"""Owner-only US watchlist using delayed consolidated Alpaca daily closes."""

import asyncio
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from math import isclose, isfinite
import os

import httpx
from redis.exceptions import RedisError

from app.domains.indmoney_us import alpaca_quotes
from app.domains.scorecards import us_bottom_screener as rules
from app.domains.scorecards.us_market_sessions import NEW_YORK, session_schedule
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client


BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
SOURCE = "Alpaca delayed SIP · private US watchlist"
MAX_SYMBOLS = 20
MAX_PAGES = 4
DELAY = timedelta(minutes=16)


class DataUnavailable(ValueError):
    pass


def configured_for(owner):
    return owner is not None and alpaca_quotes.configured_for(owner)


def available_symbols(owner):
    if not configured_for(owner):
        return []
    return sorted(row["instrument"] for row in alpaca_quotes.read_verified_listings(owner)["listings"])


def watchlist_mappings(symbols, verified):
    """Resolve exact exchange keys or a unique bare ticker, never a guessed venue."""
    by_instrument = {row["instrument"]: row for row in verified}
    by_ticker = {}
    for row in verified:
        by_ticker.setdefault(row["symbol"], []).append(row)

    selected, missing = {}, []
    for entry in symbols:
        needle = entry.strip().upper()
        options = by_ticker.get(needle, ())
        row = by_instrument.get(needle) if ":" in needle else options[0] if len(options) == 1 else None
        if row is None or row["instrument"] in selected:
            missing.append({"symbol": entry, "outcome": "unassessed", "reason": "listing_identity_unverified_or_duplicate"})
        else:
            selected[row["instrument"]] = row
    return selected, missing


def canonical_symbols(owner, symbols):
    verified = alpaca_quotes.read_verified_listings(owner)["listings"]
    selected, missing = watchlist_mappings(symbols, verified)
    if missing:
        raise ValueError("Choose distinct symbols from the owner’s verified US listings.")
    return sorted(selected)


def session_window(close, now):
    if close.tzinfo is None:
        raise DataUnavailable("A verified US exchange close is required.")
    local = close.astimezone(NEW_YORK)
    schedule = session_schedule(local.date())
    if not schedule or schedule[-1][1] != local or len(schedule) < rules.SESSIONS:
        raise DataUnavailable("A verified US exchange close is required.")
    if now < close + DELAY:
        raise DataUnavailable("Delayed US bars are requested 16 minutes after the regular session closes.")
    # Historical `asof` fixes symbol mapping, not the corporate-action basis.
    # Fetch the just-completed edition before the next regular session starts.
    today = now.astimezone(NEW_YORK).date()
    if any(day > local.date() and datetime.combine(day, time(9, 30), NEW_YORK) <= now
           for day, _ in session_schedule(today)):
        raise DataUnavailable("The latest regular close can be verified after the current US session finishes.")
    return tuple(day for day, _ in schedule[-rules.SESSIONS:])


def capture_bars(grouped, bars, invalid, symbols, days):
    if not isinstance(grouped, dict) or not grouped.keys() <= symbols:
        raise DataUnavailable("Alpaca returned an unexpected symbol or daily-bar format.")
    for symbol, candles in grouped.items():
        if not isinstance(candles, list):
            invalid.add(symbol)
            continue
        for candle in candles:
            try:
                stamp = datetime.fromisoformat(candle["t"])
                value = candle["c"]
                local = stamp.astimezone(NEW_YORK) if stamp.tzinfo else None
                if (local is None or local.time() != time.min or local.date() not in days or
                        local.date() in bars[symbol] or type(value) not in (int, float) or
                        not isfinite(value) or value <= 0):
                    raise ValueError("Invalid daily close")
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid.add(symbol)
                continue
            bars[symbol][local.date()] = float(value)


async def fetch_bars(client, guard, headers, symbols, days, close, adjustment):
    params = {
        "symbols": ",".join(sorted(symbols)), "timeframe": "1Day", "feed": "sip", "currency": "USD",
        "adjustment": adjustment, "asof": days[-1].isoformat(),
        "start": datetime.combine(days[0], time.min, NEW_YORK).isoformat(),
        "end": close.astimezone(NEW_YORK).isoformat(), "limit": 1000,
    }
    collected = {symbol: {} for symbol in symbols}
    required, invalid, page_tokens = set(days), set(), set()
    for _ in range(MAX_PAGES):
        if not await guard.admit():
            raise DataUnavailable("Alpaca is temporarily waiting for its quote budget.")
        response = await client.get(BARS_URL, params=params, headers=headers)
        if response.status_code == 429:
            await guard.backoff(response.headers.get("Retry-After"))
            raise DataUnavailable("Alpaca is temporarily rate-limiting historical requests.")
        if response.status_code in (401, 403):
            raise DataUnavailable("The existing Alpaca account could not access delayed consolidated US history.")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise DataUnavailable("Alpaca returned an unexpected daily-bar format.")
        capture_bars(data.get("bars"), collected, invalid, symbols, required)
        token = data.get("next_page_token")
        if token is None:
            return {symbol: values for symbol, values in collected.items() if symbol not in invalid and values.keys() == required}
        if not isinstance(token, str) or not token or len(token) > 2048 or token in page_tokens:
            raise DataUnavailable("Alpaca returned inconsistent historical pagination.")
        page_tokens.add(token)
        params["page_token"] = token
    raise DataUnavailable("Alpaca historical pagination did not finish within its request budget.")


