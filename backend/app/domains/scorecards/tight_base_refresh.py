"""Retry incomplete India playbook chart evidence against the original capture."""

import asyncio
import base64
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import JSON, case, cast, func, or_, select, type_coerce
from sqlalchemy.orm import aliased

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.zerodha.upstox_quote_guard import redis_client
from .csv_import_format import read_csv
from .csv_imports import add, kind, records
from .india_chart_recovery import ChartRecovery
from .og_advice_sources import india_tight_base_error
from .og_chart_advice import TIGHT_BASE_CHANNEL_POLICY, TIGHT_BASE
from .og_setup_gate import POLICY as SETUP_POLICY, SCANS

log = logging.getLogger(__name__)
SCOPE = "gpt-output-2-tight-base"
EVENT = "chart-revision"
PROGRESS = "chart-recovery"
REPAIR_GRACE = timedelta(seconds=90)
RECENT_CAPTURE_AGE = timedelta(days=4)


def scoped_scan(upload):
    return upload.get("scan", TIGHT_BASE)


def coverage_for(upload):
    return upload.get("setup_coverage") or upload.get("tight_base_coverage") or {}


def repairable(upload):
    coverage = coverage_for(upload)
    supported = (upload.get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY
                 or upload.get("setup_policy") == SETUP_POLICY and scoped_scan(upload) in SCANS)
    return (supported and coverage.get("unverified", 0) > 0
            and not coverage.get("directory_unavailable"))


def wait_for_charts(upload, now):
    return repairable(upload) and now < datetime.fromisoformat(upload["uploaded_at"]) + REPAIR_GRACE


async def revision(db, owner, upload_id, revision_id=None, *, scan=TIGHT_BASE):
    from .gpt_csv_output import scan_scope

    query = records(owner, "india", scan_scope(scan), EVENT).where(ActivityLog.resource_id == upload_id)
    if revision_id is not None:
        query = query.where(ActivityLog.id == revision_id)
    row = await db.scalar(query.order_by(ActivityLog.id.desc()).limit(1))
    return {**json.loads(row.details), "id": row.id} if row else None


async def selected_revision(db, owner, upload_id, revision_id, *, scan=TIGHT_BASE):
    if revision_id == 0:
        return None
    saved = await revision(db, owner, upload_id, revision_id, scan=scan)
    if not saved and revision_id is not None:
        raise HTTPException(404, "This chart revision is unavailable for the selected capture.")
    return saved


async def progress_record(db, owner, scope, upload_id):
    query = records(owner, "india", scope, PROGRESS).where(ActivityLog.resource_id == upload_id)
    return await db.scalar(query.order_by(ActivityLog.id.desc()).limit(1))


def save_progress(db, owner, scope, upload_id, recovery, outcome, row=None, *, requested_at=None):
    data = {"state": recovery.snapshot(), "outcome": outcome, "requested_at": requested_at}
    if row is None:
        add(db, owner, "india", scope, PROGRESS, data, upload_id)
    else:
        row.details = json.dumps(data, ensure_ascii=False, allow_nan=False)


async def progress_summary(db, owner, scope, upload_id):
    row = await progress_record(db, owner, scope, upload_id)
    if row:
        outcome = json.loads(row.details)["outcome"]
        return {key: outcome[key] for key in ("coverage", "checked_at")}
    return None


async def with_latest_evidence(db, owner, upload):
    scan = scoped_scan(upload)
    if repairable(upload) and (saved := await revision(db, owner, upload["id"], scan=scan)):
        coverage = saved["coverage"]
        return {**upload, "valid": coverage["qualified"], "chart_checked_at": saved["checked_at"],
                **({"tight_base_coverage": coverage, "tight_base_evidence_id": saved["id"]} if scan == TIGHT_BASE else
                   {"chart_evidence_id": saved["id"]}),
                **({"setup_coverage": coverage, "selection": coverage.get("selection")} if upload.get("setup_policy") else {})}
    return upload


def result(charts, coverage, checked_at, revision_id=None):
    return {"coverage": coverage, "error": india_tight_base_error(coverage), "checked_at": checked_at,
            "qualified_listings": sorted(charts), "chart_revision": revision_id}


