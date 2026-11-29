"""Fetch display evidence off the dashboard request path. Never place orders."""

import asyncio
import json
import os
from datetime import datetime, time, timedelta, timezone
from statistics import mean

import httpx
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.bottom_fishing.market import issuer_actions
from app.domains.indmoney_us import alpaca_quotes
from app.domains.scorecards.research import INDIA, NEW_YORK, supplement_indian_bars
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.zerodha import upstox_quotes
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from .distribution_reference import (
    ERRORS,
    amfi,
    fmp_valuation,
    india_issuer,
    number,
    us_classification,
    us_directory,
)
from .distribution_prices import public_prices
from .distributions import MODELS, cache_key, holdings


def setup(prices, source):
    dates = sorted(prices)[-200:]
    if len(dates) < 200 or any(number(prices[d]) is None for d in dates):
        return {}
    closes = [float(prices[d]) for d in dates]
    close, fast, slow = closes[-1], mean(closes[-50:]), mean(closes)
    if close >= fast:
        category = "Above both" if close >= slow else "Recovery"
    else:
        category = "Pullback" if close >= slow else "Below both"
    return dict(
        technical=category,
        close=close,
        sma50=fast,
        sma200=slow,
        technical_asof=dates[-1],
        technical_source=source,
    )


async def indian_technicals(client, cache, owner, username, rows, stamp):
    if not upstox_quotes.configured_for(owner, username):
        return {}
    master = await upstox_quotes.technical_instruments(client)
    eligible = {
        r["listing"]: r["isin"]
        for r in rows
        if r.get("isin") and master.get(r["listing"], {}).get("isin") == r["isin"]
    }
    bars = {k: [] for k in eligible}
    if not bars:
        return {}
    calendars = {v: session_calendar(stamp, v, [], 200) for v in {"NSE", "BSE"}}
    await supplement_indian_bars(
        client,
        bars,
        stamp,
        [],
        owner,
        sessions=200,
        calendars=calendars,
        optional_volume=True,
    )
    result = {}
    for listing, series in bars.items():
        days = list(calendars[listing.split(":")[0]])
        prices = {r["as_of"][:10]: r["close"] for r in series}
        if len(days) < 200 or not set(days) <= prices.keys():
            continue
        isin = eligible[listing]
        events = (await issuer_actions(client, cache, [isin], days[0], days[-1]))[isin]
        # Upstox's historical adjustment basis is not independently established on action dates.
        # For those series require raw official closes and apply the verified ledger once.
        if events is None or any(not e["multiplier"] for e in events):
            continue
        if events:
            from app.domains.scorecards.technical_sources import (
                archive_url,
                extract_archive,
            )
            from app.domains.scorecards.research import download
            import math

            venue = listing.split(":")[0]
            for day in days:
                if not any(day < e["date"] for e in events):
                    continue
                key = f"dist:rawclose:1:{isin}:{venue}:{day}"
                cached = await cache.get(key)
                if cached is None:
                    url = archive_url(venue, day)
                    raw = extract_archive(
                        await download(client, url),
                        venue,
                        day,
                        calendars[venue][day],
                        {listing: isin},
                        url,
                    )
                    matches = raw.get(listing, [])
                    if len(matches) != 1:
                        break
                    cached = matches[0]["close"]
                    await cache.set(key, str(cached), ex=86400 * 30)
                prices[day] = float(cached) / math.prod(
                    e["multiplier"] for e in events if e["date"] > day
                )
            else:
                result[listing] = setup(
                    prices, "Exchange closes and verified issuer action ledger"
                )
            continue
        result[listing] = setup(
            prices, "Upstox daily closes · verified action-free interval"
        )
    return result


async def us_technicals(client, owner, rows, now):
    if not alpaca_quotes.configured_for(owner):
        return {}
    reg = {
        r["instrument"]: r["vendor_symbol"]
        for r in alpaca_quotes.read_verified_listings(owner)["listings"]
    }
    result = {}
    end = now.astimezone(NEW_YORK)
    day = end.date() if end.time() >= time(16) else end.date() - timedelta(days=1)
    for r in rows:
        vendor = reg.get(r["listing"])
        if not vendor:
            continue
        params = {
            "symbols": vendor,
            "timeframe": "1Day",
            "start": (day - timedelta(days=410)).isoformat(),
            "end": (day + timedelta(days=1)).isoformat(),
            "adjustment": "split",
            "feed": "iex",
            "limit": 1000,
        }
        response = await client.get(
            "https://data.alpaca.markets/v2/stocks/bars",
            params=params,
            headers={
                "APCA-API-KEY-ID": os.environ["ALPACA_DATA_KEY_ID"],
                "APCA-API-SECRET-KEY": os.environ["ALPACA_DATA_SECRET_KEY"],
            },
        )
        if response.status_code != 200:
            continue
        bars = response.json().get("bars", {}).get(vendor, [])
        closes = {b["t"][:10]: b["c"] for b in bars if b["t"][:10] <= day.isoformat()}
        result[r["listing"]] = setup(closes, "Alpaca IEX · split-adjusted daily bars")
    return result


