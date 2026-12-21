"""Owner-approved, capped risk-only assessments; never mutate scorecard ranks."""
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog, User
from app.domains.auth.workflow_models import read_stage_models
from app.domains.scorecards import storage, threat_workflow, threat_spend
from app.domains.scorecards.threat_lineage import cutoff

from .anti_churning_service import schedule_for

log = logging.getLogger(__name__)
ACTION = "anti_churning.risk_opt_in"
BUDGET = 5


async def enabled_for(db, owner, portfolio):
    value = await db.scalar(select(ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action == ACTION,
        ActivityLog.resource_type == portfolio,
    ).order_by(ActivityLog.id.desc()).limit(1))
    return value == "true"


async def settings(db, owner, portfolio, final_id):
    enabled = await enabled_for(db, owner, portfolio)
    final = await storage.lookup(db, owner, portfolio, "final", final_id)
    if not final:
        raise HTTPException(404, "Saved final unavailable")
    revision_id = final.data["revision_id"]
    row = await db.scalar(select(storage.Stage).where(
        storage.Stage.workflow_id == final.row.workflow_id,
        storage.of_kind("attempt", revision_id),
        storage.Stage.summary_json["card"].as_string() == "threats",
    ).order_by(storage.Stage.id.desc()).limit(1))
    return {"enabled": enabled, "budget_inr": BUDGET, "attempt_id": row.id if row else None,
            "status": row.status if row else "not_requested"}


async def enqueue(db, user, portfolio, final_id):
    from app.domains.scorecards.router import Start, workflow
    from app.domains.runs.schemas import RunModelTarget
    from app.domains.runs.spend_guard import request_quote, SpendLimitError

    final = await storage.latest_final(db, user.id, portfolio)
    if not final or final.id != final_id:
        raise HTTPException(409, "Only the latest saved final can be assessed")
    if not threat_workflow.enabled(portfolio):
        raise HTTPException(503, "The verified Threats queue is disabled")
    revision = await storage.lookup(db, user.id, portfolio, "revision", final.data["revision_id"], card="threats")
    if not revision or revision.manifest.get("strategy") != "og":
        raise HTTPException(422, "An OG revision is required")
    now = datetime.now(timezone.utc)
    schedule = schedule_for("india" if portfolio == "india" else "us", now)
    stamp = cutoff(revision.manifest.get("as_of"))
    if not schedule or not stamp or not max(schedule.values()) <= stamp <= now:
        raise HTTPException(409, "A fresh completed-session OG scan is required for a risk assessment")
    wf = await workflow(db, user.id, portfolio, final.result_json["sequence"])
    existing = await db.scalar(select(storage.Stage).where(
        storage.Stage.workflow_id == wf.id,
        storage.of_kind("attempt", revision.id),
        storage.Stage.summary_json["card"].as_string() == "threats",
    ).order_by(storage.Stage.id.desc()).limit(1))
    if existing:
        return {"id": existing.id, "status": existing.status}
    # A pre-existing unlimited/higher allowance is not permission to exceed this
    # feature's finite cap. Do not change another workflow's approval.
    saved = await db.scalar(threat_spend._cap(wf.id))
    cap = saved.summary_json["budget_paise"] if saved else BUDGET * 100
    if type(cap) is not int or not 0 < cap <= BUDGET * 100:
        raise HTTPException(409, "Existing Threats allowance is incompatible with the anti-churning cap")
    choices = (await read_stage_models(db, user.id)).get("threats", ["deepseek::deepseek-v4-flash"])
    if not choices:
        raise HTTPException(422, "Select a Threats model in your workflow preferences")
    provider, model = choices[0].split("::")
    try:
        request_quote(provider, model)
    except SpendLimitError as exc:
        raise HTTPException(422, str(exc)) from exc
    body = Start(request_key=f"anti-churn-{revision.id}", sequence=wf.sequence,
                 targets=[RunModelTarget(provider=provider, model=model)],
                 estimated_budget_inr=cap / 100)
    return await threat_workflow.admit(db, user, portfolio, revision, body, risk_only=True)


async def configure(db, user, portfolio, final_id, enabled):
    # Validate ownership before storing preference, but retain explicit opt-in
    # if a particular final is stale; the next eligible publication can run.
    owner = user.id
    await settings(db, owner, portfolio, final_id)
    db.add(ActivityLog(user_id=owner, action=ACTION, resource_type=portfolio,
                       details="true" if enabled else "false"))
    await db.commit()
    if enabled:
        try:
            await enqueue(db, user, portfolio, final_id)
        except HTTPException as exc:
            await db.rollback()
            return {**await settings(db, owner, portfolio, final_id), "notice": str(exc.detail)}
    return await settings(db, owner, portfolio, final_id)


async def scan_opted_in():
    """Recover admissions independently of browser/final publication paths."""
    from sqlalchemy import func
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    try:
        async with AsyncSessionLocal() as db:
            latest = select(func.max(ActivityLog.id)).where(
                ActivityLog.action == ACTION,
            ).group_by(ActivityLog.user_id, ActivityLog.resource_type)
            scopes = (await db.execute(select(ActivityLog.user_id, ActivityLog.resource_type).where(
                ActivityLog.id.in_(latest), ActivityLog.details == "true",
                ActivityLog.resource_type.in_(("india", "indmoney_us")),
            ).order_by(ActivityLog.id))).all()
        for owner, portfolio in scopes:
            async with AsyncSessionLocal() as db:
                try:
                    final = await storage.latest_final(db, owner, portfolio)
                    if not final or not await enabled_for(db, owner, portfolio):
                        continue
                    state = await settings(db, owner, portfolio, final.id)
                    if state["attempt_id"]:
                        continue
                    user = await db.get(User, owner)
                    if user:
                        await enqueue(db, user, portfolio, final.id)
                except HTTPException as exc:
                    await db.rollback()
                    log.info("Anti-churning risk admission deferred owner=%s portfolio=%s: %s", owner, portfolio, exc.detail)
                except Exception:
                    await db.rollback()
                    log.exception("Anti-churning risk admission failed owner=%s portfolio=%s", owner, portfolio)
    finally:
        await async_engine.dispose()
