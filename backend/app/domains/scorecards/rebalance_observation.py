"""Run the lean candidate against an owned, immutable incumbent case."""
from decimal import Decimal
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.jobs.execution_claim import KEY as CLAIM_KEY
from app.domains.jobs.models import Job
from app.domains.jobs.output_sources import SOURCE_CONTEXT_KIND
from app.domains.runs.spend_guard import SpendLimitError, request_ceiling_paise
from app.infrastructure.database.outbox.dispatch import dispatch_one, obligation
from app.infrastructure.database.outbox.models import OutboxMessage
from app.infrastructure.database.session import AsyncSessionLocal, get_async_db
from app.shared.types import JobStatus

from . import rebalance_observation_policy as admission, rebalance_policy, rebalance_progress, storage
from .prompts import build_prompt
from .rebalance_lean import DEFAULT_REQUEST_LIMIT, FLASH_MODEL, LEAN_ROUTE


router = APIRouter()
log = logging.getLogger(__name__)
PORTFOLIOS = {"india": "india", "indmoney_us": "us"}
Portfolio = Literal["india", "indmoney_us"]
PositiveID = Annotated[int, Path(gt=0)]
KIND = "rebalance_observation"
IDENTITY = "rebalance-observation/" + rebalance_policy.VERSION + "/" + LEAN_ROUTE


class ObservationStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_cost_inr: Decimal = Field(ge=Decimal("0.01"), le=admission.MAX_CASE_PAISE / 100, decimal_places=2)

    @field_validator("max_cost_inr", mode="before")
    @classmethod
    def numeric_cap(cls, value):
        if type(value) not in (int, float, Decimal):
            raise ValueError("Enter an INR amount as a number.")
        return value


def _response(*, enabled, reason=None, observation=None, first=None, ceiling=None):
    can_start = enabled and reason is None and observation is None and ceiling is not None
    return {
        "enabled": enabled, "can_start": can_start, "reason": reason, "model": FLASH_MODEL,
        "minimum_cap_inr": first / 100 if first is not None else None,
        "maximum_cap_inr": ceiling / 100 if ceiling is not None else None,
        "recommended_cap_inr": min(ceiling, first * DEFAULT_REQUEST_LIMIT) / 100 if can_start else None,
        "observation": observation,
    }


async def _baseline(db, owner, portfolio, baseline_id):
    stage, workflow = storage.Stage, storage.Workflow
    data = stage.summary_json
    result = data["result"]
    row = (await db.execute(select(
        stage.workflow_id, stage.run_id, stage.status, workflow.status.label("workflow_status"),
        data["revision_id"].as_integer().label("revision_id"), data["settings"].label("settings"),
        data["card"].as_string().label("card"),
        data["data_recovery"].as_boolean().label("data_recovery"),
        data["recovered_from"].as_integer().label("recovered_from"),
        result["rebalance_version"].as_integer().label("version"),
        result["recovered_from"].as_integer().label("result_recovered_from"),
    ).join(workflow).where(
        stage.id == baseline_id, storage.of_kind("attempt"),
        workflow.user_id == owner, workflow.portfolio == portfolio,
    ))).one_or_none()
    if not row or row.card != "rebalance":
        raise HTTPException(404, "Rebalance output was not found.")
    return row


def _original_problem(baseline):
    settings = baseline.settings or {}
    old = settings.get("rebalance_policy") or {}
    if (baseline.workflow_status == "cancelled" or baseline.status not in {"completed", "partial", "unassessed"}
            or baseline.run_id is None or baseline.version != 2 or baseline.data_recovery or baseline.recovered_from
            or baseline.result_recovered_from or settings.get("parent") or not settings.get("packet_id")
            or old.get("mode") not in {None, "shadow"}):
        return "Select a terminal original Rebalance output with its frozen evidence."
    return None


async def _existing(db, baseline):
    return await storage.by_key(db, KIND, IDENTITY, workflow_id=baseline.workflow_id, revision_id=baseline.revision_id)