async def recheck(db, owner, upload, source, *, requested=False):
    from .gpt_csv_output import scan_scope
    from .india_setup_selection import recovery_priority, select as select_setup
    from .og_advice_sources import india_tight_base_assessment

    scan = scoped_scan(upload)
    scope = scan_scope(scan)
    saved = await revision(db, owner, upload["id"], scan=scan)
    if saved:
        return result(saved["charts"], saved["coverage"], saved["checked_at"], saved["id"])
    original_charts = source.get("tight_base_charts", source.get("setup_charts", {}))
    if not repairable(upload):
        return result(original_charts, coverage_for(upload), upload.get("chart_checked_at", upload["uploaded_at"]))
    row = await progress_record(db, owner, scope, upload["id"])
    previous_details = row.details if row else None
    progress = json.loads(previous_details) if previous_details else {}
    if progress and not progress["outcome"]["coverage"]["unverified"]:
        return progress["outcome"]
    recovery = ChartRecovery.restore(progress.get("state"), original_charts)
    cutoff = datetime.fromisoformat(upload["data_as_of"])
    setup = upload.get("setup_policy") == SETUP_POLICY
    chart_args = {"recovery": recovery}
    if setup:
        headers, rows, _ = await asyncio.to_thread(read_csv, base64.b64decode(source["content"]),
                                                    allow_empty=source.get("verified_empty", False))
        chart_args.update(setup=scan, priority=await asyncio.to_thread(
            recovery_priority, scan, headers, rows, source["resolutions"], upload))
    charts, coverage = await india_tight_base_assessment(db, source["resolutions"], cutoff, recover=True,
                                                         directory_unavailable=bool(source.get("directory_warnings")),
                                                         owner=owner, **chart_args)
    if setup:
        charts, coverage = select_setup(scan, charts, coverage, headers, rows, source["resolutions"], upload)
    checked_at = datetime.now(timezone.utc).isoformat()
    outcome = result(charts, coverage, checked_at)
    # Commit shared exchange evidence before coordinating the private capture update.
    await db.commit()
    await store.lock(db, owner)
    saved = await revision(db, owner, upload["id"], scan=scan)
    if saved:
        await db.commit()
        return result(saved["charts"], saved["coverage"], saved["checked_at"], saved["id"])
    # Refresh the pre-network row in case a worker or manual recheck advanced the same sweep.
    row = await progress_record(db, owner, scope, upload["id"])
    if row:
        await db.refresh(row)
    if outcome["error"]:
        if row and row.details != previous_details:
            latest = json.loads(row.details)
            if requested:
                row.details = json.dumps({**latest, "requested_at": checked_at}, ensure_ascii=False, allow_nan=False)
            outcome = latest["outcome"]
        else:
            save_progress(db, owner, scope, upload["id"], recovery, outcome, row,
                          requested_at=checked_at if requested else progress.get("requested_at"))
    else:
        data = {"charts": charts, "coverage": coverage, "checked_at": checked_at}
        row = add(db, owner, "india", scope, EVENT, data, upload["id"])
        await db.flush()
        outcome["chart_revision"] = row.id
    await db.commit()
    return outcome


async def recent_captures(db, now):
    from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage
    from .fresh_scan import AUTO_REBALANCE_ACTIVE_STATUSES
    from .gpt_csv_output import scan_scope

    upload = ActivityLog
    witness = aliased(ActivityLog)
    scopes = [scan_scope(scan) for scan in SCANS]
    cutoff = now - RECENT_CAPTURE_AGE
    payload = (type_coerce(witness.details, JSON) if db.bind.dialect.name == "sqlite" else cast(witness.details, JSON))
    progress = select(witness.id).where(witness.user_id == upload.user_id, witness.resource_id == upload.id,
                                        witness.action.in_([kind("india", scope, PROGRESS) for scope in scopes]))
    requested = progress.where(payload["requested_at"].as_string() >= cutoff.isoformat()).exists()
    no_chart_gaps = progress.where(payload["outcome"]["coverage"]["unverified"].as_integer() == 0).exists()
    ranked = select(upload.id, upload.resource_id, func.row_number().over(
        partition_by=(upload.user_id, upload.action), order_by=upload.id.desc()).label("position")).where(
        upload.action.in_([kind("india", scope, "upload") for scope in scopes]), upload.resource_id.is_not(None),
        or_(upload.created_at >= cutoff.replace(tzinfo=None), requested),
    ).subquery()
    active = select(AutoRebalanceWorkflowStage.id).join(AutoRebalanceWorkflow).where(
        AutoRebalanceWorkflowStage.id == ranked.c.resource_id,
        AutoRebalanceWorkflow.user_id == upload.user_id,
        AutoRebalanceWorkflow.portfolio == "india", AutoRebalanceWorkflow.status.in_(AUTO_REBALANCE_ACTIVE_STATUSES),
    ).exists()
    has_revision = select(witness.id).where(witness.user_id == upload.user_id, witness.resource_id == upload.id,
                                            witness.action.in_([kind("india", scope, EVENT) for scope in scopes])).exists()
    rows = await db.execute(select(upload.id, upload.user_id, upload.details).join(ranked, ranked.c.id == upload.id)
                            .where(or_(ranked.c.position == 1, active, requested), ~has_revision, ~no_chart_gaps)
                            .order_by(case((requested, 0), else_=1), upload.id.desc()))
    return [(owner, {**json.loads(details), "id": upload_id}) for upload_id, owner, details in rows]


async def retry_recent_capture(sessions):
    from .gpt_csv_output import archived_file, scan_scope

    async with sessions() as db:
        captures = await recent_captures(db, datetime.now(timezone.utc))
    pending = [(owner, upload) for owner, upload in captures if repairable(upload)]
    if not pending:
        return
    async with redis_client() as cache:
        for owner, upload in pending:
            if not await cache.set(f"tight-base:refresh:v1:{upload['id']}", "1", nx=True, ex=75):
                continue
            async with sessions() as db:
                source = await archived_file(db, owner, "india", upload["id"], scope=scan_scope(scoped_scan(upload)))
                outcome = await recheck(db, owner, upload, source)
            remaining = outcome["coverage"]["unverified"]
            if remaining:
                key = f"tight-base:refresh-progress:v1:{upload['id']}"
                previous = await cache.get(key)
                await cache.set(key, str(remaining), ex=86400)
                if previous == str(remaining) and not outcome["coverage"].get("recovery_batch", {}).get("remaining_in_sweep"):
                    await cache.expire(f"tight-base:refresh:v1:{upload['id']}", 300)
            return


async def serve(sessions):
    while True:
        try:
            async with asyncio.timeout(40):
                await retry_recent_capture(sessions)
        except Exception:
            log.exception("Could not refresh saved India playbook chart coverage")
        await asyncio.sleep(30)
