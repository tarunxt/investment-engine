"""Run-wide INR admission, using reserved records in the workflow-stage ledger.

A reservation is committed before its transport is called. Uncertain dispatches
keep their entire liability. Estimates and incomplete usage reports cannot
release capacity for another stage or retry.
"""
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import TYPE_CHECKING

from sqlalchemy import select, tuple_, update
from sqlalchemy.exc import SQLAlchemyError

from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage, Run, RunJob
from app.infrastructure.database.sync_session import SyncSessionLocal

if TYPE_CHECKING:
    from app.domains.scorecards.threat_spend import Scope

BUDGET_STAGE = "sc1.budget.v1"
MAX_PAISE = 10_000_000
EQUITY_PORTFOLIOS = frozenset({"india", "indmoney_us"})


class SpendLimitError(RuntimeError):
    """A provider call cannot be authorized under the workflow budget."""


@dataclass(frozen=True)
class RunBudget:
    root_id: int | None
    user_id: int
    job_id: int
    portfolio: str
    threats: "Scope | None" = None
    rebalance_observation: bool = False


_active: ContextVar[RunBudget | None] = ContextVar("equity_run_budget", default=None)


def budget_active() -> bool:
    return _active.get() is not None


def _amounts(record: dict) -> tuple[int, int]:
    limit, held = record.get("limit_paise"), record.get("held_paise")
    if (record.get("version") != 1 or type(limit) is not int or type(held) is not int
            or not 0 <= held <= limit <= MAX_PAISE):
        raise SpendLimitError("Run spending authorization is invalid; no paid work authorized.")
    return limit, held


def _receipt(record: dict | None) -> dict:
    if record is None:
        return {"max_cost_inr": None, "headroom_inr": None}
    limit, held = _amounts(record)
    return {"max_cost_inr": limit / 100, "headroom_inr": (limit - held) / 100}


def _lookup(user_id: int, portfolio: str, sequence: int):
    return select(Stage).join(Workflow, Workflow.id == Stage.workflow_id).where(
        Workflow.user_id == user_id, Workflow.portfolio == portfolio, Workflow.sequence == sequence,
        Stage.stage == BUDGET_STAGE,
    )


async def attach_budget(db, workflow, *, limit_paise: int | None, parent_sequence: int | None) -> dict:
    """Attach before the transaction that creates the new workflow commits."""
    if parent_sequence is not None:
        portfolio = workflow.portfolio
        parent = await db.scalar(select(Workflow.id).where(
            Workflow.user_id == workflow.user_id, Workflow.portfolio == portfolio,
            Workflow.sequence == parent_sequence))
        if parent is None:
            raise SpendLimitError("The original workflow was not found for this account.")
        source = await db.scalar(_lookup(workflow.user_id, portfolio, parent_sequence))
        if source is not None:
            root = source
            if "root_id" in source.summary_json:
                root = await db.scalar(_root_query(source.summary_json["root_id"], workflow.user_id, portfolio))
            if root is None:
                raise SpendLimitError("Original workflow spending authorization is unavailable.")
            maximum, _ = _amounts(root.summary_json)
            if limit_paise is not None and limit_paise != maximum:
                raise SpendLimitError("A recovery must retain its original whole-run spending limit.")
            await db.flush()
            db.add(Stage(workflow_id=workflow.id, stage=BUDGET_STAGE, status="completed",
                         summary_json={"version": 1, "root_id": root.id}))
            return _receipt(root.summary_json)
    if limit_paise is None:
        return _receipt(None)
    payload = {"version": 1, "limit_paise": limit_paise, "held_paise": 0}
    receipt = _receipt(payload)
    await db.flush()
    db.add(Stage(workflow_id=workflow.id, stage=BUDGET_STAGE, status="completed", summary_json=payload))
    return receipt


def _root_query(root_id, user_id, portfolio):
    return select(Stage).join(Workflow, Workflow.id == Stage.workflow_id).where(
        Stage.id == root_id, Stage.stage == BUDGET_STAGE, Workflow.portfolio == portfolio,
        Workflow.user_id == user_id)


def _observation_budget(root_id, user_id, portfolio, job_id):
    from app.domains.scorecards.storage import of_kind
    return select(Stage).join(Workflow, Workflow.id == Stage.workflow_id).where(
        Stage.id == root_id, Stage.job_id == job_id, of_kind("rebalance_observation"),
        Workflow.user_id == user_id, Workflow.portfolio == portfolio, Workflow.status != "cancelled",
        Stage.status == "queued",
    )