async def gather(owner, username, market, rows, cache, client, key):
    now = datetime.now(timezone.utc)
    today = now.astimezone(INDIA if market == "india" else NEW_YORK).date()
    india = market == "india"

    async def attempt(awaitable, fallback):
        try:
            return await awaitable
        except ERRORS:
            return fallback

    tech = asyncio.create_task(
        attempt(
            (
                indian_technicals(client, cache, owner, username, rows, now)
                if india
                else us_technicals(client, owner, rows, now)
            ),
            {},
        )
    )
    if india:
        directory, dated = await attempt(amfi(client, cache, today), ({}, None))
    else:
        directory = await attempt(us_directory(client, cache, today), {})
    gate = asyncio.Semaphore(4)

    async def classify(row):
        facts = {}
        symbol = row["symbol"]
        async with gate:
            if india:
                cap = directory.get(row["isin"])
                if cap:
                    facts.update(
                        cap=cap[0],
                        cap_asof=dated,
                        cap_source="AMFI half-year classification",
                    )
                    if cap[1] and cap[1] != "-":
                        facts.update(
                            await attempt(
                                india_issuer(client, cache, cap[1], today), {}
                            )
                        )
                elif (
                    row["listing"].startswith("NSE:")
                    and row.get("isin", "")
                    and row["isin"].startswith("INE")
                ):
                    facts.update(
                        await attempt(india_issuer(client, cache, symbol, today), {})
                    )
            else:
                venue = row["listing"].split(":")[0]
                candidates = [
                    c
                    for c in directory.get(symbol, [])
                    if venue == "US" or c["venue"] == venue
                ]
                if len(candidates) == 1:
                    facts.update(
                        us_classification(candidates[0], today),
                        listing=candidates[0]["venue"] + ":" + symbol,
                    )
                if len(candidates) == 1 or venue != "US":
                    facts.update(
                        await attempt(fmp_valuation(client, cache, symbol, today), {})
                    )
        return row["listing"], facts

    price_gate = asyncio.Semaphore(5)
    async def public_setup(row):
        listing = row["listing"]
        if not india and listing.startswith("US:"):
            matches = directory.get(row["symbol"], [])
            if len(matches) != 1:
                return listing, {}
            listing = matches[0]["venue"] + ":" + row["symbol"]
        async with price_gate:
            prices = await public_prices(client, listing, now)
            return row["listing"], setup(prices, "Yahoo Finance · split-adjusted daily closes")

    price_jobs = [asyncio.create_task(public_setup(row)) for row in rows]
    jobs = [asyncio.create_task(classify(r)) for r in rows]
    done, pending = await asyncio.wait(jobs, timeout=65) if jobs else (set(), set())
    for job in pending:
        job.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    facts = {r["listing"]: {} for r in rows}
    for job in done:
        listing, fields = job.result()
        facts[listing] = fields
    updated = datetime.now(timezone.utc).isoformat()
    await cache.set(
        key, json.dumps(dict(facts=facts, state="pending", updated_at=updated)), ex=200
    )
    try:
        technicals = await asyncio.wait_for(tech, timeout=30)
    except asyncio.TimeoutError:
        technicals = {}
    if price_jobs:
        await asyncio.wait(price_jobs, timeout=25)
    for job in price_jobs:
        if not job.done():
            job.cancel()
    for row in await asyncio.gather(*price_jobs, return_exceptions=True):
        if isinstance(row, tuple):
            listing, fields = row
            facts[listing].update(fields)
    for listing, value in technicals.items():
        if value:
            facts[listing].update(value)
    return facts


async def collect(owner, market, snapshot_id, captured_at):
    try:
        async with AsyncSessionLocal() as db:
            model = MODELS[market]
            snap = await db.scalar(
                select(model).where(model.user_id == owner, model.id == snapshot_id)
            )
            if snap is None or snap.captured_at.isoformat() != captured_at:
                return
            rows = holdings(snap, market, owner)
            username = await db.scalar(select(User.username).where(User.id == owner))
        key = cache_key(owner, market, snapshot_id, captured_at)
        async with redis_client() as cache, httpx.AsyncClient(
            timeout=8,
            follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio research"},
        ) as client:
            facts = await gather(owner, username, market, rows, cache, client, key)
            await cache.set(
                key,
                json.dumps(
                    dict(
                        facts=facts,
                        state="ready",
                        updated_at=datetime.now(timezone.utc).isoformat(),
                    ),
                    allow_nan=False,
                ),
                ex=14400 if any(facts.values()) else 600,
            )
            await cache.delete(key + ":queued")
    finally:
        await async_engine.dispose()
