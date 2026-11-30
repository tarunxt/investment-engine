"""Completed-session, ISIN-verified history for Indian dashboard holdings."""

import asyncio
import json
import logging
import math
import os
from datetime import date, time, timedelta
from zipfile import BadZipFile

from app.domains.bottom_fishing.market import calendar, issuer_actions
from app.domains.scorecards.research import INDIA, download, supplement_indian_bars
from app.domains.scorecards.technical_sources import archive_url, extract_archive, nse_actions, session_calendar
from app.domains.zerodha import upstox_quotes
from app.domains.zerodha.upstox_history import daily_history
from app.domains.zerodha.upstox_quote_guard import QuoteGuard
from .distribution_prices import public_prices, setup
from .distribution_reference import ERRORS, number

log = logging.getLogger(__name__)
VENUES = ("NSE", "BSE")
SOURCE_ERRORS = ERRORS + (EOFError, BadZipFile, RuntimeError)
SESSIONS = 200


def history_listings(row, master, by_isin):
    listing, isin = row["listing"], row.get("isin")
    venue, _, _ = listing.partition(":")
    exact_isin = master.get(listing, {}).get("isin")
    matches = by_isin.get(isin, {})
    exchanges = (venue, "NSE" if venue == "BSE" else "BSE") if venue in VENUES else VENUES
    conflict = exact_isin and isin and exact_isin != isin
    candidates = []
    for exchange in exchanges:
        if exchange == venue and listing in master and not conflict:
            candidates.append(listing)
            continue
        options = matches.get(exchange, [])
        if exchange == "NSE" and len(options) > 1:
            options = [candidate for candidate in options if master[candidate].get("series") == "EQ"]
        if len(options) == 1:
            candidates.append(options[0])
        elif exchange == venue and not options and not conflict:
            candidates.append(listing)
    return candidates


def completed_window(prices, calendar_days, stamp):
    if not prices:
        return [], []
    days = sorted(prices)
    latest = days[-1]
    if (stamp.astimezone(INDIA).date() - date.fromisoformat(latest)).days > 7:
        return [], []
    dates = sorted(set(days).union(d for d in calendar_days if days[0] <= d <= latest))[-SESSIONS:]
    if len(dates) < SESSIONS:
        return [], []
    return dates, [day for day in dates if number(prices.get(day)) is None]


async def raw_close(client, cache, archive_gate, listing, isin, day, stamp):
    venue = listing.split(":")[0]
    key = f"dist:rawclose:2:{isin}:{venue}:{day}"
    cached = await cache.get(key)
    if cached is not None:
        return number(cached)
    url = archive_url(venue, day)
    try:
        async with archive_gate:
            data = await download(client, url)
        matches = (await asyncio.to_thread(
            extract_archive, data, venue, day, stamp, {listing: isin}, url
        )).get(listing, [])
    except SOURCE_ERRORS:
        return None
    if len(matches) == 1:
        value = matches[0]["close"]
        await cache.set(key, str(value), ex=86400 * 30)
        return value
    return None


async def adjust_upstox(prices, days, events, official):
    if events is None or any(not number(e.get("multiplier")) for e in events):
        return {}
    result = {day: prices[day] for day in days}
    start = days[0]
    for boundary in sorted({event["date"] for event in events}):
        segment = [day for day in days if start <= day < boundary]
        start = boundary
        if not segment:
            continue
        raw = await official(segment[-1])
        if raw is None:
            return {}
        factor = math.prod(e["multiplier"] for e in events if e["date"] >= boundary)
        if math.isclose(prices[segment[-1]], raw, rel_tol=0.002):
            result.update({day: prices[day] / factor for day in segment})
        elif not math.isclose(prices[segment[-1]], raw / factor, rel_tol=0.002):
            return {}
    return result


async def recent_upstox_closes(client, cache, guard, listing, isin, gaps, completed):
    segment = listing.split(":")[0] + "_EQ|" + isin
    start = date.fromisoformat(gaps[0]) - timedelta(days=10)
    end = date.fromisoformat(gaps[-1]) + timedelta(days=10)
    history = await daily_history(client, cache, guard, segment, start.isoformat(), end.isoformat(), sessions=completed)
    return {day: candle.values[4] for day, candle in history.candles.items()}


def comparable_closes(prices, alternate, gaps):
    """Match the same venue and price basis on days surrounding each missing close."""
    observed = sorted(day for day in prices.keys() & alternate.keys() if number(prices[day]))
    verified = {}
    for day in gaps:
        close = number(alternate.get(day))
        before = next((d for d in reversed(observed) if d < day), None)
        after = next((d for d in observed if day < d), None)
        if close and before and after and all(
            abs((date.fromisoformat(anchor) - date.fromisoformat(day)).days) <= 7
            and math.isclose(float(prices[anchor]), alternate[anchor], rel_tol=0.0005, abs_tol=0.03)
            for anchor in (before, after)
        ):
            verified[day] = close
    return verified


