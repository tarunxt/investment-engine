"""Owner-approved, capped risk-only assessments; never mutate scorecard ranks."""
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog, User
from app.domains.auth.workflow_models import read_stage_models
from app.domains.scorecards import storage, threat_workflow, threat_spend
from app.domains.scorecards.threat_lineage import cutoff

from .anti_churning_service import verified_schedule_for

log = logging.getLogger(__name__)
ACTION = "anti_churning.risk_opt_in"
BUDGET = 5


async def quoted_model(db, owner, cap_paise):
    """Preflight only: read the configured route and its contractual ceiling.

    This is also safe to run on a status read, so a deferred automatic
    assessment cannot appear as an unexplained 'not requested' after reload.
    No reservation, provider call or preference mutation occurs here.
    """
    from app.domains.runs.spend_guard import request_quote, SpendLimitError

    choices = (await read_stage_models(db, owner)).get("threats", ["deepseek::deepseek-v4-flash"])
    if not choices:
        raise HTTPException(422, "Select a Threats model in your workflow preferences")
    # Try only the owner's saved choices, in order. A fallback must have
    # its own verified quote within the very same allowance; no additional
    # request, implicit model choice or relaxation of the cap is authorized.
    notices = []
    for choice in choices:
        if not isinstance(choice, str) or choice.count("::") != 1 or not all(choice.split("::")):
            notices.append("The Threats model preference is invalid")
            continue
        provider, model = choice.split("::")
        try:
            amount, _ = request_quote(provider, model)
        except SpendLimitError as exc:
            notices.append(str(exc))
            continue
        if amount > cap_paise:
            notices.append(f"One verified model request requires ₹{amount / 100:.2f}; the Threats allowance is ₹{cap_paise / 100:.2f}.")
            continue
        return provider, model
    raise HTTPException(422, " · ".join(dict.fromkeys(notices)))


async def risk_preflight(db, owner, portfolio, final):
    """Common non-dispatch checks for manual, scheduled and status paths."""
    if (final.result_json or {}).get("analysis_only"):
        raise HTTPException(409, "PARTIAL / ANALYSIS-ONLY: paid Threats admission is blocked")
    if not threat_workflow.enabled(portfolio):
        raise HTTPException(503, "The verified Threats queue is disabled")
    revision = await storage.lookup(db, owner, portfolio, "revision", final.data["revision_id"], card="threats")
    if not revision or revision.manifest.get("strategy") != "og":
        raise HTTPException(422, "An OG revision is required")
    if revision.manifest.get("analysis_only"):
        raise HTTPException(409, "PARTIAL / ANALYSIS-ONLY: paid Threats admission is blocked")
    now = datetime.now(timezone.utc)
    schedule = await verified_schedule_for("india" if portfolio == "india" else "us", now, db=db)
    stamp = cutoff(revision.manifest.get("as_of"))
    if not schedule or not stamp or not max(schedule.values()) <= stamp <= now:
        raise HTTPException(409, "A fresh completed-session OG scan is required for a risk assessment")
    saved = await db.scalar(threat_spend._cap(final.row.workflow_id))
    cap = saved.summary_json["budget_paise"] if saved else BUDGET * 100
    if type(cap) is not int or not 0 < cap <= BUDGET * 100:
        raise HTTPException(409, "Existing Threats allowance is incompatible with the anti-churning cap")
    provider, model = await quoted_model(db, owner, cap)
    return revision, cap, provider, model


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
    if (final.result_json or {}).get("analysis_only"):
        return {"enabled": enabled, "budget_inr": BUDGET, "attempt_id": None,
                "status": "admission_blocked", "analysis_only": True,
                "notice": "PARTIAL / ANALYSIS-ONLY: paid Threats admission is blocked"}
    revision_id = final.data["revision_id"]
    row = await db.scalar(select(storage.Stage).where(
        storage.Stage.workflow_id == final.row.workflow_id,
        storage.of_kind("attempt", revision_id),
        storage.Stage.summary_json["card"].as_string() == "threats",
    ).order_by(storage.Stage.id.desc()).limit(1))
    result = {"enabled": enabled, "budget_inr": BUDGET, "attempt_id": row.id if row else None,
              "status": row.status if row else "not_requested"}
    if enabled and not row:
        try:
            latest = await storage.latest_final(db, owner, portfolio)
            if not latest or latest.id != final.id:
                raise HTTPException(409, "Only the latest saved final can be assessed")
            await risk_preflight(db, owner, portfolio, final)
        except HTTPException as exc:
            result.update(status="admission_blocked", notice=str(exc.detail))
    return result


async def enqueue(db, user, portfolio, final_id):
    from app.domains.scorecards.router import Start, workflow
    from app.domains.runs.schemas import RunModelTarget
    final = await storage.latest_final(db, user.id, portfolio)
    if not final or final.id != final_id:
        raise HTTPException(409, "Only the latest saved final can be assessed")
    if (final.result_json or {}).get("analysis_only"):
        raise HTTPException(409, "PARTIAL / ANALYSIS-ONLY: paid Threats admission is blocked")
    revision_id = final.data["revision_id"]
    wf = await workflow(db, user.id, portfolio, final.result_json["sequence"])
    existing = await db.scalar(select(storage.Stage).where(
        storage.Stage.workflow_id == wf.id,
        storage.of_kind("attempt", revision_id),
        storage.Stage.summary_json["card"].as_string() == "threats",
    ).order_by(storage.Stage.id.desc()).limit(1))
    if existing:
        return {"id": existing.id, "status": existing.status}
    revision, cap, provider, model = await risk_preflight(db, user.id, portfolio, final)
    body = Start(request_key=f"anti-churn-{revision.id}", sequence=wf.sequence,
                 targets=[RunModelTarget(provider=provider, model=model)],
                 estimated_budget_inr=cap / 100)
    return await threat_workflow.admit(db, user, portfolio, revision, body, risk_only=True)


async def configure(db, user, portfolio, final_id, enabled):
    # Validate ownership before storing preference, but retain explicit opt-in
    # if a particular final is stale; the next eligible publication can run.
    owner = user.id
    state = await settings(db, owner, portfolio, final_id)
    if state.get("analysis_only"):
        raise HTTPException(409, state["notice"])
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
                    if state["attempt_id"] or state["status"] == "admission_blocked":
                        if state.get("notice"):
                            log.info("Anti-churning risk admission deferred owner=%s portfolio=%s: %s", owner, portfolio, state["notice"])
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
