from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.recovery import manual_zerodha_order_scope
from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import User
from app.domains.dashboard.market_sessions import kite_capture_session
from app.domains.portfolio_trades.provenance import capture_order_buy_snapshots
from app.domains.zerodha.audit import ZerodhaAuditLog, ZerodhaAuditRepository
from app.domains.zerodha.basket import (
    is_kite_quote_permission_error_message,
    prepare_basket_order_from_request,
)
from app.domains.zerodha.basket_reconciliation import (
    BASKET_TAG_PATTERN, FINISH, RECONCILED, START, basket_event, order_key, reconcile_basket,
)
from app.domains.zerodha.connections import (
    PROFILE_EVENT, broker_profile, check_revision, lock_connection, read_connection, readable_token, save_profile,
)
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.order_validation import (
    ZerodhaPriceGuardInput,
    guard_zerodha_limit_price,
)
from app.domains.zerodha.portfolio import current_snapshot_date, kite_holding_values, kite_holdings_totals
from app.domains.zerodha.repository import (
    ZerodhaCredentialRepository,
    ZerodhaPortfolioSnapshotRepository,
)
from app.domains.zerodha.schemas import (
    KiteBrokerConnection,
    ZerodhaCallbackRequest,
    ZerodhaLoginUrlResponse,
    ZerodhaPrepareBasketRequest,
    ZerodhaPrepareBasketResponse,
    ZerodhaProtectedMarketRequest,
    ZerodhaProtectedMarketResponse,
    ZerodhaProtectedMarketOrderResult,
    ZerodhaSequencedProtectedMarketRequest,
    ZerodhaSequencedProtectedMarketResponse,
    ZerodhaPreparedBasketOrder,
    ZerodhaPortfolioOverviewResponse,
    ZerodhaPortfolioSnapshotDetailResponse,
    ZerodhaPortfolioSnapshotSummaryResponse,
    ZerodhaPortfolioSyncResponse,
    ZerodhaPortfolioPositions,
    ZerodhaPlaceOrderRequest,
    ZerodhaPlaceOrderResponse,
    ZerodhaStatusResponse,
)
from app.domains.zerodha.service import KiteError, ZerodhaService, service_for_user
from app.domains.zerodha.tasks import sync_portfolio_snapshot_task
from app.infrastructure.database.session import get_async_db

logger = logging.getLogger(__name__)

ZERODHA_AUTO_MARKET_PROTECTION = -1
# Leave headroom below Kite's ten placements per second across both basket phases.
KITE_BASKET_ORDER_INTERVAL_SECONDS = 0.125

router = APIRouter(prefix="/zerodha", tags=["zerodha"])
_svc = ZerodhaService()

INDIA_MARKET_EXCHANGES = {"NSE", "BSE"}
INDIA_MARKET_TZ = timezone(timedelta(hours=5, minutes=30))
INDIA_MARKET_OPEN = time(9, 15)
INDIA_MARKET_CLOSE = time(15, 30)


def _is_regular_market_open(exchange: str, now: datetime | None = None) -> bool:
    """Return whether regular equity market orders are currently accepted.

    We intentionally keep this deterministic and conservative for Zerodha India
    equity basket orders. Exchange holidays are still enforced by Kite; outside
    normal weekday NSE/BSE hours we use AMO when requested by the client.
    """
    if exchange.upper() not in INDIA_MARKET_EXCHANGES:
        return True
    current = (now or datetime.now(tz=timezone.utc)).astimezone(INDIA_MARKET_TZ)
    if current.weekday() >= 5:
        return False
    current_time = current.time()
    return INDIA_MARKET_OPEN <= current_time <= INDIA_MARKET_CLOSE


def _order_average_price(order: dict) -> float | None:
    value = order.get("average_price") or order.get("average_price_decimal")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


async def _get_order_average_prices(
    svc: ZerodhaService, access_token: str, order_ids: set[str]
) -> dict[str, float]:
    if not order_ids:
        return {}

    average_prices: dict[str, float] = {}
    # Kite MARKET orders usually complete quickly, but the order book can lag
    # the placement response. Retry briefly so the UI can show the final Avg.
    # Price without making the route a long-running operation.
    for attempt in range(3):
        if attempt > 0:
            await asyncio.sleep(0.6)
        try:
            orders = await svc.get_orders(access_token)
        except Exception:
            logger.exception(
                "Failed to read Zerodha order book for average execution prices"
            )
            return average_prices
        for order in orders:
            order_id = str(order.get("order_id") or "").strip()
            if order_id not in order_ids or order_id in average_prices:
                continue
            average_price = _order_average_price(order)
            if average_price is not None:
                average_prices[order_id] = average_price
        if len(average_prices) == len(order_ids):
            break
    return average_prices


def _instrument_key(exchange: str, tradingsymbol: str) -> str:
    return f"{exchange.upper()}:{tradingsymbol.upper()}"


def _quote_number(quote: dict, key: str) -> float | None:
    value = quote.get(key)
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def _prepared_basket_order_from_quote(order, quote: dict) -> ZerodhaPreparedBasketOrder:
    last_price = _quote_number(quote, "last_price") or order.price
    guard = guard_zerodha_limit_price(
        ZerodhaPriceGuardInput(
            side=order.transaction_type,
            requested_price=order.price,
            last_price=last_price,
            lower_circuit_limit=_quote_number(quote, "lower_circuit_limit"),
            upper_circuit_limit=_quote_number(quote, "upper_circuit_limit"),
            tick_size=_quote_number(quote, "tick_size"),
        )
    )
    return ZerodhaPreparedBasketOrder(
        tradingsymbol=order.tradingsymbol.upper(),
        exchange=order.exchange.upper(),
        transaction_type=order.transaction_type,
        quantity=order.quantity,
        requested_price=order.price,
        price=guard.price,
        last_price=last_price,
        tick_size=guard.tick_size,
        lower_circuit_limit=guard.lower_circuit_limit,
        upper_circuit_limit=guard.upper_circuit_limit,
        adjusted=guard.adjusted,
        reasons=list(guard.reasons),
    )




