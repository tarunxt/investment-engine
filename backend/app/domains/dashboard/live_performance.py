"""Read-only, market-hours dashboard refresh with per-account cached valuations."""

import asyncio
from datetime import UTC, datetime, timedelta
import logging
from time import monotonic
from uuid import uuid4

import httpx
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.domains.bottom_fishing.archive_calendar import reviewed_events
from app.domains.bottom_fishing.query_evidence import exchange_close
from app.domains.indmoney_us.alpaca_quotes import MIC, configured_for, read_alpaca_quotes
from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository
from app.domains.scorecards.technical_sources import verified_calendar_events
from sqlalchemy import select
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.portfolio import kite_holding_values, kite_holdings_totals, normalize_holding
from app.domains.zerodha.repository import ZerodhaCredentialRepository, token_for_credential
from app.domains.zerodha.service import KiteError, ZerodhaService, service_for_user
from app.domains.zerodha.upstox_quote_guard import RELEASE, redis_client, retry_after_seconds
from app.domains.zerodha.upstox_quotes import read_upstox_indices, read_upstox_quotes
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from app.shared.portfolio_summary import daily_return_percent

from .benchmarks import INDICES, session_closes
from .distribution_cache import read_us_prices
from .distributions import finite
from .live_quotes import (
    FINAL_CLOSE_DELAY, KITE_INDICES, PUBLIC_COOLDOWN, SessionWindow, add_cached_equity_closes, broker_indices, iso_stamp, positive,
    public_quote, source_mark, upstox_indices,
)
from .market_sessions import session_open
from .pnl_benchmarks import CATALOG, cached_prices, closing_prices, current_holidays, history_closes, index_key
from .portfolio_performance import holding_movers
from .schemas import DashboardLiveData, DashboardLiveHolding, DashboardLivePerformance, DashboardLivePortfolio, Market
from .us_portfolio_estimate import us_positions

log = logging.getLogger(__name__)
kite_service = ZerodhaService()
REFRESH_SECONDS = {"india": 15, "us": 15}
RETENTION_SECONDS = 7 * 86400
RECENT_QUOTE = timedelta(minutes=2)


def latest_window(market, now, holidays=()):
    events = list((reviewed_events() | verified_calendar_events(holidays)).values()) if market == "india" else ()
    closes = session_closes(market, now, events, include_open=True)
    started = sorted(day for day, close in closes.items() if session_open(market, day, close) <= now)
    if len(started) < 2:
        return None
    previous, day = started[-2:]
    return SessionWindow(day, previous, session_open(market, day, closes[day]), closes[day])


def live_key(owner, market, day, *, final_close=False):
    version = "v2" if market == "india" else "v1"
    return f"dashboard:live:{version}:{owner}:{market}:{day}" + (":regular-close-v2" if final_close else "")


def cached_data(raw):
    try:
        data = DashboardLiveData.model_validate_json(raw) if raw else DashboardLiveData()
    except ValidationError:
        log.warning("Dashboard live data cache was invalid")
        return DashboardLiveData()

    # Cache entries written before portfolio values were exposed already have
    # the marked holding rows. They remain usable through a rolling deploy.
    portfolio = data.portfolio
    if portfolio and portfolio.holdings and "market_value" not in portfolio.model_fields_set:
        values = estimated_portfolio_values(portfolio.holdings)
        portfolio.market_value = values["market_value"]
        if portfolio.holdings_as_of and portfolio.day_pct is None:
            portfolio.partial_day_pnl = values.get("partial_day_pnl")
            portfolio.partial_day_pct = values.get("partial_day_pct")
    return data