def _frozen_query(kind, item_id, workflow_id):
    return select(storage.Stage).where(
        storage.Stage.id == item_id, storage.Stage.workflow_id == workflow_id, storage.of_kind(kind),
    )


def _frozen_inputs(revision, packet, portfolio):
    if not revision or not packet or packet.summary_json.get("revision_id") != revision.id:
        return None
    manifest = storage.Document(revision, "rebalance").manifest
    research = packet.summary_json.get("research") or {}
    keys = [stock["listing"] for stock in manifest["stocks"]]
    packets = research.get("packets") or {}
    if (manifest.get("market") != PORTFOLIOS[portfolio] or manifest.get("strategy") not in rebalance_policy.STRATEGIES
            or research.get("version") != 4 or not keys or len(set(keys)) != len(keys)
            or set(keys) != set(packets)):
        return None
    eligible = sorted(key for key in keys if (packets[key].get("allowed") or {}).get("cruxx"))
    if not eligible:
        return None
    return manifest, research, eligible


async def _limits(db, owner, campaign):
    data = storage.Stage.summary_json
    allocated = await db.scalar(select(func.sum(data["limit_paise"].as_integer())).join(storage.Workflow).where(
        storage.of_kind(KIND), storage.Workflow.user_id == owner,
    ))
    ceiling = min(admission.MAX_CASE_PAISE, max(0, campaign - (allocated or 0)))
    try:
        first = max(1, request_ceiling_paise("deepseek", FLASH_MODEL))
    except SpendLimitError as exc:
        return None, ceiling, str(exc)
    reason = "The remaining research allowance is below the verified request ceiling." if ceiling < first else None
    return first, ceiling, reason


def _project(manifest, research, policy, job=None, eligible=None):
    jobs = [(job, 0, eligible, [], research)] if job is not None else []
    result = rebalance_progress.project_records(manifest, jobs, research, {**policy, "mode": "candidate"})
    rows = [{key: row.get(key) for key in ("listing", "score", "coverage", "action")} for row in result["rows"]]
    return {"rows": rows, "scored": sum(row["score"] is not None for row in rows),
            "rebalance_version": result["rebalance_version"], "job_ids": result["job_ids"],
            "model_routing": result.get("model_routing")}


def _view(observation, job_status, outbox_state, claim_state, job_error=None):
    data = observation.data
    result = observation.result_json
    preview = result or data["preview"]
    if result:
        status = data["result_status"]
    elif job_status == JobStatus.FAILED and "cancelled" in (job_error or "").lower():
        status = "cancelled"
    elif claim_state == "reconciliation_needed":
        status = "reconciliation"
    elif job_status == JobStatus.PROCESSING:
        status = "processing"
    elif job_status in JobStatus.terminal() or outbox_state == "uncertain":
        status = "reconciliation"
    elif job_status is None or outbox_state in {"dead_letter", "suppressed"}:
        status = "failed"
    else:
        status = "queued"
    return {
        "id": observation.id, "baseline_id": data["baseline_id"], "status": status,
        "job_id": observation.row.job_id, "model": FLASH_MODEL,
        "max_cost_inr": data["limit_paise"] / 100, "reserved_inr": data["held_paise"] / 100,
        "scored": preview["scored"], "expected": len(preview["rows"]), "rows": preview["rows"],
    }


async def _read_view(db, observation, owner):
    job = (await db.execute(select(
        Job.status, OutboxMessage.state, Job.runtime_metadata_json[CLAIM_KEY]["state"].as_string(), Job.error_message,
    ).outerjoin(OutboxMessage, OutboxMessage.job_id == Job.id).where(
        Job.id == observation.row.job_id, Job.user_id == owner,
    ))).one_or_none()
    return _view(observation, *(job or (None, None, None, None)))


