"""Owner-only entry points for the independent Upstox screener."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.domains.auth.dependencies import get_current_user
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


@router.get("")
async def current(response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not upstox_runs.enabled(user):
        return unavailable()
    return upstox_runs.public(await upstox_runs.latest(db, user.id))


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
