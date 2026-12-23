"""Account-owned visibility and templates for each portfolio's Strategies menu."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog, User
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/profile/strategy-preferences")
ACTION = "portfolio.strategy_preferences"
Market = Literal["india", "us"]
TemplateId = Annotated[str, Field(pattern=r"^strategy-template-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]


class TemplateChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(min_length=1, max_length=200)]
    name: Annotated[str, Field(min_length=1, max_length=300)]


class StrategyTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: TemplateId
    screeners: Annotated[list[TemplateChoice], Field(max_length=100)]
    scorecards: Annotated[list[TemplateChoice], Field(max_length=100)]


class StrategyPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Annotated[int, Field(ge=0, strict=True)]
    hidden: Annotated[list[Literal["ogs", "swing", "bfs"] | TemplateId], Field(max_length=103)]
    templates: Annotated[list[StrategyTemplate], Field(max_length=100)]

    @field_validator("hidden")
    @classmethod
    def canonical_hidden(cls, ids):
        return sorted(set(ids))


async def read_preferences(db: AsyncSession, user_id: int, market: Market) -> StrategyPreferences:
    record = await db.scalar(
        select(ActivityLog).where(
            ActivityLog.user_id == user_id,
            ActivityLog.action == ACTION,
            ActivityLog.resource_type == market,
        ).order_by(ActivityLog.id.desc()).limit(1)
    )
    if record is None:
        return StrategyPreferences(revision=0, hidden=[], templates=[])
    return StrategyPreferences.model_validate_json(record.details)


@router.get("", response_model=StrategyPreferences)
async def get_strategy_preferences(
    market: Market,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await read_preferences(db, user.id, market)


@router.put("", response_model=StrategyPreferences)
async def put_strategy_preferences(
    market: Market,
    selection: StrategyPreferences,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    response.headers["Cache-Control"] = "private, no-store"
    # Lock the account even on the first write, when no preference row exists.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    current = await read_preferences(db, user.id, market)
    if current.revision and current.hidden == selection.hidden and current.templates == selection.templates:
        return current
    if current.revision != selection.revision:
        raise HTTPException(409, "Strategy selections changed on another device")

    saved = selection.model_copy(update={"revision": current.revision + 1})
    db.add(ActivityLog(
        user_id=user.id, action=ACTION, resource_type=market, details=saved.model_dump_json(),
    ))
    await db.commit()
    return saved
