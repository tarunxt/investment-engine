"""Freeze and enqueue the non-model screeners installed for one India workflow."""
import json

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.runs.models import AutoRebalanceWorkflow
from app.infrastructure.database.session import get_async_db
from .screener_library import read_library, router
from .screener_runs import FINISHED, PENDING, RUNNING

BATCH = "screeners.workflow.v1"


async def workflow_id(db, owner, sequence):
    key = await db.scalar(select(AutoRebalanceWorkflow.id).where(
        AutoRebalanceWorkflow.user_id == owner, AutoRebalanceWorkflow.portfolio == "india",
        AutoRebalanceWorkflow.sequence == sequence))
    if key is None:
        raise HTTPException(404, "Unknown OGS workflow.")
    return key


async def outputs(db, owner, key):
    records = (await db.scalars(select(ActivityLog).where(ActivityLog.user_id == owner,
        ActivityLog.resource_id == key, ActivityLog.action.in_((PENDING, RUNNING, FINISHED)))
        .order_by(ActivityLog.id))).all()
    result = {}
    for record in records:
        data = json.loads(record.details)
        result[record.resource_type] = dict(id=record.id, status=data["status"],
            count=data.get("report", {}).get("total"), error=data.get("error"))
    return result


@router.get("/workflow/{sequence}")
async def read_runs(sequence: int, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await outputs(db, user.id, await workflow_id(db, user.id, sequence))


@router.post("/workflow/{sequence}", status_code=202)
async def start_runs(sequence: int, request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    await store.lock(db, user.id)
    key = await workflow_id(db, user.id, sequence)
    marker = await db.scalar(select(ActivityLog.id).where(ActivityLog.user_id == user.id,
        ActivityLog.resource_id == key, ActivityLog.action == BATCH))
    if not marker:
        _, library = await read_library(db, user.id)
        custom = {s["id"]: s for s in library["custom"]}
        for screen in library["assigned"]["og"]:
            if screen == "swing":
                continue
            if screen == "bottom":
                _, settings = await store.latest(db, user.id, store.CONFIG, {})
                data = dict(bottom_settings=settings, query=settings.get("screen_query", ""),
                            latest_results=settings.get("latest_results", False))
            else:
                item = custom[screen]
                data = dict(query=item["query"], latest_results=item["latest_results"])
            db.add(ActivityLog(user_id=user.id, resource_id=key, resource_type=screen, action=PENDING,
                               details=json.dumps(dict(status="queued", **data))))
        db.add(ActivityLog(user_id=user.id, resource_id=key, action=BATCH, details="{}"))
        await db.flush()
    response = await outputs(db, user.id, key)
    await db.commit()
    request.app.state.screener_wake.set()
    return response
