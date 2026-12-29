"""Pin a separate Screener.in capture for each selected India scan."""

import json
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.mails import scorecard_wakeup
from app.domains.mails.completion_events import RESOURCE, add_completion_event
from app.domains.mails.service import get_mail_preferences_from_session
from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
from app.domains.runs.workflow_events import record

from . import csv_scorecard_schema, screener_queries, storage
from .csv_import_format import CSV_SCREENER
from .og_chart_advice import TIGHT_BASE

KIND = "fresh_scan_request"
RELAY_RETRY_AFTER = timedelta(minutes=12)
CAPTURE_TIMEOUT = timedelta(minutes=30)  # permits the existing 12-minute relay retry


def qualifies(upload, requested_at):
    if (not upload or upload.get("source") != "Screener.in"
            or not upload.get("filename", "").startswith(csv_scorecard_schema.EDITION_PREFIX)
            or upload.get("parameters") != len(csv_scorecard_schema.INPUTS)
            or not upload.get("data_as_of")):
        return False
    try:
        return datetime.fromisoformat(upload["data_as_of"]) > datetime.fromisoformat(requested_at)
    except (TypeError, ValueError):
        return False


async def request_for(db, workflow_id, scan=CSV_SCREENER):
    key = str(workflow_id) if scan == CSV_SCREENER else f"{workflow_id}:{scan}"
    return await storage.by_key(db, KIND, key, workflow_id=workflow_id)


async def accepted_capture(db, owner, request_id, details):
    from .gpt_csv_output import latest_upload, scan_scope

    scan = details.get("scan", CSV_SCREENER)
    scope = scan_scope(scan)
    upload = await latest_upload(db, owner, "india", scope=scope, request_id=request_id)
    if upload is None and scan == CSV_SCREENER and not details.get("query_version"):
        legacy = await latest_upload(db, owner, "india", scope=scope)
        if legacy and not legacy.get("request_id"):
            upload = legacy
    if not qualifies(upload, details["requested_at"]):
        return None
    if scan != CSV_SCREENER:
        from .tight_base_refresh import with_latest_evidence

        return await with_latest_evidence(db, owner, upload)
    return upload


def queue_relay(db, user, workflow_id, request, scans, *, retry=False):
    add_completion_event(db.sync_session, user_id=user.id, resource_id=workflow_id,
                         payload={"kind": scorecard_wakeup.FRESH_SCAN_KIND, "request_id": request.id})
    record(db, workflow_id, "fresh_scan.wakeup_queued", "csv", request_id=request.id, scans=scans,
           **({"retry": True} if retry else {}))


async def gmail_status(db, owner, workflow_id):
    """Read the committed mail receipt and the same workflow's frozen requests."""
    deliveries = await db.scalars(select(ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow_id,
        ActivityLog.resource_type == RESOURCE, ActivityLog.action == "completion.processed",
    ))
    sent = set()
    for details in deliveries:
        data = json.loads(details or "{}")
        if data.get("kind") == scorecard_wakeup.FRESH_SCAN_KIND and data.get("delivery_status") == "sent":
            sent.add(data.get("request_id"))
    if not sent:
        return None
    requests = dict((await db.execute(select(storage.Stage.id, storage.Stage.summary_json).where(
        storage.Stage.workflow_id == workflow_id, storage.of_kind(KIND),
    ))).tuples().all())
    if not sent.intersection(requests):
        return None
    return "processed" if all(request.get("upload_id") for request in requests.values()) else "sent"


def capture_expired(request, now):
    return now - datetime.fromisoformat(request.data["requested_at"]) >= CAPTURE_TIMEOUT


def capture_overdue(request, now):
    return now - datetime.fromisoformat(request.data["requested_at"]) >= RELAY_RETRY_AFTER


async def resolve(db, user, workflow_id, chosen):
    """Freeze the selected queries together before emitting the existing scheduler wake-up."""
    scans = [scan for scan in chosen if scan in screener_queries.NAMES]
    if not scans:
        return {}
    requests = {scan: await request_for(db, workflow_id, scan) for scan in scans}
    existing = next((item for item in requests.values() if item), None)
    if existing and existing.data.get("selected", chosen) != chosen:
        raise HTTPException(409, "This workflow already has a different screener selection.")
    now = datetime.now(timezone.utc)
    retry_due = existing and capture_overdue(existing, now) and not capture_expired(existing, now) and not existing.data.get("relay_retried_at")
    if not existing or retry_due:
        inbox = scorecard_wakeup.recipient(user)
        relay_enabled = await db.run_sync(
            lambda session: get_mail_preferences_from_session(session, user.id)[scorecard_wakeup.PREFERENCE]
        )
    if not existing:
        configurations = {scan: await screener_queries.configuration(db, user.id, scan) for scan in scans}
        if scans == [CSV_SCREENER] and not (inbox or relay_enabled or configurations[CSV_SCREENER]["version"]):
            return {}
        requested_at = now.isoformat()
        for scan, config in configurations.items():
            key = str(workflow_id) if scan == CSV_SCREENER else f"{workflow_id}:{scan}"
            query_args = [config["relaxed_query"]] if config.get("relaxed_query") else []
            requests[scan] = await storage.append(db, workflow_id, KIND, key, {
                "scan": scan, **screener_queries.india_run_query(scan, config["query"], *query_args), "query_version": config["version"],
                "requested_at": requested_at, "selected": chosen,
            })
        if inbox and relay_enabled:
            queue_relay(db, user, workflow_id, next(iter(requests.values())), scans)
    captures = {scan: (request, await accepted_capture(db, user.id, request.id, request.data))
                for scan, request in requests.items() if request}
    if retry_due and inbox and relay_enabled:
        remaining = {scan: request for scan, (request, upload) in captures.items() if upload is None}
        if remaining:
            # The workflow dispatch holds the per-owner lock. Record one second
            # handoff and its outbox event together, using the original requests.
            existing.row.summary_json = {**existing.data, "relay_retried_at": now.isoformat()}
            queue_relay(db, user, workflow_id, next(iter(remaining.values())), list(remaining), retry=True)
    return captures


