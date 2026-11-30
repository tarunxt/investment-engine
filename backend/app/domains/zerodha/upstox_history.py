"""Share completed Upstox candles across Cred-X market-data consumers."""
import json
import math
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from redis.exceptions import LockNotOwnedError

INDIA = ZoneInfo("Asia/Kolkata")
BASE = "https://api.upstox.com/v3/historical-candle"
RETENTION = 400 * 86400
EMPTY_DAY_RECHECK = timedelta(days=7)


@dataclass(frozen=True)
class Candle:
    values: list
    received_at: str
    url: str


@dataclass
class History:
    candles: dict[str, Candle] = field(default_factory=dict)
    reason: str | None = None
    retry_after: int = 0


def _calendar_days(first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def _buckets(key_prefix, days):
    buckets = defaultdict(list)
    for day in days:
        buckets[f"{key_prefix}:{day[:4]}"].append(day)
    return buckets


async def _read(cache, key_prefix, days, use_empty_days):
    candles, empty_days = {}, set()
    cutoff = datetime.now(timezone.utc) - EMPTY_DAY_RECHECK
    for key, dates in _buckets(key_prefix, days).items():
        values = await cache.hmget(key, dates)
        for day, raw in zip(dates, values, strict=True):
            if raw is None:
                continue
            try:
                record = json.loads(raw)
                if isinstance(record, str):
                    if use_empty_days and (date.fromisoformat(day).weekday() >= 5 or datetime.fromisoformat(record) >= cutoff):
                        empty_days.add(day)
                else:
                    candles[day] = Candle(*record)
            except (TypeError, ValueError):
                continue
    return candles, empty_days


def _missing_ranges(days, available):
    first = last = None
    for day in days:
        if day in available:
            if first is not None:
                yield first, last
            first = last = None
        else:
            first = first or day
            last = day
    if first is not None:
        yield first, last


def _unpack(payload, first, last):
    candles = {}
    if payload.get("status", "success") != "success":
        raise ValueError("Unsuccessful Upstox history response")
    rows = payload["data"]["candles"]
    if not isinstance(rows, list):
        raise ValueError("Unexpected Upstox history response")
    for row in rows:
        if not isinstance(row, list) or len(row) < 5:
            raise ValueError("Unexpected Upstox candle")
        stamp = datetime.fromisoformat(row[0])
        if stamp.tzinfo is None:
            raise ValueError("Upstox candle has no timezone")
        day = stamp.astimezone(INDIA).date().isoformat()
        if first <= day <= last:
            op, high, low, close = row[1:5]
            if day in candles or not all(type(v) in (float, int) and math.isfinite(v) for v in (op, high, low, close)):
                raise ValueError("Invalid or duplicate Upstox candle")
            if not 0 < low <= min(op, close) <= max(op, close) <= high:
                continue
            volume = row[5] if len(row) > 5 else None
            if type(volume) not in (float, int) or not math.isfinite(volume) or volume < 0:
                volume = None
            candles[day] = [row[0], op, high, low, close, volume]
    return candles


async def _write(cache, key_prefix, records):
    for key, days in _buckets(key_prefix, records).items():
        async with cache.pipeline(transaction=True) as pipe:
            pipe.hset(key, mapping={d: records[d] for d in days})
            pipe.expire(key, RETENTION)
            await pipe.execute()


async def daily_history(client, cache, guard, instrument, first, last, *,
                        sessions=None, calendar=(), known=(), require_volume=False):
    """Return saved rows and fetch gaps within the caller's completed-session window.

    ``known`` marks dates the caller already has from another source. A supplied
    session calendar is authoritative, so a missing candle never counts as covered.
    A calendar-range consumer can reuse a checked older date without a candle
    (for example a weekend) for a bounded period.
    """
    verified_sessions = set(calendar)
    if sessions is None:
        days = _calendar_days(first, last)
        if verified_sessions:
            earliest, latest = min(verified_sessions), max(verified_sessions)
            days = [d for d in days if d < earliest or d > latest or d in verified_sessions]
    else:
        days = sorted({d for d in sessions if first <= d <= last})
    if not days:
        return History()

    # Anonymous dashboard requests must not inherit data from the restricted token.
    namespace = "upstox:public-candles" if guard is None else "upstox:candles"
    key_prefix = f"{namespace}:v1:{instrument}"

    async def available():
        saved, empty_days = await _read(cache, key_prefix, days, sessions is None)
        if require_volume:
            saved = {day: candle for day, candle in saved.items() if candle.values[5] is not None}
        return saved, set(known) | saved.keys() | (empty_days - verified_sessions)

    saved, covered = await available()
    if all(day in covered for day in days):
        return History(saved)

    lock = cache.lock(f"{key_prefix}:lock", timeout=120, blocking_timeout=2)
    if not await lock.acquire():
        saved, covered = await available()
        return History(saved) if all(day in covered for day in days) else History(saved, "Upstox history fetch in progress")
    try:
        saved, covered = await available()
        # Start with the newest gaps when a shared quota limits the pass.
        for start, end in reversed(list(_missing_ranges(days, covered))):
            url = f"{BASE}/{quote(instrument, safe='')}/days/1/{end}/{start}"
            if guard is not None and not await guard.admit():
                ttl = await cache.pttl(guard.cooldown)
                return History(saved, "Upstox history quota", max(60, (ttl + 999) // 1000))
            headers = {"Authorization": "Bearer " + os.environ["UPSTOX_ANALYTICS_TOKEN"]} if guard is not None else {}
            try:
                response = await client.get(url, headers=headers)
                if response.status_code == 429:
                    from .upstox_quote_guard import retry_after_seconds
                    retry = response.headers.get("Retry-After")
                    if guard is not None:
                        await guard.backoff(retry)
                    return History(saved, "Upstox HTTP 429", retry_after_seconds(retry))
                response.raise_for_status()
                fetched = _unpack(response.json(), start, end)
            except (httpx.HTTPError, TypeError, ValueError, KeyError):
                return History(saved, "Upstox historical candles unavailable")
            if not fetched:
                continue
            received = datetime.now(timezone.utc).isoformat()
            records = {d: json.dumps([v, received, url], separators=(",", ":")) for d, v in fetched.items()}
            if sessions is None:
                # Leave trailing gaps open. The latest completed candle may still be arriving.
                for day in _calendar_days(start, max(fetched)):
                    records.setdefault(day, json.dumps(received))
            await _write(cache, key_prefix, records)
            saved.update({d: Candle(v, received, url) for d, v in fetched.items()
                          if (sessions is None or d in days) and (not require_volume or v[5] is not None)})
        return History(saved)
    finally:
        try:
            await lock.release()
        except LockNotOwnedError:
            pass