async def read_live_performance(owner: int, username: str | None, market: Market, indices=None):
    from .tasks import collect_live_performance
    from .market_data_queue import register_market, worker_available

    now = datetime.now(UTC)
    window = None
    data = DashboardLiveData()
    portfolio_intraday = False
    try:
        async with redis_client() as cache:
            window = latest_window(market, now, await current_holidays(cache, market, now))
            if window:
                closed = now >= window.close
                key = live_key(owner, market, window.day, final_close=closed)
                data = cached_data(await cache.get(key))
                if indices is not None:
                    await cache.set(key + ":indices", ",".join(indices), ex=RETENTION_SECONDS)
                await register_market(cache, owner, market, now, request_close=closed and (
                    data.portfolio is None or data.portfolio.day_pct is None or
                    any(name not in data.indices or data.indices[name].change_pct is None
                        for name in (indices or [spec.key for spec in INDICES[market]]))))
                due = not closed or now >= window.close + FINAL_CLOSE_DELAY
                # Compatibility fallback during worker startup or rollback; the
                # dedicated read-only lane normally owns collection.
                if (due and not await worker_available(cache) and not await cache.exists(key + ":working")
                        and await cache.set(key + ":queued", "1", nx=True, ex=180 if closed else REFRESH_SECONDS[market])):
                    try:
                        await asyncio.wait_for(asyncio.to_thread(
                            collect_live_performance.apply_async,
                            args=(owner, username, market, window.day.isoformat()), expires=30, retry=False,
                        ), timeout=1.2)
                    except TimeoutError:
                        # The publisher may still finish. Leave its short queue lease in place.
                        log.warning("Dashboard live refresh publication timed out for %s", market)
                    except Exception:
                        log.exception("Dashboard live refresh could not be queued for %s", market)
                if closed and data.portfolio is None:
                    intraday = cached_data(await cache.get(live_key(owner, market, window.day)))
                    if intraday.portfolio:
                        portfolio_intraday = True
                        data.portfolio = intraday.portfolio
                        data.indices = {**intraday.indices, **data.indices}
    except (RedisError, RuntimeError, OSError):
        log.warning("Dashboard live data coordination unavailable")
        window = window or latest_window(market, now)
    return DashboardLivePerformance(
        **data.model_dump(), day=window.day if window else None,
        market_open=bool(window and now < window.close),
        regular_close=bool(window and now >= window.close + FINAL_CLOSE_DELAY),
        portfolio_intraday=portfolio_intraday, checked_at=now,
    )


def portfolio_values(value, day_pnl, cost):
    total = finite(value - cost) if value is not None and cost is not None else None
    return dict(
        market_value=value,
        day_pnl=day_pnl, day_pct=daily_return_percent(value, day_pnl),
        total_pnl=total, total_pct=daily_return_percent(value, total),
    )


def estimated_portfolio_values(holdings):
    def total(rows, field):
        values = [getattr(row, field) for row in rows]
        return finite(sum(values)) if values and all(value is not None for value in values) else None

    active = [row for row in holdings if row.quantity != 0]
    covered = [row for row in active if row.value is not None and row.day_pnl is not None]
    value, cost = total(active, "value"), total(active, "cost")
    if len(covered) == len(active):
        return portfolio_values(value, total(covered, "day_pnl"), cost)
    partial_pnl = total(covered, "day_pnl")
    return dict(
        **portfolio_values(value, None, cost), partial_day_pnl=partial_pnl,
        partial_day_pct=daily_return_percent(total(covered, "value"), partial_pnl),
    )


async def kite_request(cache, owner, operation, read):
    key = f"dashboard:kite-live:v1:{owner}:{operation}:cooldown"
    if await cache.get(key):
        return None
    try:
        async with asyncio.timeout(5):
            return await read()
    except KiteError as exc:
        kind = exc.error_type
        delay = 900 if kind == "PermissionException" else 60 if kind in {"TokenException", "RateLimitException"} else 20
        await cache.set(key, "1", ex=delay)
        log.info("Dashboard Kite %s read unavailable (%s)", operation, kind)
        if operation == "holdings" and kind == "TokenException":
            return "reconnect_kite"
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            await cache.set(key, "1", ex=retry_after_seconds(exc.response.headers.get("Retry-After")))
        log.info("Dashboard Kite %s request failed (%d)", operation, exc.response.status_code)
    except (httpx.HTTPError, TimeoutError, ValueError):
        log.info("Dashboard Kite %s read unavailable", operation)
    return None


