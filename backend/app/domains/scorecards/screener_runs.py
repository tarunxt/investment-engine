"""Execute requested library queries through the same account-scoped market-data service as BFS."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import uuid4

import httpx
from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import JSON, cast, or_, select, type_coerce

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog, User
from app.domains.bottom_fishing import closing_edition, market, store, upstox_runs
from app.domains.bottom_fishing.actionables import screen_review_only
from app.domains.bottom_fishing.cloud_screen import query_matches
from app.domains.bottom_fishing.review import candle_cutoff
from app.domains.bottom_fishing.worker import INDIA
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.runs.workflow_events import record
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import configured_for, equity_analysis_configured_for
from app.infrastructure.database.session import get_async_db
from .universe import utc
from .screener_library import CustomId, RunnableScreener, UPSTOX_SCREENER, read_library, read_us_library, router, us_router

log = logging.getLogger(__name__)
PENDING, RUNNING, FINISHED = ("screeners.run." + name for name in ("pending", "running", "finished"))
BULK_PENDING, BULK_RUNNING = ("screeners.bulk." + name for name in ("pending", "running"))
ACTIVE_ACTIONS = (PENDING, RUNNING, BULK_PENDING, BULK_RUNNING)
WORKFLOW_ACTIONS = (*ACTIVE_ACTIONS, FINISHED)
PUBLIC_QUERY_FIELDS = ("rows", "total", "universe_size", "unknown", "complete", "source", "missing_counts",
                       "discovery_undecided", "error",
                       "closing_edition", "external_matches_only", "edition", "last_verified", "query_coverage",
                       "discovery_coverage", "reason_counts", "publication_service_level", "deferred")


async def latest_run(db, owner, key):
    return await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_type == key, ActivityLog.resource_id.is_(None),
        ActivityLog.action.in_((PENDING, RUNNING, FINISHED))).order_by(ActivityLog.id.desc()).limit(1))


async def save_or_queue_us_screen(db, owner, *, csv_import=None):
    from .us_bottom_screener import read_current

    work = await latest_run(db, owner, "us-bottom")
    if work and work.action != FINISHED:
        return work
    now = datetime.now(timezone.utc)
    closing = await read_current(db, now)
    if closing["status"] == "completed" and not screen_review_only(closing["report"]):
        edition = closing["report"]["edition"]
        prior = (public_run(work) or {}).get("report", {}).get("edition", {})
        prior_csv = json.loads(work.details).get("csv_import") if work and csv_import else None
        same_csv = not csv_import or (prior_csv or {}).get("id") == csv_import["id"]
        if same_csv and (prior.get("id"), prior.get("revision")) == (edition["id"], edition["revision"]):
            return work
        action, details = FINISHED, {**closing, "finished_at": now.isoformat()}
    else:
        action, details = PENDING, {"status": "queued", "market": "us"}
    if csv_import:
        details["csv_import"] = csv_import
    work = ActivityLog(user_id=owner, action=action, resource_type="us-bottom", details=json.dumps(details, allow_nan=False))
    db.add(work)
    await db.flush()
    return work


async def cancel_workflow_runs(db, owner, workflow_id, reason, now):
    rows = await db.scalars(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow_id,
        ActivityLog.action.in_(ACTIVE_ACTIONS),
    ).order_by(ActivityLog.id).with_for_update())
    for row in rows:
        prior = json.loads(row.details)
        row.action = FINISHED
        row.details = json.dumps(dict(status="cancelled", error=reason, finished_at=now.isoformat(),
            **({ "us_rule_queries": prior["us_rule_queries"] } if "us_rule_queries" in prior else {})))


def screen_diagnostic(data):
    report = data.get("report") or {}
    if data.get("error"):
        return data["error"]
    if data.get("status") != "partial":
        return None
    reasons = [report["error"]] if report.get("error") else []
    if report.get("unknown"):
        reasons.append(f"{report['unknown']} listings have missing query inputs.")
    fields = report.get("missing_counts") or {}
    if fields:
        reasons.append("Missing inputs: " + ", ".join(
            f"{name} ({count})" for name, count in sorted(fields.items(), key=lambda pair: (-pair[1], pair[0]))))
    if report.get("discovery_undecided"):
        reasons.append(f"Discovery evidence incomplete for {report['discovery_undecided']} listings.")
    return " ".join(reasons) or "The saved partial screener result omitted its input coverage and provider error."


def bulk_candidates_ready(status, report):
    return (status == "completed" and report.get("complete") is True
            and report.get("edition", {}).get("ready") is True
            and not report.get("stale") and not report.get("review_only") and not screen_review_only(report))


def public_run(record):
    if not record:
        return None
    data = json.loads(record.details)
    return {k: data[k] for k in ("status", "market_as_of", "report", "error", "started_at", "finished_at") if k in data}


@router.get("/{key}/result")
async def result(key: RunnableScreener, db=Depends(get_async_db), user=Depends(get_current_user),
                 record: Annotated[int | None, Query(ge=1)] = None):
    if key == UPSTOX_SCREENER and not upstox_runs.owner_access(user):
        raise HTTPException(404, "This screener is unavailable.")
    if record is not None:
        saved = await db.scalar(select(ActivityLog).where(
            ActivityLog.id == record, ActivityLog.user_id == user.id,
            ActivityLog.resource_type == key, ActivityLog.action.in_(WORKFLOW_ACTIONS),
        ))
        if saved is None:
            raise HTTPException(404, "Unknown screener record.")
        return public_run(saved)
    return public_run(await latest_run(db, user.id, key))


@router.get("/custom/{key}/history")
async def custom_history(key: CustomId, before: Annotated[int | None, Query(ge=1)] = None,
                         db=Depends(get_async_db), user=Depends(get_current_user)):
    query = select(ActivityLog).where(
        ActivityLog.user_id == user.id, ActivityLog.resource_type == key, ActivityLog.action == FINISHED,
    )
    if before is not None:
        query = query.where(ActivityLog.id < before)
    rows = (await db.scalars(query.order_by(ActivityLog.id.desc()).limit(26))).all()
    items = []
    for row in rows[:25]:
        value = public_run(row)
        report = value.get("report") or {}
        items.append({
            "id": row.id, "status": value["status"], "market_as_of": value.get("market_as_of"),
            "finished_at": value.get("finished_at"), "matches": report.get("total"),
            "unassessed": report.get("unknown"),
        })
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > 25 else None}


@us_router.get("/bottom/result")
async def us_result(sequence: int | None = None, db=Depends(get_async_db), user=Depends(get_current_user),
                    record: int | None = None):
    if record is not None:
        saved = await db.scalar(select(ActivityLog).where(
            ActivityLog.id == record, ActivityLog.user_id == user.id, ActivityLog.action == FINISHED,
            ActivityLog.resource_type == "us-bottom", ActivityLog.resource_id.is_(None)))
        if not saved:
            raise HTTPException(404, "Unknown standalone Bottom Fishing run.")
        return public_run(saved)
    if sequence is None:
        return public_run(await latest_run(db, user.id, "us-bottom"))
    from .workflow_screeners import workflow_id

    key = await workflow_id(db, user.id, sequence, "indmoney_us")
    record = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == user.id, ActivityLog.resource_id == key, ActivityLog.resource_type == "bottom",
        ActivityLog.action.in_((PENDING, RUNNING, FINISHED))).order_by(ActivityLog.id.desc()).limit(1))
    return public_run(record)


@us_router.get("/bottom/history")
async def us_history(before: int | None = None, db=Depends(get_async_db), user=Depends(get_current_user)):
    workflow = AutoRebalanceWorkflow
    query = select(ActivityLog, workflow.sequence).outerjoin(
        workflow, (workflow.id == ActivityLog.resource_id) & (workflow.user_id == user.id) &
        (workflow.portfolio == "indmoney_us")
    ).where(
        ActivityLog.user_id == user.id, ActivityLog.action == FINISHED,
        or_(
            (ActivityLog.resource_type == "us-bottom") & ActivityLog.resource_id.is_(None),
            (ActivityLog.resource_type == "bottom") & workflow.id.is_not(None),
        ),
    )
    if before is not None:
        query = query.where(ActivityLog.id < before)
    rows = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    items = []
    for row, sequence in rows[:20]:
        value = public_run(row)
        report = value.get("report") or {}
        items.append({
            "id": row.id, "sequence": sequence, "status": value["status"],
            "finished_at": value.get("finished_at") or utc(row.created_at).isoformat(),
            "market_as_of": value.get("market_as_of"), "total": report.get("total"),
            "universe_size": report.get("universe_size"), "unknown": report.get("unknown"),
        })
    return {"items": items, "next_before": rows[19][0].id if len(rows) > 20 else None}


@us_router.post("/bottom/run", status_code=202)
async def queue_us_bottom(request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    await store.lock(db, user.id)
    _, library = await read_us_library(db, user.id)
    if "bottom" not in library["assigned"]["og"]:
        raise HTTPException(409, "Add Bottom Fishing to your IndMoney US board before running it.")
    work = await save_or_queue_us_screen(db, user.id)
    response = public_run(work)
    await db.commit()
    if response["status"] in ("queued", "running"):
        request.app.state.screener_wake.set()
    return response


@router.post("/{key}/run", status_code=202)
async def request_run(key: CustomId, request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await queue_library_run(key, request, db, user)


@router.post("/bfs/{key}/run", status_code=202)
async def run_bfs_tile(key: RunnableScreener, request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await queue_library_run(key, request, db, user, require_bfs_tile=True)


async def queue_library_run(key, request, db, user, *, require_bfs_tile=False):
    upstox = key == UPSTOX_SCREENER
    if upstox and not upstox_runs.owner_access(user):
        raise HTTPException(404, "This screener is unavailable.")
    if not (upstox_runs.enabled(user) if upstox else configured_for(user.id, user.username)):
        raise HTTPException(409, "Market data is unavailable for this account.")
    await store.lock(db, user.id)
    _, library = await read_library(db, user.id)
    if require_bfs_tile and key not in library["assigned"]["bfs"]:
        raise HTTPException(409, "This screener is no longer on the Bottom Fishing board.")
    work = await latest_run(db, user.id, key)
    if not work or work.action == FINISHED:
        if upstox:
            _, settings = await store.read_settings(db, user.id)
            data = dict(upstox=True, query=settings["screen_query"], latest_results=settings["latest_results"])
        else:
            definition = next((item for item in library["custom"] if item["id"] == key), None)
            if not definition:
                raise HTTPException(404, "This screener is unavailable.")
            data = dict(query=definition["query"], latest_results=definition["latest_results"])
        data["status"] = "queued"
        work = ActivityLog(user_id=user.id, action=PENDING, resource_type=key, details=json.dumps(data))
        db.add(work)
    response = public_run(work)
    await db.commit()
    request.app.state.screener_wake.set()
    return response


async def claim(sessions):
    now = datetime.now(timezone.utc)
    async with sessions() as db:
        payload = (type_coerce(ActivityLog.details, JSON) if db.bind.dialect.name == "sqlite"
                   else cast(ActivityLog.details, JSON))
        retry_at = payload["retry_at"].as_string()
        row = await db.scalar(select(ActivityLog).where(or_(
            ActivityLog.action.in_((PENDING, BULK_PENDING)) & (retry_at.is_(None) | (retry_at <= now.isoformat())),
            ActivityLog.action.in_((RUNNING, BULK_RUNNING)) &
            (payload["lease_until"].as_string() <= now.isoformat())
        )).order_by(ActivityLog.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return None
        data = json.loads(row.details)
        bulk = row.action in (BULK_PENDING, BULK_RUNNING)
        if bulk:
            data["bulk"] = True
        data.setdefault("started_at", now.isoformat())
        data.update(status="running", token=uuid4().hex, attempts=data.get("attempts", 0) + 1,
                    lease_until=(now + timedelta(minutes=5)).isoformat())
        row.action, row.details = BULK_RUNNING if bulk else RUNNING, json.dumps(data)
        if (data.get("parameter_revision") or data.get("us_parameter_revision")) and row.resource_id:
            record(db, row.resource_id, "parameters.recovery_started", "parameters",
                   revision_id=data.get("parameter_revision") or data["us_parameter_revision"], attempt=data["attempts"])
        elif data.get("workflow_id") and data["workflow_id"] == row.resource_id:
            record(db, row.resource_id, "screener.started", "screeners",
                   screener_id=row.resource_type, record_id=row.id, attempt=data["attempts"],
                   lease_until=data["lease_until"])
        job = (row.id, row.user_id, data)
        await db.commit()
        return job


async def execute_india(sessions, owner, data):
    bottom_settings = data.get("bottom_settings")
    progress = {}
    async with sessions() as db:
        username = await db.scalar(select(User.username).where(User.id == owner))
        if bottom_settings is not None and not str(bottom_settings.get("screen_query", "")).strip():
            # Queued workflows from before defaults were initialized can still run.
            _, bottom_settings = await store.read_settings(db, owner)
    ready = equity_analysis_configured_for if bottom_settings is not None else configured_for
    if not ready(owner, username):
        raise ValueError("Market data is unavailable for this account.")
    if bottom_settings is not None:
        settings = store.Settings.model_validate(bottom_settings).model_dump()
        async with sessions() as db:
            state, _ = await closing_edition.shared_state(db, owner, settings)
        if state is not None:
            report = state["original_results"]
            return dict(status=state["screen_status"], market_as_of=state["market_as_of"],
                        report={k: report[k] for k in PUBLIC_QUERY_FIELDS if k in report})
    async with redis_client() as cache, httpx.AsyncClient(timeout=8) as client:
        now = datetime.now(INDIA)
        stamp, calendar = candle_cutoff(now, await market.calendar(client, cache, now, sessions=sessions))
        settings = dict(screen_query=data["query"], latest_results=data["latest_results"])
        if bottom_settings is not None:
            from app.domains.bottom_fishing.cloud_screen import scan
            settings = store.Settings.model_validate(bottom_settings).model_dump()
            async with sessions() as db:
                _, export = await store.closing_input(db, owner, settings, stamp, calendar)
                _, cloud = await store.latest(db, owner, store.LIVE, {})
                settings["closing_export"] = export
                closing = closing_edition.at_close(stamp, calendar)
                edition = await closing_edition.read_with_review(db, settings, stamp) if closing and not export else None
                prior = await store.screen_progress(db, owner, settings, stamp) if not closing else None
            state = await scan(client, cache, owner, settings, stamp, calendar, previous=cloud.get("state"),
                               background_display=True, screen_only=True, progress=prior, edition=edition)
            report = state["original_results"]
            status = state["screen_status"]
            progress["screen_progress"] = dict(screen_query=state["screen_query"], receipt={
                k: report[k] for k in ("source", "at", "pending_inputs", "last_examined", "complete", "closing_export") if k in report
            })
        else:
            report, _, _ = await query_matches(client, cache, owner, settings, stamp, calendar)
            status = "completed" if report["complete"] else "partial"
    return dict(status=status, market_as_of=stamp.isoformat(),
                report={k: report[k] for k in PUBLIC_QUERY_FIELDS if k in report},
                **progress)


async def execute_us(sessions, *, read_only=False):
    from .us_bottom_screener import REQUEST_HEADERS, discover, read_current

    now = datetime.now(timezone.utc)
    if read_only:
        async with sessions() as db:
            return await read_current(db, now)
    async with redis_client() as cache, httpx.AsyncClient(timeout=8, headers=REQUEST_HEADERS) as client:
        return await discover(client, cache, now, sessions=sessions)


async def execute_upstox(sessions, owner, data, record_id):
    async with sessions() as db:
        user = await db.get(User, owner)
    if not upstox_runs.enabled(user):
        return dict(status="failed", error="The owner's Upstox connection is unavailable.")
    output = await upstox_runs.scan_output(sessions, owner, data, record_id)
    output["query"] = data["query"]
    if report := output.get("report"):
        output["market_as_of"] = output["as_of"]
        report.update(total=report["matched"], unknown=report["unresolved"])
    return output


async def execute(sessions, record_id, owner, data):
    if data.get("saved_rule_repair"):
        from .og_saved_recovery import execute_job

        await execute_job(sessions, record_id, owner, data)
        return
    if "parameter_revision" in data or "us_parameter_revision" in data:
        from .run_parameter_work import execute_job

        await execute_job(sessions, record_id, owner, data)
        return
    if data.get("closing_archive") or "us_rule_queries" in data:
        from .us_rule_recovery import execute_job

        await execute_job(sessions, record_id, owner, data)
        return
    us = data.get("market") == "us"
    bulk = data.get("bulk") is True
    optional_bottom = bool(data.get("defer_bottom") and (bulk or us or data.get("bottom_settings")))
    failure_type = None
    try:
        if data["attempts"] > 2:
            raise ValueError("The scan was interrupted twice. Run it again.")
        async with asyncio.timeout(60 if optional_bottom else 240):
            if bulk:
                from app.domains.bottom_fishing.bulk_screen import workflow_output

                output = await workflow_output(sessions, owner, data["market"], data)
            elif data.get("upstox"):
                output = await execute_upstox(sessions, owner, data, record_id)
            else:
                output = await (execute_us(sessions, read_only=optional_bottom) if us else execute_india(sessions, owner, data))
        if bulk and not bulk_candidates_ready(output["status"], output.get("report") or {}):
            output["status"] = "partial"
            output["report"] = {**(output.get("report") or {}), "rows": [], "deferred": True, "complete": False}
        if output["status"] == "partial":
            output["error"] = screen_diagnostic(output)
    except Exception as exc:
        failure_type = type(exc).__name__
        log.exception("Library screener run %s failed", record_id)
        error = str(exc) if isinstance(exc, ValueError) else f"Market-data scan failed ({type(exc).__name__})."
        if optional_bottom:
            output = dict(status="partial", report=dict(rows=[], deferred=True, complete=False), error=(
                "Bottom Fishing deferred. The workflow can continue with its other inputs. " + error))
        else:
            output = dict(status="failed", error=error + ("" if isinstance(exc, ValueError) else " Run it again."))
    async with sessions() as db:
        if started_at := data.get("started_at"):
            output["started_at"] = started_at
        output["finished_at"] = datetime.now(timezone.utc).isoformat()
        if "csv_import" in data:
            output["csv_import"] = data["csv_import"]
        row = await db.get(ActivityLog, record_id, with_for_update=True)
        running = BULK_RUNNING if bulk else RUNNING
        if row and row.action == running and json.loads(row.details)["token"] == data["token"]:
            row.action, row.details = FINISHED, json.dumps(output, allow_nan=False)
            if data.get("workflow_id") and data["workflow_id"] == row.resource_id:
                report = output.get("report") or {}
                record(db, row.resource_id, "screener.finished", "screeners",
                       screener_id=row.resource_type, record_id=row.id, attempt=data["attempts"],
                       status=output["status"], error_type=failure_type, has_diagnostic=bool(output.get("error")),
                       listings=report.get("total"), missing=report.get("unknown"),
                       deferred=report.get("deferred"), market_as_of=output.get("market_as_of"))
                for scan, receipt in report.get("scans", {}).items():
                    record(db, row.resource_id, "screener.finished", "screeners", screener_id=scan,
                           record_id=row.id, status=receipt["status"], listings=receipt["total"],
                           has_diagnostic=bool(receipt.get("error")), market_as_of=receipt["market_as_of"])
            await db.commit()


async def run_claimed(sessions, job):
    try:
        await execute(sessions, *job)
    except Exception:
        # A persistence failure leaves the lease available to the next sweep.
        log.exception("Could not finish screener %s", job[0])


async def serve(sessions, wake):
    from .tight_base_refresh import serve as refresh_tight_base
    from .us_rule_recovery import serve as prepare_us_closes, serve_directory
    from .automatic_partial_merge import sweep as sweep_partial_merges

    async with asyncio.TaskGroup() as active:
        active.create_task(refresh_tight_base(sessions))
        active.create_task(prepare_us_closes(sessions, wake))
        active.create_task(serve_directory(sessions))
        while True:
            try:
                wake.clear()
                while job := await claim(sessions):
                    active.create_task(run_claimed(sessions, job))
                await sweep_partial_merges(sessions)
                await asyncio.wait_for(wake.wait(), timeout=30)
            except TimeoutError:
                pass
            except Exception:
                log.exception("Screener queue sweep failed")
                await asyncio.sleep(5)