async def _deliver(message_id):
    try:
        async with AsyncSessionLocal() as db:
            await dispatch_one(db, message_id)
    except Exception:
        log.exception("Could not deliver Rebalance observation obligation %s", message_id)


async def _publish_pending_on_retry(db, existing, background):
    # A replay can recover a missed post-commit callback. The outbox will not
    # publish delivered, terminal or uncertain obligations a second time.
    message = await db.scalar(select(OutboxMessage.id).where(
        OutboxMessage.job_id == existing.row.job_id, OutboxMessage.state == "pending",
    ))
    if message is not None:
        background.add_task(_deliver, message)


@router.get("/{portfolio}/attempts/{baseline_id}/rebalance-observation")
async def read_observation(portfolio: Portfolio, baseline_id: PositiveID, db: AsyncSession = Depends(get_async_db),
                           user: User = Depends(get_current_user)):
    owner = user.id
    campaign = admission.campaign_limit(owner)
    baseline = await _baseline(db, owner, portfolio, baseline_id)
    existing = await _existing(db, baseline)
    if existing:
        return _response(enabled=campaign is not None, observation=await _read_view(db, existing, owner))
    if campaign is None:
        return _response(enabled=False, reason="Live research is disabled for this account.")
    if reason := _original_problem(baseline):
        return _response(enabled=True, reason=reason)
    # The small manifest projection lets the UI identify legacy cases without
    # fetching the larger provider packet on every visit.
    manifest = (await db.execute(select(
        storage.Stage.summary_json["manifest"]["strategy"].as_string(),
        storage.Stage.summary_json["manifest"]["market"].as_string(),
    ).where(storage.Stage.id == baseline.revision_id, storage.Stage.workflow_id == baseline.workflow_id,
            storage.of_kind("revision")))).one_or_none()
    if not manifest or manifest[0] not in rebalance_policy.STRATEGIES or manifest[1] != PORTFOLIOS[portfolio]:
        return _response(enabled=True, reason="A frozen India or US strategy is required for a promotion case.")
    first, ceiling, reason = await _limits(db, owner, campaign)
    return _response(enabled=True, reason=reason, first=first, ceiling=ceiling)