def report(assessments, *, error=None):
    gaps = Counter(row["reason"] for row in assessments if row["outcome"] == "unassessed")
    matches = sorted((row for row in assessments if row["outcome"] == "matched"),
                     key=lambda row: (-row["drawdown_percent"], row["instrument"]))
    unresolved = sum(gaps.values())
    complete = bool(assessments) and not unresolved
    return {
        "rows": matches if complete else [], "total": len(matches) if complete else 0,
        "universe_size": len(assessments), "unknown": unresolved, "complete": complete,
        "source": SOURCE, "methodology": rules.METHOD, "assessments": assessments,
        "query_coverage": {"universe": len(assessments), "matched": len(matches),
                           "rejected": len(assessments) - len(matches) - unresolved,
                           "unresolved": unresolved, "accounted": len(assessments)},
        "reason_counts": dict(gaps),
        **({"error": error or "Some watchlist entries lack verified raw and adjusted closes."} if not complete else {}),
    }


def unavailable(symbols, message, reason="provider_unavailable"):
    return report([{"symbol": symbol, "outcome": "unassessed", "reason": reason} for symbol in symbols], error=message)


def assess(row, days, raw, adjusted):
    symbol = row["vendor_symbol"]
    instrument = row["instrument"]
    identity = {key: row[key] for key in ("instrument", "symbol", "listing_mic", "security_id", "share_class")}
    base = {"instrument": instrument, "exchange": instrument.split(":", 1)[0],
            "symbol": row["symbol"], "name": row["symbol"], "identity": identity}
    if symbol not in raw or symbol not in adjusted:
        return {**base, "outcome": "unassessed", "reason": "verified_price_window_missing"}
    # A forward adjustment or inconsistent provider basis invalidates the close.
    # Keep the daily price arrays transient and retain only derived signal metrics.
    if not isclose(raw[symbol][days[-1]], adjusted[symbol][days[-1]], rel_tol=1e-8, abs_tol=1e-8):
        return {**base, "outcome": "unassessed", "reason": "adjustment_does_not_anchor_to_close"}
    values = rules.evaluate({day: (raw[symbol][day], adjusted[symbol][day]) for day in days}, days)
    drawdown, change = values["drawdown_percent"], values["day_change_percent"]
    if not isfinite(drawdown) or not isfinite(change):
        return {**base, "outcome": "unassessed", "reason": "verified_price_window_missing"}
    qualified = all(values["filters"].values())
    return {**base, "outcome": "matched" if qualified else "excluded", "qualified": qualified,
            "drawdown_percent": drawdown, "day_change_percent": change, "filters": values["filters"]}


async def evaluate(sessions, owner, close, symbols, *, now=None):
    """Evaluate the requested owner's exact watchlist, without placing orders or storing bars."""
    if (not isinstance(symbols, (list, tuple)) or not 1 <= len(symbols) <= MAX_SYMBOLS or
            not all(isinstance(value, str) and 1 <= len(value.strip()) <= 40 for value in symbols)):
        return report([], error=f"Choose between 1 and {MAX_SYMBOLS} US watchlist symbols.")
    if not configured_for(owner):
        return unavailable(symbols, "Connect the owner’s existing Alpaca market-data credentials for the US watchlist.")
    now = now or datetime.now(timezone.utc)
    try:
        days = session_window(close, now)
    except DataUnavailable as exc:
        return unavailable(symbols, str(exc), "closing_window_pending_or_unavailable")
    verified = alpaca_quotes.read_verified_listings(owner)["listings"]
    selected, missing = watchlist_mappings(symbols, verified)
    if not selected:
        return report(missing, error="Choose symbols with verified Alpaca listing mappings.")
    vendors = {row["vendor_symbol"] for row in selected.values()}
    headers = {"APCA-API-KEY-ID": os.environ["ALPACA_DATA_KEY_ID"],
               "APCA-API-SECRET-KEY": os.environ["ALPACA_DATA_SECRET_KEY"], "Accept": "application/json"}
    try:
        async with asyncio.timeout(18), redis_client() as redis, httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            guard = QuoteGuard(redis, owner, "private-us-history", vendors)
            for name in ("base", "stats", "cooldown"):
                setattr(guard, name, getattr(guard, name).replace("upstox:full-quotes:v1:", "alpaca:iex-display:v1:", 1))
            raw = await fetch_bars(client, guard, headers, vendors, days, close, "raw")
            adjusted = await fetch_bars(client, guard, headers, vendors, days, close, "split,dividend")
    except DataUnavailable as exc:
        return unavailable(symbols, str(exc))
    except (httpx.HTTPError, RedisError, TimeoutError, RuntimeError, OSError, ValueError):
        return unavailable(symbols, "Alpaca historical data or its shared quote budget is temporarily unavailable.")
    return report([*missing, *(assess(row, days, raw, adjusted) for row in selected.values())])
