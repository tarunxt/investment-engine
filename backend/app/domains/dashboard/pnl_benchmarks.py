"""Shared closing histories for the selectable portfolio benchmarks."""

import asyncio
from datetime import UTC, date, datetime, timedelta
import json
import logging

import httpx
from pydantic import FiniteFloat, TypeAdapter, ValidationError
from redis.exceptions import RedisError

from app.domains.bottom_fishing.archive_calendar import available_at, official_close, reviewed_events
from app.domains.scorecards.technical_sources import session_calendar, verified_calendar_events
from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.zerodha.upstox_quote_guard import redis_client

from .benchmarks import INDIA, INDICES, NEW_YORK, PUBLIC_COOLDOWN, Index, daily_prices
from .pnl_schemas import IndexOption, PnlBenchmark
from .schemas import Market

log = logging.getLogger(__name__)
PRICE_MAP = TypeAdapter(dict[date, FiniteFloat])
LOOKBACK_DAYS = 380


def catalog_entries(specs, zone, currency):
    return {
        key: (name, Index(key, symbol, venue, currency, zone))
        for key, name, symbol, venue in specs
    }


CATALOG = {
    "india": {
        "nifty": ("Nifty 50", INDICES["india"][0]),
        "sensex": ("Sensex", INDICES["india"][1]),
        **catalog_entries((
            ("nifty500", "Nifty 500", "^CRSLDX", "NSI"),
            ("bank", "Nifty Bank", "^NSEBANK", "NSI"),
            ("fmcg", "Nifty FMCG", "^CNXFMCG", "NSI"),
            ("it", "Nifty IT", "^CNXIT", "NSI"),
            ("auto", "Nifty Auto", "^CNXAUTO", "NSI"),
            ("pharma", "Nifty Pharma", "^CNXPHARMA", "NSI"),
            ("metal", "Nifty Metal", "^CNXMETAL", "NSI"),
            ("energy", "Nifty Energy", "^CNXENERGY", "NSI"),
            ("infra", "Nifty Infrastructure", "^CNXINFRA", "NSI"),
            ("psubank", "Nifty PSU Bank", "^CNXPSUBANK", "NSI"),
            ("realty", "Nifty Realty", "^CNXREALTY", "NSI"),
            ("media", "Nifty Media", "^CNXMEDIA", "NSI"),
        ), INDIA, "INR"),
    },
    "us": {
        "nasdaq": ("Nasdaq Composite", INDICES["us"][0]),
        **catalog_entries((
            ("sp500", "S&P 500", "^GSPC", "SNP"),
            ("nasdaq100", "Nasdaq 100", "^NDX", ("NIM", "NMS")),
            ("dow", "Dow Jones Industrial Average", "^DJI", "DJI"),
            ("russell2000", "Russell 2000", "^RUT", ("WCB", "RUS", "NYB")),
            ("nyse", "NYSE Composite", "^NYA", "NYQ"),
            ("sp500it", "S&P 500 Information Technology", "^SP500-45", "SNP"),
            ("sp500finance", "S&P 500 Financials", "^SP500-40", "SNP"),
            ("sp500energy", "S&P 500 Energy", "^SP500-10", "SNP"),
            ("sp500health", "S&P 500 Health Care", "^SP500-35", "SNP"),
        ), NEW_YORK, "USD"),
    },
}
DEFAULT_INDICES = {"india": ("nifty", "sensex"), "us": ("nasdaq", "sp500", "dow")}


def history_closes(market: Market, now: datetime, holidays=(), *, venue="NSE", delayed=False):
    if market == "us":
        return {
            day: close for day, close in session_schedule(now.astimezone(NEW_YORK).date(), LOOKBACK_DAYS)
            if close + (timedelta(minutes=15) if delayed else timedelta()) <= now
        }
    events = reviewed_events() | verified_calendar_events(holidays)
    sessions = session_calendar(now, venue, list(events.values()), sessions=280)
    cutoff = available_at if delayed else official_close
    return {date.fromisoformat(day): close for day, end in sessions.items()
            if (close := cutoff(datetime.fromisoformat(end))) <= now}


