"""Public daily NSE evidence, completed Upstox candles, observed consolidated financials."""
import asyncio
import csv
import io
import json
import math
import os
from hashlib import sha256

import httpx
from datetime import datetime, timedelta
from urllib.parse import quote
from redis.exceptions import LockNotOwnedError, RedisError

from app.domains.scorecards.research import INDIA, download
from app.domains.scorecards import chart_receipts, market_archive
from app.domains.scorecards.bottom_metrics import cache_event
from app.domains.scorecards.technical_sources import archive_url, extract_archive, session_calendar, nse_actions, action_ledger, HOLIDAYS
from app.domains.zerodha.upstox_history import BASE as UPSTOX_HISTORY_URL, daily_history
from app.domains.zerodha.upstox_quotes import technical_instruments
from . import archive_calendar
from .issuer import facts, financials  # preserve published market-data entry points
from .discovery import DEFAULTS, Discovery, daily_pattern
from .strategy import finite

INDEX = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
INDEX_FALLBACK = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"
BENCH = "NSE:NIFTYBEES"


async def archive_download(client, primary, alternate):
    try:
        return await download(client, primary)
    except httpx.HTTPError:
        return await download(client, alternate)


async def venue_archive_download(client, venue, day, *, preferred_url=None, attempts=None):
    archive = archive_url(venue, day)
    if venue == "NSE":
        first, second = archive.replace("nsearchives.", "archives."), archive
        if attempts is None:
            # Keep the existing Bullpen archive transport contract; chart
            # recovery passes a receipt list and records each actual endpoint.
            return await archive_download(client, first, second), archive
    else:
        direct = market_archive.bse_bar_csv_url(day)
        first, second = (archive, direct) if preferred_url == archive else (direct, archive)
    headers = {"User-Agent": "Cred-X/1.0", "Accept": "text/csv, application/octet-stream"}

    async def fetch(url):
        receipt, started = chart_receipts.start_attempt(url)
        if attempts is not None:
            attempts.append(receipt)
        try:
            options = {"headers": headers} if venue == "BSE" else {}
            if attempts is not None:
                options["receipt"] = receipt
            payload = await download(client, url, **options)
            if venue == "BSE" and url == direct:
                header = payload.partition(b"\n")[0].removeprefix(b"\xef\xbb\xbf").rstrip(b"\r").split(b",")
                if not {b"TradDt", b"ISIN", b"OpnPric", b"HghPric", b"LwPric", b"ClsPric", b"TtlTradgVol"}.issubset(header):
                    raise ValueError("Unexpected BSE CSV response")
            elif not payload.startswith(b"PK\x03\x04"):
                raise ValueError("Unexpected exchange ZIP response")
        except (httpx.HTTPError, ValueError, asyncio.CancelledError) as exc:
            chart_receipts.end_attempt(receipt, started, error=exc)
            raise
        chart_receipts.end_attempt(receipt, started)
        return payload, url

    # Preserve the official alternate on transport/format failure, and report
    # the URL that actually returned the bytes instead of the canonical name.
    try:
        return await fetch(first)
    except (httpx.HTTPError, ValueError):
        return await fetch(second)


def issuer_action_key(isin, start, end):
    return f"bottom:issuer-actions:{isin}:{start}:{end}"


async def cached_issuer_actions(cache, isins, start, end):
    """Read only ledgers verified for the exact issuer and adjustment interval."""
    result = {}
    unique = sorted(set(isins))
    for offset in range(0, len(unique), 256):
        batch = unique[offset:offset + 256]
        raw = await cache.mget([issuer_action_key(isin, start, end) for isin in batch])
        for isin, payload in zip(batch, raw, strict=True):
            if payload is None:
                continue
            try:
                events = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if isinstance(events, list) and all(
                isinstance(event, dict) and isinstance(event.get("date"), str)
                and start < event["date"] <= end
                and "multiplier" in event and (event["multiplier"] is None or
                     (type(event["multiplier"]) in (int, float) and math.isfinite(event["multiplier"])
                      and event["multiplier"] > 0))
                for event in events
            ):
                result[isin] = events
    return result