async def history_budgets(db, workflows):
    scopes = {w.id: (w.user_id, w.portfolio) for w in workflows if w.portfolio in EQUITY_PORTFOLIOS}
    if not scopes:
        return {}
    records = list((await db.scalars(select(Stage).where(
        Stage.workflow_id.in_(scopes), Stage.stage == BUDGET_STAGE))).all())
    roots = {r.id: (r, scopes[r.workflow_id]) for r in records if "root_id" not in r.summary_json}
    missing = {r.summary_json["root_id"] for r in records if "root_id" in r.summary_json} - roots.keys()
    if missing:
        rows = await db.execute(select(Stage, Workflow.user_id, Workflow.portfolio)
            .join(Workflow, Workflow.id == Stage.workflow_id).where(
                Stage.id.in_(missing), Stage.stage == BUDGET_STAGE,
                tuple_(Workflow.user_id, Workflow.portfolio).in_(set(scopes.values()))))
        roots.update({r.id: (r, (owner, portfolio)) for r, owner, portfolio in rows})
    receipts = {}
    for record in records:
        root = roots.get(record.summary_json.get("root_id", record.id))
        if root is None or root[1] != scopes[record.workflow_id]:
            raise SpendLimitError("Original workflow spending authorization is unavailable.")
        receipts[record.workflow_id] = _receipt(root[0].summary_json)
    return receipts


def bind_job_budget(db, job):
    portfolio = getattr(job, "auto_rebalance_portfolio", None)
    sequence = getattr(job, "auto_rebalance_sequence", None)
    from app.domains.scorecards import rebalance_observation_policy as observation
    marked, observation_id = observation.job_marker(job)
    if marked:
        from app.domains.scorecards.rebalance_lean import FLASH_MODEL, LEAN_ROUTE
        from app.domains.jobs.output_sources import scorecard_batch_for_job

        batch = scorecard_batch_for_job(job)
        if (type(observation_id) is not int or observation_id <= 0 or portfolio not in EQUITY_PORTFOLIOS
                or sequence is not None or observation.campaign_limit(job.user_id) is None
                or job.provider != "deepseek" or job.model != FLASH_MODEL or not batch
                or batch.get("card") != "rebalance" or batch.get("rebalance_route") != LEAN_ROUTE
                or batch.get("rebalance_challenger_model") is not None):
            raise SpendLimitError("The Rebalance observation has no valid spending authorization.")
        row = db.scalar(_observation_budget(observation_id, job.user_id, portfolio, job.id))
        if row is None or row.summary_json.get("revision_id") != batch.get("rebalance_v2"):
            raise SpendLimitError("The Rebalance observation spending authorization is unavailable.")
        _amounts(row.summary_json)
        return _active.set(RunBudget(row.id, job.user_id, job.id, portfolio, rebalance_observation=True))
    if portfolio not in EQUITY_PORTFOLIOS or sequence is None:
        # Older persisted jobs may only carry the workflow identity on the parent.
        from sqlalchemy import inspect
        from app.domains.jobs.models import Job
        if isinstance(job, Job) and inspect(job).persistent:
            linked = set(db.execute(select(Run.auto_rebalance_portfolio, Run.auto_rebalance_sequence)
                .join(RunJob, RunJob.run_id == Run.id).where(
                    RunJob.job_id == job.id, Run.user_id == job.user_id,
                    Run.auto_rebalance_portfolio.in_(EQUITY_PORTFOLIOS),
                    Run.auto_rebalance_sequence.is_not(None))).all())
            if len(linked) > 1 or any(portfolio not in (None, p) or sequence not in (None, n)
                                      for p, n in linked):
                raise SpendLimitError("Conflicting workflow identity; no paid work authorized.")
            if linked:
                portfolio, sequence = linked.pop()
        if portfolio not in EQUITY_PORTFOLIOS or sequence is None:
            return _active.set(None)
    row = db.scalar(_lookup(job.user_id, portfolio, sequence))
    from app.domains.scorecards.threat_spend import bind as bind_threats

    threats = bind_threats(db, job)
    if row is None:
        return _active.set(RunBudget(None, job.user_id, job.id, portfolio, threats) if threats else None)
    data = row.summary_json
    if not isinstance(data, dict) or data.get("version") != 1:
        raise SpendLimitError("Invalid workflow spending authorization.")
    return _active.set(RunBudget(data.get("root_id", row.id), job.user_id, job.id, portfolio, threats))

def reset_job_budget(token):
    if token is not None:
        _active.reset(token)


def _quote(ceilings, provider, model, phase):
    # Each exact operation needs a documented contractual upper bound covering
    # input, output, cached/reasoning tokens, taxes, FX and any bundled tools.
    entry = ceilings.get(f"{provider}:{model or '-'}:{phase}")
    message = f"No verified all-in INR ceiling for {provider}/{model or '-'}/{phase}; dispatch declined."
    if not isinstance(entry, dict):
        raise SpendLimitError(message)
    amount, reference = entry.get("max_paise"), entry.get("contract_ref")
    try:
        expiry = datetime.fromisoformat(entry["valid_until"])
    except (TypeError, ValueError, KeyError):
        raise SpendLimitError(message) from None
    if (expiry.tzinfo is None or expiry <= datetime.now(timezone.utc) or type(amount) is not int
            or amount < 0 or not isinstance(reference, str) or not reference.strip() or len(reference) > 128):
        raise SpendLimitError(message)
    return amount, reference