async def current_holidays(cache, market, now):
    if market == "us":
        return ()
    try:
        return json.loads(await cache.get(f"bottom:calendar:{now.astimezone(INDIA).year}") or "[]")
    except (ValueError, TypeError):
        return ()


def index_key(market, index):
    return f"dashboard:index-closes:v2:{market}:{index}"


def cached_prices(raw):
    try:
        return PRICE_MAP.validate_json(raw) if raw else {}
    except ValidationError:
        log.warning("Invalid dashboard closing price cache")
        return {}


async def closing_prices(cache, client, market, index, closes, *, required_day=None):
    if not closes:
        return {}
    key = index_key(market, index.key)
    raw, checked = await cache.mget(key, key + ":checked")
    prices = cached_prices(raw)
    if await cache.get(PUBLIC_COOLDOWN):
        return prices
    if checked:
        if required_day is None or prices.get(required_day, 0) > 0:
            return prices
        # An older successful history must not postpone recovery of a newly
        # required close for 15–60 minutes. Bound targeted retries across
        # owners and retain the ordinary fetch lease.
        if not await cache.set(key + f":required:{required_day}", "1", ex=300, nx=True):
            return prices
    if not await cache.set(key + ":fetch", "1", ex=60, nx=True):
        return prices
    prices = {day: price for day, price in (prices | await daily_prices(client, index, closes, cache=cache, required_day=required_day)).items() if day in closes}
    async with cache.pipeline(transaction=True) as update:
        if prices:
            update.set(key, PRICE_MAP.dump_json(prices), ex=30 * 86400)
        update.set(key + ":checked", "1", ex=900 if prices else 3600)
        update.delete(key + ":fetch")
        await update.execute()
    return prices


def index_points(prices, days, baseline):
    start = prices.get(baseline)
    if start is None or start <= 0:
        return {}
    return {day: 100 * (prices[day] / start - 1) for day in days if day in prices and prices[day] > 0}


async def plot_benchmarks(cache, market, indices, days, previous, latest):
    from .tasks import collect_benchmark_history

    result = []
    needed = []
    for index in indices:
        key = index_key(market, index)
        raw, checked, queued = await cache.mget(key, key + ":checked", key + ":queued")
        prices = cached_prices(raw)
        points = index_points(prices, days, previous)
        pending = bool(queued)
        if latest and not checked and not pending:
            pending = bool(await cache.set(key + ":queued", "1", ex=90, nx=True))
            if pending:
                needed.append(index)
        status = "pending" if pending else "ready" if points else "unavailable"
        result.append(PnlBenchmark(key=index, status=status, points=points))
    if needed:
        try:
            await asyncio.wait_for(asyncio.to_thread(
                collect_benchmark_history.apply_async, args=(market, needed), expires=60, retry=False,
            ), timeout=1.5)
        except Exception:
            log.exception("Could not queue dashboard closing history for %s", market)
    return result


async def refresh_plot_benchmarks(market, indices):
    if not indices or len(indices) > len(CATALOG[market]) or not set(indices) <= CATALOG[market].keys():
        raise ValueError("Unknown dashboard benchmark selection")
    now = datetime.now(UTC)
    async with redis_client() as cache, httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio research (https://cred-x.in)"}, timeout=7,
    ) as client:
        holidays = await current_holidays(cache, market, now)
        gate = asyncio.Semaphore(5)

        async def refresh(key):
            async with gate:
                venue = "BSE" if key == "sensex" else "NSE"
                closes = history_closes(market, now, holidays, venue=venue, delayed=True)
                await closing_prices(cache, client, market, CATALOG[market][key][1], closes)
                await cache.delete(index_key(market, key) + ":queued")

        await asyncio.gather(*(refresh(key) for key in set(indices)))
