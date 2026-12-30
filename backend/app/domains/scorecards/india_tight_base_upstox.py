"""Private, rate-limited India Tight Base recovery when exchange history is incomplete."""
import asyncio
from bisect import bisect_right
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime
import json
import logging
import math
from uuid import uuid4

import httpx
from redis.exceptions import RedisError

from app.domains.bottom_fishing import upstox_data
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, RELEASE, redis_client
from . import technical_sources
from .research import INDIA

log = logging.getLogger(__name__)
MAX_REQUESTS = 96
FETCH_CONCURRENCY = 4
REQUEST_SPACING = 0.075  # Leave room under the shared 20-read/second limit for other account traffic.
TIMEOUT = 11
CACHE_TTL = 12 * 3600
RETRY_TTL = 240
PRIVATE_CACHE = "tight-base:private:v1"
OHLCV = ("open", "high", "low", "close", "volume")
NO_PRICE_ACTIONS = frozenset({"agm", "egm", "board meeting", "buyback", "annual general meeting",
                              "extraordinary general meeting", "annual general meeting (agm)",
                              "extraordinary general meeting (egm)"})
FETCH_ERRORS = upstox_data.STOP_CODES | {"unavailable", "invalid_response"}


def action_key(isin, first, last):
    return f"actions:{isin}:{first}:{last}"


def action_witness(isin, provider):
    return {"actions": provider["actions"], "sources": [f"{upstox_data.FUNDAMENTALS_URL}/{isin}/corporate-actions"]}


async def cached_action_windows(owner, identities, schedule):
    """Reuse validated private observations for this owner and exact date window without a broker read."""
    if not identities or not schedule:
        return {}
    first, last = next(iter(schedule)), next(reversed(schedule))
    isins = list(dict.fromkeys(identities.values()))
    keys = [f"{PRIVATE_CACHE}:{owner}:{action_key(isin, first, last)}" for isin in isins]
    try:
        async with asyncio.timeout(2), redis_client() as cache:
            receipts = await cache.mget(keys)
    except (TimeoutError, RedisError, OSError, RuntimeError):
        log.warning("Could not read cached India chart action evidence")
        return {}
    windows = {}
    for isin, saved in zip(isins, receipts, strict=True):
        if saved is None:
            continue
        try:
            provider = json.loads(saved)
            if isinstance(provider["actions"], list):
                windows[isin] = action_witness(isin, provider)
        except (KeyError, TypeError, ValueError):
            continue
    return {key: windows[isin] for key, isin in identities.items() if isin in windows}


def effective_date(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.strptime(value, "%d %b %Y").date()
        except ValueError:
            return None


def event_date(event):
    primary = effective_date(event.get("expiry_date"))
    details = event.get("event_details") or []
    dates = {effective_date(field.get("value")) for field in details if isinstance(field, dict)
             and str(field.get("name", "")).strip().casefold() in {"ex date", "ex-date", "effective date",
                                                                   "ex dividend date"}}
    dates.discard(None)
    if primary:
        dates.add(primary)
    return next(iter(dates)) if len(dates) == 1 else None


def ledger(events, first, last):
    """Keep non-trading events out of adjustment math, and keep cash ex-dates for candle checks."""
    relevant, ex_dates = [], set()
    missing_cash_date = False
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("name"), str):
            raise ValueError("Invalid corporate-action entry")
        name = event["name"].strip().lower()
        if not name:
            raise ValueError("Missing corporate-action name")
        if name in NO_PRICE_ACTIONS:
            continue
        effective = event_date(event)
        if effective is None:
            if "dividend" in name or "interest" in name:
                missing_cash_date = True
                continue
            raise ValueError("Missing or conflicting corporate-action ex-date")
        day = effective.isoformat()
        if day > first:
            ex_dates.add(day)
        relevant.append({**event, "expiry_date": day})
    return {"actions": technical_sources.action_ledger(relevant, first, last),
            "ex_dates": sorted(ex_dates), "missing_cash_date": missing_cash_date}


def compatible_daily_bars(official, replacement, schedule, ex_dates):
    """Require interchangeable raw prices and volumes within each affected adjustment period."""
    gaps = schedule.keys() - official.keys()
    if not gaps or not gaps <= replacement.keys():
        return {}
    anchors = set()
    for day in schedule.keys() & official.keys() & replacement.keys():
        left, right = official[day], replacement[day]
        for key in OHLCV:
            a, b = left.get(key), right.get(key)
            if key == "volume" and a is None:
                continue  # Fill only missing dates, never an official candle's missing volume.
            if a is None or b is None or not math.isclose(a, b, rel_tol=0, abs_tol=1e-5):
                return {}
        if left.get("volume") is not None:
            anchors.add(bisect_right(ex_dates, day))
    if any(bisect_right(ex_dates, day) not in anchors for day in gaps):
        return {}
    return {day: replacement[day] for day in gaps}


