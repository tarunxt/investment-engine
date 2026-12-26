"""Venue-session archives and point-in-time source reconciliation for Technical v3."""
import asyncio
import base64
import csv
import io
import json
import logging
import os
import re
import zipfile
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from statistics import mean

import httpx
from redis.exceptions import RedisError

from . import market_archive
from .rebalance_identity import SIEMENS_ALIAS, SIEMENS_IDENTITY, SIEMENS_SHORT_ALIAS, SWING_IDENTITIES, documented_alias
from .research import INDIA, bar, download, supplement_indian_bars
from .technical_v3 import BENCHMARK, calculate, normalise
from .universe import digest
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import (
    MASTER_TTL,
    equity_analysis_configured_for,
    technical_instruments,
    technical_instruments_observed_at,
)

log = logging.getLogger(__name__)
HOLIDAYS = "https://api.upstox.com/v2/market/holidays"
NSE_ACTION_PAGE = "https://www.nseindia.in/companies-listing/corporate-filings-actions"
MASTER = market_archive.INDIA_MASTER
ERRORS = (httpx.HTTPError, ValueError, OSError, KeyError, TypeError, EOFError, RuntimeError, RedisError, zipfile.BadZipFile)
# Published 2026 Indian cash-equity calendar, including the Budget and Muhurat sessions.
CLOSED_2026 = set("01-15 01-26 03-03 03-26 03-31 04-03 04-14 05-01 05-28 06-26 09-14 10-02 10-20 11-10 11-24 12-25".split())
SPECIAL_2026 = {"02-01":time(15,30), "11-08":time(15,35)}
CALENDAR_HISTORY_TTL = 86400 * 800


def verified_calendar_events(events):
    """Retain dated NSE/BSE session overrides from the published provider calendar."""
    result = {}
    for event in events if isinstance(events, list) else ():
        if not isinstance(event, dict):
            continue
        day = event.get("date")
        try:
            if date.fromisoformat(day).isoformat() != day:
                continue
        except (TypeError, ValueError):
            continue
        reported_closed, reported_open = event.get("closed_exchanges"), event.get("open_exchanges")
        closed = ([venue for venue in reported_closed if venue in ("NSE", "BSE")]
                  if isinstance(reported_closed, (tuple, list)) else [])
        opened = []
        for entry in reported_open if isinstance(reported_open, (tuple, list)) else ():
            if not isinstance(entry, dict) or entry.get("exchange") not in ("NSE", "BSE"):
                continue
            try:
                end_time = float(entry["end_time"])
                close = datetime.fromtimestamp(end_time / 1000, INDIA)
            except (KeyError, TypeError, OSError, OverflowError, ValueError):
                continue
            if close.date().isoformat() == day:
                opened.append({"exchange": entry["exchange"], "end_time": int(end_time)})
        if closed or opened:
            result[day] = {"date": day, "closed_exchanges": closed, "open_exchanges": opened}
    return result



async def read_verified_calendar_events(cutoff, *, sessions=180, future_days=40, db=None,
                                        known_at=None, first_day=None, use_cache=True):
    """Read the published annual calendars without fetching a provider.

    The existing closing archive has reviewed and timestamped calendar
    receipts. Live review can also use the Tech3 annual cache; historical
    replay cannot borrow a cache publication without an observation timestamp.
    Missing coverage remains a visible, fail-closed condition.
    """
    local = cutoff.astimezone(INDIA)
    first = first_day or local.date() - timedelta(days=max(105, sessions * 2))
    last = local.date() + timedelta(days=future_days)
    years = set(range(first.year, last.year + 1))
    reviewed = {}
    if db is not None:
        from app.domains.bottom_fishing import archive_calendar
        reviewed.update(archive_calendar.reviewed_events())
    redis = None
    if use_cache:
        try:
            redis = redis_client()
        except RuntimeError:
            log.warning("Verified India calendar cache client unavailable")

    async def year_events(year):
        try:
            raw = await asyncio.wait_for(redis.get(f"tech3:calendar-year:v1:{year}"), timeout=2)
            values = verified_calendar_events(json.loads(raw)) if raw else {}
        except (RedisError, ValueError, TypeError, OSError, TimeoutError):
            log.warning("Verified India calendar cache read unavailable for %s", year)
            return {}
        return {day: event for day, event in values.items() if day.startswith(f"{year}-")}

    cached = {}
    if redis is not None:
        for annual in await asyncio.gather(*(year_events(year) for year in sorted(years))):
            cached.update(annual)
    covered = {date.fromisoformat(day).year for day in reviewed.keys() | cached.keys()} | {2026}
    durable = {}
    if db is not None and years - covered:
        # Retain the archive's same exact observed-at boundary. Unlike a
        # mutable Redis key this is usable in a retrospective outcome read.
        as_of = known_at or cutoff
        durable = await archive_calendar.observed_events(db, local.date(), as_of, first)
    merged = {**reviewed, **durable, **cached}
    return [event for day, event in sorted(merged.items()) if date.fromisoformat(day).year in years]


