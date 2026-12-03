"""Owner-only entry points for the independent Upstox screener."""

from fastapi import APIRouter, Depends, Request, Response

from app.domains.auth.dependencies import get_current_user
from app.infrastructure.database.session import get_async_db

from . import upstox_runs

router = APIRouter(prefix="/runs/scorecards/india/bottom-fishing/screen/upstox", tags=["equity-screeners"])


def unavailable():
    return {"enabled": False, "status": "unavailable", "error": "This screener requires the owner's Upstox Analytics connection."}


@router.get("")
async def current(response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return unavailable()
    return upstox_runs.public(await upstox_runs.latest(db, user.id))


@router.post("", status_code=202)
async def start(request: Request, response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return unavailable()
    payload = upstox_runs.public(await upstox_runs.enqueue(db, user.id))
    await db.commit()
    request.app.state.upstox_screen_wake.set()
    return payload
