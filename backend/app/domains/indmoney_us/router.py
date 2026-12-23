from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.dashboard.market_sessions import indmoney_suggested_session
from app.domains.indmoney_us.price_service import IndMoneyUsCurrentPriceService
from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository
from app.domains.indmoney_us.schemas import (
    IndMoneyUsCurrentPricesRequest,
    IndMoneyUsCurrentPricesResponse,
    IndMoneyUsPortfolioOverviewResponse,
    LastPasteResponse,
    IndMoneyUsPortfolioSnapshotCreateRequest,
    IndMoneyUsPortfolioSnapshotDetailResponse,
    IndMoneyUsPortfolioSnapshotSummaryResponse,
)
from app.domains.indmoney_us.service import IndMoneyUsPortfolioService
from app.domains.indmoney_us.snapshot_validation import validate_holdings_snapshot
from app.domains.zerodha.snapshot_updates import publish_indmoney_snapshot
from app.domains.dashboard.distributions import warm_saved_distribution
from app.domains.portfolio_trades.sync import import_verified_trades, us_snapshot_trade_coverage
from app.domains.portfolio_trades.tasks import enqueue_reconciliation
from app.infrastructure.database.session import get_async_db
from app.shared.exceptions import NotFoundException

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/indmoney-us", tags=["indmoney-us"])
service = IndMoneyUsPortfolioService()
price_service = IndMoneyUsCurrentPriceService()


