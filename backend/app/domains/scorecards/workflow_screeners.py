"""Freeze and enqueue the non-model screeners installed for one workflow."""
import json
from datetime import datetime, timezone
from typing import Literal

from .universe import utc
from pydantic import BaseModel, ConfigDict

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.bottom_fishing.actionables import screen_review_only
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.runs.run_identity import guard_workflow_dispatch
from app.domains.runs.workflow_events import record
from app.infrastructure.database.session import get_async_db
from .screener_library import BULK_SCREENER, CSV_SCREENER, UPSTOX_SCREENER, ScreenerId, read_library, read_us_library, router, us_router
from .screener_runs import BULK_PENDING, PENDING, WORKFLOW_ACTIONS, bulk_candidates_ready, screen_diagnostic
from . import fresh_scan, screener_queries, tight_base_refresh, us_rule_screeners
from .og_advice_sources import india_tight_base_error

BATCH = "screeners.workflow.v1"
SWING_SELECTION = "screeners.workflow.swing_selection.v1"


class ScreenSelection(BaseModel):
    screen_ids: list[ScreenerId] | None = None
    us_rule_capture: bool = False
    auto_partial_merge: bool = False


class CaptureRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Older API versions reject this value instead of starting ordinary dispatch.
    screen_ids: Literal["retry-expired-captures"]


async def workflow_id(db, owner, sequence, portfolio="india"):
    key = await db.scalar(select(AutoRebalanceWorkflow.id).where(
        AutoRebalanceWorkflow.user_id == owner, AutoRebalanceWorkflow.portfolio == portfolio,
        AutoRebalanceWorkflow.sequence == sequence))
    if key is None:
        raise HTTPException(404, "Unknown OGS workflow.")
    return key


