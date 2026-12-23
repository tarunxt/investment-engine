"""Fetch market evidence on the dashboard's background worker."""

import asyncio
import json
import logging
import os
from datetime import datetime, time, timedelta, timezone

import httpx
from redis.exceptions import RedisError
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.indmoney_us import alpaca_quotes
from app.domains.scorecards.research import INDIA, NEW_YORK
from app.domains.zerodha.upstox_quote_guard import RELEASE, redis_client
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from .distribution_cache import TTL, holding_key, merge_recent, recent_facts, remembered, save_us_prices
from .distribution_india import indian_technicals
from .distribution_prices import public_chart, setup
from .distribution_reference import ERRORS, amfi, fmp_valuation, india_issuer, us_classification, us_directory, us_ticker
from .distribution_us import SecPeers
from .distributions import MODELS, cache_key, holdings
from .distribution_details import decode, materialize_details
from .pnl_estimates import save_closing_estimates

log = logging.getLogger(__name__)


async def source(name, operation, fallback, timeout):
    try:
        return await asyncio.wait_for(operation, timeout=timeout)
    except ERRORS + (EOFError, RuntimeError) as exc:
        log.info("Dashboard source %s could not refresh (%s)", name, type(exc).__name__)
        return fallback


async def collect_rows(name, rows, read, facts, timeout):
    jobs = {asyncio.create_task(read(row)): row["listing"] for row in rows}
    if not jobs:
        return
    try:
        done, _ = await asyncio.wait(jobs, timeout=timeout)
        for job in done:
            error = job.exception()
            if error is None:
                facts[jobs[job]].update(job.result())
            else:
                log.warning("Dashboard %s could not refresh a listing (%s)", name, type(error).__name__)
        if len(done) < len(jobs):
            log.info("Dashboard %s reached its refresh budget with %d listings pending", name, len(jobs) - len(done))
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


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


async def india_reference(client, cache, rows, facts, today):
    directory, dated = await source("AMFI", amfi(client, cache, today), ({}, None), 25)
    gate = asyncio.Semaphore(4)

    async def classify(row):
        cap = directory.get(row["isin"])
        symbol = cap[1] if cap else row["symbol"] if (
            row["listing"].startswith("NSE:") and (row.get("isin") or "").startswith("INE")
        ) else None
        if cap:
            facts[row["listing"]].update(cap=cap[0], cap_asof=dated, cap_source="AMFI half-year classification")
        if not symbol or symbol == "-":
            return {}
        async with gate:
            return await source("Screener", india_issuer(client, cache, symbol, today), {}, 40)

    await collect_rows("India issuer facts", rows, classify, facts, timeout=67)


async def us_reference(client, cache, rows, facts, today, directory):
    gate = asyncio.Semaphore(6)
    matches = {}
    for row in rows:
        listing, symbol = row["listing"], row["symbol"]
        venue = listing.split(":")[0]
        candidates = [c for c in directory.get(us_ticker(symbol), []) if venue == "US" or c["venue"] == venue]
        if len(candidates) == 1:
            matches[listing] = candidates[0]
            facts[listing].update(us_classification(candidates[0], today), listing=candidates[0]["venue"] + ":" + symbol)
        facts[listing]["valuation_reason"] = "Peer sources did not respond within the refresh window" if listing in matches else (
            "No unique US exchange listing in the market-cap directory"
        )

    async with SecPeers(client, cache, today, directory) as sec:
        async def classify(row):
            match = matches.get(row["listing"])
            async with gate:
                primary = await source("SEC peer valuations", sec.valuation(match), {}, 90) if match else {}
                if primary.get("valuation"):
                    return primary
                if os.getenv("FMP_API_KEY") and (match or not row["listing"].startswith("US:")):
                    alternate = await source("FMP valuations", fmp_valuation(client, cache, row["symbol"], today), {}, 8)
                    if alternate.get("valuation"):
                        return alternate
                return primary or ({"valuation_reason": "Public filing or comparable peer data unavailable"} if match else {})

        await collect_rows("US peer valuations", rows, classify, facts, timeout=108)