@router.get("/portfolio", response_model=IndMoneyUsPortfolioOverviewResponse)
async def get_portfolio_overview(
    limit: int = Query(default=30, ge=1, le=120),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = IndMoneyUsPortfolioSnapshotRepository(db)
    snapshots = await repo.list_by_user(current_user.id, limit=limit)
    latest = (
        IndMoneyUsPortfolioSnapshotDetailResponse(**service.serialize_detail(snapshots[0]))
        if snapshots
        else None
    )
    history = [
        IndMoneyUsPortfolioSnapshotSummaryResponse(**service.serialize_summary(snapshot))
        for snapshot in snapshots
    ]
    return IndMoneyUsPortfolioOverviewResponse(latest=latest, history=history)


@router.post("/portfolio", response_model=IndMoneyUsPortfolioSnapshotDetailResponse)
async def create_portfolio_snapshot(
    background: BackgroundTasks,
    request: IndMoneyUsPortfolioSnapshotCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = IndMoneyUsPortfolioSnapshotRepository(db)
    if request.source_snapshot_id is not None:
        if request.market_session_date is None or request.trade_history is not None or request.captured_at is not None:
            raise HTTPException(422, "Session confirmation requires an explicit source date and no new capture or trades")
        try:
            snapshot = await repo.confirm_session(current_user.id, request.source_snapshot_id,
                                                  request.market_session_date, request.raw_text)
        except ValueError as exc:
            await db.rollback()
            raise HTTPException(422, str(exc)) from exc
        if snapshot is None:
            raise HTTPException(404, "Source snapshot not found")
        await db.commit()
        # Reconciliation binds to the new snapshot ID even when holdings are unchanged.
        background.add_task(enqueue_reconciliation, current_user.id, "us")
        await asyncio.to_thread(publish_indmoney_snapshot, current_user.id, snapshot.id)
        background.add_task(warm_saved_distribution, current_user.id, "us", snapshot.id, snapshot.captured_at.isoformat())
        logger.info("INDmoney session attestation source %s revision %s for user %s",
                    request.source_snapshot_id, snapshot.id, current_user.id)
        return IndMoneyUsPortfolioSnapshotDetailResponse(**service.serialize_detail(snapshot))

    snapshot_data = service.parse_snapshot(
        request.raw_text,
        captured_at=request.captured_at,
        market_session_date=request.market_session_date,
    )
    validate_holdings_snapshot(snapshot_data)
    try:
        if request.trade_history is not None:
            await import_verified_trades(db, current_user.id, "us", request.trade_history)
        count, gaps = await db.run_sync(us_snapshot_trade_coverage, current_user.id,
                                       snapshot_data["holdings"], snapshot_data["captured_at"])
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    if gaps:
        snapshot_data["parse_warnings"] = [*snapshot_data.get("parse_warnings", []),
            f"Execution history quantity coverage: {count - len(gaps)}/{count} holdings. "
            f"Import the latest broker trades for {', '.join(gaps)}; holdings alone cannot verify buys."]
        logger.warning("INDmoney execution history incomplete for user %s: %s/%s",
                       current_user.id, count - len(gaps), count)
    snapshot = await repo.create_snapshot(
        {
            **snapshot_data,
            "user_id": current_user.id,
        }
    )
    await db.commit()
    background.add_task(enqueue_reconciliation, current_user.id, "us")
    await asyncio.to_thread(publish_indmoney_snapshot, current_user.id, snapshot.id)
    background.add_task(warm_saved_distribution, current_user.id, "us", snapshot.id, snapshot.captured_at.isoformat())
    logger.info(
        "Saved INDmoney US snapshot %s for user %s with status %s",
        snapshot.id,
        current_user.id,
        snapshot.parse_status,
    )
    return IndMoneyUsPortfolioSnapshotDetailResponse(**service.serialize_detail(snapshot))


@router.get("/portfolio/session-suggestion")
async def suggest_market_session(
    captured_at: datetime | None = None,
    _current_user: User = Depends(get_current_user),
):
    return {"market_session_date": indmoney_suggested_session(captured_at or datetime.now(timezone.utc))}


@router.get("/portfolio/last-paste", response_model=LastPasteResponse | None)
async def last_pasted_snapshot(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    row = await IndMoneyUsPortfolioSnapshotRepository(db).last_paste(current_user.id)
    if row is None:
        return None
    return LastPasteResponse(raw_text=row.raw_text, pasted_at=row.created_at.replace(tzinfo=timezone.utc))


@router.get("/portfolio/{snapshot_id}", response_model=IndMoneyUsPortfolioSnapshotDetailResponse)
async def get_portfolio_snapshot(
    snapshot_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    repo = IndMoneyUsPortfolioSnapshotRepository(db)
    snapshot = await repo.get_by_user_and_id(current_user.id, snapshot_id)
    if not snapshot:
        raise NotFoundException("INDmoney US portfolio snapshot not found")
    return IndMoneyUsPortfolioSnapshotDetailResponse(**service.serialize_detail(snapshot))


@router.post("/prices/current", response_model=IndMoneyUsCurrentPricesResponse)
async def get_current_prices(
    request: IndMoneyUsCurrentPricesRequest,
    _current_user: User = Depends(get_current_user),
):
    quotes = await price_service.fetch_quotes(
        [
            {
                "exchange": quote.exchange,
                "symbol": quote.symbol,
            }
            for quote in request.quotes
        ]
    )
    return IndMoneyUsCurrentPricesResponse(
        quotes=quotes,
        market_open=any(quote.get("market_open") for quote in quotes),
        fetched_at=datetime.now(timezone.utc),
    )


@router.get("/prices/display")
async def get_display_quotes(
    instruments: list[str] = Query(min_length=1, max_length=50),
    current_user: User = Depends(get_current_user),
):
    """Read-only IEX display estimates; credentials never enter the response."""
    from .alpaca_quotes import read_alpaca_quotes, validate_instruments
    try:
        keys = validate_instruments(instruments)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return await read_alpaca_quotes(current_user.id, keys)


@router.get("/prices/listings")
async def get_verified_display_listings(
    instruments: list[str] | None = Query(default=None, min_length=1, max_length=50),
    current_user: User = Depends(get_current_user),
):
    """Read owner-bound nonsecret mappings, verifying missing requested listings."""
    from .alpaca_quotes import read_verified_listings, resolve_display_listings, validate_instruments
    if instruments is None:
        return read_verified_listings(current_user.id)
    try:
        keys = validate_instruments(instruments)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    listings = await resolve_display_listings(current_user.id, keys)
    return {"listings": list(listings.values()), "reason": None if listings else "Verified US listing metadata unavailable"}