async def issuer_actions(client, cache, isins, start, end):
    gate = asyncio.Semaphore(4)
    async def ledger(isin):
        key = issuer_action_key(isin, start, end)
        try:
            cached = await cache.get(key)
            if cached is not None:
                return isin, json.loads(cached)
            async with gate:
                response = await client.get(f"https://api.upstox.com/v2/fundamentals/{isin}/corporate-actions",
                                            headers={"Authorization":"Bearer "+os.environ["UPSTOX_ANALYTICS_TOKEN"]})
            response.raise_for_status()
            body = response.json()
            if body.get("status") != "success" or not isinstance(body.get("data"), list):
                return isin, None
            events = action_ledger(body["data"], start, end)
            await cache.set(key, json.dumps(events), ex=3600)
            return isin, events
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return isin, None
    return dict(await asyncio.gather(*(ledger(isin) for isin in set(isins))))


async def calendar(client, cache, stamp, *, sessions=None):
    local = stamp.astimezone(INDIA)
    key = "bottom:calendar:" + str(local.year)
    raw = await cache.get(key)
    try:
        cached = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        cached = None
    hit = archive_calendar.has_year(cached, local.year)
    cache_event("exchange_calendar", hit)
    if hit:
        return cached
    try:
        response = await client.get(HOLIDAYS)
        response.raise_for_status()
        events = response.json()["data"]
        if not archive_calendar.has_year(events, local.year):
            raise ValueError(f"No verified India exchange calendar for {local.year}")
    except (httpx.HTTPError, KeyError, ValueError, TypeError, TimeoutError):
        from .closing_inputs import recent_calendar

        retained = None
        if sessions is not None:
            async with sessions() as db:
                retained = await recent_calendar(db, local.date())
        events = retained or archive_calendar.reviewed_for_year(local.year)
        if events is None:
            raise
        # Recover with known exchange dates while letting the provider retry soon.
        await cache.set(key, json.dumps(events), ex=300)
        return events
    await cache.set(key, json.dumps(events), ex=86400)
    return events


