import asyncio
from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.infrastructure.database.session import get_async_db

from .basket_receipts import ApprovalRequest, LinkRequest, approve_basket, approval_list, approval_view, link_basket_fills
from .anti_churning_settings import PolicyUpdate, PolicyPreview, PolicyConflict, read_settings, save_settings
from .broker_charges import ChargeImport, save_charges
from .paired_baskets import BasketCapture, capture_pair, pair_summary
from .reconciliation import last_reconciliation
from .sync import import_verified_trades
from .schemas import ExecutionPage, HistoryFill, HistoryQuery, ImportResult, Portfolio, ReconciliationStatus, TradeImport
from .service import read_executions, read_history
from .tasks import enqueue_reconciliation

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
        return await db.run_sync(read_history, user.id, portfolio, body.listings, body.as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{portfolio}/buy-history/import", response_model=ImportResult)
async def import_buy_history(
    portfolio: Portfolio, body: TradeImport, background: BackgroundTasks, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    market = "india" if portfolio == "india" else "us"
    try:
        result = await import_verified_trades(db, user.id, market, body)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    background.add_task(enqueue_reconciliation, user.id, market)
    return result


@router.get("/{portfolio}/buy-history/reconciliation", response_model=ReconciliationStatus | None)
async def trade_reconciliation(
    portfolio: Portfolio, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    return await db.run_sync(last_reconciliation, user.id, "india" if portfolio == "india" else "us")


@router.post("/{portfolio}/buy-history/reconciliation", status_code=202)
async def request_trade_reconciliation(portfolio: Portfolio, user: User = Depends(get_current_user)):
    queued = await asyncio.to_thread(enqueue_reconciliation, user.id, "india" if portfolio == "india" else "us", manual=True)
    if not queued:
        raise HTTPException(503, "The trade reconciliation worker is unavailable")
    return {"status": "queued"}


@router.post("/{portfolio}/buy-history/approvals")
async def freeze_approved_basket(
    portfolio: Portfolio, body: ApprovalRequest, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        from .anti_churning_service import guard_saved_final
        guarded_review = await guard_saved_final(db, user.id, portfolio, body.final_id,
            [(row.listing, row.side, row.quantity, row.amount) for row in body.rows])
        result = await db.run_sync(approve_basket, user.id, portfolio, body, guarded_review)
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


@router.get("/{portfolio}/strategy-performance")
async def strategy_performance(
    portfolio: Portfolio, days: int = Query(7, ge=1, le=90),
    horizon: int = Query(0, ge=0, le=60), db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    from datetime import datetime, timedelta
    from app.domains.scorecards.research import INDIA, NEW_YORK
    from app.domains.scorecards.strategy_performance import evaluate_strategy

    zone = INDIA if portfolio == "india" else NEW_YORK
    end = datetime.now(zone).date()
    return await evaluate_strategy(db, user.id, portfolio, end - timedelta(days=days - 1), end, horizon, zone)


@router.get("/{portfolio}/anti-churning/settings")
async def anti_churning_settings(
    portfolio: Portfolio, response: Response, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    return await read_settings(db, user.id, portfolio)


@router.put("/{portfolio}/anti-churning/settings")
async def update_anti_churning_settings(
    portfolio: Portfolio, body: PolicyUpdate, response: Response, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        saved = await save_settings(db, user.id, portfolio, body)
        await db.commit()
        # Independently read the committed revision, not the pending ORM event.
        persisted = await read_settings(db, user.id, portfolio)
        if persisted["revision"] != saved["revision"] or persisted["values"] != saved["values"]:
            raise PolicyConflict("Settings changed before confirmation. Reload the saved policy.")
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
        return persisted
    except PolicyConflict as exc:
        await db.rollback()
        raise HTTPException(409, str(exc)) from exc


@router.post("/{portfolio}/anti-churning/preview")
async def preview_anti_churning_settings(
    portfolio: Portfolio, body: PolicyPreview, response: Response,
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .anti_churning_service import review
    saved = await read_settings(db, user.id, portfolio)
    if saved["revision"] != body.revision:
        raise HTTPException(409, "Saved settings changed. Reload before previewing.")
    try:
        result = await review(db, user.id, portfolio, body.final_id,
                              max_stocks=body.max_stocks, policy=body.values.to_policy(),
                              include_replay=False)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    # This hypothetical result is not a production policy revision or receipt.
    # No save, approval, broker operation, calibration or AI request occurs.
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    return {**result, "preview": True, "base_policy_revision": saved["revision"]}


@router.get("/{portfolio}/anti-churning/review")
async def anti_churning_review(
    portfolio: Portfolio, response: Response, final_id: int = Query(gt=0), max_stocks: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .anti_churning_service import review
    try:
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
        return await review(db, user.id, portfolio, final_id, max_stocks=max_stocks)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.get("/{portfolio}/anti-churning/risk")
async def anti_churning_risk_status(
    portfolio: Portfolio, final_id: int = Query(gt=0),
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .anti_churning_risk import settings
    return await settings(db, user.id, portfolio, final_id)


@router.put("/{portfolio}/anti-churning/risk")
async def anti_churning_risk_configure(
    portfolio: Portfolio, final_id: int = Query(gt=0), enabled: bool = Query(),
    db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
):
    from .anti_churning_risk import configure
    return await configure(db, user, portfolio, final_id, enabled)


@router.post("/{portfolio}/buy-history/charges")
async def save_broker_charges(
    portfolio: Portfolio, body: ChargeImport, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        orders = await db.run_sync(save_charges, user.id, portfolio, body.receipts)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(422, str(exc)) from exc
    await db.commit()
    return {"orders": orders}


@router.post("/{portfolio}/anti-churning/paired-basket")
async def observe_paired_basket(
    portfolio: Portfolio, body: BasketCapture, db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    try:
        entry = await capture_pair(db, user.id, portfolio, body)
        saved = pair_summary(entry)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(409, str(exc)) from exc
    await db.commit()
    return saved


@router.get("/{portfolio}/anti-churning/calibration")
async def calibration_status(
    portfolio: Portfolio, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
    study: Literal["holding_period", "refined_exits"] = "holding_period",
):
    if study == "refined_exits":
        from .exit_replay import status
        return await status(db, user.id, portfolio)
    from .after_cost_calibration import status
    return await db.run_sync(status, user.id, portfolio)


@router.post("/{portfolio}/anti-churning/calibration")
async def evaluate_after_cost(
    portfolio: Portfolio, db: AsyncSession = Depends(get_async_db), user: User = Depends(get_current_user),
    study: Literal["holding_period", "refined_exits"] = "holding_period",
):
    if study == "refined_exits":
        from .exit_replay import replay
        result = await replay(db, user.id, portfolio)
    else:
        from .after_cost_calibration import calibrate
        result = await calibrate(db, user.id, portfolio)
    await db.commit()
    return result
