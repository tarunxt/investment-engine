"""Retry incomplete India playbook chart evidence against the original capture."""

import asyncio
import base64
import json
import logging
import os
from time import monotonic
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import JSON, case, cast, func, or_, select, type_coerce
from sqlalchemy.orm import aliased

from app.domains.auth.models import ActivityLog
from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage
from app.domains.runs.workflow_events import record as record_workflow_event, record_listing_batches
from app.domains.bottom_fishing import store
from app.domains.zerodha.upstox_quote_guard import redis_client
from .csv_import_format import read_csv
from .csv_imports import add, kind, records
from .india_chart_recovery import ChartRecovery
from .market_archive import timestamp
from .og_advice_sources import india_listing, india_tight_base_error
from .og_chart_advice import TIGHT_BASE_CHANNEL_POLICY, TIGHT_BASE
from .og_setup_gate import POLICY as SETUP_POLICY, SCANS

log = logging.getLogger(__name__)
SCOPE = "gpt-output-2-tight-base"
EVENT = "chart-revision"
PINNED_PARTIAL = "chart-revision-at-merge"
PROGRESS = "chart-recovery"
REPAIR_GRACE = timedelta(seconds=90)
FIRST_RECHECK_GRACE = timedelta(seconds=150)
RECENT_CAPTURE_AGE = timedelta(days=4)


def scoped_scan(upload):
    return upload.get("scan", TIGHT_BASE)


def coverage_for(upload):
    return upload.get("setup_coverage") or upload.get("tight_base_coverage") or {}


def repairable(upload):
    if upload.get("retry_of_request_id"):
        return False
    coverage = coverage_for(upload)
    supported = (upload.get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY
                 or upload.get("setup_policy") == SETUP_POLICY and scoped_scan(upload) in SCANS)
    return (supported and coverage.get("unverified", 0) > 0
            and not coverage.get("directory_unavailable"))


def wait_for_charts(upload, now):
    if not repairable(upload):
        return False
    grace = FIRST_RECHECK_GRACE if upload.get("chart_recovery_pending") else REPAIR_GRACE
    return now < datetime.fromisoformat(upload["uploaded_at"]) + grace


async def revision(db, owner, upload_id, revision_id=None, *, scan=TIGHT_BASE):
    from .gpt_csv_output import scan_scope

    scope = scan_scope(scan)
    events = (EVENT,) if revision_id is None else (EVENT, PINNED_PARTIAL)
    query = select(ActivityLog).where(ActivityLog.user_id == owner, ActivityLog.resource_id == upload_id,
                                      ActivityLog.action.in_([kind("india", scope, event) for event in events]))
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


def save_progress(db, owner, scope, upload_id, recovery, outcome, charts, row=None, *, requested_at=None):
    data = {"state": recovery.snapshot(), "outcome": outcome, "charts": charts, "requested_at": requested_at}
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
    if not repairable(upload):
        return upload
    scan = scoped_scan(upload)
    if saved := await revision(db, owner, upload["id"], scan=scan):
        return apply_evidence(upload, saved["coverage"], saved["checked_at"], saved["id"])
    if upload.get("chart_recovery_pending"):
        from .gpt_csv_output import scan_scope

        checked_at = json_payload(db, ActivityLog.details)["outcome"]["checked_at"].as_string()
        recovered = await db.scalar(select(ActivityLog.id).where(
            ActivityLog.user_id == owner, ActivityLog.resource_id == upload["id"],
            ActivityLog.action == kind("india", scan_scope(scan), PROGRESS), checked_at > upload["chart_checked_at"],
        ).limit(1))
        if recovered:
            return {**upload, "chart_recovery_pending": False}
    return upload


def apply_evidence(upload, coverage, checked_at, evidence_id):
    tight_base = scoped_scan(upload) == TIGHT_BASE
    return {**upload, "valid": coverage["qualified"], "chart_checked_at": checked_at,
            **({"tight_base_coverage": coverage, "tight_base_evidence_id": evidence_id} if tight_base else
               {"chart_evidence_id": evidence_id}),
            **({"setup_coverage": coverage, "selection": coverage.get("selection")} if upload.get("setup_policy") else {})}


async def pin_progress(db, owner, upload):
    """Freeze verified matches from a partial recheck in the existing Stage 2 transaction."""
    from .gpt_csv_output import scan_scope

    if not repairable(upload):
        return upload
    scope = scan_scope(scoped_scan(upload))
    row = await progress_record(db, owner, scope, upload["id"])
    if row is None:
        return upload
    progress = json.loads(row.details)
    outcome, charts = progress["outcome"], progress.get("charts")
    original, current = coverage_for(upload), outcome["coverage"]
    if (charts is None or current.get("directory_unavailable") or current["qualified"] < original["qualified"]
            or (current["qualified"] == original["qualified"] and current["unverified"] >= original["unverified"])):
        return upload
    checked_at = outcome["checked_at"]
    saved = add(db, owner, "india", scope, PINNED_PARTIAL,
                {"charts": charts, "coverage": current, "checked_at": checked_at}, upload["id"])
    await db.flush()
    return apply_evidence(upload, current, checked_at, saved.id)