async def daily(client, cache, stamp, comparison=None, discovery=None, *, durable=False, closing_inputs=None):
    """Cache each session archive across users, only read ordinary NSE shares with matching ISIN."""
    rules = Discovery.model_validate(discovery or {})
    replay = closing_inputs.replay if closing_inputs else {}
    master = (await closing_inputs.universe(lambda: technical_instruments(client)) if closing_inputs
              else await technical_instruments(client))
    day = stamp.date().isoformat()
    async def constituents(size):
        cache_key = f"bottom:universe:v1:{day}" if size==500 else f"bottom:index:{size}:{day}"
        raw = await cache.get(cache_key)
        cache_event("index_constituents", bool(raw))
        if raw:
            return json.loads(raw)
        data = await archive_download(client,INDEX.replace("500",str(size)),INDEX_FALLBACK.replace("500",str(size)))
        rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        found = {"NSE:"+r["Symbol"]:r["ISIN Code"].strip() for r in rows if r["Series"]=="EQ"}
        if len(found) < size*.9:
            raise ValueError(f"Nifty {size} constituent feed is incomplete")
        await cache.set(cache_key,json.dumps(found),ex=86400)
        return found

    async def closing_constituents(size):
        if closing_inputs:
            return await closing_inputs.discovery_input(f"close-members:{size}", lambda: constituents(size))
        return await constituents(size)

    members = await closing_constituents(500)
    universes = {500:members}
    for size in rules.indices():
        if size!=500:
            try:
                universes[size]=await closing_constituents(size)
            except (httpx.HTTPError, ValueError, KeyError):
                universes[size]=None
    def membership(key):
        listing = master.get(key,{})
        flags={f"nifty_{size}_member":(None if stocks is None else int(key in stocks and stocks[key]==listing.get("isin")))
               for size,stocks in universes.items()}
        return rules.check("universe", **flags, nse_equity=int(listing.get("series")=="EQ"),
                           isin_match=int(key in master and (key not in members or listing["isin"]==members[key])))
    keys = {k:v for k,v in members.items() if master.get(k,{}).get("isin")==v} if comparison is None else {}
    if comparison is None and (rules.minimum < 5 or rules.formulas["universe"] != DEFAULTS["universe"]):
        keys.update({k:v["isin"] for k,v in master.items() if k.startswith("NSE:") and v["series"]=="EQ"
                     and v.get("isin") and (k not in members or v["isin"] == members[k])})
    keys.update({k:master[k]["isin"] for k in [BENCH] if k in master and k.startswith("NSE:")})
    rows = {"NSE:"+r["symbol"]:r for r in (comparison or []) if r.get("exchange", "NSE") == "NSE"}
    for k, row in rows.items():
        current = master.get(k, {}).get("isin")
        row["universe"] = membership(k)
        row["identity_matches"] = bool(current and (k not in members or current == members[k])
                                       and row.get("isin") in (None, "", current))
        if row["identity_matches"]:
            keys[k] = current
            row["isin"] = current
        else:
            row["evidence_reason"] = "identity_mismatch" if current else "unverified_identity"
    async def history_calendar():
        holidays = await calendar(client, cache, stamp)
        return session_calendar(stamp.replace(hour=0, minute=0), "NSE", holidays, rules.lookback)

    sessions = (await closing_inputs.discovery_input(f"close-calendar:{rules.lookback}", history_calendar)
                if closing_inputs else await history_calendar())
    if len(sessions) != rules.lookback:
        raise ValueError("Incomplete exchange calendar")
    gate = asyncio.Semaphore(4)
    durable_days = {}
    if replay:
        async with closing_inputs.sessions() as db:
            archived = await market_archive.read_bars(
                db, "india", keys, sessions, datetime.fromisoformat(replay["finished_at"]),
            )
    elif durable:
        archived = await market_archive.read_cached(
            market_archive.read_bars, "india", keys, sessions, datetime.now(INDIA),
        )
    else:
        archived = {}
    if archived:
        for name, history in archived.items():
            for day, item in history.items():
                durable_days.setdefault(day, {})[name] = item
    async def session(day, close):
        available = durable_days.get(day, {})
        if replay or available and keys.keys() <= available.keys():
            return available
        key = "bottom:archive:v1:" + day
        payload = await cache.get(key)
        cache_event("exchange_archive", bool(payload))
        url = archive_url("NSE", day)
        if payload is None:
            async with gate:
                data = await archive_download(client, url.replace("nsearchives.", "archives."), url)
            all_keys = {k:v["isin"] for k,v in master.items() if k.startswith("NSE:")}
            records = await asyncio.to_thread(extract_archive, data, "NSE", day, close, all_keys, url)
            values = {k:{f:r[0][f] for f in ("as_of","close","high","low","volume","isin")} for k,r in records.items() if len(r)==1}
            await cache.set(key, json.dumps(values), ex=86400*35)
            return values
        return json.loads(payload)
    days = await asyncio.gather(*(session(d,c) for d,c in sessions.items()))
    start = datetime.fromisoformat(next(iter(sessions)))
    actions_key = f"bottom:actions:{start.date()}:{day}"
    async def official_actions():
        raw = await cache.get(actions_key)
        cache_event("corporate_actions", bool(raw))
        if raw is None:
            url = ("https://www.nseindia.com/api/corporates-corporateActions?index=equities"
               f"&from_date={start:%d-%m-%Y}&to_date={stamp:%d-%m-%Y}")
            raw = (await download(client, url)).decode()
            nse_actions(json.loads(raw), keys.values())
            await cache.set(actions_key, raw, ex=6*3600)
        return json.loads(raw)

    action_coverage = {}
    try:
        events = (await closing_inputs.discovery_input(f"close-actions:{start.date()}", official_actions)
                  if closing_inputs else await official_actions())
        actions = nse_actions(events, keys.values())
    except (httpx.HTTPError, ValueError):
        if replay:
            raise
        if rows:
            wanted = [keys[k] for k in rows if k in keys]
            actions = await issuer_actions(client, cache, wanted, start.date().isoformat(), day)
        else:
            wanted = set(keys.values())
            actions = await cached_issuer_actions(cache, wanted, start.date().isoformat(), day)
            if not actions:
                raise
            action_coverage = dict(corporate_action_source="cached_issuer_ledgers",
                                   verified_issuer_ledgers=len(actions), requested_issuer_ledgers=len(wanted),
                                   issuer_coverage_incomplete=len(actions) < len(wanted))
    levels = {}
    covered = 0
    prepared = {}
    rules_key = sha256(rules.model_dump_json().encode()).hexdigest()
    for k,isin in keys.items():
        bars = [d[k].copy() for d in days if k in d and d[k]["isin"]==isin]
        if k == BENCH and k not in rows:
            continue
        events = actions.get(isin)
        if events is None or any(not finite(a.get("multiplier")) or a["multiplier"] <= 0 for a in events):
            if k in rows:
                rows[k]["evidence_reason"] = "missing_corporate_actions"
            continue
        if len(bars) != rules.lookback:
            if k in rows:
                rows[k]["evidence_reason"] = "missing_daily_history"
            continue
        for b in bars:
            factor = math.prod(a["multiplier"] for a in events if b["as_of"][:10]<a["date"]<=day)
            for f in ("high","low","close"):
                b[f] /= factor
            b["volume"] = b["volume"]*factor if b["volume"] is not None else None
        covered += int(k in (rows if comparison is not None else members))
        prepared[k] = (bars, master[k]["tick"], isin, membership(k))
    patterns = await prepared_patterns(cache, rules, rules_key, prepared)
    for k, (flags, pattern) in patterns.items():
        if k in rows:
            rows[k].update(flags)
        if pattern and (k in members or k in rows or comparison is None and k != BENCH):
            levels[k] = pattern
    benchmark = days[-1].get(BENCH)
    mismatches = [k for k, isin in members.items() if k in master and master[k].get("isin") != isin]
    return levels, benchmark and benchmark["close"], dict(
        universe=len(members) if comparison is None else len(rows), covered=covered,
        identity_mismatches=mismatches, **action_coverage)


