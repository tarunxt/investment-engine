"""Authenticated, stored-only reads for both broker risk monitors."""

from datetime import date
from typing import Generic, Literal, TypeVar

from fastapi import APIRouter, Depends, Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.infrastructure.database.session import get_async_db

from .risk_service import latest_risk

router = APIRouter(tags=["portfolio-risk"])


class CoverageGap(BaseModel):
    listing: str
    status: Literal["Unverified"]
    reason: str
    snapshot_row: int


class Coverage(BaseModel):
    checked: int
    holdings: int
    gaps: list[CoverageGap] | None = None


class EventObservation(BaseModel):
    listing: str
    status: Literal["Event risk", "Filing watch", "Sector watch"]
    reason: str
    source_url: str
    published_at: AwareDatetime
    received_at: AwareDatetime
    earliest_execution_at: AwareDatetime | None
    quote_at: AwareDatetime | None = None
    gap_percent: float | None = None
    spread: float | None = None


class HeldObservation(BaseModel):
    listing: str
    snapshot_row: int | None = None
    status: Literal["Unverified", "No alert", "Watch", "Review size", "Confirmed support break"]
    reason: str
    support: float | None = None
    close: float | None = None
    dma20: float | None = None
    volume_ratio: float | None = None
    five_session_return: float | None = None
    as_of: AwareDatetime | None = None
    received_at: AwareDatetime | None = None
    source_url: str | None = None


Observation = TypeVar("Observation")


class RiskWindow(BaseModel, Generic[Observation]):
    cutoff: AwareDatetime
    session_date: date
    version: str
    coverage: Coverage
    rows: list[Observation]


class BrokerRiskResponse(BaseModel):
    overnight_enabled: bool
    held_enabled: bool
    overnight: RiskWindow[EventObservation] | None
    held: RiskWindow[HeldObservation] | None


async def response_payload(db, owner, market, key, captured_at):
    overnight, held = settings.portfolio_overnight_risk_enabled, settings.portfolio_held_risk_enabled
    saved = await latest_risk(db, owner, market, key, captured_at) if overnight or held else {}
    return {"overnight_enabled": overnight, "held_enabled": held,
            "overnight": saved.get("overnight") if overnight else None,
            "held": saved.get("held") if held else None}


@router.get("/zerodha/portfolio/{snapshot_date}/risk-monitor", response_model=BrokerRiskResponse)
async def get_india_risk(
    snapshot_date: date, captured_at: AwareDatetime, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await response_payload(db, user.id, "india", snapshot_date.isoformat(), captured_at)


@router.get("/indmoney-us/portfolio/{snapshot_id}/risk-monitor", response_model=BrokerRiskResponse)
async def get_us_risk(
    snapshot_id: int, captured_at: AwareDatetime, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await response_payload(db, user.id, "us", str(snapshot_id), captured_at)


@router.get("/portfolio-exit-scans/{market}")
async def get_current_exit_coverage(
    market: Literal["india", "us"], response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    """Latest saved owner-scoped holdings only; independent of a rebalance."""
    from .exit_read import current_exit_coverage

    response.headers["Cache-Control"] = "private, no-store"
    return await current_exit_coverage(db, user.id, market)


@router.post("/portfolio-exit-scans/{market}/shadow")
async def generate_current_exit_shadow(
    market: Literal["india", "us"], response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .exit_read import build_current_shadow

    response.headers["Cache-Control"] = "private, no-store"
    return await build_current_shadow(db, user.id, market)
