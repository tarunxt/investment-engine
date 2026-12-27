"""Authenticated, stored-only reads for both broker risk monitors."""

from datetime import UTC, date, datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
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
    threat_run: int | None = None,
    threat_details: bool = False,
    threat_request: UUID | None = None,
    technical_references: bool = False,
):
    """Latest saved owner-scoped holdings only; independent of a rebalance."""
    from .exit_read import current_exit_coverage

    response.headers["Cache-Control"] = "private, no-store"
    if threat_run is not None:
        from .native_threat_read import stage3_status

        if threat_run < 1:
            raise HTTPException(422, "A positive workflow sequence is required.")
        return await stage3_status(db, user.id, market, threat_run, include_rows=threat_details, request_id=threat_request)
    if technical_references:
        return await current_exit_coverage(db, user.id, market, technical_references=True)
    return await current_exit_coverage(db, user.id, market)


@router.post("/portfolio-exit-scans/{market}/shadow")
async def generate_current_exit_shadow(
    market: Literal["india", "us"], response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .exit_read import build_current_shadow

    response.headers["Cache-Control"] = "private, no-store"
    return await build_current_shadow(db, user.id, market)

class ConfirmProtectiveMailTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["Send one non-trading test email"]


@router.get("/portfolio-exit-scans/mail-test/receipt")
async def read_protective_mail_test(
    response: Response, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .protective_mail_test import read_test
    response.headers["Cache-Control"] = "private, no-store"
    return await read_test(db, owner=user.id, settings=settings, now=datetime.now(UTC))


@router.post("/portfolio-exit-scans/mail-test/receipt")
async def send_protective_mail_test(
    request: ConfirmProtectiveMailTest, response: Response, background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .protective_mail_test import enqueue_test, dispatch_test_background
    response.headers["Cache-Control"] = "private, no-store"
    receipt = await enqueue_test(db, owner=user.id, settings=settings, now=datetime.now(UTC))
    if receipt["can_attempt"]:
        background_tasks.add_task(dispatch_test_background, user.id)
    return receipt


class ResolveProtectiveEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=300)


@router.post("/portfolio-exit-scans/{market}/events/{event_id}/acknowledge")
async def acknowledge_protective_event(
    market: Literal["india", "us"], event_id: UUID, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .protective_runtime import acknowledge
    event = await acknowledge(db, owner=user.id, market=market, event_id=str(event_id), now=datetime.now(UTC))
    if event is None:
        raise HTTPException(404, "Owned risk event unavailable")
    data = {"id": event.id, "state": event.state, "acknowledged": True, "resolved": event.resolved_at is not None}
    await db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return data


@router.post("/portfolio-exit-scans/{market}/events/{event_id}/resolve")
async def resolve_protective_event(
    market: Literal["india", "us"], event_id: UUID, request: ResolveProtectiveEvent, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .protective_runtime import resolve
    if not request.reason.strip():
        raise HTTPException(422, "Documented user decision required")
    event = await resolve(db, owner=user.id, market=market, event_id=str(event_id), reason=request.reason, now=datetime.now(UTC))
    if event is None:
        raise HTTPException(404, "Owned risk event unavailable")
    data = {"id": event.id, "state": event.state, "resolved": event.resolved_at is not None}
    await db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return data
