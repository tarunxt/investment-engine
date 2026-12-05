"""Owner-only entry points for the independent Upstox screener."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import or_, select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.scorecards.screener_library import UPSTOX_SCREENER
from app.domains.scorecards.screener_runs import WORKFLOW_ACTIONS
from app.infrastructure.database.session import get_async_db

from . import upstox_runs

router = APIRouter(prefix="/runs/scorecards/india/bottom-fishing/screen/upstox", tags=["equity-screeners"])


class RunInputs(BaseModel):
    codes: list[Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True,
                                                 pattern=r"^(?:NSE:|BSE:)?[A-Za-z0-9&._-]{1,64}$")]] = Field(
        default_factory=list, max_length=50,
    )

    @field_validator("codes")
    @classmethod
    def distinct_codes(cls, codes):
        if len(set(codes)) != len(codes):
            raise ValueError("Enter each stock code once.")
        return codes


def unavailable():
    return {"enabled": False, "status": "unavailable", "error": "This screener requires the owner's Upstox Analytics connection."}


def owned_runs(user_id):
    return select(ActivityLog).where(ActivityLog.user_id == user_id, or_(
        ActivityLog.action == upstox_runs.JOB,
        (ActivityLog.resource_type == UPSTOX_SCREENER) & ActivityLog.action.in_(WORKFLOW_ACTIONS),
    ))


@router.get("/history")
async def history(response: Response, before: Annotated[int | None, Query(ge=1)] = None, db=Depends(get_async_db),
                  user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return {**unavailable(), "items": [], "next_before": None}
    query = owned_runs(user.id)
    if before is not None:
        query = query.where(ActivityLog.id < before)
    rows = (await db.scalars(query.order_by(ActivityLog.id.desc()).limit(26))).all()
    items = []
    for row in rows[:25]:
        saved = upstox_runs.public(row)
        report = saved.pop("report", None) or {}
        items.append({
            **{key: saved.get(key) for key in ("id", "status", "as_of", "requested_at", "finished_at")},
            **{key: report.get(key) for key in ("universe", "matched", "rejected", "unresolved")},
        })
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > 25 else None}


@router.get("")
async def current(response: Response, db=Depends(get_async_db), user=Depends(get_current_user), record: int | None = None):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return unavailable()
    query = owned_runs(user.id)
    if record is not None:
        query = query.where(ActivityLog.id == record)
    row = await db.scalar(query.order_by(ActivityLog.id.desc()).limit(1))
    if record is not None and row is None:
        raise HTTPException(404, "Unknown Upstox screener run.")
    return upstox_runs.public(row)


@router.post("", status_code=202)
async def start(request: Request, response: Response, inputs: RunInputs | None = None,
                db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return unavailable()
    payload = upstox_runs.public(await upstox_runs.enqueue(db, user.id, codes=inputs.codes if inputs else ()))
    await db.commit()
    request.app.state.upstox_screen_wake.set()
    return payload