def request_ceiling_paise(provider, model):
    return request_quote(provider, model)[0]


def request_quote(provider, model):
    from app.core.config import settings
    return _quote(settings.zerodha_run_charge_ceilings, provider, model, "request")


async def check_run_requests(db, command, targets):
    """Reject an unaffordable set of first calls before saving jobs or queue obligations."""
    portfolio = command.auto_rebalance_portfolio
    if portfolio not in EQUITY_PORTFOLIOS or command.auto_rebalance_sequence is None:
        return
    budget = await db.scalar(_lookup(command.user_id, portfolio, command.auto_rebalance_sequence))
    if budget is None:
        return
    record = budget.summary_json
    if "root_id" in record:
        root = await db.scalar(_root_query(record["root_id"], command.user_id, portfolio))
        if root is None:
            raise SpendLimitError("Original workflow spending authorization is unavailable.")
        record = root.summary_json
    limit, held = _amounts(record)
    per_batch = sum(request_ceiling_paise(t.provider, t.model) for t in targets)
    required = per_batch * max(1, len(command.batch_prompts))
    if required > limit - held:
        raise SpendLimitError(
            f"First model requests require INR {required / 100:.2f} in reservations; "
            f"INR {(limit - held) / 100:.2f} remains in this workflow."
        )


async def request_capacity(db, workflow, provider, model):
    """Preview first-call admission. Transport reservations still enforce the shared limit."""
    receipt = (await history_budgets(db, [workflow])).get(workflow.id)
    if not receipt:
        return None, None
    try:
        amount = request_ceiling_paise(provider, model)
    except SpendLimitError as exc:
        return 0, str(exc)
    available = round(receipt["headroom_inr"] * 100)
    if amount == 0:
        return None, None  # The verified first request consumes no budget capacity.
    if available < amount:
        return 0, f"Run has INR {available/100:.2f} available; one request requires INR {amount/100:.2f}."
    return available // amount, None


def reserve_transport(provider, model, phase, attempt_id, *, session_factory=None):
    context = _active.get()
    if context is None:
        return
    from app.core.config import settings
    quote = _quote(settings.zerodha_run_charge_ceilings, provider, model, phase) if context.root_id is not None else None
    # The root row serializes workers from every stage and recovery. The
    # compare-and-swap also protects dialects which ignore SELECT FOR UPDATE.
    try:
        with (session_factory or SyncSessionLocal)() as db, db.begin():
            if context.threats is not None:
                from app.domains.scorecards.threat_spend import reserve

                reserve(db, context.threats, provider, model, phase, attempt_id)
            if quote is None:
                return
            amount, reference = quote
            if context.rebalance_observation:
                from app.domains.scorecards.rebalance_observation_policy import campaign_limit
                if campaign_limit(context.user_id) is None:
                    raise SpendLimitError("Rebalance observation spending is disabled for this account.")
                query = _observation_budget(context.root_id, context.user_id, context.portfolio, context.job_id)
            else:
                query = _root_query(context.root_id, context.user_id, context.portfolio)
            root = db.scalar(query.with_for_update(of=Stage))
            if root is None:
                raise SpendLimitError("Run spending authorization disappeared; dispatch declined.")
            limit, held = _amounts(root.summary_json)
            if held + amount > limit:
                raise SpendLimitError(
                    f"Whole-run spending limit: INR {(limit-held)/100:.2f} remaining; "
                    f"this call needs an INR {amount/100:.2f} reservation.")
            result = db.execute(update(Stage).where(
                Stage.id == root.id, Stage.summary_json["held_paise"].as_integer() == held,
            ).values(summary_json={**root.summary_json, "held_paise": held + amount})
                .execution_options(synchronize_session=False))
            if result.rowcount != 1:
                raise SpendLimitError("Concurrent budget reservation; this call was not dispatched.")
            key = "sc1.inr." + sha256(attempt_id.encode()).hexdigest()[:24]
            db.add(Stage(workflow_id=root.workflow_id, stage=key, job_id=context.job_id, status="completed",
                         summary_json={"version": 1, "attempt_id": attempt_id, "provider": provider,
                                       "model": model, "phase": phase, "held_paise": amount,
                                       "contract_ref": reference}))
    except SQLAlchemyError as exc:
        raise SpendLimitError("Could not confirm the run spending reservation; dispatch declined.") from exc