async def india_portfolio(raw, window, observed):
    if not isinstance(raw, list) or not window.includes(observed, observed):
        return None
    if any(not isinstance(row, dict) for row in raw):
        return None
    rows = [normalize_holding(row) for row in raw]
    totals = kite_holdings_totals(rows, len(rows))
    holdings = []
    for row in rows:
        values = kite_holding_values(row)
        last, close = positive(row.get("last_price")), positive(row.get("close_price"))
        change = finite(row.get("day_change_percentage"))
        if change is None and last and close:
            change = finite(100 * (last / close - 1))
        holdings.append(DashboardLiveHolding(
            symbol=row["tradingsymbol"], exchange=row["exchange"], quantity=values["quantity"],
            pending_quantity=row.get("t1_quantity"), average=row.get("average_price"),
            price=last, cost=values["invested_value"], value=values["market_value"], pnl=row.get("pnl"),
            day_pnl=values["day_change_value"], day_pct=change, as_of=observed, source="kite",
        ))
    return DashboardLivePortfolio(
        as_of=observed, sources=["kite"], movers=await holding_movers(rows, "india", observed),
        holdings=holdings,
        **portfolio_values(totals["market_value"], totals["day_change_value"], totals["invested_value"]),
    )


async def public_indices(cache, client, market, window, present, selected=(), *, final_close=False):
    cutoff = datetime.now(UTC) - RECENT_QUOTE
    candidates = {spec.key: spec for spec in INDICES[market]}
    candidates.update({key: CATALOG[market][key][1] for key in selected if key in CATALOG[market]})
    specs = [spec for spec in candidates.values() if spec.key not in present or present[spec.key].as_of < cutoff]
    marks = await asyncio.gather(*(public_quote(cache, client, spec, window, final_close=final_close) for spec in specs))
    return {spec.key: mark for spec, mark in zip(specs, marks, strict=True)
            if mark and (spec.key not in present or mark.as_of > present[spec.key].as_of)}


async def add_index_closes(cache, client, market, marks, window, now, selected=(), *, final_close=False):
    # A live quote and its prior closing level can arrive independently.
    # Use only the identity-validated, completed daily bar for the exact
    # previous exchange session; never substitute today's partial bar or an
    # older available day. This applies to broker and Yahoo indices alike.
    candidates = {spec.key: spec for spec in INDICES[market]}
    candidates.update({key: CATALOG[market][key][1] for key in selected if key in CATALOG[market]})
    candidates.update({key: CATALOG[market][key][1] for key in marks if key in CATALOG[market]})
    final_close = final_close and now >= window.close + FINAL_CLOSE_DELAY
    missing = [spec for key, spec in candidates.items()
               if (key in marks and marks[key].previous_close is None) or (key not in marks and final_close)]
    if not missing:
        return

    async def add_close(spec):
        mark = marks.get(spec.key)
        prices = cached_prices(await cache.get(index_key(market, spec.key)))
        close = positive(prices.get(window.previous))
        current = positive(prices.get(window.day)) if final_close and mark is None else None
        required = window.day if final_close and mark is None and current is None else window.previous
        if (close is None or (mark is None and current is None)) and not await cache.get(PUBLIC_COOLDOWN):
            # Independent historical retrieval uses the existing per-index
            # lease, historical cache, and provider retry interval.
            holidays = await current_holidays(cache, market, now)
            venue = "BSE" if spec.key == "sensex" else "NSE"
            closes = history_closes(market, now, holidays, venue=venue, delayed=True)
            if required in closes:
                prices = await closing_prices(cache, client, market, spec, closes, required_day=required)
                close = close or positive(prices.get(window.previous))
                if final_close and mark is None:
                    current = current or positive(prices.get(window.day))
        if mark is None and final_close and current is not None:
            # Historical cache contains verified completed bars only; apply
            # the same session-close timestamp as the direct Yahoo path.
            mark = source_mark(current, close, window.close, "yahoo_finance", window, now)
            if mark is not None:
                marks[spec.key] = mark
        if mark is not None and close is not None:
            mark.previous_close = close
        else:
            log.info("Dashboard %s benchmark %s missing closing evidence for %s (previous %s)",
                     market, spec.key, window.day, window.previous)

    try:
        async with asyncio.timeout(5):
            await asyncio.gather(*(add_close(spec) for spec in missing))
    except TimeoutError:
        log.info("Dashboard %s benchmark previous closes reached their refresh budget", market)
    except (RedisError, OSError, RuntimeError):
        log.warning("Dashboard %s benchmark previous-close recovery unavailable", market)


