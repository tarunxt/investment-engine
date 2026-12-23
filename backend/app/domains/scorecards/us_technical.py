"""Verified US candle inputs and a five-candle Technical score fallback."""
import asyncio
import math
import os
import re
from datetime import datetime, time, timedelta
from statistics import mean

import httpx

from app.domains.indmoney_us import alpaca_quotes
from . import storage
from .bottom_us import history
from .research import NEW_YORK, bar
from .scoring import favorable
from .signals import daily_series
from .universe import digest
from .us_market_sessions import session_schedule

WINDOW = 5
ALPACA_BARS = "https://data.alpaca.markets/v2/stocks/bars"
LOOKUP_ERRORS = (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, OSError, OverflowError)
RULE_BATCH_TIMEOUT = 20
RULE_PAGE_LIMIT = 10_000


async def alpaca_history(client, owner, listings, cutoff, closes, *, feed="iex", identities=None,
                         discover_verified=False, telemetry=None, data_available_at=None, verified_roster=None):
    if not alpaca_quotes.configured_for(owner):
        return {}
    first, last = min(closes), max(closes)
    end = (last + timedelta(days=1)).isoformat()
    if feed == "sip":
        # SIP publication can lag the close. A recovery can check later while
        # the original close and candle schedule continue to bound the prices.
        delayed = (data_available_at or cutoff) - timedelta(minutes=16)
        if delayed < closes[last]:
            return {}
        end = min(delayed, datetime.combine(last + timedelta(days=1), time.min, NEW_YORK)).isoformat()
    manifest = alpaca_quotes.read_verified_listings(owner)["listings"]
    if discover_verified:
        try:
            if verified_roster is not None:
                manifest = list(alpaca_quotes.frozen_rule_listings(owner, listings, verified_roster).values())
                if telemetry is not None:
                    telemetry["frozen_vendor_mapping_count"] = len(manifest)
            else:
                async with asyncio.timeout(5):
                    manifest = list((await alpaca_quotes.resolve_display_listings(owner, listings)).values())
        except (TimeoutError, *LOOKUP_ERRORS) as exc:
            if telemetry is not None:
                from .us_market import source_failure

                source_failure(telemetry, "alpaca_listing_directory", exc)
    if feed == "sip" or discover_verified:
        from app.domains.runs.final_us_positions import resolve_listing

        manifest = [
            row for row in manifest
            if resolve_listing(tuple(row["instrument"].split(":", 1)), [row])[1]
            == (identities or {}).get(row["instrument"])
        ]
    verified = {r["instrument"]: r["vendor_symbol"] for r in manifest}
    if feed == "iex":
        from .us_market import BENCHMARK

        # SPY is the fixed market benchmark even if the portfolio does not hold it.
        verified.setdefault(BENCHMARK, "SPY")
    symbols = {verified[key]: key for key in listings if key in verified}
    if not symbols:
        return {}
    headers = {"APCA-API-KEY-ID": os.environ["ALPACA_DATA_KEY_ID"], "APCA-API-SECRET-KEY": os.environ["ALPACA_DATA_SECRET_KEY"]}
    page_limit = RULE_PAGE_LIMIT if discover_verified else 1000
    results = {}

    async def batch(vendors):
        params = {
            "symbols": ",".join(vendors), "timeframe": "1Day", "feed": feed, "currency": "USD",
            "adjustment": "split", "asof": last.isoformat(), "start": first.isoformat(),
            "end": end, "limit": page_limit,
        }
        observed, duplicates, tokens = {}, set(), set()
        try:
            # The caller's fallback has its own deadline. Finish here first so
            # a slow later page cannot discard earlier verified observations.
            async with asyncio.timeout(7):
                for _ in range(4):
                    response = await client.get(ALPACA_BARS, params=params, headers=headers)
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload.get("bars"), dict):
                        break
                    for vendor, candles in payload["bars"].items():
                        if vendor not in vendors or not isinstance(candles, list):
                            continue
                        dated = observed.setdefault(vendor, {})
                        for candle in candles:
                            try:
                                stamp = datetime.fromisoformat(candle["t"])
                            except (KeyError, TypeError, ValueError):
                                continue
                            if stamp.utcoffset() is None:
                                continue
                            day = stamp.astimezone(NEW_YORK).date()
                            if day not in closes:
                                continue
                            if day in dated:
                                duplicates.add(vendor)
                                break
                            dated[day] = bar(day, NEW_YORK, [candle.get(k) for k in "ohlcv"], ALPACA_BARS, cutoff,
                                             close_at=closes[day].isoformat())
                    token = payload.get("next_page_token")
                    if not isinstance(token, str) or not token or token in tokens:
                        break
                    tokens.add(token)
                    params = {**params, "page_token": token}
        except (TimeoutError, *LOOKUP_ERRORS) as exc:
            if telemetry is not None:
                from .us_market import source_failure

                source_failure(telemetry, f"alpaca_{feed}", exc)
        finally:
            # Retain verified pages even if the overall batch deadline cancels
            # a request while its next page is in flight.
            results.update({symbols[vendor]: dates for vendor, dates in observed.items() if vendor not in duplicates})

    vendors = sorted(symbols)
    size = min(40, max(1, page_limit // len(closes)))
    groups = [vendors[i:i+size] for i in range(0, len(vendors), size)]
    if discover_verified:
        from .us_market import source_results

        gate = asyncio.Semaphore(6)

        async def read(group):
            async with gate:
                return await batch(group)

        tasks = {i: asyncio.create_task(read(group)) for i, group in enumerate(groups)}
        await source_results(tasks, timeout=RULE_BATCH_TIMEOUT)
    else:
        await asyncio.gather(*(batch(group) for group in groups))
    return results


def available_window(rows, sessions, cutoff):
    missing = [day.isoformat() for day in sessions if not rows.get(day)]
    if missing:
        return [], "Missing verified US candles for " + ", ".join(missing)
    bars, reason = daily_series([rows[d] for d in sessions], cutoff.isoformat())
    return (bars, None) if len(bars) == WINDOW else ([], reason or "US candle prices or volume could not be verified")


async def collect(manifest, requested=None):
    cutoff = datetime.fromisoformat(manifest["as_of"])
    keys = [r["listing"] for r in manifest["stocks"] if requested is None or r["listing"] in requested]
    candles = {key: [] for key in keys}
    schedule = await asyncio.to_thread(session_schedule, cutoff.astimezone(NEW_YORK).date())
    closes = dict([(day, close) for day, close in schedule if close <= cutoff][-WINDOW:])
    sessions = list(closes)
    reasons = {}
    async with httpx.AsyncClient(timeout=4.5, follow_redirects=False, headers={"User-Agent":"Mozilla/5.0"}) as client:
        if len(sessions) != WINDOW:
            reasons = dict.fromkeys(keys, "Five completed US exchange sessions could not be confirmed")
        else:
            gate = asyncio.Semaphore(10)

            async def read(key):
                if not re.fullmatch(r"(?:NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN):[A-Z0-9.-]{1,24}", key):
                    return [], "Exact US venue or ticker could not be verified"
                async with gate:
                    rows = await history(client, key, cutoff, sessions, window_size=WINDOW, closes=closes)
                return available_window(rows, sessions, cutoff)

            tasks = {asyncio.create_task(read(key)): key for key in keys}
            if tasks:
                try:
                    done, _ = await asyncio.wait(tasks, timeout=22)
                    for job, key in tasks.items():
                        if job in done:
                            candles[key], reasons[key] = job.result()
                        else:
                            reasons[key] = "US candle source timed out"
                finally:
                    for job in tasks:
                        if not job.done():
                            job.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            missing = [key for key in keys if not candles[key]]
            if missing:
                for key, rows in (await alpaca_history(client, manifest["owner_id"], missing, cutoff, closes)).items():
                    recovered, _ = available_window(rows, sessions, cutoff)
                    if recovered:
                        candles[key], reasons[key] = recovered, None
    return {"us_technical_version": 1, "listings": candles, "gaps": {k: v for k, v in reasons.items() if v},
            "notices": sorted(set(v for v in reasons.values() if v)), "sessions": [day.isoformat() for day in sessions]}


def candle_trend(candles):
    """Rate the net move in average true ranges on the existing -3 to +3 scale."""
    previous = candles[0]["open"]
    ranges = []
    for candle in candles:
        ranges.append(max(candle["high"] - candle["low"], abs(candle["high"] - previous), abs(candle["low"] - previous)))
        previous = candle["close"]
    move = previous - candles[0]["open"]
    typical = mean(ranges)
    trend = min(3, math.floor(abs(move) / typical + .5)) if typical else 0
    return (-trend if move < 0 else trend), move, typical


def output(manifest, packet, result=None, *, previous=None):
    result = result or {"errors": [], "job_ids": [], "model_tables": [], "recovered_pairs": []}
    models = {r["listing"]: r for r in result.get("rows", [])}
    carried = {r["listing"]: r for r in (previous or {}).get("rows", []) if r.get("score") is not None}
    rows, gaps = [], {}
    for stock in manifest["stocks"]:
        key = stock["listing"]
        if key in carried:
            rows.append(carried[key])
            continue
        model = models.get(key, {})
        candles = packet["listings"].get(key, [])
        if len(candles) != WINDOW:
            reason = packet["gaps"].get(key, "Missing verified US daily candles")
            gaps.setdefault(reason, []).append(key)
            rows.append({**model, "listing": key, "score": None, "coverage": "Unassessed", "reason": reason,
                         "raw_rows": model.get("raw_rows", [])})
            continue
        trend, move, scale = candle_trend(candles)
        signed = model.get("signed_terms", {})
        rule_based = signed.get("candles") is None
        chosen = trend if rule_based else signed["candles"]
        rows.append({**model, "listing": key, "score": favorable(chosen), "coverage": "Complete",
                     "terms": {**model.get("terms", {}), "candles": favorable(chosen)},
                     "signed_terms": {**signed, "candles": chosen}, "raw_rows": model.get("raw_rows", []),
                     "reason": "Five-candle rule applied" if rule_based else "Model trend supported by five verified candles",
                     "us_candle_evidence": {"candles": candles, "rule_based": rule_based, "move": move, "average_true_range": scale}})
    scored = sum(r["score"] is not None for r in rows)
    reviewed = sum(bool(r.get("raw_rows")) for r in rows)
    return {**result, "rows": rows, "scored": scored, "us_technical_version": 1, "us_sessions": packet["sessions"],
            "as_of": manifest["as_of"],
            "status": "completed" if scored == len(rows) else "partial" if scored else "unassessed",
            "technical_counts": {"expected": len(rows), "complete": scored, "provisional": 0,
                                 "insufficient": len(rows) - scored, "commentary": reviewed, "evidence_gaps": gaps}}


def save(attempt, manifest, packet, *, previous=None):
    result = {**output(manifest, packet, previous=previous), "id": attempt.id, "revision_id": attempt.data["revision_id"],
              "card": "technical", "jobs": 0, "completed": 0, "attempt_cost_inr": 0,
              "as_of": manifest["as_of"], "research_notices": packet["notices"], "source_hashes": {}}
    attempt.row.status = result["status"]
    attempt.row.summary_json = {**attempt.data, "data_recovery": True, "result": result}
    return result


async def recover(db, original, revision, owner):
    previous = original.result_json
    missing = {row["listing"] for row in previous["rows"] if row.get("score") is None}
    if not missing:
        return previous
    manifest, revision_id = revision.manifest, revision.id
    original_id, workflow_id, run_id = original.id, original.row.workflow_id, original.row.run_id
    await db.commit()
    packet = await collect(manifest, missing)
    fresh = output(manifest, packet, previous=previous)
    if fresh["rows"] == previous["rows"]:
        return previous
    identity = f"technical/us-recovery/{original_id}/{digest(fresh['rows'])}"
    await storage.lookup(db, owner, "indmoney_us", "revision", revision_id, lock=True)
    found = await storage.by_key(db, "attempt", identity, workflow_id=workflow_id, revision_id=revision_id)
    if found:
        await db.commit()
        return found.result_json
    attempt = await storage.append(db, workflow_id, "attempt", identity,
                                   {"card": "technical", "settings": {"targets": [], "assignments": [], "research": packet},
                                    "recovered_from": original_id}, revision_id=revision_id)
    attempt.row.run_id = run_id
    result = save(attempt, manifest, packet, previous=previous)
    await db.commit()
    return result