@router.post("/{portfolio}/attempts/{baseline_id}/rebalance-observation")
async def start_observation(portfolio: Portfolio, baseline_id: PositiveID, body: ObservationStart,
                            background: BackgroundTasks, db: AsyncSession = Depends(get_async_db),
                            user: User = Depends(get_current_user)):
    owner = user.id
    campaign = admission.campaign_limit(owner)
    if campaign is None:
        raise HTTPException(403, "Live research is disabled for this account.")
    baseline = await _baseline(db, owner, portfolio, baseline_id)
    if reason := _original_problem(baseline):
        raise HTTPException(409, reason)
    revision = await db.scalar(_frozen_query("revision", baseline.revision_id, baseline.workflow_id))
    packet = await db.scalar(_frozen_query("packet", baseline.settings["packet_id"], baseline.workflow_id))
    inputs = _frozen_inputs(revision, packet, portfolio)
    if not inputs:
        raise HTTPException(409, "A matching frozen strategy and usable thesis evidence are required.")
    manifest, research, eligible = inputs
    policy = {"version": rebalance_policy.VERSION, "mode": "observe", "market": manifest["market"],
              "strategy": manifest["strategy"], "route": LEAN_ROUTE, "request_limit": DEFAULT_REQUEST_LIMIT}
    old = baseline.settings.get("rebalance_policy") or {}
    policy.update({key: old[key] for key in ("profile", "horizon_weeks") if key in old})
    cap = int(body.max_cost_inr * 100)
    preview = _project(manifest, research, policy)
    # Match the production lean worker's local inputs for its selective repair
    # and cache decisions. Only public thesis facts cross the provider boundary.
    prompt = build_prompt(storage.Document(revision, "rebalance"), "rebalance", eligible, [], research)
    # The same lock serializes allocations across both markets, including
    # multiple metadata requests submitting one frozen case simultaneously.
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    if existing := await _existing(db, baseline):
        out = _response(enabled=True, observation=await _read_view(db, existing, owner))
        await _publish_pending_on_retry(db, existing, background)
        await db.commit()  # Release the owner allocation lock before delivery.
        return out
    first, ceiling, reason = await _limits(db, owner, campaign)
    if reason:
        raise HTTPException(409, reason)
    if not first <= cap <= ceiling:
        raise HTTPException(409, "Choose a cap between the verified request ceiling and the available research allowance.")
    observation = await storage.append(db, baseline.workflow_id, KIND, IDENTITY, {
        "version": 1, "card": "rebalance", "baseline_id": baseline_id, "limit_paise": cap, "held_paise": 0,
        "settings": {"packet_id": packet.id, "rebalance_policy": policy, "listings": eligible},
        "preview": preview,
    }, revision_id=revision.id)
    observation.row.status = "queued"
    batch = {"kind": "equity_scorecard_batch_v1", "card": "rebalance", "listings": eligible,
             "rebalance_v2": revision.id, admission.MARKER: observation.id,
             **rebalance_policy.batch_options({**policy, "mode": "candidate"})}
    job = Job(user_id=owner, provider="deepseek", model=FLASH_MODEL, prompt=prompt, status=JobStatus.PENDING,
              auto_rebalance_portfolio=portfolio,
              request_context_json={"kind": SOURCE_CONTEXT_KIND, "market": manifest["market"], "scorecard_batch": batch})
    db.add(job)
    await db.flush()
    observation.row.job_id = job.id
    message = obligation(job)
    db.add(message)
    message_id = message.id
    out = _response(enabled=True, observation=_view(observation, job.status, "pending", None))
    await db.commit()
    background.add_task(_deliver, message_id)
    return out


def publish_terminal(db, job_id):
    """Persist the research result without running normal workflow publication."""
    job = db.get(Job, job_id)
    marked, observation_id = admission.job_marker(job)
    if not job or not marked or job.status not in JobStatus.terminal():
        return
    stage, workflow = storage.Stage, storage.Workflow
    match = db.scalar(select(stage).join(workflow).where(
        stage.id == observation_id, stage.job_id == job.id, storage.of_kind(KIND),
        workflow.user_id == job.user_id, workflow.portfolio == job.auto_rebalance_portfolio,
    ).with_for_update(of=stage).execution_options(populate_existing=True))
    if match is None or match.summary_json.get("result"):
        return
    data = match.summary_json
    settings = data["settings"]
    revision = db.scalar(_frozen_query("revision", data["revision_id"], match.workflow_id))
    packet = db.scalar(_frozen_query("packet", settings["packet_id"], match.workflow_id))
    inputs = _frozen_inputs(revision, packet, job.auto_rebalance_portfolio)
    if inputs is None or settings["listings"] != inputs[2]:
        raise ValueError("Rebalance observation no longer matches its frozen evidence.")
    manifest, research, eligible = inputs
    result = _project(manifest, research, settings["rebalance_policy"], job, eligible)
    cancelled = job.status == JobStatus.FAILED and "cancelled" in (job.error_message or "").lower()
    status = "cancelled" if cancelled else job.status.value
    if status == "completed" and (result.get("model_routing") or {}).get("stopped_reason"):
        status = "partial"
    claim = (job.runtime_metadata_json or {}).get(CLAIM_KEY, {})
    routing = result.get("model_routing") or {}
    no_provider_calls = (status in {"completed", "partial"} and claim.get("provider_started") is False
                         and data["held_paise"] == 0 and routing.get("paid_requests") == 0)
    match.summary_json = {**data, "result": result, "result_status": status,
                          **({"no_provider_calls": True} if no_provider_calls else {})}
    match.status = status
    match.completed_at = job.updated_at
    db.commit()