async def outputs(db, owner, key):
    from .run_parameter_work import RESOURCE as PARAMETER_CAPTURE
    from .us_run_parameters import RESOURCE as LEGACY_PARAMETER_CAPTURE

    records = (await db.scalars(select(ActivityLog).where(ActivityLog.user_id == owner,
        ActivityLog.resource_id == key, ActivityLog.action.in_((BATCH, *WORKFLOW_ACTIONS)))
        .order_by(ActivityLog.id))).all()
    result = {}
    for record in records:
        if record.resource_type in (PARAMETER_CAPTURE, LEGACY_PARAMETER_CAPTURE):
            continue
        data = json.loads(record.details)
        if record.action == BATCH:
            result.update(data.get("capture_failures", {}))
            scans = dict(data.get("csv_scans", {}))
            if csv := data.get("csv_import"):
                scans[CSV_SCREENER] = csv
            for scan, csv in scans.items():
                coverage = csv.get("tight_base_coverage") or csv.get("setup_coverage")
                error = india_tight_base_error(coverage) if coverage else None
                partial = error or (coverage is None and csv["unmatched"])
                result[scan] = dict(id=csv["id"], status="partial" if partial else "completed",
                                    count=csv["valid"], unmatched=csv["unmatched"],
                                    error=error,
                                    market_as_of=csv["data_as_of"],
                                    last_run_at=utc(record.created_at).isoformat())
                result[scan].update({field: csv[field] for field in
                    ("parameters", "portfolio_upload_id", "duration_seconds", "started_at", "finished_at",
                     "tight_base_coverage", "tight_base_evidence_id", "setup_coverage", "setup_policy", "selection",
                     "chart_evidence_id") if field in csv})
                if coverage is not None:
                    result[scan]["chart_coverage_missing"] = coverage.get("unverified", 0) + coverage.get("query_unverified", 0)
                if csv.get("portfolio_upload_id") and csv.get("uploaded_at") and not csv.get("started_at"):
                    saved_request = await fresh_scan.request_for(db, key, scan)
                    if saved_request and saved_request.data.get("upload_id") == csv["portfolio_upload_id"]:
                        result[scan].update(started_at=saved_request.data["requested_at"], finished_at=csv["uploaded_at"])
            continue
        report = data.get("report") or {}
        if record.resource_type == us_rule_screeners.RESOURCE:
            for scan in data.get("us_rule_queries", {}):
                captured = report.get("scans", {}).get(scan, {})
                result[scan] = us_rule_screeners.stage_output(record, data, captured)
            continue
        bulk = record.resource_type == BULK_SCREENER
        review_only = report.get("stale") or screen_review_only(report)
        if bulk and data["status"] in ("completed", "partial"):
            review_only = not bulk_candidates_ready(data["status"], report)
        result[record.resource_type] = dict(id=record.id, status=data["status"],
            count=0 if review_only else report.get("total"),
            error=screen_diagnostic(data),
            started_at=data.get("started_at") or utc(record.created_at).isoformat(),
            finished_at=data.get("finished_at"),
            market_as_of=data.get("market_as_of"), last_run_at=data.get("finished_at") or
            utc(record.created_at).isoformat())
        if data.get("finished_at"):
            started = utc(datetime.fromisoformat(result[record.resource_type]["started_at"]))
            finished = utc(datetime.fromisoformat(data["finished_at"]))
            result[record.resource_type]["duration_seconds"] = max(0, round((finished - started).total_seconds()))
        if record.resource_type in ("bottom", BULK_SCREENER) and not report.get("stale"):
            result[record.resource_type].update({
                field: report[field] for field in ("edition", "last_verified", "query_coverage", "discovery_coverage",
                                                   "publication_service_level")
                if field in report
            })
            if fallback := result[record.resource_type].get("last_verified"):
                result[record.resource_type]["last_verified"] = {k: v for k, v in fallback.items() if k != "rows"}
    if not records:
        parent = await db.get(AutoRebalanceWorkflow, key)
        if parent.portfolio == "india" and parent.status in fresh_scan.AUTO_REBALANCE_ACTIVE_STATUSES:
            pending = {}
            for scan in screener_queries.NAMES:
                scan_request = await fresh_scan.request_for(db, key, scan)
                if scan_request and not scan_request.data.get("upload_id"):
                    upload = await fresh_scan.accepted_capture(db, owner, scan_request.id, scan_request.data)
                    pending[scan] = (scan_request, upload)
            result.update(fresh_scan.workflow_progress(pending))
    return result


async def validate_swing_screener_selection(db, owner, key, portfolio, selected):
    """Freeze selection identity, not rule completion, under the parent row lock.

    The rule batch may not exist yet (including while India awaits fresh CSVs).
    Keep the exact selection contract in both launch orders without reading or
    waiting for any rule output. The intent commits atomically with the Swing.
    """
    chosen = set(selected)
    if len(chosen) != len(selected):
        raise HTTPException(409, "Duplicate workflow screener selection.")
    marker = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == key,
        ActivityLog.action == BATCH,
    ))
    if marker is not None:
        if chosen != set(json.loads(marker.details).get("screen_ids", [])):
            raise HTTPException(409, "Swing screener selection does not match the frozen workflow batch.")
        return
    if portfolio == "india":
        for scan in screener_queries.NAMES:
            request = await fresh_scan.request_for(db, key, scan)
            if request and chosen != set(request.data.get("selected", selected)):
                raise HTTPException(409, "Swing screener selection does not match the frozen capture requests.")
    _, library = await (read_us_library if portfolio == "indmoney_us" else read_library)(db, owner)
    if not chosen <= (set(library["assigned"]["og"]) - {"swing"}):
        raise HTTPException(409, "Screener selection changed. Refresh the board.")
    db.add(ActivityLog(user_id=owner, resource_id=key, action=SWING_SELECTION,
                       details=json.dumps({"screen_ids": sorted(chosen)})))