def json_payload(db, column):
    return type_coerce(column, JSON) if db.bind.dialect.name == "sqlite" else cast(column, JSON)


async def attach_workflow_progress(db, owner, outputs):
    from .gpt_csv_output import scan_scope

    captures = {row["portfolio_upload_id"]: scan for scan, row in outputs.items() if scan in SCANS
                and row.get("portfolio_upload_id") and coverage_for(row).get("unverified")}
    if not captures:
        return
    scope = {kind("india", scan_scope(scan), event): event for scan in captures.values() for event in (EVENT, PROGRESS)}
    payload = json_payload(db, ActivityLog.details)
    final = ActivityLog.action.in_([action for action, event in scope.items() if event == EVENT])
    original, progress = payload["coverage"], payload["outcome"]["coverage"]
    rows = await db.execute(select(
        ActivityLog.resource_id, ActivityLog.id, final,
        case((final, payload["checked_at"].as_string()), else_=payload["outcome"]["checked_at"].as_string()),
        case((final, original["unverified"].as_integer()), else_=progress["unverified"].as_integer()),
        case((final, original["qualified"].as_integer()), else_=progress["qualified"].as_integer()),
        case((final, original["query_unverified"].as_integer()), else_=progress["query_unverified"].as_integer()),
    ).where(ActivityLog.user_id == owner, ActivityLog.resource_id.in_(captures), ActivityLog.action.in_(scope))
        .order_by(final.desc(), ActivityLog.id.desc()))
    for upload_id, row_id, terminal, checked_at, unverified, qualified, query_unverified in rows:
        row = outputs[captures[upload_id]]
        if "chart_recovery" not in row and checked_at and checked_at > (row.get("finished_at") or row["last_run_at"]):
            row["chart_recovery"] = {"checked_at": checked_at, "unverified": unverified, "qualified": qualified,
                                     "query_unverified": query_unverified or 0, "revision": row_id if terminal else None}