async def prepared_patterns(cache, rules, rules_key, prepared):
    """Share verified features across routes only when the adjusted window is identical."""
    keys = dict.fromkeys(prepared)
    for listing, inputs in prepared.items():
        normalized = json.dumps([listing, rules_key, inputs], sort_keys=True, separators=(",", ":"))
        keys[listing] = "bottom:features:v1:" + sha256(normalized.encode()).hexdigest()
    if not keys:
        return {}
    try:
        saved = await cache.mget(list(keys.values()))
        values = dict(zip(keys, saved, strict=True))
        can_write = True
    except (AttributeError, RedisError, TypeError, ValueError):
        values, can_write = {}, False
    out, missing = {}, {}
    for listing, inputs in prepared.items():
        try:
            cached = json.loads(values[listing]) if values.get(listing) else None
        except (ValueError, TypeError):
            cached = None
        valid = (isinstance(cached, list) and len(cached) == 2 and isinstance(cached[0], dict)
                 and (cached[1] is None or isinstance(cached[1], dict) and cached[1].get("isin") == inputs[2]))
        cache_event("verified_setup_features", valid)
        if valid:
            out[listing] = cached
        else:
            out[listing] = missing[keys[listing]] = daily_pattern(*inputs, rules)
    if missing and can_write:
        try:
            async with cache.pipeline(transaction=False) as pipe:
                for key, value in missing.items():
                    pipe.set(key, json.dumps(value, allow_nan=False), ex=7 * 86400)
                await pipe.execute()
        except (AttributeError, RedisError, TypeError, ValueError):
            pass
    return out


