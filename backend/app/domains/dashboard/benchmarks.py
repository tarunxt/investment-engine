"""Shared, read-only daily index closes for dashboard performance comparisons."""

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, FiniteFloat, ValidationError
from redis.exceptions import RedisError

from app.domains.bottom_fishing.market import calendar
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.zerodha.upstox_quote_guard import redis_client, retry_after_seconds

from .company_names import refresh_india_company_names
from .schemas import Benchmark, Market

log = logging.getLogger(__name__)
INDIA = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")
MARKET_ZONES = {"india": INDIA, "us": NEW_YORK}
SESSION_LIMIT = 30
INTRADAY_BAR = timedelta(minutes=15)
PUBLIC_COOLDOWN = "dashboard:public-live:v1:cooldown"
INDEX_ERRORS = (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, OSError, OverflowError)


@dataclass(frozen=True)
class Index:
    key: str
    symbol: str
    exchange: str | tuple[str, ...]
    currency: str
    zone: ZoneInfo


INDICES = {
    "india": (
        Index("nifty", "^NSEI", "NSI", "INR", INDIA),
        Index("sensex", "^BSESN", "BSE", "INR", INDIA),
    ),
    "us": (
        Index("nasdaq", "^IXIC", "NIM", "USD", NEW_YORK),
        Index("sp500", "^GSPC", "SNP", "USD", NEW_YORK),
        Index("dow", "^DJI", "DJI", "USD", NEW_YORK),
    ),
}


class IndexHistory(BaseModel):
    sessions: dict[date, datetime] = Field(default_factory=dict)
    returns: dict[Benchmark, dict[date, FiniteFloat]] = Field(default_factory=dict)
    intraday: dict[Benchmark, dict[date, list[tuple[int, FiniteFloat]]]] = Field(default_factory=dict)


def session_closes(market: Market, now: datetime, holidays=(), *, venue="NSE", include_open=False):
    if market == "us":
        return {
            day: close for day, close in session_schedule(now.astimezone(NEW_YORK).date(), 65)
            if include_open or close <= now
        }
    if include_open:
        now = now.astimezone(INDIA).replace(hour=23, minute=59)
    return {
        date.fromisoformat(day): datetime.fromisoformat(close)
        for day, close in session_calendar(now, venue, holidays, SESSION_LIMIT + 1).items()
    }


def observations(result: dict, index: Index):
    meta = result["meta"]
    identity = tuple(meta.get(key) for key in (
        "symbol", "exchangeName", "currency", "instrumentType", "exchangeTimezoneName",
    ))
    symbol, exchange, currency, kind, zone = identity
    venues = (index.exchange,) if isinstance(index.exchange, str) else index.exchange
    if (symbol, currency, kind, zone) != (index.symbol, index.currency, "INDEX", index.zone.key) or exchange not in venues:
        return []
    timestamps = result["timestamp"]
    values = result["indicators"]["quote"][0]["close"]
    return [
        (datetime.fromtimestamp(timestamp, index.zone), value)
        for timestamp, value in zip(timestamps, values, strict=True)
        if type(timestamp) is int and type(value) in (int, float) and math.isfinite(value) and value > 0
    ]


def index_returns(prices, days):
    return {
        day: 100 * (prices[day] / prices[previous] - 1)
        for previous, day in zip(days, days[1:])
        if previous in prices and day in prices
    }


async def chart(client, host, index, **params):
    url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(index.symbol, safe='')}"
    response = await client.get(url, params=params, timeout=7)
    response.raise_for_status()
    return observations(response.json()["chart"]["result"][0], index)


async def daily_prices(client, index, closes, *, cache=None, required_day=None):
    if not closes:
        return {}
    best = {}
    for host in ("query1", "query2"):
        if cache is not None and await cache.get(PUBLIC_COOLDOWN):
            break
        try:
            daily = await chart(client, host, index, interval="1d", range="2y", includePrePost="false")
            points = {stamp.date(): value for stamp, value in daily if stamp.date() in closes}
            # Keep independently validated exact-day observations from either
            # host when one history is missing the specifically requested day.
            if required_day is not None:
                best = points | best
                if required_day in best and max(closes) in best:
                    return best
            elif points and max(points) == max(closes):
                return points
            elif len(points) > len(best):
                best = points
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429 and cache is not None:
                delay = retry_after_seconds(exc.response.headers.get("Retry-After"))
                await cache.set(PUBLIC_COOLDOWN, "1", ex=delay)
                log.warning("Dashboard index history rate limited; honoring %ss shared cooldown", delay)
                break
        except INDEX_ERRORS:
            continue
    log.info("Dashboard index %s is missing its latest verified close", index.symbol)
    return best


def intraday_returns(bars, closes, prices, now):
    by_day = {}
    days = sorted(closes)
    previous_close = {day: prices[prev] for prev, day in zip(days, days[1:]) if prev in prices}
    for start, price in sorted(bars):
        day = start.date()
        end = start + INTRADAY_BAR
        if day in previous_close and end <= now and end <= closes[day]:
            by_day.setdefault(day, []).append((int(end.timestamp()), 100 * (price / previous_close[day] - 1)))
    return by_day


