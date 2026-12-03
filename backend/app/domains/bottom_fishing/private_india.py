"""Owner-only, end-of-day watchlist evidence from the Upstox read-only API."""

import asyncio
from collections import Counter
from datetime import date, datetime, timedelta
import logging
import os
import re
from urllib.parse import quote

import httpx
from redis.exceptions import RedisError

from app.domains.scorecards import us_bottom_screener as reversal
from app.domains.scorecards.technical_sources import INDIA, session_calendar
from app.domains.zerodha.upstox_history import BASE as HISTORY_URL, _unpack as unpack_history
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments
from . import archive_calendar
from .closing_inputs import recent_calendar


DEFAULT_SYMBOLS = (
    "NSE:RELIANCE", "NSE:TCS", "NSE:HDFCBANK", "NSE:ICICIBANK",
    "NSE:INFY", "NSE:SBIN", "NSE:ITC", "NSE:LT",
)
SOURCE = "Upstox daily candles · private watchlist"
WATCHLIST_LIMIT = 20
ACTION_URL = "https://api.upstox.com/v2/fundamentals/{isin}/corporate-actions"
PUBLISH_DELAY = timedelta(minutes=15)
log = logging.getLogger(__name__)


class DataUnavailable(Exception):
    """A non-sensitive evidence failure rather than a negative screen result."""


def _owner_token(user_id):
    for owner_key, token_key in (
        ("BFS2_PRIVATE_UPSTOX_OWNER_USER_ID", "BFS2_PRIVATE_UPSTOX_ANALYTICS_TOKEN"),
        ("UPSTOX_LTP_OWNER_USER_ID", "UPSTOX_ANALYTICS_TOKEN"),
    ):
        owner = os.getenv(owner_key, "").strip()
        if owner and str(user_id) == owner:
            token = os.getenv(token_key, "").strip()
            if token:
                return token
    return None


def configured_for(user_id):
    return _owner_token(user_id) is not None


def listing_keys(symbols):
    normalized = []
    for value in symbols:
        listing = value.strip().upper()
        if ":" not in listing:
            listing = f"NSE:{listing}"
        if not re.fullmatch(r"(NSE|BSE):[A-Z0-9][A-Z0-9&._-]{0,29}", listing):
            raise ValueError("Use an NSE or BSE equity symbol, for example NSE:RELIANCE.")
        normalized.append(listing)
    listings = tuple(dict.fromkeys(normalized))
    if not 1 <= len(listings) <= WATCHLIST_LIMIT:
        raise ValueError(f"Add between 1 and {WATCHLIST_LIMIT} India listings.")
    return listings


async def closing_windows(sessions, close):
    async with sessions() as db:
        observed = await recent_calendar(db, close.date())
    events = await archive_calendar.events(sessions, close, observed)
    windows = {}
    for venue in ("NSE", "BSE"):
        days = session_calendar(close, venue, events, reversal.SESSIONS)
        verified = tuple(day for day, stamp in days.items()
                         if archive_calendar.official_close(datetime.fromisoformat(stamp)) <= close)
        if len(verified) == reversal.SESSIONS and verified[-1] == close.date().isoformat():
            windows[venue] = verified
    return windows


async def request_json(client, guard, url, headers):
    if not await guard.admit():
        raise DataUnavailable("upstox_read_budget")
    response = await client.get(url, headers=headers)
    if response.status_code == 429:
        await guard.backoff(response.headers.get("Retry-After"))
        raise DataUnavailable("upstox_rate_limit")
    if response.status_code in (401, 403):
        raise DataUnavailable("upstox_read_access")
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("status") != "success":
        raise DataUnavailable("upstox_response_unverified")
    return result


def action_in_window(payload, first, last):
    events = payload.get("data")
    if not isinstance(events, list):
        raise DataUnavailable("corporate_actions_unverified")
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("name"), str):
            raise DataUnavailable("corporate_actions_unverified")
        effective = event.get("expiry_date")
        try:
            day = date.fromisoformat(effective)
        except (TypeError, ValueError):
            try:
                day = datetime.strptime(effective, "%d %b %Y").date()
            except (TypeError, ValueError) as exc:
                raise DataUnavailable("corporate_actions_unverified") from exc
        if first < day <= last:
            return True
    return False