@router.get("/workflow/{sequence}")
async def read_runs(sequence: int, db=Depends(get_async_db), user=Depends(get_current_user),
                    include_fresh_scan_email: bool = False):
    key = await workflow_id(db, user.id, sequence)
    result = await outputs(db, user.id, key)
    await tight_base_refresh.attach_workflow_progress(db, user.id, result)
    if include_fresh_scan_email:
        return {"outputs": result, "fresh_scan_email_status": await fresh_scan.gmail_status(db, user.id, key)}
    return result


@us_router.get("/workflow/{sequence}")
async def read_us_runs(sequence: int, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await outputs(db, user.id, await workflow_id(db, user.id, sequence, "indmoney_us"))


@router.post("/workflow/{sequence}", status_code=202)
async def start_runs(sequence: int, request: Request, db=Depends(get_async_db), user=Depends(get_current_user),
                     body: ScreenSelection | CaptureRetry | None = None):
    if isinstance(body, CaptureRetry):
        result = await fresh_scan.retry_expired(db, user, sequence)
        await db.commit()
        return result
    return await start_workflow_runs(sequence, request, db, user, body, "india")


@us_router.post("/workflow/{sequence}", status_code=202)
async def start_us_runs(sequence: int, request: Request, db=Depends(get_async_db), user=Depends(get_current_user),
                        body: ScreenSelection | None = None):
    return await start_workflow_runs(sequence, request, db, user, body, "indmoney_us")


async def start_workflow_runs(sequence, request, db, user, body, portfolio):
    await store.lock(db, user.id)
    key = await workflow_id(db, user.id, sequence, portfolio)
    marker = await db.scalar(select(ActivityLog).where(ActivityLog.user_id == user.id,
        ActivityLog.resource_id == key, ActivityLog.action == BATCH))
    selected = set(body.screen_ids) if body and body.screen_ids is not None else None
    if not marker:
        await guard_workflow_dispatch(db, user.id, portfolio, sequence)
        _, library = await (read_us_library if portfolio == "indmoney_us" else read_library)(db, user.id)
        custom = {s["id"]: s for s in library.get("custom", [])}
        assigned = set(library["assigned"]["og"]) - {"swing"}
        if selected is not None and not selected <= assigned:
            raise HTTPException(409, "Screener selection changed. Refresh the board.")
        chosen = sorted(assigned - {BULK_SCREENER} if selected is None else selected)
        # The parent lock serializes this check with new Swing creation.
        intent = await db.scalar(select(ActivityLog).where(
            ActivityLog.user_id == user.id, ActivityLog.resource_id == key,
            ActivityLog.action == SWING_SELECTION))
        if intent is not None and set(chosen) != set(json.loads(intent.details)["screen_ids"]):
            raise HTTPException(409, "Screener selection does not match the frozen Swing selection.")
        batch = {"screen_ids": chosen}
        market = "us" if portfolio == "indmoney_us" else "india"
        native_us = market == "us" and bool(body and body.us_rule_capture)
        if native_us:
            batch["us_og_rule_capture"] = True
        captures = await fresh_scan.resolve(db, user, key, chosen) if market == "india" else {}
        now = datetime.now(timezone.utc)
        if any(not fresh_scan.capture_expired(item, now) and
               (upload is None or tight_base_refresh.wait_for_charts(upload, now))
               for item, upload in captures.values()):
            response = fresh_scan.workflow_progress(captures)
            await db.commit()
            return response
        if captures or (not native_us and CSV_SCREENER in chosen):
            from .csv_imports import current, freeze_portfolio_csv

            for scan, (item, upload) in captures.items():
                if upload is None:
                    # A terminal timeout freezes this exact missing receipt;
                    # never substitute a prior capture or erase valid siblings.
                    item.row.summary_json = {**item.data, "capture_closed_at": now.isoformat()}
                    batch.setdefault("capture_failures", {})[scan] = {
                        "id": item.id, "status": "failed", "count": None,
                        "error": "Same-run Screener.in capture timed out after 30 minutes.",
                        "started_at": item.data["requested_at"], "finished_at": now.isoformat(),
                    }
                    continue
                if scan != CSV_SCREENER:
                    upload = await tight_base_refresh.pin_progress(db, user.id, upload)
                receipt = await freeze_portfolio_csv(db, user.id, market, "og", source=upload, scan=scan)
                if receipt is None:
                    raise HTTPException(409, "The requested Screener.in snapshot could not be pinned for this run.")
                finished_at = upload.get("chart_checked_at", upload["uploaded_at"])
                receipt = {**receipt, "started_at": item.data["requested_at"], "finished_at": finished_at}
                if scan == CSV_SCREENER:
                    batch["csv_import"] = receipt
                else:
                    batch.setdefault("csv_scans", {})[scan] = receipt
                fresh_scan.record_upload(db, item, upload)
            if CSV_SCREENER in chosen and CSV_SCREENER not in captures:
                batch["csv_import"] = (await freeze_portfolio_csv(db, user.id, market, "og")
                                       or await current(db, user.id, market, "og", preview=True))
        if market == "us":
            queries, relaxed = {}, {}
            for screen in chosen:
                if screen in screener_queries.PLAYBOOKS or (native_us and screen == CSV_SCREENER):
                    configuration = await screener_queries.configuration(db, user.id, screen, "us")
                    queries[screen] = configuration["query"]
                    if configuration.get("relaxed_query"):
                        relaxed[screen] = configuration["relaxed_query"]
            if queries:
                db.add(ActivityLog(user_id=user.id, resource_id=key, resource_type=us_rule_screeners.RESOURCE,
                    action=PENDING, details=json.dumps(dict(status="queued", workflow_id=key, market="us",
                                                            decision_at=datetime.now(timezone.utc).isoformat(),
                                                            **screener_queries.us_run_queries(queries, relaxed)))))
        for screen in chosen:
            if screen in screener_queries.NAMES:
                continue
            action = PENDING
            if screen == BULK_SCREENER:
                from app.domains.bottom_fishing.bulk_screen import freeze, remember

                market = "us" if portfolio == "indmoney_us" else "india"
                frozen = await freeze(db, user.id, market, datetime.now(timezone.utc))
                await remember(db, user.id, market, frozen)
                data = dict(frozen, market=market, bulk=True, defer_bottom=True)
                action = BULK_PENDING
            elif portfolio == "indmoney_us":
                data = dict(market="us", defer_bottom=True)
            elif screen == "bottom":
                _, settings = await store.read_settings(db, user.id)
                data = dict(bottom_settings=settings, query=settings["screen_query"], defer_bottom=True,
                            latest_results=settings["latest_results"])
            elif screen == UPSTOX_SCREENER:
                _, settings = await store.read_settings(db, user.id)
                data = dict(upstox=True, query=settings["screen_query"], latest_results=settings["latest_results"])
            else:
                item = custom[screen]
                data = dict(query=item["query"], latest_results=item["latest_results"])
            db.add(ActivityLog(user_id=user.id, resource_id=key, resource_type=screen, action=action,
                               details=json.dumps(dict(status="queued", workflow_id=key, **data))))
        db.add(ActivityLog(user_id=user.id, resource_id=key, action=BATCH, details=json.dumps(batch)))
        if body and body.auto_partial_merge:
            from .automatic_partial_merge import enqueue

            enqueue(db, user.id, key)
        await db.flush()
        csv = batch.get("csv_import") or {}
        record(db, key, "screeners.dispatched", "screeners", selected=chosen,
               csv_id=csv.get("id"), csv_as_of=csv.get("data_as_of"), csv_valid_rows=csv.get("valid"))
    response = await outputs(db, user.id, key)
    if marker and selected is not None and selected != set(json.loads(marker.details).get("screen_ids", response)):
        raise HTTPException(409, "This workflow already has a different screener selection.")
    await db.commit()
    request.app.state.screener_wake.set()
    return response