async def previous_session_close(client, cache, guard, instrument, session):
    key = f"bottom:benchmark-close:{instrument}:{session}"
    cached = await cache.get(key)
    if cached is not None:
        try:
            close = float(cached)
        except (ValueError, TypeError):
            close = None
        if finite(close) and close > 0:
            return close
    history = await daily_history(client, cache, guard, instrument, session, session, sessions=(session,))
    candle = history.candles.get(session)
    if candle is None:
        return None
    close = candle.values[4]
    if not finite(close) or close <= 0:
        return None
    await cache.set(key, str(close), ex=7*86400)
    return close


async def candles(client, key, stamp, guard, *, replay_at=None):
    stamp = stamp.astimezone(INDIA)
    day, cutoff = stamp.date().isoformat(), stamp.isoformat()
    cache = guard.redis
    cache_key = f"upstox:five-minute:v1:{key}:{day}"

    async def saved_bars():
        raw = await cache.get(cache_key)
        try:
            saved = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            return {}
        return {key: bar for key, bar in saved.items() if isinstance(bar, dict) and key == bar.get("end")
                and finite(bar.get("close")) and bar["close"] > 0} if isinstance(saved, dict) else {}

    def through_cutoff(bars):
        return [bars[end] for end in sorted(bars) if end <= cutoff]

    def observed_by_cutoff(bar):
        try:
            return datetime.fromisoformat(bar["received_at"]) <= replay_at
        except (KeyError, ValueError, TypeError):
            return False

    # A later bar in the cache does not repair a missing historical cutoff.
    previous = (stamp - timedelta(minutes=5)).isoformat()

    def has_window(bars):
        return cutoff in bars and (stamp.time().hour == 9 and stamp.time().minute == 20 or previous in bars)

    bars = await saved_bars()
    if replay_at:
        bars = {end: bar for end, bar in bars.items() if observed_by_cutoff(bar)}
        return through_cutoff(bars) if has_window(bars) else []
    cache_event("closed_five_minute_window", has_window(bars))
    if has_window(bars):
        return through_cutoff(bars)
    lock = cache.lock(cache_key + ":lock", timeout=20, blocking_timeout=2)
    if not await lock.acquire():
        return through_cutoff(await saved_bars())
    try:
        bars = await saved_bars()
        if has_window(bars) or not await guard.admit():
            return through_cutoff(bars)
        instrument = quote(key, safe="")
        if stamp.date() == datetime.now(INDIA).date():
            url = f"{UPSTOX_HISTORY_URL}/intraday/{instrument}/minutes/5"
        else:
            url = f"{UPSTOX_HISTORY_URL}/{instrument}/minutes/5/{day}/{day}"
        response = await client.get(url, headers={"Authorization": "Bearer " + os.environ["UPSTOX_ANALYTICS_TOKEN"]})
        if response.status_code == 429:
            await guard.backoff(response.headers.get("Retry-After"))
        response.raise_for_status()
        observed = datetime.now(INDIA)
        for values in response.json()["data"]["candles"]:
            if not isinstance(values, list) or len(values) < 6:
                continue
            t, op, hi, lo, cl, vol, *_ = values
            if not isinstance(t, str) or not all(finite(x) for x in (op, hi, lo, cl, vol)):
                continue
            try:
                start = datetime.fromisoformat(t)
            except ValueError:
                continue
            if start.tzinfo is None:
                continue
            end = start.astimezone(INDIA) + timedelta(minutes=5)
            if end.date() == stamp.date() and end <= observed and 0 < lo <= min(op, cl) <= max(op, cl) <= hi and vol > 0:
                bar = dict(end=end.isoformat(), open=op, high=hi, low=lo, close=cl)
                existing = bars.get(bar["end"], {})
                if not existing.get("received_at") or any(existing.get(field) != value for field, value in bar.items()):
                    bars[bar["end"]] = {**bar, "received_at": observed.isoformat()}
        if bars:
            await cache.set(cache_key, json.dumps(bars), ex=7 * 86400)
        return through_cutoff(bars)
    finally:
        try:
            await lock.release()
        except LockNotOwnedError:
            pass
