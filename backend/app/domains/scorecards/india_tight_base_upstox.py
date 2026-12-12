"""Private, rate-limited India Tight Base recovery when exchange history is incomplete."""
import asyncio
from bisect import bisect_right
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime
import json
import logging
import math

import httpx

from app.domains.bottom_fishing import upstox_data
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from . import market_archive, technical_sources
from .research import INDIA

log = logging.getLogger(__name__)
MAX_REQUESTS = 24
FETCH_CONCURRENCY = 4
TIMEOUT = 8
CACHE_TTL = 12 * 3600
RETRY_TTL = 240
OHLCV = ("open", "high", "low", "close", "volume")


def ledger(events, first, last):
    """Keep non-trading events out of adjustment math, and keep cash ex-dates for candle checks."""
    relevant, ex_dates = [], set()
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("name"), str):
            raise ValueError("Invalid corporate-action entry")
        name = event["name"].strip().lower()
        if not name:
            raise ValueError("Missing corporate-action name")
        if name in {"agm", "egm", "board meeting", "buyback", "annual general meeting", "extraordinary general meeting"}:
            continue
        day = event.get("expiry_date")
        if not isinstance(day, str):
            raise ValueError("Missing corporate-action ex-date")
        try:
            effective = date.fromisoformat(day)
        except ValueError:
            effective = datetime.strptime(day, "%d %b %Y").date()
        if effective.isoformat() > first:
            ex_dates.add(effective.isoformat())
        relevant.append(event)
    return {"actions": technical_sources.action_ledger(relevant, first, last),
            "ex_dates": sorted(ex_dates)}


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
    if ex_dates and any(bisect_right(ex_dates, day) not in anchors for day in gaps):
        return {}
    return {day: replacement[day] for day in gaps}


class PrivateRecovery:
    def __init__(self, client, cache, owner, token):
        self.client, self.cache, self.token = client, cache, token
        self.guard = QuoteGuard(cache, owner, "tight-base-private-recovery", ())
        self.namespace = f"tight-base:private:v1:{owner}"
        self.limit = asyncio.Semaphore(FETCH_CONCURRENCY)
        self.deadline = asyncio.get_running_loop().time() + TIMEOUT
        self.calls = 0
        self.stop = None
        self.stats = Counter()

    async def load(self, key, fetch):
        key = f"{self.namespace}:{key}"
        saved = await self.cache.get(key)
        if saved is not None:
            result = json.loads(saved)
            self.stats["private_cache_hits"] += 1
            return result
        async with self.limit:
            if self.stop or self.calls >= MAX_REQUESTS:
                return None
            if not await self.cache.set(key + ":request", "1", nx=True, ex=RETRY_TTL):
                return None
            self.calls += 1
            try:
                result = await fetch()
            except upstox_data.UpstoxUnavailable as exc:
                if exc.code in upstox_data.STOP_CODES:
                    self.stop = exc.code
                self.stats["private_requests_failed"] += 1
                return None
            except (ValueError, KeyError, TypeError, OverflowError):
                self.stats["private_requests_failed"] += 1
                return None
            await self.cache.set(key, json.dumps(result, allow_nan=False), ex=CACHE_TTL)
            return result

    async def fill(self, identities, schedule, archive, action_windows):
        first, last = next(iter(schedule)), next(reversed(schedule))

        async def recover(listing, isin):
            rows = archive.get(listing, {})
            need_bars = not schedule.keys() <= rows.keys()
            if not need_bars and listing in action_windows:
                return

            async def read_actions():
                events = await upstox_data.corporate_actions(self.client, self.guard, self.token, isin)
                return ledger(events, first, last)

            provider = await self.load(f"actions:{isin}:{first}:{last}", read_actions)
            if provider is None:
                return
            if listing not in action_windows:
                action_windows[listing] = {"actions": provider["actions"],
                                            "sources": [f"{upstox_data.FUNDAMENTALS_URL}/{isin}/corporate-actions"]}
                self.stats["private_action_windows"] += 1
            if not need_bars:
                return

            async def read_prices():
                instrument = f"{listing.split(':', 1)[0]}_EQ|{isin}"
                candles, url = await upstox_data.daily_candles(
                    self.client, self.guard, self.token, instrument, first, last)
                observed = datetime.now(INDIA).isoformat()
                return {day: {**dict(zip(OHLCV, values[1:6], strict=True)), "received_at": observed, "url": url}
                        for day, values in candles.items() if day in schedule and values[5] is not None}

            candles = await self.load(f"candles:{listing}:{isin}:{first}:{last}", read_prices)
            if not candles:
                return
            ex_dates = sorted(set(provider["ex_dates"]) | {event["date"] for event in action_windows[listing]["actions"]})
            recovered = compatible_daily_bars(rows, candles, schedule, ex_dates)
            if recovered:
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