async def assess(client, guard, headers, listing, instrument, window):
    exchange, symbol = listing.split(":", 1)
    identity = {"exchange": exchange, "symbol": symbol, "name": symbol}
    isin = instrument.get("isin") if isinstance(instrument, dict) else None
    if not isinstance(isin, str) or not re.fullmatch(r"INE[A-Z0-9]{9}", isin) or isin[7:9] != "01":
        return {**identity, "outcome": "unassessed", "reason": "ordinary_listing_unverified"}
    identity.update(isin=isin, name=instrument.get("name") or symbol)
    if not window:
        return {**identity, "outcome": "unassessed", "reason": "venue_session_unverified"}

    first, last = window[0], window[-1]
    key = quote(f"{exchange}_EQ|{isin}", safe="")
    history = f"{HISTORY_URL}/{key}/days/1/{last}/{first}"
    try:
        # Credentialed candle payloads remain in this call. The legacy history
        # cache is intentionally not used because it is keyed by instrument.
        actions = await request_json(client, guard, ACTION_URL.format(isin=isin), headers)
        if action_in_window(actions, date.fromisoformat(first), date.fromisoformat(last)):
            # Upstox does not document the daily candle adjustment basis.
            return {**identity, "outcome": "excluded", "reason": "corporate_action_in_window"}
        candles = unpack_history(await request_json(client, guard, history, headers), first, last)
        if not set(window).issubset(candles):
            raise DataUnavailable("daily_close_missing")
        prices = {day: (candles[day][4], candles[day][4]) for day in window}
        values = reversal.evaluate(prices, window)
        return {**identity, **values, "price_source": SOURCE,
                "outcome": "matched" if all(values["filters"].values()) else "excluded"}
    except DataUnavailable as exc:
        return {**identity, "outcome": "unassessed", "reason": str(exc)}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError):
        return {**identity, "outcome": "unassessed", "reason": "upstox_evidence_unavailable"}


def summary(assessments, listings, error=None):
    matched = [row for row in assessments if row["outcome"] == "matched"]
    rejected = sum(row["outcome"] == "excluded" for row in assessments)
    decided = len(matched) + rejected
    unresolved = len(listings) - decided
    complete = bool(listings) and unresolved == 0
    reasons = Counter(row["reason"] for row in assessments if "reason" in row)
    if unresolved and not assessments and error:
        reasons[error] = unresolved
    return {
        "rows": matched if complete else [],
        "total": len(matched) if complete else None,
        "universe_size": len(listings),
        "unknown": unresolved,
        "complete": complete,
        "assessments": assessments,
        "source": SOURCE,
        "methodology": "21 completed daily candles. Price reversal screen with corporate-action windows excluded.",
        "query_coverage": {"universe": len(listings), "matched": len(matched), "rejected": rejected,
                           "unresolved": unresolved, "accounted": decided},
        "reason_counts": dict(reasons),
        **({"error": error or "One or more watchlist listings lack verified closing evidence."} if not complete else {}),
    }


async def evaluate(sessions, owner, close, symbols):
    try:
        listings = listing_keys(symbols)
    except (AttributeError, TypeError, ValueError) as exc:
        return summary([], (), str(exc))
    token = _owner_token(owner)
    if not token:
        return summary([], listings, "Connect your own Upstox Analytics Token to run the private India watchlist.")
    if close.utcoffset() is None:
        return summary([], listings, "The India exchange close could not be verified.")
    close = close.astimezone(INDIA)
    if datetime.now(INDIA) < close + PUBLISH_DELAY:
        return summary([], listings, "Waiting for the completed Upstox daily candle after the exchange close.")

    windows = await closing_windows(sessions, close)
    if not windows:
        return summary([], listings, "The India exchange calendar could not verify 21 completed sessions.")
    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    try:
        async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            instruments = await technical_instruments(client)
            guard = QuoteGuard(cache, owner, "bfs2-private-watchlist-v1", listings)
            concurrency = asyncio.Semaphore(4)

            async def evaluate_listing(listing):
                async with concurrency:
                    return await assess(client, guard, headers, listing, instruments.get(listing),
                                        windows.get(listing.split(":", 1)[0]))

            return summary(await asyncio.gather(*(evaluate_listing(listing) for listing in listings)), listings)
    except (httpx.HTTPError, OSError, RedisError, RuntimeError, ValueError):
        log.warning("Private India watchlist market data could not be retrieved")
        return summary([], listings, "Upstox market data or read coordination is unavailable.")