def workflow_progress(captures):
    from .tight_base_refresh import wait_for_charts

    received = sum(upload is not None for _, upload in captures.values())
    now = datetime.now(timezone.utc)
    relay_retried = any(request.data.get("relay_retried_at") for request, _ in captures.values())
    progress = {}
    for scan, (request, upload) in captures.items():
        progress[scan] = {
            "id": request.id, "status": "running",
            "waiting_for_fresh_scan": True, "started_at": request.data["requested_at"],
            "captures_received": received, "captures_total": len(captures),
            "count": None, "error": None,
        }
        if upload:
            progress[scan].update(capture_received_at=upload["uploaded_at"],
                                  count=(upload["valid"] if upload.get("tight_base_policy") or upload.get("setup_policy") else upload.get("records")),
                                  parameters=upload["parameters"])
            if wait_for_charts(upload, now):
                progress[scan]["checking_setup_charts"] = True
                if scan == TIGHT_BASE:
                    progress[scan]["checking_tight_base_charts"] = True
        elif capture_overdue(request, now):
            progress[scan].update(capture_overdue=True, relay_retried=relay_retried)
    return progress


def record_upload(db, request, upload):
    request.row.summary_json = {**request.data, "upload_id": upload["id"]}
    record(db, request.row.workflow_id, "fresh_scan.accepted", request.data.get("scan", CSV_SCREENER),
           request_id=request.id, upload_id=upload["id"], requested_at=request.data["requested_at"],
           capture_at=upload.get("data_as_of"), uploaded_at=upload.get("uploaded_at"),
           chart_checked_at=upload.get("chart_checked_at"), rows=upload.get("records"), metrics=upload.get("parameters"))


async def pending(db, owner):
    rows = (await db.execute(select(storage.Workflow.sequence, storage.Stage.id, storage.Stage.summary_json)
        .join(storage.Stage, storage.Stage.workflow_id == storage.Workflow.id)
        .where(storage.Workflow.user_id == owner, storage.Workflow.portfolio == "india",
               storage.Workflow.status.in_(AUTO_REBALANCE_ACTIVE_STATUSES), storage.of_kind(KIND))
        .order_by(storage.Workflow.sequence, storage.Stage.id))).all()
    result = []
    for sequence, request_id, details in rows:
        if details.get("upload_id") or details.get("capture_closed_at") or await accepted_capture(db, owner, request_id, details):
            continue
        scan = details.get("scan", CSV_SCREENER)
        result.append(dict(sequence=sequence, request_id=request_id, scan=scan, name=screener_queries.NAMES[scan],
                           query=details.get("query", screener_queries.DEFAULTS[scan]),
                           requested_at=details["requested_at"]))
    return result


async def validate_publication(db, owner, scan, request_id, as_of, *, details=False):
    request = await storage.lookup(db, owner, "india", KIND, request_id)
    if not request or request.data.get("scan", CSV_SCREENER) != scan:
        raise HTTPException(404, "This Screener.in request is unavailable for the selected scan.")
    parent = await db.get(storage.Workflow, request.row.workflow_id)
    if parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES or request.data.get("upload_id") or request.data.get("capture_closed_at"):
        raise HTTPException(409, "This run is no longer waiting for the selected capture.")
    if as_of <= datetime.fromisoformat(request.data["requested_at"]):
        raise HTTPException(422, "Capture the results after this run requested the scan.")
    return request.data if details else request.data.get("query", screener_queries.DEFAULTS[scan])


def still_waiting(session, owner, workflow_id, request_id):
    parent = session.get(storage.Workflow, workflow_id)
    request = session.get(storage.Stage, request_id)
    return bool(parent and parent.user_id == owner and parent.portfolio == "india"
                and parent.status in AUTO_REBALANCE_ACTIVE_STATUSES
                and request and request.workflow_id == workflow_id
                and request.stage.startswith(storage.prefix(KIND)) and not request.summary_json.get("upload_id")
                and not request.summary_json.get("capture_closed_at"))