def session_calendar(cutoff, venue, holidays, sessions=60):
    local=cutoff.astimezone(INDIA)
    by_date = verified_calendar_events(holidays)
    # A verified Indian exchange calendar establishes the year for both venues.
    # Closures and special opening hours still apply only to their named venue.
    years = {day[:4] for day in by_date}
    schedule={}
    for offset in range(max(105, sessions * 2),-1,-1):
        day=local.date()-timedelta(days=offset)
        if day.year!=2026 and str(day.year) not in years:
            schedule.clear()
            continue
        md=day.strftime("%m-%d")
        regular=day.weekday()<5 and (day.year!=2026 or md not in CLOSED_2026)
        close=time(15,30) if regular else None
        if day.year==2026 and md in SPECIAL_2026:
            close=SPECIAL_2026[md]
        event=by_date.get(day.isoformat(),{})
        closed = event.get("closed_exchanges")
        if isinstance(closed, (tuple, list)) and venue in closed:
            close=None
        opened = event.get("open_exchanges")
        for item in opened if isinstance(opened, (tuple, list)) else ():
            if not isinstance(item, dict) or item.get("exchange") != venue:
                continue
            try:
                ends_at = datetime.fromtimestamp(float(item["end_time"]) / 1000, INDIA)
            except (ValueError, KeyError, OSError, TypeError, OverflowError):
                continue
            if ends_at.date() == day:
                close = ends_at.time()
        if close:
            end=datetime.combine(day,close,INDIA)
            if end<=local:
                schedule[day.isoformat()]=end.isoformat()
    return dict(list(schedule.items())[-sessions:])


# Legacy Swing exports used the escaped ticker M_M. The NSE filing identifies the
# ordinary equity share class; a current, matching same-venue master is required.
FILING = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_180552_30072026161119_iXBRL_WEB.html"
VERIFIED_ALIASES = {"NSE:M_M": ("NSE:M&M", "INE101A01026", FILING), SIEMENS_ALIAS: SIEMENS_IDENTITY, **SWING_IDENTITIES}


def resolve_aliases(keys, master, stocks=()):
    identity = {s["listing"]: s for s in stocks}
    aliases={}
    for key in keys:
        if (key == SIEMENS_ALIAS or key in SWING_IDENTITIES) and not documented_alias(identity.get(key, {"listing": key}), master):
            continue
        if key not in VERIFIED_ALIASES:
            continue
        target,isin,_=VERIFIED_ALIASES[key]
        if master.get(target,{}).get("isin")==isin and (key not in master or master[key]["isin"]==isin):
            aliases[key]=target
    return aliases


def alias_ledger(raw, target, verified):
    return {**verified, "listing":raw, "canonical_listing":target, "identity_source":VERIFIED_ALIASES[raw][2],
            "input_hash":digest([verified["input_hash"], raw, target, VERIFIED_ALIASES[raw]])}


def eligible_vintage(row,cutoff):
    stamp=row.get("published_at") or row.get("received_at")
    try:
        observed=datetime.fromisoformat(stamp)
        return observed.tzinfo is not None and observed<=cutoff
    except (ValueError, TypeError):
        return False


def dated_bars(rows):
    """Discard malformed cached records before indexing them by session."""
    if not isinstance(rows, (list, tuple)):
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != "daily_bar" or not row.get("url"):
            continue
        try:
            stamp = datetime.fromisoformat(row["as_of"])
        except (KeyError, ValueError, TypeError):
            continue
        if stamp.tzinfo is not None:
            result.append(row)
    return result


archive_url = market_archive.india_bar_url


def extract_archive(data, venue, day, close, wanted, url, *, nse_series=("EQ",), diagnostics=None):
    found={}
    by_isin={}
    if isinstance(wanted,dict):
        for listing,isin in wanted.items():
            if isin:
                by_isin.setdefault(isin,[]).append(listing)
    wanted_keys=set(wanted)
    with ExitStack() as stack:
        if venue == "BSE" and url == market_archive.bse_bar_csv_url(day):
            stream = io.BytesIO(data)
        else:
            archive = stack.enter_context(zipfile.ZipFile(io.BytesIO(data)))
            files = [f for f in archive.infolist() if f.filename.lower().endswith(".csv") and f.file_size <= 16_000_000]
            if len(files) != 1:
                raise ValueError("Unexpected exchange archive")
            stream = stack.enter_context(archive.open(files[0]))
        text = stack.enter_context(io.TextIOWrapper(stream, encoding="utf-8-sig"))
        reader = csv.DictReader(text)
        if diagnostics is not None:
            required = {"TradDt", "ISIN", "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"}
            if venue == "NSE":
                required.add("SctySrs")
            if not required.issubset(reader.fieldnames or ()) or not (
                    {"TckrSymb", "FinInstrmId"} & set(reader.fieldnames or ())):
                raise ValueError("Unexpected exchange archive columns")
            diagnostics.update(session_rows=0, reasons={})
        for row in reader:
            if diagnostics is not None and row.get("TradDt") == day:
                diagnostics["session_rows"] += 1
                symbol_matches = {f"{venue}:{symbol}" for symbol in (row.get("TckrSymb"), row.get("FinInstrmId"))} & wanted_keys
                for key in symbol_matches:
                    if isinstance(wanted, dict) and wanted.get(key) != row.get("ISIN"):
                        diagnostics["reasons"][key] = "isin_mismatch"
                    elif venue == "NSE" and row.get("SctySrs") not in nse_series:
                        diagnostics["reasons"][key] = "unsupported_series"
            if row.get("TradDt") != day or (venue == "NSE" and row.get("SctySrs") not in nse_series):
                continue
            matches={f"{venue}:{symbol}" for symbol in (row.get("TckrSymb"),row.get("FinInstrmId"))} & wanted_keys
            aliases=by_isin.get(row.get("ISIN"),[])
            if len(aliases)==1:
                matches.add(aliases[0])
            for key in matches:
                if isinstance(wanted, dict) and wanted.get(key) and wanted[key] != row.get("ISIN"):
                    continue
                values=[row.get(k) for k in ("OpnPric","HghPric","LwPric","ClsPric","TtlTradgVol")]
                item=bar(date.fromisoformat(day),INDIA,values,url,datetime.max.replace(tzinfo=timezone.utc),optional_volume=True)
                if item:
                    item.update(as_of=close,isin=row.get("ISIN"),basis="venue-raw")
                    found.setdefault(key,[]).append(item)
                elif diagnostics is not None:
                    diagnostics["reasons"][key] = "invalid_ohlcv"
        if diagnostics is not None and not diagnostics["session_rows"]:
            raise ValueError("Exchange archive did not contain requested session")
    return found