async def intraday_prices(client, index):
    for host in ("query2", "query1"):
        try:
            bars = await chart(client, host, index, range="1mo", interval="15m", includePrePost="false")
            if bars:
                return bars
        except INDEX_ERRORS:
            continue
    log.info("Dashboard index %s intraday bars unavailable", index.symbol)
    return []


async def fetch_index(cache, client, market, index, closes, now, holidays):
    from .pnl_benchmarks import closing_prices, history_closes

    completed = {day: end for day, end in closes.items() if end + timedelta(minutes=10) <= now}
    venue = "BSE" if index.key == "sensex" else "NSE"
    historical = history_closes(market, now, holidays, venue=venue, delayed=True)
    prices, bars = await asyncio.gather(
        closing_prices(cache, client, market, index, historical), intraday_prices(client, index),
    )
    days = sorted(completed)[-(SESSION_LIMIT + 1):]
    returns = index_returns(prices, days)
    intraday = intraday_returns(bars, closes, prices, now)
    current = bool(returns and days and max(returns) == days[-1])
    return returns, intraday, current


def cache_key(market: Market) -> str:
    return f"dashboard:benchmark-history:v2:{market}"


def decode_history(raw: str | None) -> IndexHistory:
    if raw:
        try:
            return IndexHistory.model_validate_json(raw)
        except ValidationError:
            log.warning("Invalid dashboard benchmark cache")
    return IndexHistory()


def has_prices(history: IndexHistory) -> bool:
    return any(history.returns.values()) or any(history.intraday.values())


async def read_index_history(market: Market, *, saved_only: bool = False):
    from .tasks import collect_benchmark_history

    key = cache_key(market)
    data = IndexHistory()
    try:
        async with redis_client() as cache:
            raw, checked, queued = await cache.mget(key, key + ":checked", key + ":queued")
            data = decode_history(raw)
            if checked:
                return data, "ready" if has_prices(data) else "unavailable"
            if saved_only:
                return data, "pending" if queued else "ready" if has_prices(data) else "unavailable"
            if queued or not await cache.set(key + ":queued", "1", ex=100, nx=True):
                return data, "pending"
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(
                        collect_benchmark_history.apply_async, args=(market,), expires=60, retry=False,
                    ),
                    timeout=1.5,
                )
            except TimeoutError:
                # Publishing can still complete in its thread. Keep the lease until it expires.
                log.warning("Dashboard benchmark refresh publish timed out for %s", market)
            except Exception:
                log.exception("Could not queue dashboard benchmark refresh for %s", market)
                await cache.set(key + ":checked", "1", ex=60)
                return data, "ready" if has_prices(data) else "unavailable"
            return data, "pending"
    except (RedisError, OSError, RuntimeError):
        log.warning("Dashboard benchmark cache unavailable for %s", market)
        return data, "unavailable"


async def refresh_index_history(market: Market):
    key = cache_key(market)
    now = datetime.now(UTC)
    async with redis_client() as cache, httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio research (https://cred-x.in)"},
        timeout=6,
    ) as client:
        holidays = []
        if market == "india":
            try:
                holidays = await calendar(client, cache, now.astimezone(INDIA))
            except (httpx.HTTPError, RedisError, KeyError, TypeError, ValueError):
                log.info("Dashboard India market calendar unavailable")
        specs = INDICES[market]
        schedules = [
            session_closes(
                market, now, holidays, venue="BSE" if index.key == "sensex" else "NSE", include_open=True,
            )
            for index in specs
        ]
        sessions = dict(sorted(schedules[0].items())[-SESSION_LIMIT:])
        index_jobs = asyncio.gather(*(
            fetch_index(cache, client, market, index, schedule, now, holidays)
            for index, schedule in zip(specs, schedules, strict=True)
        ))
        if market == "india":
            results, _ = await asyncio.gather(index_jobs, refresh_india_company_names(cache, client))
        else:
            results = await index_jobs
        history = decode_history(await cache.get(key))
        for index, (points, intraday, _) in zip(specs, results, strict=True):
            retained = history.returns.get(index.key, {}) | points
            history.returns[index.key] = {day: pct for day, pct in retained.items() if day in sessions}
            retained_bars = history.intraday.get(index.key, {}) | intraday
            history.intraday[index.key] = {day: bars for day, bars in retained_bars.items() if day in sessions}
        history.sessions = sessions
        current = all(is_current for _, _, is_current in results)
        trading_day_open = bool(sessions and max(sessions.values()) > now)
        async with cache.pipeline(transaction=True) as update:
            update.set(key, history.model_dump_json(), ex=7 * 86400)
            update.set(key + ":checked", "1", ex=900 if current and not trading_day_open else 120)
            update.delete(key + ":queued")
            await update.execute()