def _build_protected_market_order_data(order) -> dict[str, str]:
    return {
        "variety": "regular",
        "tradingsymbol": order.tradingsymbol.upper(),
        "exchange": order.exchange.upper(),
        "transaction_type": order.transaction_type.upper(),
        "quantity": str(order.quantity),
        "product": "CNC",
        "validity": "DAY",
        "order_type": "MARKET",
        "market_protection": order.market_protection,
    }


def _order_result_from_request(order, status: str, order_id: str | None = None, error: str | None = None, quantity: int | None = None):
    return ZerodhaProtectedMarketOrderResult(
        tradingsymbol=order.tradingsymbol.upper(),
        exchange=order.exchange.upper(),
        transaction_type=order.transaction_type.upper(),
        quantity=quantity if quantity is not None else order.quantity,
        status=status,
        order_id=order_id,
        error=error,
    )


async def _buy_history_receipt(db: AsyncSession, user_id: int, final_id: int | None,
                               results: list[ZerodhaProtectedMarketOrderResult], as_of: datetime) -> dict:
    orders = [
        {"order_id": row.order_id, "listing": f"{row.exchange}:{row.tradingsymbol}"}
        for row in results if row.status == "placed" and row.transaction_type == "BUY" and row.order_id
    ]
    if not orders:
        return {}
    try:
        # A metadata query failure must not invalidate a successfully placed order.
        async with db.begin_nested():
            snapshots = await db.run_sync(
                capture_order_buy_snapshots, user_id, final_id, {row["listing"] for row in orders}, as_of,
            )
    except Exception:
        logger.exception("Failed to capture Zerodha buy snapshots for user %s", user_id)
    else:
        for order in orders:
            order["snapshot"] = snapshots[order["listing"]]
    return {"buy_history": {"final_id": final_id, "orders": orders}}


def _kite_order_terminal(order: dict) -> bool:
    return str(order.get("status") or "").upper() in {"COMPLETE", "REJECTED", "CANCELLED"}

def _kite_order_filled_quantity(order: dict) -> int:
    value = order.get("filled_quantity") or order.get("filled_quantity_pending") or 0
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0

def _kite_order_average_price(order: dict) -> float:
    try:
        return max(0.0, float(order.get("average_price") or order.get("price") or 0))
    except (TypeError, ValueError):
        return 0.0

def _available_margin_from_kite_margins(margins: dict) -> float | None:
    equity = margins.get("equity") if isinstance(margins, dict) else None
    available = equity.get("available") if isinstance(equity, dict) else None
    for key in ("live_balance", "cash", "opening_balance"):
        value = available.get(key) if isinstance(available, dict) else None
        if isinstance(value, (int, float)):
            return float(value)
    return None

async def _wait_for_terminal_orders(svc: ZerodhaService, token: str, order_ids: set[str], timeout_seconds: int, poll_interval_seconds: float) -> tuple[list[dict], bool]:
    deadline = datetime.now(tz=timezone.utc) + timedelta(seconds=timeout_seconds)
    latest: list[dict] = []
    while True:
        orders = await svc.get_orders(token)
        latest = [order for order in orders if str(order.get("order_id") or "") in order_ids]
        if len(latest) >= len(order_ids) and all(_kite_order_terminal(order) for order in latest):
            return latest, True
        if datetime.now(tz=timezone.utc) >= deadline:
            return latest, False
        await asyncio.sleep(poll_interval_seconds)

def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None


def _snapshot_summary(
    snapshot: ZerodhaPortfolioSnapshot,
) -> ZerodhaPortfolioSnapshotSummaryResponse:
    return ZerodhaPortfolioSnapshotSummaryResponse(
        snapshot_date=snapshot.snapshot_date,
        market_session_date=snapshot.market_session_date or kite_capture_session(snapshot.captured_at),
        captured_at=snapshot.captured_at,
        source=snapshot.source,
        holdings_count=snapshot.holdings_count,
        net_positions_count=snapshot.net_positions_count,
        day_positions_count=snapshot.day_positions_count,
        holdings_market_value=snapshot.holdings_market_value,
        holdings_invested_value=snapshot.holdings_invested_value,
        holdings_pnl=snapshot.holdings_pnl,
        holdings_day_change_value=snapshot.holdings_day_change_value,
        kite_holdings=kite_holdings_totals(snapshot.holdings, snapshot.holdings_count),
        available_margin=snapshot.available_margin,
        positions_pnl=snapshot.positions_pnl,
        positions_m2m=snapshot.positions_m2m,
    )


def _snapshot_detail(
    snapshot: ZerodhaPortfolioSnapshot,
) -> ZerodhaPortfolioSnapshotDetailResponse:
    return ZerodhaPortfolioSnapshotDetailResponse(
        **_snapshot_summary(snapshot).model_dump(),
        holdings=[{**row, "kite": kite_holding_values(row)} for row in snapshot.holdings or []],
        positions=ZerodhaPortfolioPositions(
            net=snapshot.net_positions or [],
            day=snapshot.day_positions or [],
        ),
    )