async def indian_technicals(client, cache, owner, username, rows, stamp):
    async def source(operation, fallback):
        try:
            return await operation
        except SOURCE_ERRORS as exc:
            log.info("Dashboard India price source unavailable (%s)", type(exc).__name__)
            return fallback

    local = stamp.astimezone(INDIA)
    master, holidays = await asyncio.gather(
        source(upstox_quotes.technical_instruments(client), {}),
        source(calendar(client, cache, local), []),
    )
    schedule = {venue: session_calendar(stamp, venue, holidays, SESSIONS + 5) for venue in VENUES}
    by_isin = {}
    for listing, instrument in master.items():
        venue = listing.split(":")[0]
        by_isin.setdefault(instrument["isin"], {}).setdefault(venue, []).append(listing)

    plans = {row["listing"]: history_listings(row, master, by_isin) for row in rows}
    use_upstox = upstox_quotes.configured_for(owner, username)
    history_guard = QuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "history", []) if use_upstox else None
    price_gate = asyncio.Semaphore(5)
    archive_gate = asyncio.Semaphore(4)
    bulk_actions = None
    ledger_start = (local.date() - timedelta(days=415)).isoformat()
    ledger_end = local.date().isoformat()

    async def load_bulk_actions():
        key = f"dist:nse-actions:1:{ledger_end}"
        raw = await cache.get(key)
        if raw:
            return json.loads(raw)
        start, end = date.fromisoformat(ledger_start), date.fromisoformat(ledger_end)
        url = ("https://www.nseindia.com/api/corporates-corporateActions?index=equities"
               f"&from_date={start:%d-%m-%Y}&to_date={end:%d-%m-%Y}")
        data = json.loads(await download(client, url, follow_redirects=True))
        actions = nse_actions(data, [isin for isin, listings in by_isin.items() if listings.get("NSE")])
        await cache.set(key, json.dumps(actions), ex=3600)
        return actions

    async def ledger(isin, days):
        nonlocal bulk_actions
        events = None
        if by_isin.get(isin, {}).get("NSE") and days[0] >= ledger_start:
            if bulk_actions is None:
                bulk_actions = asyncio.create_task(source(load_bulk_actions(), {}))
            events = (await asyncio.shield(bulk_actions)).get(isin)
        if events is None and use_upstox:
            events = (await issuer_actions(client, cache, [isin], days[0], days[-1])).get(isin)
        return None if events is None else [e for e in events if days[0] < e["date"] <= days[-1]]

    async def assess(listing, isin):
        venue = listing.split(":")[0]
        market_days = schedule[venue]
        # A provider may include today's partial bar on a special trading session.
        end = date.fromisoformat(next(reversed(market_days))) if market_days else (
            local.date() if local.time() >= time(15, 30) else local.date() - timedelta(days=1)
        )

        async def official(day):
            return await raw_close(client, cache, archive_gate, listing, isin, day, market_days.get(day, day))

        async with price_gate:
            prices = await public_prices(client, listing, stamp, end)
        days, gaps = completed_window(prices, market_days, stamp)
        sources = ["Yahoo Finance · split-adjusted daily closes"]
        if days and gaps and len(gaps) <= 3 and isin:
            if master.get(listing, {}).get("isin") == isin:
                async with price_gate:
                    alternate = await source(recent_upstox_closes(client, cache, history_guard, listing, isin, gaps, market_days), {})
                recovered = comparable_closes(prices, alternate, gaps)
                if recovered:
                    prices.update(recovered)
                    sources.append("Upstox daily closes for missing sessions")
                    gaps = [d for d in gaps if d not in recovered]
            if gaps:
                events = await ledger(isin, days)
                if events is not None and all(number(e.get("multiplier")) for e in events):
                    for day in gaps:
                        close = await official(day)
                        if close is not None:
                            prices[day] = close / math.prod(e["multiplier"] for e in events if day < e["date"])
                    sources.append("verified exchange closes")
        if days:
            facts = setup({d: prices.get(d) for d in days}, " · ".join(sources))
            if facts:
                return facts

        if use_upstox and isin and master.get(listing, {}).get("isin") == isin:
            bars = {listing: []}
            async with price_gate:
                await supplement_indian_bars(client, bars, stamp, [], owner, sessions=SESSIONS + 5,
                                            calendars=schedule, optional_volume=True)
            prices = {r["as_of"][:10]: r["close"] for r in bars[listing] if r["as_of"][:10] <= end.isoformat()}
            days, gaps = completed_window(prices, market_days, stamp)
            if days and not gaps:
                daily_closes = await adjust_upstox(prices, days, await ledger(isin, days), official)
                return setup(daily_closes, "Upstox daily closes · verified corporate actions")
        return {}

    async def holding(row):
        display = row["listing"]
        for listing in plans[display]:
            isin = master.get(listing, {}).get("isin") or row.get("isin")
            facts = await source(assess(listing, isin), {})
            if facts:
                if listing != display:
                    facts["technical_source"] += f" · {listing} (same ISIN)"
                return display, facts
        reason = ("No verified exchange identity" if not plans[display]
                  else "Fewer than 200 verified completed-session closes across available sources")
        return display, {"technical_reason": reason}

    tasks = [asyncio.create_task(holding(row)) for row in rows]
    try:
        if not tasks:
            return {}
        done, pending = await asyncio.wait(tasks, timeout=96)
        if pending:
            log.info("Dashboard India price refresh ended with %d listings pending", len(pending))
        return dict(task.result() for task in done)
    finally:
        if bulk_actions is not None:
            tasks.append(bulk_actions)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
