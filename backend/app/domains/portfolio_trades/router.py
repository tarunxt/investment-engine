from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.dashboard.models import DashboardPnlBackfill
from app.infrastructure.database.session import get_async_db

from .imports import parse_tradebook
from .indmoney_workbook import parse_indmoney_workbook
from .repository import save_fills
from .schemas import ExecutionPage, HistoryFill, HistoryQuery, ImportResult, Portfolio, TradeImport
from .service import read_executions, read_history

router = APIRouter()


@router.get("/{portfolio}/buy-history/executions", response_model=ExecutionPage)
async def trade_executions(
    portfolio: Portfolio, since: date | None = None, offset: int = Query(default=0, ge=0, le=20_000),
    limit: int = Query(default=100, ge=1, le=200), db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    return await db.run_sync(read_executions, user.id, portfolio, offset, limit, since)


@router.post("/{portfolio}/buy-history/read", response_model=dict[str, list[HistoryFill]])
async def basket_buy_history(
    portfolio: Portfolio, body: HistoryQuery, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        return await db.run_sync(read_history, user.id, portfolio, body.listings)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{portfolio}/buy-history/import", response_model=ImportResult)
async def import_buy_history(
    portfolio: Portfolio, body: TradeImport, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    market = "india" if portfolio == "india" else "us"
    try:
        if body.xlsx is not None:
            if market != "us":
                raise ValueError("Use the Zerodha equity Tradebook CSV for India")
            fills, ignored = parse_indmoney_workbook(body.xlsx), 0
        else:
            fills, ignored = parse_tradebook(body.csv or "", market)
        imported = await db.run_sync(save_fills, user.id, market, fills)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    if imported:
        # Invalidate derived marks atomically with the newly verified fills.
        # Changing requested_at also fences any already-running old replay.
        await db.execute(update(DashboardPnlBackfill).where(
            DashboardPnlBackfill.user_id == user.id,
            DashboardPnlBackfill.market == market,
        ).values(status="partial", requested_at=datetime.now(UTC), result={
            "value_history_version": 0,
            "message": "Broker trade history changed; historical marks need replay.",
        }))
    await db.commit()
    return ImportResult(imported=imported, duplicates=len(fills) - imported, ignored=ignored)
