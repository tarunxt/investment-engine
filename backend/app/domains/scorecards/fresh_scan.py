"""Require a new Screener.in edition for the India OG workflow's CSV Screener."""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.mails import scorecard_wakeup
from app.domains.mails.completion_events import add_completion_event
from app.domains.mails.service import get_mail_preferences_from_session
from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
from app.domains.runs.workflow_events import record

from . import csv_scorecard_schema, storage

KIND = "fresh_scan_request"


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


async def request_for(db, workflow_id):
    return await storage.by_key(db, KIND, str(workflow_id), workflow_id=workflow_id)


async def resolve(db, user, workflow_id):
    """Under the workflow dispatch lock, create one request or find its fresh input."""
    from .gpt_csv_output import latest_upload

    request = await request_for(db, workflow_id)
    if request is None:
        inbox = scorecard_wakeup.recipient(user)
        relay_enabled = await db.run_sync(
            lambda session: get_mail_preferences_from_session(session, user.id)[scorecard_wakeup.PREFERENCE]
        )
        if not (inbox or relay_enabled):
            return None, None
    parent = await db.get(storage.Workflow, workflow_id)
    if parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES:
        raise HTTPException(409, "This run is no longer waiting for Fresh Scan.")
    if request is None:
        request = await storage.append(db, workflow_id, KIND, str(workflow_id), {
            "requested_at": datetime.now(timezone.utc).isoformat(),
        })
        if inbox and relay_enabled:
            add_completion_event(db.sync_session, user_id=user.id, resource_id=workflow_id,
                                 payload={"kind": scorecard_wakeup.FRESH_SCAN_KIND, "request_id": request.id})
            record(db, workflow_id, "fresh_scan.wakeup_queued", "csv", request_id=request.id)
    latest = await latest_upload(db, user.id, "india")
    return request, latest if qualifies(latest, request.data["requested_at"]) else None


def waiting_output(request):
    return {"id": request.id, "status": "queued", "waiting_for_fresh_scan": True,
            "count": None, "error": None}


def record_upload(db, request, upload):
    request.row.summary_json = {**request.data, "upload_id": upload["id"]}
    record(db, request.row.workflow_id, "fresh_scan.accepted", "csv",
           request_id=request.id, upload_id=upload["id"], requested_at=request.data["requested_at"],
           capture_at=upload.get("data_as_of"), rows=upload.get("records"), metrics=upload.get("parameters"))


async def pending(db, owner):
    from .gpt_csv_output import latest_upload

    rows = (await db.execute(select(storage.Workflow.sequence, storage.Stage.summary_json)
        .join(storage.Stage, storage.Stage.workflow_id == storage.Workflow.id)
        .where(storage.Workflow.user_id == owner, storage.Workflow.portfolio == "india",
               storage.Workflow.status.in_(AUTO_REBALANCE_ACTIVE_STATUSES), storage.of_kind(KIND))
        .order_by(storage.Workflow.sequence))).all()
    if not rows:
        return []
    latest = await latest_upload(db, owner, "india")
    return [{"sequence": sequence, "requested_at": details["requested_at"]} for sequence, details in rows
            if not details.get("upload_id") and not qualifies(latest, details["requested_at"])]


def still_waiting(session, owner, workflow_id, request_id):
    parent = session.get(storage.Workflow, workflow_id)
    request = session.get(storage.Stage, request_id)
    return bool(parent and parent.user_id == owner and parent.portfolio == "india"
                and parent.status in AUTO_REBALANCE_ACTIVE_STATUSES
                and request and request.workflow_id == workflow_id
                and request.stage.startswith(storage.prefix(KIND)) and not request.summary_json.get("upload_id"))
