"""Resolve live screen display columns independently of the five-minute scan."""
import asyncio
import json
import logging
import os
from datetime import date, datetime
from uuid import uuid4

import httpx

from app.domains.zerodha.upstox_quote_guard import QuoteGuard, RELEASE, redis_client
from . import columns, market, screen_ratios
from .issuer import issuer
from app.domains.scorecards.rebalance_filings import published

log = logging.getLogger(__name__)
CANONICAL = {name.casefold(): name for name in columns.NAMES}
HISTORY = {"Volume", "CMP by 200 DMA", *(f"Volume {span} average" for span in ("1week", "1month", "1year")),
           *(f"DMA {n}{suffix}" for n in (50, 200) for suffix in ("", " previous day"))}


def keys(row, session, history_day):
    identity = f"{row['exchange']}:{row['symbol']}:{row.get('isin') or row.get('exchange_token') or ''}"
    base = f"bottom:display:v3:{identity}"
    return f"{base}:issuer:{session}", f"{base}:history:v4:{history_day}", f"{base}:last-issuer"


async def overlay(cache, report, stamp):
    rows = report.get("rows", [])
    if not rows:
        return
    session = stamp[:10]
    day = report.get("history_day", stamp)
    lookup = [key for row in rows for key in keys(row, session, day)]
    records = await cache.mget(lookup)
    ratio_keys = [key + ":" + metric for key in lookup[::3] for metric in screen_ratios.METRICS]
    ratios = await cache.mget(ratio_keys)
    for i, row in enumerate(rows):
        financial, history, previous = [json.loads(raw) if raw else {} for raw in records[i*3:i*3+3]]
        fallback = previous if previous.get("session", "9999") <= session else {}
        observed = financial if financial.get("status") == "ready" else fallback
        values = row.setdefault("columns", {})
        for name, value in observed.get("values", {}).items():
            values.setdefault(name, value)
        values.update(history.get("values", {}))
        cmp_dma = columns.ratio(values.get("Current price"), values.get("DMA 200"))
        if cmp_dma is not None:
            values["CMP by 200 DMA"] = cmp_dma
        row["column_status"] = {name: (history if name in HISTORY else financial).get("status", "loading")
                                for name in report.get("column_names", columns.DEFAULT) if name not in values}
        for name in row["column_status"].keys() & HISTORY:
            dependency = "DMA 200" if name == "CMP by 200 DMA" else name
            row["column_status"][name] = history.get("metric_status", {}).get(dependency, "loading")
            if name == "CMP by 200 DMA" and dependency in values:
                row["column_status"][name] = "missing_price"
        pat_basis = None
        for offset, metric in enumerate(screen_ratios.METRICS):
            if metric in values or metric not in row["column_status"]:
                continue
            raw = ratios[2*i + offset]
            record = json.loads(raw) if raw else {}
            result = record.get("values", {}).get(metric)
            if result is not None and (metric != screen_ratios.PAT or not observed.get("quarter")
                                       or isinstance(record.get("quarter"), dict)
                                       or record.get("quarter") == observed["quarter"]):
                if metric == screen_ratios.PAT and isinstance(record.get("quarter"), dict):
                    pat_basis = record["quarter"]
                values[metric] = result
                row["column_status"].pop(metric)
            else:
                row["column_status"][metric] = record.get("status", "loading")
        row["issuer_observed_at"] = observed.get("observed_at")
        row["issuer_quarter"] = observed.get("quarter")
        if pat_basis:
            label = f"Prior-year PAT: {pat_basis['period']} ({pat_basis['basis']}, Screener)"
            row["issuer_quarter"] = " · ".join(filter(None, [row["issuer_quarter"], label]))


async def resolve(cache, key, fetch, *, session, last=None):
    if await cache.exists(key):
        return
    lease = key + ":lock"
    token = uuid4().hex
    if not await cache.set(lease, token, nx=True, ex=90):
        return
    try:
        if await cache.exists(key):
            return
        try:
            async with asyncio.timeout(45):
                values, quarter = await fetch()
            record = dict(values=values, quarter=quarter, session=session, status="ready",
                          observed_at=datetime.now(market.INDIA).isoformat())
        except (httpx.HTTPError, KeyError, ValueError, IndexError, TimeoutError):
            log.warning("Display lookup will retry for %s", key, exc_info=True)
            await cache.set(key, json.dumps({"status": "retry"}), ex=120)
            return
        payload = json.dumps(record, allow_nan=False)
        async with cache.pipeline(transaction=True) as pipe:
            pipe.set(key, payload, ex=3*86400)
            if last and values:
                pipe.set(last, payload, ex=30*86400)
            await pipe.execute()
    finally:
        await cache.eval(RELEASE, 1, lease, token)


def history_too_short(name, listed_on, day):
    since = published(listed_on)
    if since is None:
        return False
    age = (date.fromisoformat(day[:10]) - since.date()).days
    if name.startswith("DMA "):
        minimum = int(name.split()[1]) - 1 + int(name.endswith("previous day"))
    else:
        minimum = {"Volume 1week average": 7, "Volume 1month average": 30,
                   "Volume 1year average": 365}.get(name, 0)
    return 0 <= age < minimum


