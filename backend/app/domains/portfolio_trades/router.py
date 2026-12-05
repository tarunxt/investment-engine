from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.infrastructure.database.session import get_async_db

from .imports import parse_tradebook
from .repository import save_fills
from .schemas import HistoryFill, HistoryQuery, ImportResult, Portfolio, TradeImport
from .service import read_history

router = APIRouter()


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
        fills, ignored = parse_tradebook(body.csv, market)
        imported = await db.run_sync(save_fills, user.id, market, fills)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    return ImportResult(imported=imported, duplicates=len(fills) - imported, ignored=ignored)
