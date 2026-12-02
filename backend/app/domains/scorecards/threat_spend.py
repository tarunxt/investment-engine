"""Reserve Threats provider calls for both markets before any upstream dispatch."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select

from app.core.config import settings
from app.domains.ai_providers.base import FROZEN_THREATS_TIMEOUT_SECONDS
from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.auth.models import User
from app.domains.jobs.output_sources import scorecard_batch_for_job
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage, RunJob

CAP = "sc1.threats.cap"
RESERVATION = "sc1.trq."
INDIA = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class Scope:
    workflow_id: int
    user_id: int
    job_id: int
    provider: str
    model: str
    deadline: int
    budget_paise: int | None


def _paise(inr):
    return int(Decimal(str(inr)) * 100) if inr is not None else None


def _cap(workflow_id):
    return select(Stage).where(Stage.workflow_id == workflow_id, Stage.stage == CAP)


async def authorize(db, workflow, requested_inr, *, evidence_only):
    """Keep a single approval across all new attempts and revisions of this workflow."""
    from app.domains.runs.spend_guard import SpendLimitError

    saved = await db.scalar(_cap(workflow.id))
    requested = _paise(requested_inr)
    if saved is not None:
        cap = saved.summary_json["budget_paise"]
        if requested is not None and cap != requested:
            raise SpendLimitError("Keep the original Threats spending limit for this workflow.")
        return cap
    if not evidence_only:
        db.add(Stage(workflow_id=workflow.id, stage=CAP, status="completed",
                     summary_json={"budget_paise": requested}))
    return requested


def bind(db, job):
    """Bind the request to its saved assignment rather than its editable prompt."""
    batch = scorecard_batch_for_job(job)
    if not batch or batch.get("card") != "threats" or batch.get("threat_protocol") != 1:
        return None
    from app.domains.runs.spend_guard import SpendLimitError

    data = Stage.summary_json
    query = select(Stage).join(Workflow).join(RunJob, RunJob.run_id == Stage.run_id).where(
        RunJob.job_id == job.id, RunJob.stage == 1, Stage.stage.startswith("sc1.a."),
        Workflow.user_id == job.user_id, Workflow.portfolio == job.auto_rebalance_portfolio,
        Workflow.sequence == job.auto_rebalance_sequence, data["card"].as_string() == "threats",
        data["threat_work"]["deadline"].as_integer().is_not(None),
    )
    record = db.scalars(query).one_or_none()
    if record is None:
        raise SpendLimitError("Threats assignment unavailable. No model request sent.")
    config, work = record.summary_json["settings"], record.summary_json["threat_work"]
    index = batch.get("threat_batch")
    batches = config.get("threat_batches", ())
    deadline = work.get("deadline")
    if (config.get("evidence_only") or type(index) is not int or not 0 <= index < len(batches)
            or batches[index] != batch.get("threat_targets") or type(deadline) is not int
            or config.get("targets") != [{"provider": job.provider, "model": job.model}]):
        raise SpendLimitError("Threats assignment differs from its authorization. No model request sent.")
    cap = db.scalar(_cap(record.workflow_id))
    amount = cap.summary_json["budget_paise"] if cap is not None else _paise(config.get("estimated_budget_inr"))
    return Scope(record.workflow_id, job.user_id, job.id, job.provider, job.model, deadline, amount)


def _account_day(now):
    return now.astimezone(INDIA).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _receipts(user_id, workflow_id, now):
    start = min(_account_day(now), now - timedelta(seconds=FROZEN_THREATS_TIMEOUT_SECONDS + 10))
    return select(Stage).join(Workflow).where(
        Workflow.user_id == user_id, Stage.stage.startswith(RESERVATION),
        or_(Stage.workflow_id == workflow_id, Stage.started_at >= start),
    )


def _utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _quote(provider, model, budget_paise):
    from app.domains.runs.spend_guard import SpendLimitError, request_quote

    try:
        return request_quote(provider, model)
    except SpendLimitError:
        if budget_paise is not None or settings.threats_account_daily_paise is not None:
            raise
        return None, None


def _capacity(receipts, workflow_id, budget_paise, request_paise, now):
    scoped = [row for row in receipts if row.workflow_id == workflow_id]
    daily = [row for row in receipts if _utc(row.started_at) >= _account_day(now)]
    limits = [
        (settings.threats_workflow_request_limit - len(scoped), "Threats workflow request limit reached."),
        (settings.threats_account_daily_request_limit - len(daily), "Account daily Threats request limit reached."),
    ]
    for limit, rows, label in ((budget_paise, scoped, "Threats workflow spending limit"),
                               (settings.threats_account_daily_paise, daily, "Account daily Threats spending limit")):
        if limit is not None:
            reservations = [row.summary_json.get("reserved_paise") for row in rows]
            if any(value is None for value in reservations) or request_paise is None:
                return 0, f"{label} cannot be verified against earlier requests."
            remaining = limit - sum(reservations)
            if remaining < request_paise:
                return 0, f"{label} cannot cover one more request."
            if request_paise:
                limits.append((remaining // request_paise, f"{label} reached."))
    capacity, reason = min(limits, key=lambda value: value[0])
    return max(0, capacity), reason


async def preview(db, workflow, config):
    from app.domains.runs.spend_guard import SpendLimitError

    target = config["targets"][0]
    budget_paise = _paise(config.get("estimated_budget_inr"))
    now = datetime.now(timezone.utc)
    try:
        amount, _ = _quote(target["provider"], target["model"], budget_paise)
    except SpendLimitError as exc:
        return 0, str(exc)
    rows = (await db.scalars(_receipts(workflow.user_id, workflow.id, now))).all()
    return _capacity(rows, workflow.id, budget_paise, amount, now)


def reserve(db, scope, provider, model, phase, attempt_id):
    from app.domains.runs.spend_guard import SpendLimitError

    if phase != "request" or (provider, model) != (scope.provider, scope.model):
        raise SpendLimitError("Threats permits one assigned model request per job.")
    now = datetime.now(timezone.utc)
    if now.timestamp() >= scope.deadline:
        raise SpendLimitError("Threats analysis deadline expired. No model request sent.")
    amount, reference = _quote(provider, model, scope.budget_paise)
    # Serialize the owner across both markets. SQLite's write transaction supplies
    # the same guarantee for offline execution where FOR UPDATE is unavailable.
    if db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    if db.scalar(select(User.id).where(User.id == scope.user_id).with_for_update()) is None:
        raise SpendLimitError("Threats account unavailable. No model request sent.")
    rows = db.scalars(_receipts(scope.user_id, scope.workflow_id, now)).all()
    if any(row.job_id == scope.job_id for row in rows):
        raise SpendLimitError("This Threats job already dispatched its one provider request.")
    capacity, reason = _capacity(rows, scope.workflow_id, scope.budget_paise, amount, now)
    if not capacity:
        raise SpendLimitError(reason)
    earliest = now.timestamp() - FROZEN_THREATS_TIMEOUT_SECONDS - 10
    active = {row.summary_json["attempt_id"] for row in rows if _utc(row.started_at).timestamp() > earliest}
    if len(active) >= settings.threats_account_concurrent_request_limit:
        finished = set(db.scalars(select(ApiUsageAttemptEvent.attempt_id).where(
            ApiUsageAttemptEvent.user_id == scope.user_id, ApiUsageAttemptEvent.attempt_id.in_(active),
            ApiUsageAttemptEvent.event_kind == "finished",
        )))
        if len(active - finished) >= settings.threats_account_concurrent_request_limit:
            raise SpendLimitError("Account Threats concurrency limit reached. No model request sent.")
    key = RESERVATION + sha256(attempt_id.encode()).hexdigest()[:24]
    db.add(Stage(workflow_id=scope.workflow_id, stage=key, job_id=scope.job_id,
                 started_at=now, status="completed",
                 summary_json={"attempt_id": attempt_id, "reserved_paise": amount, "contract_ref": reference,
                               "provider": provider, "model": model}))


async def usage(db, jobs):
    """Count reliable event-level observations including failed upstream calls."""
    if not jobs:
        return {"requests_reserved": 0, "requests_observed": 0, "requests_finished": 0,
                "unknown_cost_requests": 0, "provider_latency_ms": 0, "reserved_paise": 0}
    ids = [job.id for job in jobs]
    receipts = (await db.scalars(select(Stage.summary_json).where(
        Stage.job_id.in_(ids), Stage.stage.startswith(RESERVATION),
    ))).all()
    observations = (await db.scalars(select(ApiUsageAttemptEvent).where(
        ApiUsageAttemptEvent.job_id.in_(ids),
    ))).all()
    finished = [row for row in observations if row.event_kind == "finished"]
    measured = [row for row in finished if row.tariff_estimated_cost_usd is not None]
    costs = [row.tariff_estimated_cost_usd for row in measured]
    amounts = [row["reserved_paise"] for row in receipts]
    count = len({row.attempt_id for row in observations})
    result = {"requests_reserved": len(receipts), "requests_observed": count, "requests_finished": len(finished),
              "unknown_cost_requests": max(count, len(receipts)) - len(measured),
              "reserved_paise": sum(amounts) if amounts and all(value is not None for value in amounts) else None,
              "provider_latency_ms": round(sum(row.latency_ms or 0 for row in finished)),
              "estimated_usd": round(sum(costs), 6) if costs else None}
    for field, name in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                        ("cache_read_input_tokens", "cache_hit_input_tokens"), ("cache_miss_input_tokens", "cache_miss_input_tokens"),
                        ("reasoning_tokens", "reasoning_tokens")):
        values = [(row.reported_usage or {}).get(field) for row in finished]
        if field == "reasoning_tokens":
            for index, row in enumerate(finished):
                raw = row.reported_usage or {}
                values[index] = next((value for value in (values[index],
                    (raw.get("output_tokens_details") or {}).get(field),
                    (raw.get("completion_tokens_details") or {}).get(field)) if type(value) is int), None)
        if any(type(value) is int for value in values):
            result[name] = sum(value for value in values if type(value) is int)
    return result