def action_ledger(rows, start, end):
    events=[]
    for r in rows:
        kind=str(r["name"]).lower()
        if "dividend" in kind or "interest" in kind:
            continue
        effective = r["expiry_date"]
        try:
            day = date.fromisoformat(effective).isoformat()
        except ValueError:
            day = datetime.strptime(effective, "%d %b %Y").date().isoformat()
        if not start < day <= end:
            continue
        factor=None
        if "bonus" in kind:
            match=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*",str(r.get("ratio")))
            if match and float(match[2])>0:
                factor=1+float(match[1])/float(match[2])
        if "split" in kind or "consolidat" in kind:
            # Face values specify the direction unambiguously, including reverse splits.
            details=" ".join(str(e.get("value","")) for e in (r.get("event_details") or []))
            match=re.search(r"from\s+(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)(?:\s*/-)?\s*(?:each\s+)?to\s+(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)",details,re.I)
            if match and float(match[2])>0:
                factor=float(match[1])/float(match[2])
        event={"date":day,"kind":kind,"multiplier":factor,"ratio":r.get("ratio")}
        if event not in events:
            events.append(event)
    return sorted(events,key=lambda a:a["date"])


def nse_actions(raw, wanted):
    if not isinstance(raw,list) or not raw or not all(isinstance(r,dict) and "exDate" in r and "subject" in r and r.get("isin") for r in raw):
        raise ValueError("Incomplete NSE action ledger")
    result={isin:[] for isin in wanted}
    for r in raw:
        isin=r.get("isin")
        if isin not in wanted:
            continue
        text=r["subject"]
        day=datetime.strptime(r["exDate"],"%d-%b-%Y").date().isoformat()
        if re.search(r"split|sub.division|consolidat|bonus|rights|merger|demerger|arrangement|reduction",text,re.I):
            ratio=None
            if re.search("bonus",text,re.I):
                pair=re.search(r"(\d+)\s*:\s*(\d+)",text)
                if pair and int(pair[2]):
                    ratio=1+int(pair[1])/int(pair[2])
            elif re.search(r"split|sub.division|consolidat",text,re.I):
                vals=re.search(r"from\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)(?:\s*/-)?(?:\s*each)?\s*to\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)",text,re.I)
                if vals and float(vals[2])>0:
                    ratio=float(vals[1])/float(vals[2])
            event={"date":day,"kind":text,"multiplier":ratio}
            if event not in result[isin]:
                result[isin].append(event)
    return result


async def fetch_nse_action_window(client, url, start, end, **options):
    """Follow a redirect only to an official NSE URL for the identical action window."""
    try:
        response = await download(client, url, follow_redirects=False, **options)
    except httpx.HTTPStatusError as exc:
        location = exc.response.headers.get("location")
        if not exc.response.is_redirect or not location:
            raise
        try:
            target = str(exc.request.url.join(location))
        except httpx.InvalidURL:
            raise exc from None
        if not market_archive.verified_action_source(target, start, end):
            raise
        url = target
        response = await download(client, url, follow_redirects=False, **options)
    return json.loads(response), url


async def verified_nse_action_ledger(client, start, end):
    """Read a dated corporate-action ledger from either official NSE host."""
    mirror = market_archive.nse_action_url(start, end)
    primary = mirror.replace("www.nseindia.in", "www.nseindia.com")
    headers = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    try:
        async with asyncio.timeout(9):
            rows, source = await fetch_nse_action_window(client, primary, start, end, headers=headers, timeout=7)
            nse_actions(rows, ())
    except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError):
        try:
            async with asyncio.timeout(3):
                await download(client, NSE_ACTION_PAGE, headers={"User-Agent": headers["User-Agent"]}, timeout=3)
        except (httpx.HTTPError, TimeoutError, ValueError):
            # A healthy mirror can answer even if its public viewer fails.
            pass
        rows, source = await fetch_nse_action_window(
            client, mirror, start, end, headers={**headers, "Referer": NSE_ACTION_PAGE}, timeout=6
        )
        nse_actions(rows, ())
    return rows, source