@router.get("/connection", response_model=KiteBrokerConnection)
async def get_connection(
    response: Response,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await read_connection(db, current_user.id, service_for_user(current_user.id, _svc))


@router.get("/login-url", response_model=ZerodhaLoginUrlResponse)
async def get_login_url(current_user: User = Depends(get_current_user)):
    svc = service_for_user(current_user.id, _svc)
    return ZerodhaLoginUrlResponse(
        login_url=svc.get_login_url() if svc.is_configured else "",
        configured=svc.is_configured,
        direct_market_orders_enabled=svc.direct_market_orders_enabled,
        order_submission_blocked_reason=svc.order_submission_blocked_reason,
    )


@router.post("/callback", response_model=ZerodhaStatusResponse)
async def callback(
    request: Request,
    body: ZerodhaCallbackRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    if not svc.is_configured:
        raise HTTPException(503, detail="Zerodha is not configured on this server")

    ip = _client_ip(request)
    audit = ZerodhaAuditRepository(db)

    repo = ZerodhaCredentialRepository(db)
    if body.expected_revision:
        check_revision(current_user.id, await repo.get_stored(current_user.id), body.expected_revision)
    try:
        data = await svc.exchange_token(body.request_token)
    except KiteError as exc:
        await audit.log(
            current_user.id, "token_exchange_failed", ip, {"error": exc.message}
        )
        await db.commit()
        raise HTTPException(400, detail=exc.message)
    except Exception:
        logger.exception("Zerodha token exchange failed for user %s", current_user.id)
        await audit.log(
            current_user.id, "token_exchange_failed", ip, {"error": "unexpected"}
        )
        await db.commit()
        raise HTTPException(502, detail="Token exchange with Zerodha failed")

    login_time = datetime.now(tz=timezone.utc)
    expires_at = ZerodhaService.token_expires_at(login_time)
    access_token: str = data.get("access_token", "")

    profile = broker_profile(data)
    if body.target_client_id and (not profile or profile.client_id != body.target_client_id):
        raise HTTPException(400, "Kite returned a different client ID. Sign in with the account you selected.")

    previous = await lock_connection(db, current_user.id)
    check_revision(current_user.id, previous, body.expected_revision)
    old_token = readable_token(previous) if body.expected_revision else None
    credential = await repo.upsert(current_user.id, access_token, login_time, expires_at)
    if profile:
        await save_profile(db, current_user.id, credential, profile, login_time)
    await audit.log(
        current_user.id, "token_exchange", ip, {"expires_at": expires_at.isoformat()}
    )
    await db.commit()

    if body.expected_revision and old_token and old_token != access_token:
        await svc.invalidate_token(old_token)

    try:
        task = sync_portfolio_snapshot_task.delay(current_user.id, "login")  # type: ignore[attr-defined]
        logger.info(
            "Queued Zerodha login portfolio sync for user %s (task_id=%s)",
            current_user.id,
            task.id,
        )
    except Exception:
        logger.exception(
            "Failed to queue Zerodha login portfolio sync for user %s", current_user.id
        )

    logger.info(
        "Zerodha connected for user %s, expires %s", current_user.id, expires_at
    )
    return ZerodhaStatusResponse(
        connected=True,
        login_time=login_time,
        expires_at=expires_at,
        direct_market_orders_enabled=svc.direct_market_orders_enabled,
        order_submission_blocked_reason=svc.order_submission_blocked_reason,
    )


@router.get("/status", response_model=ZerodhaStatusResponse)
async def get_status(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    repo = ZerodhaCredentialRepository(db)
    snapshot_repo = ZerodhaPortfolioSnapshotRepository(db)
    cred = await repo.get_by_user(current_user.id)
    latest_snapshot = await snapshot_repo.get_latest_by_user(current_user.id)
    snapshot_meta = {
        "last_portfolio_sync_at": (
            latest_snapshot.captured_at if latest_snapshot else None
        ),
        "last_portfolio_snapshot_date": (
            latest_snapshot.snapshot_date if latest_snapshot else None
        ),
    }
    if not cred:
        return ZerodhaStatusResponse(
            connected=False,
            direct_market_orders_enabled=svc.direct_market_orders_enabled,
            order_submission_blocked_reason=svc.order_submission_blocked_reason,
            **snapshot_meta,
        )
    if cred.expires_at <= datetime.now(tz=timezone.utc):
        return ZerodhaStatusResponse(
            connected=False,
            direct_market_orders_enabled=svc.direct_market_orders_enabled,
            order_submission_blocked_reason=svc.order_submission_blocked_reason,
            **snapshot_meta,
        )
    return ZerodhaStatusResponse(
        connected=True,
        direct_market_orders_enabled=svc.direct_market_orders_enabled,
        order_submission_blocked_reason=svc.order_submission_blocked_reason,
        login_time=cred.login_time,
        expires_at=cred.expires_at,
        **snapshot_meta,
    )


@router.get("/portfolio/quote-capabilities")
async def portfolio_quote_capabilities(current_user: User = Depends(get_current_user)):
    """Explicitly authorized account flags only; no credential or provider read."""
    from .upstox_quotes import configured_for
    return {"upstox_ltp_enabled": configured_for(current_user.id, getattr(current_user, "username", None))}


@router.get("/portfolio/quotes")
async def portfolio_display_quotes(
    instruments: list[str] = Query(min_length=1, max_length=500),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
    upstox_only: bool = False,
):
    """Authenticated read-only quote batch; never prepare, modify or submit orders."""
    from .display_quotes import validate_instruments, read_display_quotes, quote_failure_detail
    try:
        keys = validate_instruments(instruments)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    username = getattr(current_user, "username", None)
    if upstox_only:
        from .upstox_quotes import read_upstox_quotes

        quotes = await read_upstox_quotes(current_user.id, keys, username=username)
        found = {row["instrument"] for row in quotes}
        return {"quotes": [], "missing": [key for key in keys if key not in found], "upstox_quotes": quotes}

    svc = service_for_user(current_user.id, _svc)
    token = await ZerodhaCredentialRepository(db).get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, "Not connected to Zerodha. Please login first.")
    try:
        if username is None:
            return await read_display_quotes(svc, token, keys, user_id=current_user.id)
        return await read_display_quotes(svc, token, keys, user_id=current_user.id, username=username)
    except (KiteError, TimeoutError) as exc:
        status_code, detail = quote_failure_detail(exc)
        logger.warning("Read-only portfolio quote rejected for user %s: %s", current_user.id, detail)
        raise HTTPException(status_code, detail) from exc
    except Exception as exc:
        logger.exception("Read-only portfolio quote retrieval failed for user %s", current_user.id)
        raise HTTPException(502, "Live broker quotes could not be retrieved") from exc


@router.get("/portfolio/basket-reference-prices")
async def portfolio_basket_reference_prices(
    instruments: list[str] = Query(min_length=1, max_length=500),
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    from .basket_reference_prices import reference_prices
    from .display_quotes import validate_instruments

    try:
        keys = validate_instruments(instruments)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"listings": await reference_prices(db, keys)}


@router.get("/portfolio", response_model=ZerodhaPortfolioOverviewResponse)
async def get_portfolio_overview(
    limit: int = Query(default=30, ge=1, le=120),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    snapshot_repo = ZerodhaPortfolioSnapshotRepository(db)
    snapshots = await snapshot_repo.list_by_user(
        current_user.id, limit=limit
    )
    latest = _snapshot_detail(snapshots[0]) if snapshots else None
    return ZerodhaPortfolioOverviewResponse(
        latest=latest,
        history=[_snapshot_summary(snapshot) for snapshot in snapshots],
    )


@router.post("/portfolio/sync", response_model=ZerodhaPortfolioSyncResponse)
async def queue_portfolio_sync(
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)
    cred = await repo.get_by_user(current_user.id)

    if not cred or cred.expires_at <= datetime.now(tz=timezone.utc):
        raise HTTPException(
            401,
            detail="Zerodha session expired. Please login again.",
            headers={"X-CredX-Error": "ZERODHA_SESSION_EXPIRED"},
        )

    snapshot_date = current_snapshot_date()
    try:
        task = sync_portfolio_snapshot_task.delay(current_user.id, "manual")  # type: ignore[attr-defined]
    except Exception:
        logger.exception(
            "Failed to queue Zerodha portfolio sync for user %s", current_user.id
        )
        await audit.log(
            current_user.id,
            "portfolio_sync_queue_failed",
            ip,
            {"source": "manual", "snapshot_date": snapshot_date.isoformat()},
        )
        await db.commit()
        raise HTTPException(502, detail="Failed to queue portfolio sync")

    await audit.log(
        current_user.id,
        "portfolio_sync_queued",
        ip,
        {
            "source": "manual",
            "snapshot_date": snapshot_date.isoformat(),
            "task_id": task.id,
        },
    )
    await db.commit()

    return ZerodhaPortfolioSyncResponse(
        status="queued",
        message="Portfolio sync queued",
        snapshot_date=snapshot_date,
        task_id=task.id,
    )


@router.get(
    "/portfolio/{snapshot_date}", response_model=ZerodhaPortfolioSnapshotDetailResponse
)
async def get_portfolio_snapshot(
    snapshot_date: date,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    snapshot_repo = ZerodhaPortfolioSnapshotRepository(db)
    snapshot = await snapshot_repo.get_by_user_and_date(current_user.id, snapshot_date)
    if not snapshot:
        raise HTTPException(404, detail="Portfolio snapshot not found")
    return _snapshot_detail(snapshot)


@router.get("/orders")
async def get_orders(
    request: Request,
    basket_attempt: str | None = Query(default=None, pattern=BASKET_TAG_PATTERN),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    if basket_attempt:
        saved = await basket_event(db, current_user.id, RECONCILED, basket_attempt)
        if saved:
            return saved.details["result"]
        started = await basket_event(db, current_user.id, START, basket_attempt)
        if started is None:
            raise HTTPException(404, detail="No saved receipt for this basket attempt.")
        finished = await basket_event(db, current_user.id, FINISH, basket_attempt)

    token = await repo.get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")

    if not basket_attempt:
        await audit.log(current_user.id, "token_used", ip, {"operation": "get_orders"})

    try:
        checked_at = datetime.now(timezone.utc)
        orders = await svc.get_orders(token)
    except KiteError as exc:
        await audit.log(
            current_user.id, "get_orders_failed", ip, {"error": exc.message}
        )
        await db.commit()
        if exc.error_type == "TokenException":
            raise HTTPException(409, detail="Kite session expired. Reconnect Zerodha to verify orders.") from exc
        raise HTTPException(400, detail=exc.message)
    except Exception:
        logger.exception("Failed to fetch Zerodha orders for user %s", current_user.id)
        await audit.log(
            current_user.id, "get_orders_failed", ip, {"error": "unexpected"}
        )
        await db.commit()
        raise HTTPException(502, detail="Failed to fetch orders from Zerodha")

    if basket_attempt:
        result = reconcile_basket(basket_attempt, started.details["orders"], orders, finished.details if finished else {})
        result["checked_at"] = checked_at.isoformat()
        if result["resolved"]:
            await lock_connection(db, current_user.id)
            saved = await basket_event(db, current_user.id, RECONCILED, basket_attempt)
            if saved:
                result = saved.details["result"]
            else:
                db.add(ZerodhaAuditLog(user_id=current_user.id, action=RECONCILED, details={
                    "tag": basket_attempt, "result": result,
                }))
        await db.commit()
        return result
    await audit.log(current_user.id, "get_orders", ip, {"count": len(orders)})
    await db.commit()
    return {"data": orders, "checked_at": checked_at.isoformat()}



async def _guard_og_basket_orders(db, owner, final_id, orders):
    from app.domains.portfolio_trades.anti_churning_service import guard_saved_final
    try:
        await guard_saved_final(db, owner, "india", final_id, [
            (_instrument_key(order.exchange, order.tradingsymbol), order.transaction_type,
             order.quantity, order.quantity * (getattr(order, "price", None)
                 or getattr(order, "estimated_price", None) or getattr(order, "last_price", None) or 0))
            for order in orders
        ])
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc


@router.post("/orders/prepare-basket", response_model=ZerodhaPrepareBasketResponse)
async def prepare_basket_orders(
    request: Request,
    body: ZerodhaPrepareBasketRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    token = await repo.get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")

    if not body.orders:
        return ZerodhaPrepareBasketResponse(orders=[], adjusted_count=0)

    instruments = [
        _instrument_key(order.exchange, order.tradingsymbol) for order in body.orders
    ]
    await audit.log(
        current_user.id,
        "token_used",
        ip,
        {"operation": "prepare_basket_orders", "count": len(instruments)},
    )

    quote_permission_error: KiteError | None = None
    try:
        quotes = await svc.get_quotes(token, instruments)
    except KiteError as exc:
        if is_kite_quote_permission_error_message(exc.message):
            quote_permission_error = exc
            quotes = {}
        else:
            await audit.log(
                current_user.id,
                "prepare_basket_orders_failed",
                ip,
                {"error": exc.message},
            )
            await db.commit()
            raise HTTPException(400, detail=exc.message)
    except Exception:
        logger.exception(
            "Failed to prepare Zerodha basket orders for user %s", current_user.id
        )
        await audit.log(
            current_user.id, "prepare_basket_orders_failed", ip, {"error": "unexpected"}
        )
        await db.commit()
        raise HTTPException(502, detail="Failed to validate basket orders with Zerodha")

    if quote_permission_error:
        logger.warning(
            "Falling back to requested Zerodha basket prices for user %s because live quote permission is unavailable: %s",
            current_user.id,
            quote_permission_error.message,
        )
        await audit.log(
            current_user.id,
            "prepare_basket_orders_quote_fallback",
            ip,
            {"error": quote_permission_error.message, "count": len(instruments)},
        )

    prepared_orders: list[ZerodhaPreparedBasketOrder] = []
    for order in body.orders:
        key = _instrument_key(order.exchange, order.tradingsymbol)
        quote = quotes.get(key)
        if quote_permission_error:
            try:
                prepared_orders.append(prepare_basket_order_from_request(order))
                continue
            except ValueError as exc:
                await audit.log(
                    current_user.id,
                    "prepare_basket_orders_failed",
                    ip,
                    {"error": str(exc), "instrument": key},
                )
                await db.commit()
                raise HTTPException(
                    400, detail=f"Could not compute a safe order price for {key}: {exc}"
                )
        if not isinstance(quote, dict):
            await audit.log(
                current_user.id,
                "prepare_basket_orders_failed",
                ip,
                {"error": f"missing_quote:{key}"},
            )
            await db.commit()
            raise HTTPException(
                400, detail=f"Could not fetch live Zerodha quote for {key}"
            )
        try:
            prepared_orders.append(_prepared_basket_order_from_quote(order, quote))
        except ValueError as exc:
            await audit.log(
                current_user.id,
                "prepare_basket_orders_failed",
                ip,
                {"error": str(exc), "instrument": key},
            )
            await db.commit()
            raise HTTPException(
                400, detail=f"Could not compute a safe order price for {key}: {exc}"
            )

    await _guard_og_basket_orders(db, current_user.id, body.buy_history_final_id, prepared_orders)
    adjusted_count = sum(1 for order in prepared_orders if order.adjusted)
    await audit.log(
        current_user.id,
        "prepare_basket_orders",
        ip,
        {"count": len(prepared_orders), "adjusted_count": adjusted_count},
    )
    await db.commit()
    return ZerodhaPrepareBasketResponse(
        orders=prepared_orders, adjusted_count=adjusted_count
    )


@router.post("/orders/place-protected-market", response_model=ZerodhaProtectedMarketResponse)
async def place_protected_market_orders(
    request: Request,
    body: ZerodhaProtectedMarketRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    await _guard_og_basket_orders(db, current_user.id, body.buy_history_final_id, body.orders)
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    if not svc.direct_market_orders_enabled:
        raise HTTPException(
            503,
            detail=(
                "Zerodha direct MARKET order placement is disabled on this server. "
                "Use the protected LIMIT Kite basket fallback unless the backend egress IP is allowed in Kite."
            ),
        )

    token = await repo.get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")

    if not body.orders:
        return ZerodhaProtectedMarketResponse(results=[], placed_count=0, failed_count=0)

    await audit.log(
        current_user.id,
        "token_used",
        ip,
        {"operation": "place_protected_market_orders", "count": len(body.orders)},
    )

    results: list[ZerodhaProtectedMarketOrderResult] = []
    buy_snapshot_at = datetime.now(timezone.utc)
    for order in body.orders:
        order_data: dict[str, str] = {
            "variety": "regular",
            "tradingsymbol": order.tradingsymbol.upper(),
            "exchange": order.exchange.upper(),
            "transaction_type": order.transaction_type.upper(),
            "quantity": str(order.quantity),
            "product": "CNC",
            "validity": "DAY",
            "order_type": "MARKET",
            "market_protection": order.market_protection,
        }
        try:
            with manual_zerodha_order_scope():
                result = await svc.place_order(token, order_data, variety="regular")
            results.append(ZerodhaProtectedMarketOrderResult(
                tradingsymbol=order_data["tradingsymbol"],
                exchange=order_data["exchange"],
                transaction_type=order_data["transaction_type"],
                quantity=order.quantity,
                status="placed",
                order_id=result.get("order_id", ""),
            ))
        except KiteError as exc:
            results.append(ZerodhaProtectedMarketOrderResult(
                tradingsymbol=order_data["tradingsymbol"],
                exchange=order_data["exchange"],
                transaction_type=order_data["transaction_type"],
                quantity=order.quantity,
                status="failed",
                error=exc.message,
            ))
        except Exception:
            logger.exception("Failed to place protected Zerodha MARKET order for user %s", current_user.id)
            results.append(ZerodhaProtectedMarketOrderResult(
                tradingsymbol=order_data["tradingsymbol"],
                exchange=order_data["exchange"],
                transaction_type=order_data["transaction_type"],
                quantity=order.quantity,
                status="failed",
                error="Failed to place order on Zerodha",
            ))

    placed_order_ids = {
        str(result.order_id).strip()
        for result in results
        if result.status == "placed" and result.order_id
    }
    average_prices = await _get_order_average_prices(svc, token, placed_order_ids)
    for result in results:
        if result.order_id:
            result.average_price = average_prices.get(str(result.order_id).strip())

    placed_count = sum(1 for result in results if result.status == "placed")
    failed_count = len(results) - placed_count
    await audit.log(
        current_user.id,
        "place_protected_market_orders",
        ip,
        {"placed_count": placed_count, "failed_count": failed_count,
         **await _buy_history_receipt(db, current_user.id, body.buy_history_final_id, results, buy_snapshot_at)},
    )
    await db.commit()
    return ZerodhaProtectedMarketResponse(results=results, placed_count=placed_count, failed_count=failed_count)


@router.post("/orders/place-protected-market-sequenced", response_model=ZerodhaSequencedProtectedMarketResponse)
async def place_protected_market_orders_sequenced(
    request: Request,
    body: ZerodhaSequencedProtectedMarketRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    await _guard_og_basket_orders(db, current_user.id, body.buy_history_final_id, body.orders)
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    if not svc.direct_market_orders_enabled:
        raise HTTPException(
            503,
            detail=(
                "Zerodha direct MARKET order placement is disabled on this server. "
                "Use the protected LIMIT Kite basket fallback unless the backend egress IP is allowed in Kite."
            ),
        )

    token = await repo.get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")

    sell_orders = [order for order in body.orders if order.transaction_type.upper() == "SELL"]
    buy_orders = [order for order in body.orders if order.transaction_type.upper() == "BUY"]
    if not body.orders:
        return ZerodhaSequencedProtectedMarketResponse(
            placed_count=0, failed_count=0, skipped_count=0, sell_phase_complete=True, buy_phase_attempted=False
        )

    attempt = body.basket_attempt
    tag_data = {"tag": attempt} if attempt else {}
    if attempt:
        reviewed = [order.model_dump(include={"exchange", "tradingsymbol", "transaction_type", "quantity"}) for order in body.orders]
        for row in reviewed:
            row["tradingsymbol"] = row["tradingsymbol"].upper()
        if len({order_key(row) for row in reviewed}) != len(reviewed):
            raise HTTPException(422, detail="A protected basket may have only one row per listing and side.")
        token = readable_token(await lock_connection(db, current_user.id))
        if not token:
            raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")
        if await basket_event(db, current_user.id, START, attempt):
            raise HTTPException(409, detail="This basket attempt is already recorded. Check its Kite status.")
        db.add(ZerodhaAuditLog(user_id=current_user.id, action=START, details={"tag": attempt, "orders": reviewed}))
        await db.commit()

    await audit.log(current_user.id, "token_used", ip, {"operation": "place_protected_market_sequenced", "count": len(body.orders)})

    messages: list[str] = []
    sell_results: list[ZerodhaProtectedMarketOrderResult] = []
    buy_results: list[ZerodhaProtectedMarketOrderResult] = []
    skipped_buy_results: list[ZerodhaProtectedMarketOrderResult] = []
    sell_order_ids: set[str] = set()
    failed_orders: list[dict] = []
    identity_fields = {"exchange", "tradingsymbol", "transaction_type", "quantity"}
    clock = asyncio.get_running_loop()
    next_placement = clock.time()

    async def submit(order):
        nonlocal next_placement
        wait = next_placement - clock.time()
        if wait > 0:
            await asyncio.sleep(wait)
        next_placement = clock.time() + KITE_BASKET_ORDER_INTERVAL_SECONDS
        declined = False
        try:
            with manual_zerodha_order_scope():
                response = await svc.place_order(token, {**_build_protected_market_order_data(order), **tag_data}, variety="regular")
            order_id = str(response.get("order_id") or "").strip()
            if order_id:
                return _order_result_from_request(order, "placed", order_id=order_id), False
            message = "Kite returned no order ID. Execution requires verification."
        except KiteError as exc:
            message = str(exc.message)[:300]
            declined = exc.order_declined
        except Exception:
            logger.exception("Failed to place sequenced Zerodha %s order for user %s", order.transaction_type, current_user.id)
            message = "The Kite placement response was unavailable. Execution requires verification."
        outcome = _order_result_from_request(order, "failed", error=message)
        failed_orders.append({**outcome.model_dump(include=identity_fields | {"error"}), "declined": declined})
        return outcome, declined

    for order in sell_orders:
        outcome, _ = await submit(order)
        sell_results.append(outcome)
        if outcome.order_id:
            sell_order_ids.add(outcome.order_id)

    await audit.log(current_user.id, "place_protected_market_sell_phase", ip, {"placed_count": len(sell_order_ids), "failed_count": sum(1 for r in sell_results if r.status == "failed")})

    terminal_sell_orders: list[dict] = []
    sell_phase_complete = True
    if sell_order_ids and buy_orders and body.wait_for_sell_completion:
        messages.append("Waiting for sell completion before attempting buys.")
        terminal_sell_orders, sell_phase_complete = await _wait_for_terminal_orders(svc, token, sell_order_ids, body.sell_wait_timeout_seconds, body.poll_interval_seconds)
        if not sell_phase_complete:
            messages.append("Sell wait timed out; only refreshed available margin will be used for buys.")

    usable_sell_proceeds = sum(
        _kite_order_filled_quantity(order) * _kite_order_average_price(order)
        for order in terminal_sell_orders
        if str(order.get("status") or "").upper() == "COMPLETE" or _kite_order_filled_quantity(order) > 0
    )
    if usable_sell_proceeds > 0:
        messages.append(f"Detected filled sell proceeds of approximately ₹{usable_sell_proceeds:.2f} before buy sizing.")

    refreshed_available_margin: float | None = None
    if buy_orders:
        try:
            refreshed_available_margin = _available_margin_from_kite_margins(await svc.get_margins(token))
        except Exception:
            logger.exception("Failed to refresh Zerodha margins before sequenced BUY phase for user %s", current_user.id)
            messages.append("Could not refresh live margin; buy phase skipped for safety.")

    buy_phase_attempted = False
    buy_snapshot_at = datetime.now(timezone.utc)
    buy_capital = refreshed_available_margin
    if usable_sell_proceeds > 0:
        buy_capital = max(refreshed_available_margin or 0.0, usable_sell_proceeds)
        if refreshed_available_margin is not None and buy_capital > refreshed_available_margin:
            messages.append(
                "Using detected completed sell proceeds for buy sizing because refreshed margin has not yet reflected them."
            )
    if buy_orders and buy_capital is not None:
        safety_buffer = body.safety_buffer_amount if body.safety_buffer_amount is not None else 50.0
        remaining = max(0.0, buy_capital - safety_buffer)
        buy_quotes = {}
        if remaining > 0:
            try:
                async with asyncio.timeout(6):
                    buy_quotes = await svc.get_quotes(
                        token, [_instrument_key(order.exchange, order.tradingsymbol) for order in buy_orders],
                    )
            except KiteError as exc:
                logger.warning("Kite BUY quote batch rejected for user %s (%s)", current_user.id, exc.error_type)
            except Exception:
                logger.exception("Kite BUY quote batch failed before the sequenced BUY phase for user %s", current_user.id)
            if not buy_quotes:
                messages.append(
                    "Could not refresh Kite BUY quotes, using client basket prices for affordability sizing."
                )
        for order in buy_orders:
            instrument = _instrument_key(order.exchange, order.tradingsymbol)
            quote = buy_quotes.get(instrument, {}) if isinstance(buy_quotes, dict) else {}
            unit_price = _quote_number(quote, "last_price") if isinstance(quote, dict) else None
            if unit_price is None or unit_price <= 0:
                unit_price = float(order.last_price or order.estimated_price or 0.0)
            if unit_price <= 0:
                skipped_buy_results.append(_order_result_from_request(order, "skipped", error="Could not refresh buy LTP or use a client basket price for affordability check"))
                continue
            affordable_qty = min(order.quantity, int(remaining // unit_price))
            if affordable_qty <= 0:
                skipped_buy_results.append(_order_result_from_request(order, "skipped", error="Insufficient refreshed available margin"))
                continue
            buy_phase_attempted = True
            buy_order = order.model_copy(update={"quantity": affordable_qty})
            outcome, declined = await submit(buy_order)
            buy_results.append(outcome)
            if not declined:
                # A missing receipt can still consume buying power.
                remaining -= affordable_qty * unit_price
            if affordable_qty < order.quantity:
                skipped_buy_results.append(_order_result_from_request(order, "skipped", quantity=order.quantity - affordable_qty, error="Reduced to refreshed affordable quantity"))
    elif buy_orders:
        skipped_buy_results = [_order_result_from_request(order, "skipped", error="No refreshed available margin for buy phase") for order in buy_orders]

    await audit.log(current_user.id, "place_protected_market_buy_phase", ip, {
        "placed_count": sum(1 for r in buy_results if r.status == "placed"),
        "failed_count": sum(1 for r in buy_results if r.status == "failed"),
        "skipped_count": len(skipped_buy_results),
        **await _buy_history_receipt(db, current_user.id, body.buy_history_final_id, buy_results, buy_snapshot_at),
    })
    if skipped_buy_results:
        await audit.log(current_user.id, "place_protected_market_buy_skipped", ip, {"skipped_count": len(skipped_buy_results)})
    placed_count = sum(1 for r in sell_results + buy_results if r.status == "placed")
    failed_count = sum(1 for r in sell_results + buy_results if r.status == "failed")
    skipped_count = len(skipped_buy_results)
    await audit.log(current_user.id, "place_protected_market_sequenced", ip, {"placed_count": placed_count, "failed_count": failed_count, "skipped_count": skipped_count, "sell_phase_complete": sell_phase_complete, "buy_phase_attempted": buy_phase_attempted})
    if attempt:
        db.add(ZerodhaAuditLog(user_id=current_user.id, action=FINISH, details={
            "tag": attempt,
            "placed": [row.model_dump(include=identity_fields | {"order_id"}) for row in sell_results + buy_results if row.status == "placed"],
            "failed": failed_orders,
            "skipped": [row.model_dump(include=identity_fields | {"error"}) for row in skipped_buy_results],
        }))
    await db.commit()
    return ZerodhaSequencedProtectedMarketResponse(
        sell_results=sell_results, buy_results=buy_results, skipped_buy_results=skipped_buy_results,
        placed_count=placed_count, failed_count=failed_count, skipped_count=skipped_count,
        sell_phase_complete=sell_phase_complete, buy_phase_attempted=buy_phase_attempted,
        refreshed_available_margin=refreshed_available_margin, messages=messages,
    )


@router.post("/orders", response_model=ZerodhaPlaceOrderResponse)
async def place_order(
    request: Request,
    body: ZerodhaPlaceOrderRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    token = await repo.get_plaintext_token(current_user.id)
    if not token:
        raise HTTPException(401, detail="Not connected to Zerodha. Please login first.")

    exchange = body.exchange.upper()
    requested_variety = body.variety.lower()
    market_open = _is_regular_market_open(exchange)
    variety = (
        "amo"
        if requested_variety == "regular"
        and body.auto_amo_when_closed
        and not market_open
        else requested_variety
    )

    order_data: dict[str, str] = {
        "tradingsymbol": body.tradingsymbol.upper(),
        "exchange": exchange,
        "transaction_type": body.transaction_type,
        "order_type": body.order_type,
        "quantity": str(body.quantity),
        "product": body.product,
        "validity": body.validity,
    }
    if body.order_type in {"MARKET", "SL-M"}:
        market_protection = (
            body.market_protection
            if body.market_protection != 0
            else ZERODHA_AUTO_MARKET_PROTECTION
        )
        order_data["market_protection"] = str(market_protection)
    if body.price and body.order_type != "MARKET":
        order_data["price"] = str(body.price)
    if body.trigger_price:
        order_data["trigger_price"] = str(body.trigger_price)
    order_meta = {
        "tradingsymbol": order_data["tradingsymbol"],
        "exchange": order_data["exchange"],
        "transaction_type": order_data["transaction_type"],
        "order_type": order_data["order_type"],
        "quantity": body.quantity,
        "product": order_data["product"],
        "variety": variety,
        "market_open": market_open,
        "auto_converted_to_amo": requested_variety != variety,
    }
    await audit.log(
        current_user.id, "token_used", ip, {"operation": "place_order", **order_meta}
    )

    try:
        result = await svc.place_order(token, order_data, variety=variety)
    except KiteError as exc:
        await audit.log(
            current_user.id,
            "place_order_failed",
            ip,
            {"error": exc.message, **order_meta},
        )
        await db.commit()
        raise HTTPException(400, detail=exc.message)
    except Exception:
        logger.exception("Failed to place Zerodha order for user %s", current_user.id)
        await audit.log(
            current_user.id,
            "place_order_failed",
            ip,
            {"error": "unexpected", **order_meta},
        )
        await db.commit()
        raise HTTPException(502, detail="Failed to place order on Zerodha")

    order_id = result.get("order_id", "")
    await audit.log(
        current_user.id, "place_order", ip, {"order_id": order_id, **order_meta}
    )
    await db.commit()

    logger.info("Order placed for user %s: %s", current_user.id, result)
    return ZerodhaPlaceOrderResponse(
        order_id=order_id,
        variety=variety,
        market_open=market_open,
        auto_converted_to_amo=requested_variety != variety,
    )


@router.delete("/disconnect")
async def disconnect(
    request: Request,
    expected_revision: str | None = None,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    svc = service_for_user(current_user.id, _svc)
    ip = _client_ip(request)
    repo = ZerodhaCredentialRepository(db)
    audit = ZerodhaAuditRepository(db)

    cred = await lock_connection(db, current_user.id)
    check_revision(current_user.id, cred, expected_revision)
    token = readable_token(cred)
    if token:
        await audit.log(current_user.id, "token_used", ip, {"operation": "disconnect"})
    # Remove a locally stored session even if its issuing app was reassigned.
    await repo.delete_by_user(current_user.id)
    await audit.log(current_user.id, "disconnect", ip)
    await db.commit()
    if token:
        await svc.invalidate_token(token)
    logger.info("Zerodha disconnected for user %s", current_user.id)
    return {"message": "Disconnected from Zerodha"}


@router.get("/audit-logs")
async def get_audit_logs(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
    limit: int = 100,
):
    audit = ZerodhaAuditRepository(db)
    logs = await audit.get_by_user(current_user.id, limit=min(limit, 500))
    return {
        "data": [
            {
                "id": e.id,
                "action": e.action,
                "ip_address": e.ip_address,
                "details": None if e.action == PROFILE_EVENT else e.details,
                "created_at": e.created_at.isoformat(),
            }
            for e in logs
        ]
    }
