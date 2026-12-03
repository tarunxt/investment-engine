"""Owned receipts and current status for the separate bulk screener."""

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.runs.models import AutoRebalanceWorkflow
from app.infrastructure.database.session import get_async_db
from . import bulk_screen, store


router = APIRouter(prefix="/runs/scorecards/{portfolio}/screeners/bottom-bulk", tags=["equity-screeners"])
Portfolio = Literal["india", "indmoney_us"]
FINISHED = "screeners.run.finished"


def market_for(portfolio):
    return "india" if portfolio == "india" else "us"


def result_query(owner, portfolio, *, workflow_only=False):
    workflow = AutoRebalanceWorkflow
    row = ActivityLog
    own = (row.resource_type == bulk_screen.resource_type(market_for(portfolio))) & row.resource_id.is_(None)
    og = (row.resource_type == bulk_screen.SOURCE_ID) & workflow.id.is_not(None)
    return select(row, workflow.sequence).outerjoin(workflow, (
        workflow.id == row.resource_id
    ) & (workflow.user_id == owner) & (workflow.portfolio == portfolio)).where(
        row.user_id == owner, og if workflow_only else or_(own, og),
    )


def saved_result(row):
    value = json.loads(row.details)
    fields = ("status", "market_as_of", "finished_at", "error", "report", "inputs")
    return {key: value[key] for key in fields if key in value} | {"id": row.id}


@router.get("/result")
async def result(portfolio: Portfolio, sequence: int | None = Query(None, gt=0),
                 record: int | None = Query(None, gt=0), db=Depends(get_async_db), user=Depends(get_current_user)):
    if record is not None or sequence is not None:
        query = result_query(user.id, portfolio, workflow_only=sequence is not None)
        if record is not None:
            query = query.where(ActivityLog.id == record, ActivityLog.action == FINISHED)
        if sequence is not None:
            query = query.where(AutoRebalanceWorkflow.sequence == sequence)
        found = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(1))).first()
        if found:
            return saved_result(found[0])
        if record is not None:
            raise HTTPException(404, "Unknown Bottom Fishing Screener 2 receipt.")
        return {"status": "awaiting_data", "error": "This workflow has no Bulk-data screener run."}
    market = market_for(portfolio)
    now = bulk_screen.now_utc()
    request = await bulk_screen.freeze(db, user.id, market, now)
    return await bulk_screen.current(db, market, request, now)


@router.post("/run", status_code=202)
async def run(portfolio: Portfolio, db=Depends(get_async_db), user=Depends(get_current_user)):
    market = market_for(portfolio)
    await store.lock(db, user.id)
    now = bulk_screen.now_utc()
    request = await bulk_screen.freeze(db, user.id, market, now)
    response = await bulk_screen.current(db, market, request, now)
    if response["enabled"]:
        await bulk_screen.remember(db, user.id, market, request)
    if response["can_run"]:
        row = ActivityLog
        revision = response["report"]["edition"]["revision"]
        candidates = await db.scalars(select(row).where(row.user_id == user.id, row.action == FINISHED,
            row.resource_type == bulk_screen.resource_type(market), row.resource_id.is_(None))
            .order_by(row.id.desc()).limit(30))
        for candidate in candidates:
            previous = saved_result(candidate)
            if previous.get("report", {}).get("edition", {}).get("revision") == revision:
                await db.commit()
                return {**response, "id": candidate.id, "finished_at": previous["finished_at"]}
        saved = row(user_id=user.id, action=FINISHED, resource_type=bulk_screen.resource_type(market),
                    details=json.dumps({**response, "finished_at": now.isoformat()}, allow_nan=False))
        db.add(saved)
        await db.flush()
        response = {**response, "id": saved.id, "finished_at": now.isoformat()}
    await db.commit()
    return response


@router.get("/history")
async def history(portfolio: Portfolio, before: int | None = Query(None, gt=0),
                  db=Depends(get_async_db), user=Depends(get_current_user)):
    query = result_query(user.id, portfolio).where(ActivityLog.action == FINISHED)
    if before is not None:
        query = query.where(ActivityLog.id < before)
    rows = (await db.execute(query.order_by(ActivityLog.id.desc()).limit(21))).all()
    items = []
    for row, sequence in rows[:20]:
        value = saved_result(row)
        report = value.pop("report", {})
        value.pop("inputs", None)
        value.update(sequence=sequence, total=report.get("total"), universe_size=report.get("universe_size"),
                     unknown=(report.get("query_coverage") or {}).get("unresolved"))
        items.append(value)
    return {"items": items, "next_before": items[-1]["id"] if len(rows) == 21 else None}