def action_failure_reason(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "request timed out"
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return "response could not be verified"
    return "request failed"


def resolve_history_instruments(stocks, master, previous):
    """Keep venue identity fixed, including when a source escaped punctuation."""
    aliases = {}
    for stock in stocks:
        key = stock["listing"]
        if key in master:
            continue
        venue, symbol = key.split(":", 1)
        prior = previous.get("technical", {}).get(key, {}).get("sources", {}).get("stock", {})
        known = {r["isin"] for r in previous.get("listings", {}).get(key, []) if r.get("isin")}
        known.update(i for i in (stock.get("isin"), prior.get("instrument")) if i)
        name = lambda value: re.sub(r"[^a-z0-9]", "", re.sub(r"\b(?:limited|ltd)\.?$", "", (value or "").casefold().strip()).replace("&","and"))
        verified = documented_alias(stock, master)
        if verified and (not known or known == {master[verified]["isin"]}):
            aliases[key] = verified
            continue
        if key == SIEMENS_SHORT_ALIAS:
            continue
        # Swing descriptive tickers require corroboration from the frozen issuer or ISIN.
        canonical = {
            "NSE:ICICIBC": ("NSE:ICICIBANK", "INE090A01021", "icicibank"),
            "NSE:PBFINTECH": ("NSE:POLICYBZR", "INE417T01026", "pbfintech"),
            "NSE:RIL": ("NSE:RELIANCE", "INE002A01018", "relianceindustries"),
        }.get(key)
        if canonical:
            candidate, isin, issuer = canonical
            if master.get(candidate, {}).get("isin") == isin and (
                known == {isin} or (not known and name(stock.get("name")) == issuer)
            ):
                aliases[key] = candidate
                continue
        matches = []
        for candidate, meta in master.items():
            if not candidate.startswith(venue + ":") or not meta.get("isin"):
                continue
            same_isin = known == {meta["isin"]}
            same_alias = ("_" in symbol and candidate.split(":",1)[1].replace("&","_") == symbol
                          and name(stock.get("name")) and name(stock["name"]) == name(meta.get("name")))
            if same_isin or (not known and same_alias):
                matches.append(candidate)
        if len(matches) == 1:
            aliases[key] = matches[0]
    return aliases


async def collect(manifest, username, previous=None, requested=None, *, sessions=60, pair_repair=False,
                  action_only=(), recovery_as_of=None, durable=False):
    if manifest.get("market") == "us":
        from .technical_us import collect as collect_us
        return await collect_us(manifest, previous, requested, count=sessions, **({"durable": True} if durable else {}))
    cutoff=datetime.fromisoformat(manifest["as_of"])
    receipt=datetime.now(timezone.utc)
    availability_cutoff = recovery_as_of or (receipt if pair_repair else cutoff)
    ids=[s["listing"] for s in manifest["stocks"]]
    keys=set(requested if requested is not None else ids)|{BENCHMARK}
    venues={k.split(":")[0] for k in keys}
    previous=previous or {}
    records={k:dated_bars(previous.get("listings",{}).get(k,[])) for k in keys}
    notices=[]
    provider_status={k:v for k,v in previous.get("provider_status",{}).items() if k not in keys} if pair_repair else {}
    per_key={k:[] for k in keys}
    actions={}
    action_urls={}
    action_obs={}
    calendars=dict(previous.get("calendars",{})) if pair_repair else {}
    calendar_events = {}
    master={}
    sources={}
    archive_stats = {"market": "india", "bars_requested": 0, "bar_hits": 0, "bars_available": 0,
                     "public_archive_http_requests": 0, "public_action_http_requests": 0, "action_window_hits": 0}
    new_bars = {}
    new_actions = {}
    durable_isins = {}
    actions_observed = None
    master_observed = None
    master_keys = keys | {VERIFIED_ALIASES[k][0] for k in keys if k in VERIFIED_ALIASES}
    eligible_token=equity_analysis_configured_for(manifest["owner_id"], username)
    auth={"Authorization":"Bearer "+os.environ["UPSTOX_ANALYTICS_TOKEN"]} if eligible_token else {}
    redis=None
    try:
        redis=redis_client()
    except RuntimeError:
        pass
    async def cached(key):
        if redis is not None:
            try:
                value=await redis.get("tech3:"+key)
                return json.loads(value) if value else None
            except (RedisError,ValueError):
                pass
        return None
    async def cache(key,value,ttl):
        if redis is not None:
            try:
                await redis.set("tech3:"+key,json.dumps(value,separators=(",",":")),ex=ttl)
            except RedisError:
                pass
    async with httpx.AsyncClient(timeout=5,headers={"User-Agent":"Cred-X market research (https://cred-x.in)"}) as client:
        async def calendar():
            cutoff_day = cutoff.astimezone(INDIA).date()
            first_day = cutoff_day - timedelta(days=max(105, sessions * 2))
            current_year = receipt.astimezone(INDIA).year
            years = range(first_day.year, cutoff_day.year + 1)
            archived = await asyncio.gather(*(cached(f"calendar-year:v1:{year}") for year in years))
            period = {year: verified_calendar_events(rows) for year, rows in zip(years, archived)}
            try:
                if current_year in years:
                    freshness_key = f"holidays:{current_year}"
                    saved = await cached(freshness_key)
                    if saved is None:
                        response = await client.get(HOLIDAYS, headers=auth)
                        response.raise_for_status()
                        saved = response.json()["data"]
                        if not isinstance(saved, list):
                            raise ValueError("Malformed trading calendar")
                        await cache(freshness_key, saved, 21600)
                    # Archive only years actually present in the published calendar.
                    observed = verified_calendar_events(saved)
                    for year in (*years, current_year + 1):
                        dates = {day: row for day, row in observed.items() if day.startswith(f"{year}-")}
                        if dates and dates != period.get(year):
                            await cache(f"calendar-year:v1:{year}", list(dates.values()), CALENDAR_HISTORY_TTL)
                            period[year] = dates
            except ERRORS:
                pass
            if pair_repair or durable:
                calendar_events.update(verified_calendar_events(previous.get("calendar_events")))
            for dated_events in period.values():
                calendar_events.update(dated_events)
            for venue in venues:
                dates = session_calendar(cutoff, venue, list(calendar_events.values()), sessions)
                calendars[venue] = dates
                if not dates:
                    notices.append(f"Verified {venue} exchange calendar unavailable at {cutoff.isoformat()}")
        async def instruments():
            nonlocal master, master_observed
            try:
                master=await technical_instruments(client)
                if durable:
                    master_observed = technical_instruments_observed_at()
            except ERRORS:
                notices.append("Instrument master unavailable")
                if durable:
                    master = await market_archive.read_cached(
                        market_archive.read_india_identities, master_keys, availability_cutoff, MASTER_TTL,
                    )
                    archive_stats["identity_hits"] = len(master)
        await asyncio.gather(calendar(),instruments())
        aliases={} if pair_repair else resolve_aliases(ids,master,manifest["stocks"])
        frozen_isins = {
            aliases.get(stock["listing"], stock["listing"]): stock["isin"]
            for stock in manifest["stocks"] if stock.get("isin")
        }
        # For identity-only repairs, reuse the verified same-revision evidence.
        # An unresolved alias cannot benefit from another candle download.
        if requested and not pair_repair and previous.get("technical"):
            frozen = previous["technical"]
            pending = set(requested)
            copied = {}
            copied_bars = {}
            for raw in requested:
                old = frozen.get(raw, {})
                if "Exact venue instrument unavailable" not in (old.get("reason") or ""):
                    continue
                target = aliases.get(raw)
                if not target and raw not in master:
                    pending.discard(raw)
                    continue
                verified = frozen.get(target, {})
                if (target and verified.get("coverage") == "Complete" and verified.get("as_of") == manifest["as_of"]
                        and verified.get("sources", {}).get("stock", {}).get("instrument") == master[target]["isin"]
                        and target in previous.get("listings", {})):
                    copied[raw] = alias_ledger(raw, target, verified)
                    copied_bars[raw] = previous["listings"][target]
                    pending.discard(raw)
            if not pending:
                if redis is not None:
                    await redis.aclose()
                return {**previous, "technical":{**frozen, **copied},
                        "listings":{**previous.get("listings", {}), **copied_bars}}
            previous = {**previous, "technical":{**frozen, **copied},
                        "listings":{**previous.get("listings", {}), **copied_bars}}
            records.update(copied_bars)
            keys = pending | {BENCHMARK}
        original_keys=keys.copy()
        keys={aliases.get(k,k) for k in keys}
        for key in keys:
            records.setdefault(key, dated_bars(previous.get("listings",{}).get(key,[])))
            per_key.setdefault(key,[])
        for key,evidence in previous.get("prior_bars",{}).items():
            if key not in keys or master.get(key,{}).get("isin")!=evidence["instrument"]:
                continue
            known={r["as_of"][:10] for r in records[key]}
            schedule=calendars.get(key.partition(":")[0],{})
            records[key].extend(r for r in dated_bars(evidence["bars"]) if r["as_of"][:10] in schedule
                                and r["as_of"][:10] not in known and eligible_vintage(r,availability_cutoff))
            stock=evidence["stock"]
            if (evidence.get("as_of") and datetime.fromisoformat(evidence["as_of"]).astimezone(INDIA).date()==cutoff.astimezone(INDIA).date()
                    and stock.get("action_url")):
                actions[evidence["instrument"]]=stock["actions"]
                action_urls[evidence["instrument"]]=stock["action_url"]
        pair_aliases = resolve_history_instruments(manifest["stocks"], master, previous) if pair_repair else {}
        master = {**master, **{k: master[v] for k,v in pair_aliases.items()}}
        if pair_repair:
            for key, row in previous.get("technical", {}).items():
                source = row.get("sources", {}).get("stock", {})
                isin = source.get("instrument")
                if not isin or (key in master and master[key]["isin"] != isin):
                    continue
                master.setdefault(key, {"isin":isin, "tick":source.get("tick")})
                if source.get("action_url"):
                    actions[isin] = source["actions"]
                    action_urls[isin] = source["action_url"]
        archive_status = {}
        semaphore=asyncio.Semaphore(8)
        if durable:
            durable_isins = {k: master[k]["isin"] for k in keys if k in master
                             and (k not in frozen_isins or frozen_isins[k] == master[k]["isin"])}
            venue_keys = {venue: {k: i for k, i in durable_isins.items() if k.startswith(venue + ":")}
                          for venue in calendars}
            archive_stats["venues"] = {}
            for venue, exact in venue_keys.items():
                schedule = calendars[venue]
                cached_bars = await market_archive.read_cached(
                    market_archive.read_bars, "india", exact, schedule, availability_cutoff,
                )
                requested_bars = len(schedule) * len(exact)
                hit_count = sum(len(rows) for rows in cached_bars.values())
                archive_stats["venues"][venue] = {"sessions": len(schedule), "exact_listings": len(exact),
                                                   "bars_requested": requested_bars, "bar_hits": hit_count}
                archive_stats["bars_requested"] += requested_bars
                archive_stats["bar_hits"] += hit_count
                for key, rows in cached_bars.items():
                    by_day = {r["as_of"][:10] for r in records[key]
                              if r.get("isin") == exact[key] and r.get("basis") == "venue-raw"}
                    additions = {day: row for day, row in rows.items() if day not in by_day}
                    records[key] = [r for r in records[key] if r["as_of"][:10] not in additions]
                    records[key].extend(additions.values())

        async def archive_bytes(file_key, url, close):
            saved = await cached(file_key)
            if not saved and redis is not None:
                try:
                    acquired = await redis.set("tech3:fetch:" + file_key, "1", nx=True, ex=25)
                except RedisError:
                    acquired = True
                if not acquired:
                    # Allow an overlapping run to reuse the winning fetch without requesting the venue again.
                    for _ in range(20 if durable else 5):
                        await asyncio.sleep(.2 if durable else .15)
                        saved = await cached(file_key)
                        if saved:
                            break
                    if not saved:
                        return None
            if saved:
                return (base64.b64decode(saved["zip"], validate=True), saved["received_at"],
                        saved.get("published_at"), True)
            archive_stats["public_archive_http_requests"] += 1
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                modified = response.headers.get("last-modified")
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 6_000_000:
                        raise ValueError("Oversized archive")
            received = datetime.now(timezone.utc)
            try:
                published = market_archive.timestamp(parsedate_to_datetime(modified)) if modified else None
            except (ValueError, TypeError, OverflowError):
                published = None
            if published and not datetime.fromisoformat(close) <= published <= received:
                published = None
            return (bytes(chunks), received.isoformat(), published.isoformat() if published else None, False)

        async def history(venue,day,close):
            subset={k:master.get(k,{}).get("isin") for k in keys if k.startswith(venue+":")}
            subset={k:v for k,v in subset.items() if not any(r.get("basis")=="venue-raw" and r.get("isin")==v and r["as_of"][:10]==day for r in records[k])}
            if pair_repair:
                subset = {k:i for k,i in subset.items() if k not in action_only and not any(
                    r["as_of"][:10] == day and (r.get("basis") == "venue-raw" or
                    (r.get("basis") == "unverified-provider" and i)) for r in records[k])}
            if not subset:
                return
            # Share each verified venue/instrument/session across overlapping universes.
            ck="tech3:bars:"+venue+":"+day
            fields={k:k+"|"+(isin or "") for k,isin in subset.items()}
            found={}
            if redis is not None and fields:
                try:
                    values=await redis.hmget(ck,list(fields.values()))
                    for key, blob in zip(fields, values):
                        if blob:
                            try:
                                found_rows = dated_bars(json.loads(blob))
                            except (ValueError, TypeError):
                                continue
                            if found_rows:
                                found[key] = found_rows
                except (RedisError,ValueError):
                    pass
            subset={k:v for k,v in subset.items() if k not in found}
            if subset:
                # Store the complete public exchange file once per venue/session. Its
                # publication vintage follows the file even when the requested universe changes.
                file_key=f"venue-file:v1:{venue}:{day}"
                url=archive_url(venue,day)
                async with semaphore:
                    try:
                        archive = await archive_bytes(file_key, url, close)
                        if archive is None:
                            if day == max(calendars[venue]):
                                archive_status[venue] = "Archive fetch already requested"
                        else:
                            compressed, stamp, published, was_cached = archive
                            downloaded = await asyncio.to_thread(extract_archive, compressed, venue, day, close, subset, url)
                            if day == max(calendars[venue]):
                                archive_status[venue] = "Cached daily file" if was_cached else "Daily file received"
                            if not was_cached:
                                await cache(file_key, {"zip":base64.b64encode(compressed).decode("ascii"),
                                                       "received_at":stamp, "published_at":published}, 86400*7)
                            for rows in downloaded.values():
                                for item in rows:
                                    item.update(received_at=stamp, published_at=published)
                            found.update(downloaded)
                            if downloaded and redis is not None:
                                async with redis.pipeline(transaction=True) as pipe:
                                    pipe.hset(ck, mapping={fields[k]:json.dumps(rows) for k, rows in downloaded.items()})
                                    pipe.expire(ck, 86400*(400 if sessions>60 else 7))
                                    await pipe.execute()
                    except ERRORS as exc:
                        if day == max(calendars[venue]):
                            archive_status[venue] = (f"Exchange HTTP {exc.response.status_code}"
                                if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__)
            for key,rows in found.items():
                if key in durable_isins and len(rows) == 1:
                    new_bars.setdefault(key, {})[day] = rows[0]
                rows=[r for r in dated_bars(rows) if not r.get("published_at")
                      or eligible_vintage(r, availability_cutoff)]
                by_day={r["as_of"][:10] for r in rows}
                records[key]=[r for r in records[key] if r["as_of"][:10] not in by_day]+rows
        start_day=cutoff.astimezone(INDIA).date()-timedelta(days=max(105, sessions * 2))
        end_day=cutoff.astimezone(INDIA).date()
        exchange_actions = market_archive.nse_action_url(start_day, end_day)
        isins={master[k]["isin"] for k in keys if k in master}
        dual_listed=isins & {i["isin"] for k,i in master.items() if k.startswith("NSE:") or i.get("nse_listed")}
        if durable:
            action_keys = {k: i for k, i in durable_isins.items() if i in dual_listed and i not in actions}
            action_windows = await market_archive.read_cached(
                market_archive.read_action_windows, action_keys,
                {k: (start_day.isoformat(), end_day.isoformat()) for k in action_keys}, receipt,
            )
            archive_stats["action_window_hits"] = len(action_windows)
            for key, window in action_windows.items():
                actions[action_keys[key]] = window["actions"]
                action_urls[action_keys[key]] = window["url"]
                action_obs[action_keys[key]] = window["observed_at"]
        wanted_actions = dual_listed - actions.keys()
        if wanted_actions:
            try:
                action_cache_key = f"nse-actions:v2:{start_day}:{end_day}"
                saved = await cached(action_cache_key)
                if isinstance(saved, dict) and market_archive.verified_action_source(saved.get("url"), start_day, end_day):
                    try:
                        actions_observed = market_archive.timestamp(saved.get("observed_at"))
                        if actions_observed is not None and actions_observed <= receipt:
                            new_actions = nse_actions(saved.get("rows"), wanted_actions)
                            exchange_actions = saved["url"]
                    except (ValueError, KeyError, TypeError):
                        new_actions = {}
                if not new_actions:
                    archive_stats["public_action_http_requests"] += 1
                    bulk, exchange_actions = await verified_nse_action_ledger(client, start_day, end_day)
                    new_actions = nse_actions(bulk, wanted_actions)
                    actions_observed = datetime.now(timezone.utc)
                    await cache(action_cache_key, {"rows": bulk, "url": exchange_actions,
                                                   "observed_at": actions_observed.isoformat()}, 3600)
                actions.update(new_actions)
                action_urls.update({isin:exchange_actions for isin in wanted_actions})
                action_obs.update({isin: actions_observed.isoformat() for isin in wanted_actions})
            except (*ERRORS, TimeoutError) as exc:
                notices.append(f"NSE corporate-action ledger unavailable ({action_failure_reason(exc)})")

        benchmark_isin = master.get(BENCHMARK, {}).get("isin")
        async def ledger(isin):
            key=f"actions:{isin}:{start_day}:{end_day}"
            data=await cached(key)
            url=f"https://api.upstox.com/v2/fundamentals/{isin}/corporate-actions"
            if data is None:
                if not eligible_token:
                    if isin == benchmark_isin:
                        notices.append("NIFTYBEES Upstox corporate actions unavailable (connection not configured)")
                    return
                async with semaphore:
                    try:
                        response=await client.get(url,headers=auth)
                        response.raise_for_status()
                        body=response.json()
                        if not isinstance(body, dict) or body.get("status")!="success" or not isinstance(body.get("data"),list):
                            raise ValueError("Malformed action ledger")
                        data=action_ledger(body["data"],(cutoff.date()-timedelta(days=max(110, sessions * 2))).isoformat(),cutoff.astimezone(INDIA).date().isoformat())
                        await cache(key,data,3600)
                    except (*ERRORS, TimeoutError) as exc:
                        if isin == benchmark_isin:
                            notices.append(f"NIFTYBEES Upstox corporate actions unavailable ({action_failure_reason(exc)})")
                        return
            actions[isin]=data
            action_urls[isin]=url
        for key in keys:
            prior=previous.get("technical",{}).get(key,{})
            for source in (prior.get("sources") or {}).values():
                isin=source.get("instrument")
                if prior.get("as_of")==manifest["as_of"] and isin in isins and isin not in actions and source.get("action_url"):
                    actions[isin]=source["actions"]
                    action_urls[isin]=source["action_url"]
        remaining_isins = isins - actions.keys()
        tasks = [asyncio.create_task(ledger(isin)) for isin in
                 sorted(remaining_isins, key=lambda isin: (isin != benchmark_isin, isin))]
        # Start with newest sessions. A bounded cold fetch retains all completed days.
        for days_ago in range(sessions):
            for venue,cal in calendars.items():
                dates=list(cal.items())
                if days_ago<len(dates):
                    day,close=dates[-1-days_ago]
                    tasks.append(asyncio.create_task(history(venue,day,close)))
        if tasks:
            _,pending=await asyncio.wait(tasks,timeout=22)
            for t in pending:
                t.cancel()
            outcomes=await asyncio.gather(*tasks,return_exceptions=True)
            if pending or any(isinstance(v,Exception) for v in outcomes):
                notices.append("Exchange history or actions incomplete within the retrieval window")
        if pair_repair:
            from .rebalance_close import recover_closes
            selected = [stock for stock in manifest["stocks"] if stock["listing"] in keys - set(action_only)]
            await recover_closes(client, redis, {**manifest, "stocks": selected}, username,
                                 {"calendars": calendars, "listings": records}, master,
                                 refresh=True, optional_volume=True)
        if eligible_token:
            def broker_key(k):
                return f"broker-bars:v1:{manifest['owner_id']}:{k}:{master[k]['isin']}"
            # Read pre-upgrade broker candles while their original cache is still available.
            async def reuse(k):
                if k not in master:
                    return
                saved=await cached(broker_key(k)) or []
                existing={r["as_of"][:10] for r in records[k]}
                schedule=calendars[k.partition(":")[0]]
                records[k].extend(r for r in dated_bars(saved) if r["as_of"][:10] in schedule
                                  and r["as_of"][:10] not in existing and eligible_vintage(r,availability_cutoff))
            await asyncio.gather(*(reuse(k) for k in keys))
            known = {k: {r["as_of"][:10] for r in records[k]} for k in keys}
            window = sessions if sessions > 60 or pair_repair else 55
            supplement = {k: [] for k in sorted(keys) if k not in action_only
                          and set(list(calendars[k.partition(":")[0]])[-window:]) - known[k]}
            if supplement:
                try:
                    await asyncio.wait_for(supplement_indian_bars(
                        client, supplement, cutoff, notices, manifest["owner_id"], sessions=sessions,
                        diagnostics=provider_status, optional_volume=pair_repair, verified_keys=pair_aliases,
                        calendars=calendars, known_days=known,
                    ), 25 if sessions > 60 else 10)
                except (*ERRORS, TimeoutError):
                    notices.append("Alternate history unavailable")
                for k, rows in supplement.items():
                    dates = calendars.get(k.split(":")[0], {})
                    for r in rows:
                        day = r["as_of"][:10]
                        if day in dates and day not in known[k]:
                            records[k].append({**r, "as_of": dates[day], "basis": "unverified-provider"})
    if redis is not None:
        await redis.aclose()
    if durable:
        archive_stats["identities_written"] = await market_archive.write_cached(
            market_archive.store_india_identities, master_keys, master, master_observed,
        ) if master_observed else 0
        archive_stats["bars_written"] = await market_archive.write_cached(
            market_archive.store_bars, "india", durable_isins, new_bars,
        ) if new_bars else 0
        archive_stats["action_windows_written"] = await market_archive.write_cached(
            market_archive.store_action_windows, durable_isins, start_day.isoformat(), end_day.isoformat(),
            new_actions, exchange_actions, actions_observed,
        ) if new_actions else 0
        archive_stats["bar_misses"] = archive_stats["bars_requested"] - archive_stats["bar_hits"]
        archive_stats["bars_available"] = sum(
            len({row["as_of"][:10] for row in records[k]
                 if row["as_of"][:10] in calendars.get(k.partition(":")[0], {})}) for k in durable_isins
        )
    series={}
    for k in keys:
        meta=master.get(k,{})
        isin=meta.get("isin")
        if not isin:
            per_key[k].append("Exact venue instrument unavailable")
        elif k in frozen_isins and isin != frozen_isins[k]:
            per_key[k].append("Instrument identity changed since the frozen assignment")
        if not isin or isin not in actions:
            per_key[k].append("Corporate-action history unavailable for this instrument")
        wrong=any(r.get("isin") and r["isin"]!=isin for r in records[k])
        if wrong:
            per_key[k].append("Instrument identity changed within the lookup window")
        days=list(calendars[k.split(":")[0]])
        # Retain a verified action ledger from the identical frozen packet on a transient outage.
        prior=previous.get("technical",{}).get(k,{})
        prior_stock=(prior.get("sources") or {}).get("stock",{})
        if isin and isin not in actions and prior.get("as_of")==manifest["as_of"] and prior_stock.get("instrument")==isin and prior_stock.get("action_url"):
            actions[isin]=prior_stock["actions"]
            action_urls[isin]=prior_stock["action_url"]
            per_key[k].remove("Corporate-action history unavailable for this instrument")
        events=actions.get(isin,[])
        scoring_bars = records[k]
        if days and not pair_repair:
            # Keep the raw archive for provenance. A final candle first observed after
            # the decision cutoff becomes eligible in a separate recovery revision.
            scoring_bars = [bar for bar in scoring_bars if bar["as_of"][:10] != days[-1]
                            or eligible_vintage(bar, datetime.now(timezone.utc) if recovery_as_of else cutoff)]
        series[k]=normalise(scoring_bars,days,events,manifest["as_of"])
        # A large unaccounted change of share basis must be reviewed before scoring.
        observed=[series[k][0][d] for d in days if d in series[k][0]]
        if (any(max(a[3],b[0])/min(a[3],b[0])>1.45 for a,b in zip(observed,observed[1:]))
                and any(r.get("basis")!="venue-raw" for r in records[k])):
            per_key[k].append("Exceptional price gap requires source reconciliation")
        sources[k]={"instrument":isin,"tick":meta.get("tick"),"master":MASTER,"calendar":HOLIDAYS,
                    "action_url":action_urls.get(isin),
                    **({"action_observed_at": action_obs[isin]} if isin in action_obs else {}),
                    **({"master_observed_at": meta["observed_at"]} if meta.get("observed_at") else {}),
                    "actions":events,"history_hash":digest(sorted(({a:b for a,b in r.items() if a!="received_at"} for r in records[k]),key=lambda r:(r["as_of"],r["url"]))),
                    "last_bar":max(records[k],key=lambda r:r["as_of"],default=None)}
    scoring_started = datetime.now(timezone.utc)
    index_prices=series[BENCHMARK][0]
    index_dates=list(calendars["NSE"])[-50:]
    if not per_key[BENCHMARK] and len(index_dates)==50 and all(d in index_prices for d in index_dates):
        closes=[index_prices[d][3] for d in index_dates]
        sources[BENCHMARK]["regime"]="Above SMA50" if closes[-1]>=mean(closes) else "Below SMA50"
    ledgers=dict(previous.get("technical",{}))
    for k in sorted(keys):
        if k not in {aliases.get(raw,raw) for raw in ids}:
            continue
        dates=list(calendars[k.split(":")[0]])
        row=calculate(k,manifest["as_of"],dates,series[k],({}, {}) if per_key[BENCHMARK] else series[BENCHMARK],
                      tick=sources[k]["tick"],sources={"stock":sources[k],"benchmark":sources[BENCHMARK]},
                      issues=per_key[k],benchmark_sessions=list(calendars["NSE"]))
        row["provider_status"]=provider_status.get(k, {})
        row["benchmark_missing_sessions"] = [d for d in list(calendars["NSE"])[-41:] if d not in index_prices]
        row["archive_status"] = archive_status.get(k.split(":")[0])
        row["stock_close_missing"] = bool(dates and dates[-1] not in series[k][0])
        provider_reason = row["provider_status"].get("reason")
        if row["score"] is None and provider_reason and provider_reason not in per_key[k]:
            row["reason"] = " · ".join(filter(None, (row["reason"], provider_reason)))
        row["observed_at"]=datetime.now(timezone.utc).isoformat()
        # A later history download without a pre-cutoff vintage remains a reconstruction.
        stock_bars=records[k]
        latest_source=all(eligible_vintage(r, cutoff) for r in stock_bars+records[BENCHMARK])
        row["vintage"]="prospective" if abs((receipt-cutoff).total_seconds())<=300 and latest_source else "later reconstruction"
        row["input_hash"]=digest([k,manifest["as_of"],dates,sources[k]["instrument"],sources[k]["history_hash"],sources[k]["actions"],
                                  sources[BENCHMARK]["history_hash"],sources[BENCHMARK]["actions"],row["factors"],row["reason"]])
        ledgers[k]=row
    for raw,target in aliases.items():
        if raw in original_keys and target in ledgers:
            prior=previous.get("technical",{}).get(target,{})
            verified=prior if prior.get("coverage")=="Complete" and prior.get("as_of")==manifest["as_of"] and prior.get("sources",{}).get("stock",{}).get("instrument")==VERIFIED_ALIASES[raw][1] else ledgers[target]
            ledgers[raw]=alias_ledger(raw,target,verified)
            records[raw]=previous["listings"][target] if verified is prior else records[target]
            if target not in original_keys and prior:
                ledgers[target]=prior
                records[target]=previous["listings"][target]
    finished = datetime.now(timezone.utc)
    score_times = [row["observed_at"] for row in ledgers.values() if row.get("score") is not None and row.get("observed_at")]
    timing = {"retrieval_started": receipt.isoformat(), "scoring_started": scoring_started.isoformat(),
              "first_score": min(score_times, default=None), "last_score": max(score_times, default=None),
              "evidence_seconds": round((scoring_started-receipt).total_seconds(), 2),
              "score_seconds": round((finished-scoring_started).total_seconds(), 3)}
    return {"version":3,"timing":timing,"technical":ledgers,"notices":sorted(set(notices)),"calendars":calendars,"provider_status":provider_status,
            "listings":{**previous.get("listings",{}),**records},"benchmark":records[BENCHMARK],
            "calendar_events": list(calendar_events.values()), **({"market_archive": archive_stats} if durable else {})}