async def repin_completed_workflow_charts(db, owner, workflow_id, outputs):
    """Use terminal chart evidence from the exact frozen capture during a verified merge."""
    from .csv_imports import freeze_portfolio_csv, output
    from .fresh_scan import request_for
    from .gpt_csv_output import scan_scope

    updated = dict(outputs)
    for scan, pinned in outputs.items():
        capture_id = pinned.get("portfolio_upload_id")
        if scan not in SCANS or pinned.get("status") != "partial" or not capture_id:
            continue
        saved = await revision(db, owner, capture_id, scan=scan)
        if not saved:
            continue
        coverage = saved["coverage"]
        checked = timestamp(saved["checked_at"])
        finished = timestamp(pinned.get("finished_at") or pinned.get("last_run_at"))
        if (not checked or not finished or not finished < checked <= datetime.now(timezone.utc)
                or coverage.get("unverified") != 0 or india_tight_base_error(coverage)
                or coverage.get("qualified") != len(saved["charts"])):
            continue
        request = await request_for(db, workflow_id, scan)
        if request is None:
            continue
        raw = await db.scalar(records(owner, "india", scan_scope(scan), "upload").where(
            ActivityLog.id == capture_id, ActivityLog.resource_id == request.id))
        if raw is None:
            continue
        upload = {**json.loads(raw.details), "id": raw.id}
        data_as_of = timestamp(upload.get("data_as_of"))
        if (scoped_scan(upload) != scan or not data_as_of or data_as_of != timestamp(pinned.get("market_as_of"))
                or not repairable(upload)):
            continue
        corrected = apply_evidence(upload, coverage, saved["checked_at"], saved["id"])
        frozen = await freeze_portfolio_csv(db, owner, "india", "og", source=corrected, scan=scan,
                                            workflow_only=True)
        if not frozen:
            continue
        source = await output(db, owner, "india", scan, frozen["id"])
        if {india_listing(row) for row in source["rows"]} == saved["charts"].keys():
            updated[scan] = {**pinned, **frozen, "count": coverage["qualified"], "status": "completed",
                             "error": None, "chart_coverage_missing": 0, "finished_at": saved["checked_at"]}
    return updated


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
    resolved_receipts = []
    charts, coverage = await india_tight_base_assessment(db, source["resolutions"], cutoff, recover=True,
                                                         directory_unavailable=bool(source.get("directory_warnings")),
                                                         owner=owner, resolved_receipts=resolved_receipts, **chart_args)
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
            save_progress(db, owner, scope, upload["id"], recovery, outcome, charts, row,
                          requested_at=checked_at if requested else progress.get("requested_at"))
    else:
        data = {"charts": charts, "coverage": coverage, "checked_at": checked_at}
        row = add(db, owner, "india", scope, EVENT, data, upload["id"])
        await db.flush()
        outcome["chart_revision"] = row.id
    # Link the capture through its authenticated immutable request row, not a
    # time window. A manual/unbound capture remains independent.
    capture = await db.get(ActivityLog, upload["id"])
    if capture and capture.user_id == owner and capture.resource_id:
        workflow_id = await db.scalar(select(AutoRebalanceWorkflow.id).join(
            AutoRebalanceWorkflowStage, AutoRebalanceWorkflowStage.workflow_id == AutoRebalanceWorkflow.id
        ).where(AutoRebalanceWorkflowStage.id == capture.resource_id,
                AutoRebalanceWorkflow.user_id == owner, AutoRebalanceWorkflow.portfolio == "india"))
        if workflow_id is not None:
            report = coverage.get("archive_check") or {}
            receipts = report.get("session_file_receipts", [])
            record_workflow_event(db, workflow_id, "chart.recovery_checked", scan,
                capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                checked_at=checked_at, capture_at=upload.get("data_as_of"),
                status="partial" if coverage["unverified"] else "completed",
                qualified=coverage["qualified"], unverified=coverage["unverified"],
                excluded=coverage.get("excluded", 0), gaps=coverage.get("gaps", {}),
                batch=coverage.get("recovery_batch", {}),
                archive_check={key: value for key, value in report.items() if key != "session_file_receipts"})
            for receipt in receipts:
                record_workflow_event(db, workflow_id, "chart.archive_file_checked", scan,
                    capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                    **{key: receipt[key] for key in ("provider", "venue", "session", "status", "reason", "error_type",
                                                       "cache", "retry_seconds", "matched", "url") if key in receipt},
                    archive_check={key: value for key, value in receipt.items() if key != "listings"})
                for attempt, detail in enumerate(receipt.get("attempts", []), 1):
                    record_workflow_event(db, workflow_id, "chart.archive_attempt", scan,
                        capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                        provider=receipt.get("provider"), venue=receipt.get("venue"), session=receipt.get("session"),
                        attempt=attempt, **detail)
                record_listing_batches(db, workflow_id, "chart.archive_listing", scan,
                    capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                    provider=receipt.get("provider"), venue=receipt.get("venue"), session=receipt.get("session"),
                    status=receipt.get("status"), listings=receipt.get("listings", []))
            record_listing_batches(db, workflow_id, "chart.listing_coverage", scan,
                capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                status="partial" if coverage["unverified"] else "completed",
                listings=coverage.get("unverified_listings", []))
            record_listing_batches(db, workflow_id, "chart.listing_outcome", scan,
                capture_id=upload["id"], revision_id=outcome.get("chart_revision"),
                listings=resolved_receipts)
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
    payload = json_payload(db, witness.details)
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
                            .order_by(case((active, 0), (requested, 1), else_=2), upload.id.desc()))
    return [(owner, {**json.loads(details), "id": upload_id}) for upload_id, owner, details in rows]


async def retry_recent_capture(sessions):
    from .gpt_csv_output import archived_file, scan_scope

    async with sessions() as db:
        captures = await recent_captures(db, datetime.now(timezone.utc))
    pending = [(owner, upload) for owner, upload in captures if repairable(upload)]
    if not pending:
        return False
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
            return True
    return False


async def serve(sessions):
    # Reuse the existing contained recovery service; no new scheduler, worker
    # or cloud resource. Enable only after archive read/rollback acceptance.
    next_rotation, rotation_cursor = 0.0, 0
    while True:
        if os.environ.get("CREDX_RUN_LOG_ROTATION_ENABLED") == "1" and monotonic() >= next_rotation:
            next_rotation = monotonic() + 900
            try:
                from app.domains.runs.log_archive import rotate

                async with asyncio.timeout(5), sessions() as db:
                    rotation = await rotate(db, after_id=rotation_cursor)
                    await db.commit()
                    rotation_cursor = rotation["next_after"]
                    log.info("Run log rotation receipt: %s", rotation)
            except Exception:
                log.exception("Run log rotation failed; transaction not completed")

        try:
            async with asyncio.timeout(40):
                processed = await retry_recent_capture(sessions)
        except Exception:
            log.exception("Could not refresh saved India playbook chart coverage")
            processed = False
        # Drain distinct captures without waiting between successful sweeps.
        # Each upload still has its own guarded retry interval and network budget.
        await asyncio.sleep(1 if processed else 30)