class PrivateRecovery:
    def __init__(self, client, cache, owner, token):
        self.client, self.cache, self.token = client, cache, token
        self.guard = QuoteGuard(cache, owner, "tight-base-private-recovery", ())
        self.namespace = f"{PRIVATE_CACHE}:{owner}"
        self.limit = asyncio.Semaphore(FETCH_CONCURRENCY)
        self.pace = asyncio.Lock()
        self.next_request_at = 0.0
        self.deadline = asyncio.get_running_loop().time() + TIMEOUT
        self.calls = 0
        self.stop = None
        self.stats = Counter()
        self.failures = {}

    async def load(self, key, fetch):
        key = f"{self.namespace}:{key}"
        saved = await self.cache.get(key)
        if saved is not None:
            result = json.loads(saved)
            self.stats["private_cache_hits"] += 1
            return result, None
        claim = key + ":request"
        token = uuid4().hex
        async with self.limit:
            async with self.pace:
                if self.stop or self.calls >= MAX_REQUESTS:
                    return None, self.stop or "budget"
                if not await self.cache.set(claim, token, nx=True, ex=RETRY_TTL):
                    last_failure = await self.cache.get(claim)
                    return None, last_failure if last_failure in FETCH_ERRORS else "retry"
                loop = asyncio.get_running_loop()
                await asyncio.sleep(max(0.0, self.next_request_at - loop.time()))
                self.next_request_at = loop.time() + REQUEST_SPACING
                self.calls += 1
            try:
                result = await fetch()
                packed = json.dumps(result, allow_nan=False)
            except upstox_data.UpstoxUnavailable as exc:
                if exc.code in upstox_data.STOP_CODES:
                    self.stop = exc.code
                if exc.code == "budget":
                    # The read guard denied admission before dispatch, so a later pass may retry it immediately.
                    await self.cache.eval(RELEASE, 1, claim, token)
                else:
                    await self.cache.set(claim, exc.code, xx=True, keepttl=True)
                return None, exc.code
            except (ValueError, KeyError, TypeError, OverflowError):
                await self.cache.set(claim, "invalid_response", xx=True, keepttl=True)
                return None, "invalid_response"
            await self.cache.set(key, packed, ex=CACHE_TTL)
            return result, None

    async def fill(self, identities, schedule, archive, action_windows, *, splits=None):
        first, last = next(iter(schedule)), next(reversed(schedule))

        async def recover(listing, isin):
            rows = archive.get(listing, {})
            need_bars = not schedule.keys() <= rows.keys()
            if not need_bars and listing in action_windows:
                return

            async def read_actions():
                events = await upstox_data.corporate_actions(self.client, self.guard, self.token, isin)
                return ledger(events, first, last)

            provider, failure = await self.load(action_key(isin, first, last), read_actions)
            if provider is None:
                self.failures[listing] = f"actions_{failure}"
                return
            if listing not in action_windows:
                action_windows[listing] = action_witness(isin, provider)
                self.stats["private_action_windows"] += 1
            if not need_bars:
                return
            if provider.get("missing_cash_date"):
                self.failures[listing] = "candle_basis"
                return

            async def candle_window(window, window_isin):
                start, end = next(iter(window)), next(reversed(window))
                instrument = f"{listing.split(':', 1)[0]}_EQ|{window_isin}"

                async def read_prices():
                    candles, url = await upstox_data.daily_candles(
                        self.client, self.guard, self.token, instrument, start, end)
                    observed = datetime.now(INDIA).isoformat()
                    return {day: {**dict(zip(OHLCV, values[1:6], strict=True)), "received_at": observed, "url": url}
                            for day, values in candles.items() if day in window and values[5] is not None}

                return await self.load(f"candles:{listing}:{window_isin}:{start}:{end}", read_prices)

            candles, failure = await candle_window(schedule, isin)
            ex_dates = set(provider["ex_dates"]) | {event["date"] for event in action_windows[listing]["actions"]}
            split = (splits or {}).get(listing)
            if split:
                ex_dates.update(step.effective for step in split.steps())
            recovered = compatible_daily_bars(rows, candles or {}, schedule, sorted(ex_dates))
            missing = schedule.keys() - rows.keys()
            if split and not recovered:
                eras = {}
                for day, close in schedule.items():
                    eras.setdefault(split.isin_on(day), {})[day] = close
                # A current ISIN's history can be absent or already adjusted
                # before a split. Try the dated ISIN only for its own sessions.
                for era_isin, window in eras.items():
                    if era_isin == isin or not missing & window.keys():
                        continue
                    prior, _ = await candle_window(window, era_isin)
                    if prior:
                        recovered.update(compatible_daily_bars(rows, prior, window, sorted(ex_dates)))
            if not recovered:
                self.failures[listing] = ("candle_basis" if candles and missing <= candles.keys()
                                          else f"candles_{failure or 'missing_sessions'}")
                return
            archive.setdefault(listing, {}).update({
                day: {**row, "kind": "daily_bar", "as_of": schedule[day], "basis": "venue-raw",
                      "provider_verified": True}
                for day, row in recovered.items()
            })
            self.stats["private_candle_windows"] += 1

        try:
            async with asyncio.timeout_at(self.deadline):
                async with asyncio.TaskGroup() as group:
                    for listing, isin in identities.items():
                        group.create_task(recover(listing, isin))
        except (TimeoutError, ExceptionGroup) as exc:
            log.info("India private Tight Base recovery incomplete (%s)", type(exc).__name__)


@asynccontextmanager
async def private_recovery(owner):
    """Only the configured account owner may consume or reuse its broker data."""
    token = upstox_data.owner_token(owner) if owner is not None else None
    if not token:
        yield None
        return
    stack = redis_client()
    async with stack as cache, httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
        yield PrivateRecovery(client, cache, owner, token)