async def add_india_index_closes(cache, client, marks, window, now):
    await add_index_closes(cache, client, "india", marks, window, now)


async def add_india_equity_closes(cache, client, rows, marks, previous):
    pending = {}
    for row in rows:
        venue, isin = row.get("exchange"), row.get("isin")
        mark = marks.get(f"{venue}:{row.get('tradingsymbol')}")
        if mark and mark.previous_close is None and venue in {"NSE", "BSE"} and isin:
            pending.setdefault(venue, []).append((isin, mark))

    async def load(venue, holdings):
        quotes = await exchange_close(client, cache, venue, previous.isoformat())
        for isin, mark in holdings:
            mark.previous_close = positive(quotes.get(f"{venue}_EQ|{isin}", {}).get("price"))

    try:
        async with asyncio.timeout(5):
            await asyncio.gather(*(load(venue, holdings) for venue, holdings in pending.items()))
    except TimeoutError:
        log.info("Dashboard India previous equity closes reached their refresh budget")


async def india_public_portfolio(cache, client, owner, window, *, username=None, final_close=False, session_factory=None):
    # If Kite is unavailable, price only the authenticated user's latest saved
    # holdings. The capture time remains distinct from the quote timestamps.
    model = ZerodhaPortfolioSnapshot
    async with (session_factory or AsyncSessionLocal)() as db:
        snapshot = await db.scalar(select(model).where(model.user_id == owner, model.captured_at <= datetime.now(UTC))
                                   .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if snapshot is None or not isinstance(snapshot.holdings, list) or len(snapshot.holdings) != snapshot.holdings_count:
        return None
    rows = snapshot.holdings
    if not rows or any(not isinstance(row, dict) for row in rows):
        return None
    listings = {f"{row['exchange']}:{row['tradingsymbol']}": row.get("isin") for row in rows
                if row.get("exchange") in {"NSE", "BSE"} and row.get("tradingsymbol")
                and (kite_holding_values(row)["quantity"] or 0) > 0}
    marks = {}
    gate = asyncio.Semaphore(8)

    async def read(key):
        async with gate:
            if mark := await public_quote(cache, client, key, window, final_close=final_close):
                marks[key] = mark

    async def yahoo_prices():
        try:
            async with asyncio.timeout(14):
                await asyncio.gather(*(read(key) for key in listings))
        except TimeoutError:
            log.info("Dashboard India public quote fallback reached its refresh budget")

    async def upstox_prices():
        if final_close:
            return []
        try:
            async with asyncio.timeout(5):
                return await read_upstox_quotes(owner, sorted(listings), username=username)
        except TimeoutError:
            log.info("Dashboard Upstox holdings quote read timed out")
            return []

    _, upstox = await asyncio.gather(yahoo_prices(), upstox_prices())
    now = datetime.now(UTC)
    for row in upstox:
        key = row["instrument"]
        if key not in listings or (listings[key] and listings[key] != row["isin"]):
            continue
        yahoo = marks.get(key)
        mark = source_mark(row["price"], yahoo.previous_close if yahoo else None,
                           iso_stamp(row["as_of"]), "upstox", window, now)
        if mark and (yahoo is None or mark.as_of > yahoo.as_of):
            marks[key] = mark
    if not marks:
        return None
    await add_cached_equity_closes(cache, marks, window.previous)
    await add_india_equity_closes(cache, client, rows, marks, window.previous)

    holdings, moves = [], []
    for row in rows:
        basis = kite_holding_values(row)
        quantity, cost = basis["quantity"], basis["invested_value"]
        key = f"{row.get('exchange')}:{row.get('tradingsymbol')}"
        mark = marks.get(key)
        price = mark.price if mark else None
        previous = mark.previous_close if mark else None
        value = 0 if quantity == 0 else finite(quantity * price) if quantity is not None and price is not None else None
        delta = 0 if quantity == 0 else finite(quantity * (price - previous)) if quantity is not None and price and previous else None
        change = finite(100 * (price / previous - 1)) if price and previous else None
        holdings.append(DashboardLiveHolding(
            symbol=row.get("tradingsymbol") or "", exchange=row.get("exchange") or "", quantity=quantity,
            pending_quantity=row.get("t1_quantity"), average=row.get("average_price"), price=price,
            cost=cost, value=value, pnl=finite(value-cost) if value is not None and cost is not None else None,
            day_pnl=delta, day_pct=change, as_of=mark.as_of if mark else None, source=mark.source if mark else None,
        ))
        moves.append({**row, "day_change_percentage": change, "last_price": price, "close_price": previous})

    observed = min(mark.as_of for mark in marks.values())
    return DashboardLivePortfolio(
        as_of=observed, sources=sorted({mark.source for mark in marks.values()}),
        holdings_as_of=iso_stamp(snapshot.captured_at.isoformat(), UTC),
        holdings=holdings, movers=await holding_movers(moves, "india", observed, partial=not listings.keys() <= marks.keys()),
        **estimated_portfolio_values(holdings),
    )


async def independent_parts(portfolio_read, index_read, default_portfolio):
    # Persistent worker loops do not automatically cancel orphaned sibling
    # coroutines like asyncio.run does at task exit. Settle each branch and
    # preserve valid independent evidence even if the other branch fails.
    portfolio, marks = await asyncio.gather(portfolio_read, index_read, return_exceptions=True)
    if isinstance(portfolio, asyncio.CancelledError) or isinstance(marks, asyncio.CancelledError):
        raise asyncio.CancelledError
    if isinstance(portfolio, Exception):
        log.error("Dashboard portfolio price collection failed", exc_info=(type(portfolio), portfolio, portfolio.__traceback__))
        portfolio = default_portfolio
    if isinstance(marks, Exception):
        log.error("Dashboard benchmark price collection failed", exc_info=(type(marks), marks, marks.__traceback__))
        marks = {}
    return portfolio, marks


async def collect_india(cache, client, owner, username, window, selected=(), *, final_close=False,
                        session_factory=None, on_indices=None):
    async def publish(marks):
        if on_indices is not None:
            await on_indices(marks)
        return marks

    async def final_indices():
        marks = await public_indices(cache, client, "india", window, {}, selected, final_close=True)
        await add_index_closes(cache, client, "india", marks, window, datetime.now(UTC), selected, final_close=True)
        return await publish(marks)

    if final_close:
        portfolio, marks = await independent_parts(
            india_public_portfolio(cache, client, owner, window, final_close=True, session_factory=session_factory),
            final_indices(), None,
        )
        return make_data(marks, portfolio, "ready" if portfolio else "waiting")
    token = None
    try:
        async with (session_factory or AsyncSessionLocal)() as db:
            cred = await ZerodhaCredentialRepository(db).get_by_user(owner)
            if cred and cred.expires_at > datetime.now(UTC):
                token = token_for_credential(cred)
    except (RuntimeError, ValueError):
        log.warning("Dashboard could not use the existing Kite connection")
    service = service_for_user(owner, kite_service) if token else None

    async def holdings():
        raw = await kite_request(cache, owner, "holdings", lambda: service.get_holdings(token)) if service else None
        observed = datetime.now(UTC)
        portfolio = await india_portfolio(raw, window, observed)
        if portfolio is not None:
            return portfolio, "ready"
        status = "reconnect_kite" if not service or raw == "reconnect_kite" else "waiting"
        return await india_public_portfolio(cache, client, owner, window, username=username, session_factory=session_factory), status

    async def indices():
        marks = {}
        if service:
            raw = await kite_request(cache, owner, "indices", lambda: service.get_quotes(token, list(KITE_INDICES.values())))
            marks = broker_indices(raw, window, datetime.now(UTC))
        cutoff = datetime.now(UTC) - RECENT_QUOTE
        if not KITE_INDICES.keys() <= marks.keys() or any(mark.as_of < cutoff for mark in marks.values()):
            try:
                async with asyncio.timeout(4):
                    rows = await read_upstox_indices(owner, username)
                    for key, mark in upstox_indices(rows, window, datetime.now(UTC)).items():
                        if key not in marks or mark.as_of > marks[key].as_of:
                            marks[key] = mark
            except TimeoutError:
                log.info("Dashboard Upstox index read timed out")
        marks.update(await public_indices(cache, client, "india", window, marks, selected))
        await add_india_index_closes(cache, client, marks, window, datetime.now(UTC))
        return await publish(marks)

    (portfolio, status), marks = await independent_parts(holdings(), indices(), (None, "waiting"))
    return make_data(marks, portfolio, status)


async def us_iex_quotes(owner, positions, window):
    if not configured_for(owner):
        return {}
    keys = [key for key in positions if key.partition(":")[0] in MIC]
    replies = await asyncio.gather(
        *(read_alpaca_quotes(owner, keys[start:start + 50]) for start in range(0, len(keys), 50)),
        return_exceptions=True,
    )
    now = datetime.now(UTC)
    marks = {}
    for reply in replies:
        if not isinstance(reply, dict):
            log.info("Dashboard IEX quote batch unavailable")
            continue
        for row in reply["quotes"]:
            mark = source_mark(row["price"], None, iso_stamp(row["as_of"]), "alpaca_iex", window, now)
            if mark:
                marks[row["instrument"]] = mark
    return marks


async def us_prices(cache, client, owner, positions, rows, window, *, final_close=False):
    gate = asyncio.Semaphore(8)
    public = {}
    iex = {}

    async def load_public(key, cutoff):
        async with gate:
            close_only = key in iex and iex[key].as_of >= cutoff
            if mark := await public_quote(cache, client, key, window, close_only=close_only, final_close=final_close):
                public[key] = mark

    async def load_iex():
        nonlocal iex
        if not final_close:
            try:
                async with asyncio.timeout(8):
                    iex = await us_iex_quotes(owner, positions, window)
            except TimeoutError:
                log.info("Dashboard IEX quotes timed out")

    async def load_yahoo():
        cutoff = datetime.now(UTC) - RECENT_QUOTE
        try:
            async with asyncio.timeout(15):
                await asyncio.gather(*(load_public(key, cutoff) for key in positions))
        except TimeoutError:
            log.info("Dashboard US live prices reached their refresh budget")

    # Do not make public quotes wait for an unavailable/slow IEX request.
    # Yahoo's per-symbol leases and provider Retry-After remain authoritative.
    await asyncio.gather(load_iex(), load_yahoo())
    if final_close:
        await add_cached_equity_closes(cache, public, window.previous)
        return public
    saved = await read_us_prices(cache, owner, rows, window.day.isoformat())
    marks = public.copy()
    for key, current in iex.items():
        yahoo = public.get(key)
        if yahoo and yahoo.as_of > current.as_of:
            continue
        cached = saved.get(key, {})
        close = positive(cached.get("previous_close")) if cached.get("previous_session") == window.previous.isoformat() else None
        current.previous_close = (yahoo.previous_close if yahoo else None) or close
        marks[key] = current
    await add_cached_equity_closes(cache, marks, window.previous)
    return marks


def us_live_holdings(positions, rows, marks):
    holdings = []
    for row in rows:
        key = row["listing"]
        quantity = positions[key]
        cost = row["cost"]
        mark = marks.get(key)
        exchange = key.partition(":")[0]
        if exchange == "US" and mark and mark.listing_exchange:
            exchange = mark.listing_exchange
        value = finite(quantity * mark.price) if mark else None
        delta = finite(quantity * (mark.price - mark.previous_close)) if mark and mark.previous_close else None
        holdings.append(DashboardLiveHolding(
            symbol=row["symbol"], exchange=exchange, quantity=quantity,
            average=finite(cost / quantity) if cost is not None and quantity > 0 else None,
            cost=cost, price=mark.price if mark else None, value=value,
            pnl=finite(value - cost) if cost is not None and value is not None else None,
            day_pnl=delta, day_pct=finite(100 * (mark.price / mark.previous_close - 1)) if mark and mark.previous_close else None,
            as_of=mark.as_of if mark else None, source=mark.source if mark else None,
        ))
    return holdings


def us_mover_rows(rows, holdings):
    return [
        dict(symbol=row["symbol"], company_name=row["name"], quantity=holding.quantity,
             exchange=holding.exchange, market_change_percent=holding.day_pct)
        for row, holding in zip(rows, holdings, strict=True)
    ]


async def partial_us_portfolio(snapshot, positions, rows, marks):
    if not marks:
        return None
    holdings = us_live_holdings(positions, rows, marks)
    observed = min(mark.as_of for mark in marks.values())
    return DashboardLivePortfolio(
        as_of=observed, sources=sorted({mark.source for mark in marks.values()}),
        holdings_as_of=iso_stamp(snapshot.captured_at.isoformat(), UTC),
        movers=await holding_movers(us_mover_rows(rows, holdings), "us", observed, partial=True), holdings=holdings,
        **estimated_portfolio_values(holdings),
    )


async def us_portfolio(snapshot, positions, rows, marks):
    if not positions.keys() <= marks.keys():
        return None
    held = [marks[key] for key in positions]
    observed = min(mark.as_of for mark in held)
    holdings = us_live_holdings(positions, rows, marks)
    return DashboardLivePortfolio(
        as_of=observed, sources=sorted({mark.source for mark in held}),
        holdings_as_of=snapshot.captured_at if snapshot.captured_at.tzinfo else snapshot.captured_at.replace(tzinfo=UTC),
        movers=await holding_movers(us_mover_rows(rows, holdings), "us", observed),
        holdings=holdings,
        **estimated_portfolio_values(holdings),
    )


async def collect_us(cache, client, owner, window, selected=(), *, final_close=False,
                     session_factory=None, on_indices=None):
    async def holdings():
        async with (session_factory or AsyncSessionLocal)() as db:
            snapshot = await IndMoneyUsPortfolioSnapshotRepository(db).get_latest_by_user(owner)
        now = datetime.now(UTC)
        existing = us_positions(owner, snapshot) if snapshot and iso_stamp(snapshot.captured_at.isoformat(), UTC) <= now else None
        if existing is None:
            return None, "import_holdings"
        positions, rows = existing
        marks = await us_prices(cache, client, owner, positions, rows, window, final_close=final_close)
        portfolio = await us_portfolio(snapshot, positions, rows, marks)
        return (portfolio, "ready") if portfolio else (await partial_us_portfolio(snapshot, positions, rows, marks), "waiting")

    async def indices():
        marks = await public_indices(cache, client, "us", window, {}, selected, final_close=final_close)
        await add_index_closes(cache, client, "us", marks, window, datetime.now(UTC), selected, final_close=final_close)
        if on_indices is not None:
            await on_indices(marks)
        return marks

    (portfolio, status), marks = await independent_parts(holdings(), indices(), (None, "waiting"))
    return make_data(marks, portfolio, status)


def make_data(marks, portfolio, status):
    return DashboardLiveData(
        indices={key: mark.benchmark() for key, mark in marks.items()},
        portfolio=portfolio, portfolio_status=status,
    )


def keep_newest(existing: DashboardLiveData, data: DashboardLiveData):
    for name, mark in existing.indices.items():
        new = data.indices.get(name)
        if new is None or new.as_of < mark.as_of:
            data.indices[name] = mark
    old, new = existing.portfolio, data.portfolio
    if old and (
        (new is None and data.portfolio_status == "waiting")
        or (new is not None and old.holdings_as_of == new.holdings_as_of and (
            (old.day_pct is not None and new.day_pct is None)
            or (old.as_of > new.as_of and not (old.day_pct is None and new.day_pct is not None))))
    ):
        data.portfolio = old
    return data


async def refresh_live_performance(owner, username, market, day, *, session_factory=None):
    now = datetime.now(UTC)
    lease = uuid4().hex
    started = monotonic()
    try:
        async with redis_client() as cache:
            window = latest_window(market, now, await current_holidays(cache, market, now))
            if not window or window.day.isoformat() != day:
                return
            final_close = now >= window.close
            if final_close and now < window.close + FINAL_CLOSE_DELAY:
                return
            key = live_key(owner, market, day, final_close=final_close)
            if not await cache.set(key + ":working", lease, nx=True, ex=37):
                return
            try:
                async def publish_indices(marks):
                    if not marks:
                        return
                    previous = cached_data(await cache.get(key))
                    # A benchmark-only checkpoint never changes the portfolio or
                    # misrepresents its completeness. Source timestamps remain intact.
                    for name, mark in marks.items():
                        new = mark.benchmark()
                        old = previous.indices.get(name)
                        if old is None or new.as_of >= old.as_of:
                            previous.indices[name] = new
                    previous.refreshed_at = datetime.now(UTC)
                    previous.refresh_lane = "dedicated" if session_factory is not None else "fallback"
                    await cache.set(key, previous.model_dump_json(), ex=RETENTION_SECONDS)

                async with httpx.AsyncClient(
                    timeout=3, headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio research (https://cred-x.in)"},
                ) as client:
                    raw_indices = await cache.get(key + ":indices")
                    selected = (raw_indices or "").split(",")
                    data = await (collect_india(cache, client, owner, username, window, selected, final_close=final_close, session_factory=session_factory, on_indices=publish_indices) if market == "india"
                                  else collect_us(cache, client, owner, window, selected, final_close=final_close, session_factory=session_factory, on_indices=publish_indices))
                data = keep_newest(cached_data(await cache.get(key)), data)
                data.refreshed_at = datetime.now(UTC)
                data.refresh_lane = "dedicated" if session_factory is not None else "fallback"
                await cache.set(key, data.model_dump_json(), ex=RETENTION_SECONDS)
                holdings = data.portfolio.holdings if data.portfolio else None
                log.info("Dashboard %s quote refresh: %.1fs, %d benchmarks, %d/%d holdings priced, status=%s",
                         market, monotonic() - started, len(data.indices),
                         sum(row.price is not None for row in holdings or []), len(holdings or []), data.portfolio_status)
            finally:
                await cache.eval(RELEASE, 1, key + ":working", lease)
    finally:
        if session_factory is None:
            await async_engine.dispose()
