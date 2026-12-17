from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.infrastructure.database.session import get_async_db

from .basket_receipts import ApprovalRequest, LinkRequest, approve_basket, approval_list, approval_view, link_basket_fills
from .sync import import_verified_trades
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
        result = await import_verified_trades(db, user.id, market, body)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    return result


@router.post("/{portfolio}/buy-history/approvals")
async def freeze_approved_basket(
    portfolio: Portfolio, body: ApprovalRequest, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        result = await db.run_sync(approve_basket, user.id, portfolio, body)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    return result


@router.get("/{portfolio}/buy-history/approvals")
async def list_approved_baskets(
    portfolio: Portfolio, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    return await db.run_sync(approval_list, user.id, portfolio)


@router.get("/{portfolio}/buy-history/approvals/{approval_id}")
async def read_approved_basket(
    portfolio: Portfolio, approval_id: int, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        return await db.run_sync(approval_view, user.id, portfolio, approval_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{portfolio}/buy-history/approvals/{approval_id}/link")
async def confirm_approved_execution_links(
    portfolio: Portfolio, approval_id: int, body: LinkRequest, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        result = await db.run_sync(link_basket_fills, user.id, portfolio, approval_id, body)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    return result