async def resolve_history(cache, key, fetch, names, listed_on, day):
    required = set(names) & HISTORY
    if "CMP by 200 DMA" in required:
        required.remove("CMP by 200 DMA")
        required.add("DMA 200")
    if not required:
        return
    raw = await cache.get(key)
    record = json.loads(raw) if raw else {}
    values = record.get("values", {})
    metric_status = record.get("metric_status", {})
    missing = required - values.keys()
    if not missing or all(metric_status.get(n) == "insufficient_history" for n in missing):
        return
    if await cache.exists(key + ":retry"):
        return
    token = uuid4().hex
    if not await cache.set(key + ":lock", token, nx=True, ex=90):
        return
    try:
        # Merge with any result committed between the first read and our lease.
        raw = await cache.get(key)
        record = json.loads(raw) if raw else {}
        values = record.get("values", {})
        metric_status = record.get("metric_status", {})
        if required <= values.keys() or await cache.exists(key + ":retry"):
            return
        try:
            async with asyncio.timeout(45):
                found, _ = await fetch()
            values.update(found)
        except (httpx.HTTPError, KeyError, ValueError, IndexError, TimeoutError):
            log.warning("Price history lookup will retry for %s", key)
        missing = required - values.keys()
        for name in missing:
            metric_status[name] = "insufficient_history" if history_too_short(name, listed_on, day) else "retry"
        record = dict(values=values, metric_status=metric_status)
        async with cache.pipeline(transaction=True) as pipe:
            pipe.set(key, json.dumps(record, allow_nan=False), ex=3*86400)
            if any(metric_status[n] == "retry" for n in missing):
                pipe.set(key + ":retry", "1", ex=120)
            await pipe.execute()
    finally:
        await cache.eval(RELEASE, 1, key + ":lock", token)


async def fill(sessions, owner):
    from . import store
    from .closing_edition import closed_market_stamp
    if await closed_market_stamp() is not None:
        return
    async with sessions() as db:
        version, _ = await store.read_settings(db, owner)
        _, names = await store.latest(db, owner, columns.PREF, columns.DEFAULT)
        _, live = await store.latest(db, owner, store.LIVE, {})
        _, review = await store.latest(db, owner, store.REVIEW, {})
    candidates = [o["state"] for o in (live, review) if o.get("version") == version
                  and (o.get("state", {}).get("original_results") or {}).get("source") == "Cred-X cloud"]
    state = max(candidates, key=lambda s: (s.get("market_as_of", ""), s["original_results"].get("at", "")), default={})
    report = state.get("original_results", {})
    if not report.get("rows") or not state.get("market_as_of"):
        return
    stamp = datetime.fromisoformat(state["market_as_of"])
    session = stamp.date().isoformat()
    gate = asyncio.Semaphore(3)
    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        guard = QuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-cloud", [])
        from .review import candle_cutoff
        try:
            _, calendar = candle_cutoff(stamp, await market.calendar(client, cache, stamp, sessions=sessions))
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError):
            log.warning("Display history calendar unavailable", exc_info=True)
            calendar = {}

        archives = {}

        async def project(row):
            async with gate:
                finance_key, price_key, last = keys(row, session, report.get("history_day", stamp.isoformat()))
                async def financials():
                    symbol = row["exchange_token"] if row["exchange"] == "BSE" else row["symbol"]
                    fields, _ = await issuer(client, cache, f"{row['exchange']}:{symbol}", isin=row["isin"])
                    values = {CANONICAL[k.casefold()]: v for k, v in fields.get("display", {}).items()
                              if k.casefold() in CANONICAL and k != "Current price"}
                    return values, fields.get("quarter")

                async def prices():
                    if not calendar:
                        raise ValueError("Session calendar unavailable")
                    instrument = f"{row['exchange']}_EQ|{row['isin']}"
                    from .query_evidence import exchange_close
                    day = max(d for d, close in calendar.items() if close and datetime.fromisoformat(close) <= stamp)
                    venue = row["exchange"]
                    if venue not in archives:
                        archives[venue] = asyncio.create_task(exchange_close(client, cache, venue, day))
                    official = (await asyncio.shield(archives[venue])).get(instrument)
                    values = await columns.price_facts(client, cache, guard, instrument, stamp, calendar,
                                                       row.get("session_volume"),
                                                       official_close=dict(official, day=day) if official else None)
                    if not values:
                        raise ValueError("Price history unavailable")
                    return values, None

                async def named_ratio(metric):
                    async def fetch():
                        symbol = row["exchange_token"] if row["exchange"] == "BSE" else row["symbol"]
                        fields, _ = await issuer(client, cache, f"{row['exchange']}:{symbol}", isin=row["isin"])
                        direct = fields.get("display", {}).get(metric)
                        if direct is not None:
                            return {metric: direct}, fields.get("quarter")
                        return await screen_ratios.lookup(client, cache, fields, metric, session)
                    await resolve(cache, finance_key + ":" + metric, fetch, session=session)

                await asyncio.gather(resolve(cache, finance_key, financials, session=session, last=last),
                                     resolve_history(cache, price_key, prices, names, row.get("listed_on"),
                                                     report.get("history_day", session)))
                for metric in screen_ratios.METRICS:
                    await named_ratio(metric)

        await asyncio.gather(*(project(row) for row in report["rows"]))


async def serve(sessions):
    from .worker import owners
    while True:
        try:
            if os.getenv("UPSTOX_ANALYTICS_TOKEN"):
                for owner in await owners(sessions):
                    await fill(sessions, owner)
        except Exception:
            log.exception("BFS display refresh interrupted")
        await asyncio.sleep(20)
