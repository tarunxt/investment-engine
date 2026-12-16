"""Resume parameter recovery and rule scoring from a durable workflow request."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
from fastapi import HTTPException
from sqlalchemy import JSON, cast, select, type_coerce

from app.domains.auth.models import ActivityLog
from app.domains.runs.workflow_events import record
from . import storage
from .run_parameter_coverage import assess
from .universe import digest
from .universe_scope import full_universe

log = logging.getLogger(__name__)
RESOURCE = "og-run-parameters"
INDIA_PUBLISHER_GRACE = timedelta(minutes=3)
RETRY_DELAYS = (45, 120, 240)


def managed(manifest):
    return full_universe(manifest) or bool(manifest.get("us_og_rule_capture"))


async def enqueue(db, owner, base, *, immediate=False):
    from .screener_runs import ACTIVE_ACTIONS, PENDING
    from .us_run_parameters import RESOURCE as LEGACY_US_RESOURCE

    payload = (type_coerce(ActivityLog.details, JSON) if db.bind.dialect.name == "sqlite"
               else cast(ActivityLog.details, JSON))
    workflow_id = base.row.workflow_id
    existing = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow_id,
        ActivityLog.resource_type.in_((RESOURCE, LEGACY_US_RESOURCE)), ActivityLog.action.in_(ACTIVE_ACTIONS),
        (payload["parameter_revision"].as_integer() == base.id) |
        (payload["us_parameter_revision"].as_integer() == base.id),
    ).order_by(ActivityLog.id.desc()).limit(1).with_for_update())
    if existing:
        if immediate and existing.action == PENDING:
            existing.details = json.dumps({**json.loads(existing.details), "retry_at": None})
        return
    due = None
    if not immediate and base.manifest["market"] == "india":
        due = (datetime.now(timezone.utc) + INDIA_PUBLISHER_GRACE).isoformat()
    db.add(ActivityLog(user_id=owner, resource_id=workflow_id, resource_type=RESOURCE, action=PENDING,
                       details=json.dumps({"status": "queued", "workflow_id": workflow_id,
                                           "parameter_revision": base.id, "retry_at": due})))


def initial_rows(manifest, capture, collected, cutoff):
    from .screener_parameters import measures, receipt, roster, selected_sources
    from .research import INDIA

    market = manifest["market"]
    fields = measures(market)
    seed = manifest["run_parameters"].get("rows", {})
    rows = {}
    for line, (stock, _) in enumerate(roster(manifest, selected_sources(manifest)), 2):
        listing = stock["listing"]
        row = collected.get(listing) or (capture or {}).get("rows", {}).get(listing)
        if not row and market == "india" and (prior := seed.get(listing)):
            observed = datetime.fromisoformat(prior["as_of"])
            if observed <= cutoff and observed.astimezone(INDIA).date() == cutoff.astimezone(INDIA).date():
                row = prior
        rows[listing] = row or receipt(line, cutoff.isoformat(), listing, [(None, None)] * len(fields))
    return rows


async def prepare(sessions, owner, manifest, capture, collected, cutoff):
    rows = initial_rows(manifest, capture, collected, cutoff)
    if manifest["market"] == "us":
        from .us_run_parameters import recover

        return await recover(owner, manifest, rows, cutoff)
    from .india_run_technicals import recover

    async with sessions() as db:
        repaired, reasons = await recover(db, owner, manifest, rows, cutoff)
        await db.commit()
        return repaired, reasons


async def dispatch_rules(sessions, owner, portfolio, sequence, base_id, revision_id, plan):
    from .csv_scorecard_runs import start

    if not plan:
        return {}
    receipts = {}
    for card in plan["cards"]:
        async with sessions() as db:
            body = SimpleNamespace(sequence=sequence, board_version=plan["board_version"])
            result = await start(db, SimpleNamespace(id=owner), revision_id, body, portfolio, card, active_base=base_id)
            receipts[card] = result["id"]
    return receipts


def recovery_capture(revision, request_data):
    if revision.id == request_data.get("repair_revision"):
        params = revision.manifest["run_parameters"]
        return {**params["csv"], "rows": params["rows"]}
    return request_data.get("capture")


async def execute_job(sessions, record_id, owner, data):
    from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
    from .router import workflow
    from .screener_parameters_routes import base_revision, find_request, latest_for_source, save_capture
    from .screener_runs import FINISHED, PENDING, RUNNING

    base_id = data.get("parameter_revision") or data["us_parameter_revision"]
    attempt = data["attempts"]
    async with sessions() as db:
        stage = await db.get(storage.Stage, base_id)
        parent = await db.get(storage.Workflow, data["workflow_id"])
        if not stage or not parent or stage.workflow_id != parent.id or parent.user_id != owner:
            job = await db.get(ActivityLog, record_id, with_for_update=True)
            if job and job.action == RUNNING and json.loads(job.details).get("token") == data["token"]:
                job.action, job.details = FINISHED, json.dumps({**data, "status": "cancelled"})
                await db.commit()
            return
        base = storage.Document(stage)
        portfolio, sequence = parent.portfolio, parent.sequence
        request = await find_request(db, base)
        request_data = dict(request.data) if request else {}
        latest = await latest_for_source(db, base)
        capture = recovery_capture(latest, request_data)
        previous = request_data.get("collected", {})
        cutoff = datetime.fromisoformat(capture["data_as_of"] if capture else data["started_at"])
        manifest = base.manifest
        already_saved = latest.id not in (base_id, request_data.get("repair_revision"))
        active = parent.status in AUTO_REBALANCE_ACTIVE_STATUSES

    rows, reasons, failure = {}, {}, None
    if request and not already_saved and active:
        try:
            async with asyncio.timeout(135):
                rows, reasons = await prepare(sessions, owner, manifest, capture, previous, cutoff)
        except (httpx.TimeoutException, TimeoutError):
            log.warning("Run %s parameter data request timed out", sequence, exc_info=True)
            failure = "The market-data request timed out."
        except httpx.HTTPStatusError as exc:
            failure = f"The market-data provider returned HTTP {exc.response.status_code}."
            log.warning("Run %s parameter fetch returned HTTP %s", sequence, exc.response.status_code)
        except Exception:
            log.exception("Could not recover parameters for workflow %s", sequence)
            failure = "The market-data source could not verify the required inputs."
        if not rows:
            rows = initial_rows(manifest, capture, previous, cutoff)
            reasons = dict.fromkeys(rows, failure)

    revision_id, plan = None, None
    async with sessions() as db:
        parent = await workflow(db, owner, portfolio, sequence)
        job = await db.get(ActivityLog, record_id, with_for_update=True)
        if not job or job.action != RUNNING or json.loads(job.details).get("token") != data["token"]:
            return
        current = await base_revision(db, owner, portfolio, sequence)
        request = await find_request(db, current)
        if current.id != base_id or parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or not request:
            job.action, job.details = FINISHED, json.dumps({**data, "status": "cancelled"})
            await db.commit()
            return
        published = await latest_for_source(db, current)
        repairing = published.id == request.data.get("repair_revision")
        if published.id == base_id or repairing:
            current_capture = recovery_capture(published, request.data)
            newer = (current_capture or {}).get("content_sha256") != (capture or {}).get("content_sha256")
            coverage = assess(manifest, rows, reasons)
            if newer or (coverage["unavailable"] and attempt <= len(RETRY_DELAYS)):
                delay = 0 if newer else RETRY_DELAYS[attempt - 1]
                if not newer:
                    request.row.summary_json = {**request.data, "collected": rows, "input_coverage": coverage}
                else:
                    data["attempts"] = 0
                due = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
                job.action, job.details = PENDING, json.dumps({**data, "status": "queued", "retry_at": due})
                record(db, parent.id, "parameters.recovery_retry", "parameters", revision_id=base_id,
                       attempt=attempt, missing=len(coverage["unavailable"]), retry_at=due)
                await db.commit()
                return
            filename = (capture or {}).get("filename") or f"run-{sequence}-parameters-{manifest['market']}-verified.csv"
            content_hash = (capture or {}).get("content_sha256") or digest(rows)
            source = "Run parameters CSV" if capture else "Verified market and run inputs"
            repair_id = published.id if repairing else None
            if repairing:
                content_hash = digest([repair_id, rows, coverage])
            published = await save_capture(db, current, filename, None, cutoff.isoformat(), rows,
                                           waiting_only=True, source=source, content_hash=content_hash,
                                           input_coverage=coverage, repair_revision=repair_id)
            request.row.summary_json = {key: value for key, value in request.data.items()
                                        if key not in ("capture", "collected", "input_coverage", "repair_revision")}
        revision_id, plan = published.id, request.data.get("rule_plan")
        await db.commit()

    receipts, dispatch_error = {}, None
    try:
        receipts = await dispatch_rules(sessions, owner, portfolio, sequence, base_id, revision_id, plan)
    except HTTPException as exc:
        dispatch_error = str(exc.detail)
    except Exception:
        log.exception("Could not dispatch rule scorecards for run %s", sequence)
        if attempt <= len(RETRY_DELAYS) + 1:
            # The lease lets another worker resume already-saved receipts.
            return
        dispatch_error = "The rule scorecard worker could not save its results. Open the saved inputs to retry scoring."
    async with sessions() as db:
        parent = await workflow(db, owner, portfolio, sequence)
        job = await db.get(ActivityLog, record_id, with_for_update=True)
        if job and job.action == RUNNING and json.loads(job.details).get("token") == data["token"]:
            job.action = FINISHED
            job.details = json.dumps({**data, "status": "completed", "revision_id": revision_id,
                                      "rule_receipts": receipts, "dispatch_error": dispatch_error})
            request = await storage.by_key(db, "parameters_request", str(base_id), workflow_id=parent.id, revision_id=base_id)
            if request and plan:
                request.row.summary_json = {**request.data, "rule_receipts": receipts, "dispatch_error": dispatch_error}
            record(db, parent.id, "parameters.recovery_finished", "parameters", revision_id=revision_id,
                   scorecards=len(receipts), dispatch_error=bool(dispatch_error))
            await db.commit()