async def us_price_history(client, cache, owner, rows, now, directory, facts, snapshot):
    alpaca = asyncio.create_task(source("Alpaca bars", us_technicals(client, owner, rows, now), {}, 35))
    gate = asyncio.Semaphore(5)
    marks, closes = {}, {}

    async def get(row):
        listing = row["listing"]
        if listing.startswith("US:"):
            matches = directory.get(us_ticker(row["symbol"]), [])
            if len(matches) != 1:
                return {}
            listing = matches[0]["venue"] + ":" + row["symbol"]
        history = []
        async with gate:
            prices, mark = await public_chart(client, listing, now, include_us_price=True, closing_history=history)
        if history:
            closes[row["listing"]] = history[0]
        if mark:
            marks[row["listing"]] = mark
        return setup(prices, "Yahoo Finance · split-adjusted daily closes")

    try:
        await collect_rows("US price history", rows, get, facts, timeout=40)
        try:
            async with AsyncSessionLocal.begin() as db:
                await save_closing_estimates(db, owner, snapshot, closes, now)
        except Exception:
            log.exception("Dashboard could not save US closing estimates")
        if marks:
            try:
                await save_us_prices(cache, owner, rows, marks)
            except (RedisError, OSError, RuntimeError):
                log.info("Dashboard could not save the latest US prices")
        for listing, value in (await alpaca).items():
            if value:
                facts[listing].update(value)
    finally:
        if not alpaca.done():
            alpaca.cancel()
            await asyncio.gather(alpaca, return_exceptions=True)


async def gather(owner, username, market, rows, cache, client, snapshot):
    now = datetime.now(timezone.utc)
    zone = INDIA if market == "india" else NEW_YORK
    today = now.astimezone(zone).date()
    facts = {r["listing"]: {} for r in rows}
    if market == "india":
        _, technicals = await asyncio.gather(
            india_reference(client, cache, rows, facts, today),
            source("India price history", indian_technicals(client, cache, owner, username, rows, now), {}, 110),
        )
        for listing, values in technicals.items():
            facts[listing].update(values)
    else:
        directory = await source("Nasdaq listings", us_directory(client, cache, today), {}, 22)
        await asyncio.gather(
            us_reference(client, cache, rows, facts, today, directory),
            us_price_history(client, cache, owner, rows, now, directory, facts, snapshot),
        )
    return facts


async def collect(owner, market, snapshot_id, captured_at, *, token=None, details_only=False):
    key = cache_key(owner, market, snapshot_id, captured_at)
    try:
        async with redis_client() as cache:
            try:
                if token is not None and await cache.get(key + ":queued") != token:
                    return
                # A legacy task may still be in flight during rollout. Keep its
                # original receipt semantics but don't clear another task's lease.
                if token is None:
                    legacy = await cache.get(key + ":queued")
                    if legacy not in ("1", None):
                        return
                    token = legacy
                await cache.expire(key + ":queued", 240)
                async with AsyncSessionLocal() as db:
                    model = MODELS[market]
                    snap = await db.scalar(select(model).where(model.user_id == owner, model.id == snapshot_id))
                    if snap is None or snap.captured_at.isoformat() != captured_at:
                        return
                    username = await db.scalar(select(User.username).where(User.id == owner, User.is_active.is_(True)))
                    if username is None:
                        return
                    rows = holdings(snap, market, owner)
                today = datetime.now(INDIA if market == "india" else NEW_YORK).date()
                saved = decode(await cache.get(key))
                last_known = await remembered(cache, owner, market, rows, today)
                existing_facts = saved.get("facts", last_known)
                # Materialization happens before any provider requests. Subsequent
                # GETs never parse historical stages even on a cold snapshot.
                await materialize_details(cache, key, owner, market, snap, rows, existing_facts)
                if details_only or saved or not rows:
                    return
                async with httpx.AsyncClient(timeout=8, follow_redirects=False,
                        headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio research (https://cred-x.in)"}) as client:
                    fresh = await gather(owner, username, market, rows, cache, client, snap)
                facts = {listing: merge_recent(last_known.get(listing, {}), values, today)
                         for listing, values in fresh.items()}
                needs_retry = any(not values.get("technical") or not values.get("valuation") or
                                  not values.get("cap") or not values.get("industry") for values in fresh.values())
                async with cache.pipeline(transaction=True) as pipe:
                    for row in rows:
                        portable = recent_facts(facts[row["listing"]], today)
                        if portable:
                            pipe.set(holding_key(owner, market, row), json.dumps(portable, allow_nan=False), ex=TTL)
                    pipe.set(key, json.dumps(dict(facts=facts, state="ready", updated_at=datetime.now(timezone.utc).isoformat()),
                                             allow_nan=False), ex=600 if needs_retry else 14400)
                    await pipe.execute()
                # US directory resolution can change the exact listing used to
                # retrieve action tags; refresh details only when this occurs.
                if any(facts.get(row["listing"], {}).get("listing") !=
                       existing_facts.get(row["listing"], {}).get("listing") for row in rows):
                    await materialize_details(cache, key, owner, market, snap, rows, facts, force=True)
                log.info("Dashboard %s evidence refreshed: %d/%d valuations, %d/%d technical setups", market,
                         sum(bool(row.get("valuation")) for row in facts.values()), len(rows),
                         sum(bool(row.get("technical")) for row in facts.values()), len(rows))
            finally:
                if token is not None:
                    await cache.eval(RELEASE, 1, key + ":queued", token)
    finally:
        await async_engine.dispose()
