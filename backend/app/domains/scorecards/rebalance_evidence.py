"""Point-in-time evidence for Indian Rebalance. Price series stay listing-specific."""
import asyncio
import json
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

import httpx
from redis.exceptions import RedisError

from .pair_evidence import news as collect_news
from .research import download
from .technical_sources import collect as collect_history
from .technical_v3 import normalise
from .rebalance_filings import archived_results, comparable, issuer_results, published, statement
from . import market_archive
from .rebalance_identity import SIEMENS_ALIAS, SIEMENS_IDENTITY, SWING_IDENTITIES, aliases
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import MASTER_TTL, technical_instruments

HORIZONS = {"technical-short": 20, "technical-medium": 60, "technical-long": 200}
RESULTS = "https://www.nseindia.com/api/integrated-filing-results"
FACT_TAGS = {"RevenueFromOperations", "ProfitLossForPeriod", "ProfitLossFromContinuingOperations",
             "ProfitBeforeTax", "ProfitLossForThePeriod", "ProfitLoss", "InterestEarned", "RevenueFromOperationsNet",
             "BasicEarningsLossPerShareFromContinuingOperations", "TotalIncome", "IncomeFromOperations"}
logger = logging.getLogger(__name__)
SOURCE_ERRORS = (OSError, httpx.HTTPError, RedisError, RuntimeError, ValueError, TypeError, KeyError, ElementTree.ParseError)
PRICE_BASES = {"india": {"venue-raw"}, "us": {"nasdaq-continuous", "provider-split-adjusted"}}
FILING_DEADLINE_SECONDS = 45


def result_facts(xml):
    root = ElementTree.fromstring(xml)
    periods = {}
    for context in root.findall(".//{*}context"):
        start = context.findtext(".//{*}startDate")
        end = context.findtext(".//{*}endDate")
        if start and end and not context.findall(".//{*}explicitMember") and not context.findall(".//{*}typedMember"):
            periods[context.get("id")] = (start, end)
    facts = {}
    for item in root.iter():
        tag = item.tag.rsplit("}", 1)[-1]
        period = periods.get(item.get("contextRef"))
        if tag not in FACT_TAGS or not period or not item.get("unitRef"):
            continue
        try:
            value = float(item.text)
        except (ValueError, TypeError):
            continue
        if math.isfinite(value):
            facts.setdefault(period, {})[tag] = [value, item.get("unitRef")]
    return [{"period": p, "values": facts[p]} for p in sorted(facts, key=lambda p:(p[1],p[0]), reverse=True)[:6]]


async def filings(client, symbol, cutoff, *, isin=None):
    url = RESULTS+"?"+urlencode({"index":"equities","symbol":symbol,"type":"Integrated Filing- Financials",
                               "period_ended":"all","page":1,"size":20,
                               "from_date":(cutoff-timedelta(days=185)).strftime("%d-%m-%Y"),"to_date":cutoff.strftime("%d-%m-%Y")})
    data = json.loads(await download(client, url))
    candidates = []
    for row in data.get("data",[]) if isinstance(data,dict) else []:
        if not isinstance(row, dict) or str(row.get("symbol", "")).upper() != symbol:
            continue
        if isin and (row.get("isin") or isin) != isin:
            continue
        link = str(row.get("xbrl") or "")
        if not re.fullmatch(r"https://(?:nsearchives|archives)\.nseindia\.com/[A-Za-z0-9_./%+()-]+\.xml", link, re.I):
            continue
        stamp=published(row.get("revised_Date") or row.get("broadcast_Date") or row.get("creation_Date"))
        if stamp and cutoff-timedelta(days=185)<=stamp<=cutoff:
            candidates.append((stamp,link))
    docs = []
    for stamp, link in sorted(set(candidates), reverse=True)[:3]:
        doc = statement(await download(client,link),stamp,link)
        if doc["facts"]:
            docs.append(doc)
            if comparable(doc["facts"]):
                break
    return docs


def aware_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def daily_bars_before(records, cutoff, calendar, recovery_as_of=None):
    rows = defaultdict(list)
    late_close = False
    last_session = max(calendar, default=None)
    for item in records:
        if (not isinstance(item, dict) or item.get("kind") != "daily_bar"
                or not isinstance(item.get("url"), str) or not item["url"]):
            continue
        stamp = aware_timestamp(item.get("as_of"))
        if stamp is None or stamp > cutoff:
            continue
        day = stamp.date().isoformat()
        if stamp != aware_timestamp(calendar.get(day)):
            continue
        if day == last_session:
            availability = item.get("published_at") or item.get("received_at")
            if availability is not None:
                observed = aware_timestamp(availability)
                if observed is None or observed < stamp or observed > (recovery_as_of or cutoff):
                    late_close = True
                    continue
                if observed > cutoff:
                    item = {**item, "recovered_close": True, "received_at": observed.isoformat()}
        rows[day].append(item)
    return rows, late_close


def close_receipt(key, market, instrument, day, candidates, as_of):
    if not instrument or not day:
        return None, False
    rows = [row for by_day, _ in candidates for row in by_day.get(day, [])]
    values, faults = normalise(rows, [day], [], as_of)
    if day in faults or len({str(row.get("basis")) for row in rows}) > 1:
        return None, True
    for row in sorted(rows, key=lambda item: (bool(item.get("recovered_close")), item["url"])):
        url = row["url"]
        try:
            source = urlsplit(url)
            trusted_url = source.scheme == "https" and source.hostname and not source.username and not source.password
        except (TypeError, ValueError):
            continue
        basis = row.get("basis")
        availability = row.get("published_at") or row.get("received_at")
        if trusted_url and isinstance(basis, str) and basis in PRICE_BASES[market] and day in values and availability:
            return {"kind": "verified-close", "listing": key, "instrument_id": instrument, "market": market,
                    "currency": "USD" if market == "us" else "INR", "as_of": row["as_of"], "session": day,
                    "source_url": url, "adjustment_basis": basis, "price": values[day][3],
                    "observed_at": availability,
                    "vintage": "later_recovery" if row.get("recovered_close") else "point_in_time"}, False
    return None, False


def build(stocks, history, news, long_history, reports, as_of, diagnostics=None, *, recovery_as_of=None):
    packets = {}
    cutoff = datetime.fromisoformat(as_of)
    issuer_reports = defaultdict(list)
    for stock in stocks:
        key = stock["listing"]
        isin = ((diagnostics or {}).get(key, {}).get("instrument_id") or
                history.get("technical",{}).get(key,{}).get("sources",{}).get("stock",{}).get("instrument"))
        if isin and stock.get("isin") in (None, "", isin) and re.fullmatch(r"IN[A-Z0-9]{10}",isin):
            issuer_reports[isin].extend(reports.get(key,[]))
    for stock in stocks:
        key = stock["listing"]
        src = history.get("technical",{}).get(key,{}).get("sources",{}).get("stock",{})
        refs = {}
        reasons = {}
        day_counts = {}
        blocked_history = set()
        diag = (diagnostics or {}).get(key,{})
        calendar = history.get("calendars",{}).get(stock["exchange"],{})
        last_session = max(calendar, default=None)
        market = "india" if stock["exchange"] in ("NSE", "BSE") else "us"
        instrument = src.get("instrument") or diag.get("instrument_id")
        identity_conflict = bool(instrument and stock.get("isin") and stock["isin"] != instrument)
        if identity_conflict:
            instrument = None
        base = history.get("listings",{}).get(key,[]) or news.get("listings",{}).get(key,[])
        def matches(row):
            return (isinstance(row, dict) and row.get("listing", key) == key
                    and (market != "india" or row.get("isin", instrument) == instrument)
                    and (market != "us" or row.get("security_identity", instrument) == instrument))
        candidates = [daily_bars_before(filter(matches, rows), cutoff, calendar, recovery_as_of)
                      for rows in (base, long_history.get(key, []))]
        receipt, close_blocked = close_receipt(key, market, instrument, last_session, candidates, as_of)
        for factor, count in HORIZONS.items():
            day_counts[factor] = 0
            reasons[factor] = "No verified venue calendar" if not calendar else f"Fewer than {count} sessions"
            if close_blocked:
                reasons[factor] = "Conflicting daily observations"
                blocked_history.add(factor)
                continue
            for by_day, late_close in candidates:
                days = sorted(by_day)[-count:]
                day_counts[factor]=max(day_counts[factor],len(days))
                if len(days) == count and days[-1] != last_session:
                    reasons[factor] = f"Missing latest completed venue session · required {last_session}, latest saved {days[-1]}"
                if late_close and last_session not in by_day:
                    reasons[factor] = "Latest completed venue session evidence was unavailable at the decision cutoff"
                if len(days)<count or days[-1]!=last_session:
                    continue
                if diagnostics is not None and (not instrument or not src.get("action_url")):
                    reasons[factor] = "Instrument identity or corporate-action ledger unavailable"
                    continue
                checked = [{**item, "basis": item.get("basis", "unverified-provider")}
                           for day in days for item in by_day[day]]
                series,faults=normalise(checked,days,src.get("actions",[]),as_of)
                if faults or len(series)!=count:
                    reasons[factor] = next(iter(faults.values()), "Incomplete adjusted history")
                    if faults:
                        blocked_history.add(factor)
                    continue
                prices = [series[d][3] for d in days]
                # Mixed bases, missing recent sessions and unresolved price breaks need review.
                if (set(list(sorted(calendar))[-min(count,len(calendar)):])-set(days)
                    or any(max(a,b)/min(a,b)>1.35 for a,b in zip(prices,prices[1:]))):
                    reasons[factor] = "Venue session gap or unresolved price discontinuity"
                    blocked_history.add(factor)
                    continue
                first, last = (min(by_day[day], key=lambda item: (bool(item.get("recovered_close")), item["url"]))
                               for day in (days[0], days[-1]))
                refs[factor] = {"kind":"history","as_of":last["as_of"],"url":last["url"],"start_url":first["url"],
                                "sessions":count,"from":days[0],"start":prices[0],"close":prices[-1],
                                "high_close":max(prices),"low_close":min(prices),"mean_close":round(sum(prices)/count,3)}
                if last.get("recovered_close") and last.get("received_at"):
                    refs[factor]["close_recovered_at"] = last["received_at"]
                break
        docs = (reports.get(key,[]) or issuer_reports.get(instrument,[])) if market == "us" or instrument else []
        for i,item in enumerate(docs[:2]):
            refs[f"filing{i+1}"] = item
        news_items = [item for item in news.get("listings",{}).get(key,[])
                      if isinstance(item, dict) and item.get("kind") == "exchange_notice"
                      and (published_at := aware_timestamp(item.get("as_of"))) is not None and published_at <= cutoff]
        for i,item in enumerate(news_items[:3]):
            refs[f"notice{i+1}"] = item
        allowed = {factor:[factor] if factor in refs else [] for factor in HORIZONS}
        allowed["fundamentals-short"] = [k for k,v in refs.items() if v["kind"]=="results"]
        allowed["fundamentals-medium-long"] = [k for k, v in refs.items() if v["kind"] == "results" and
                                               (v["medium_long_comparable"] if "medium_long_comparable" in v else comparable(v["facts"]))]
        allowed["cruxx"] = list(refs)
        for factor in HORIZONS:
            if not allowed[factor] and diag.get("history"):
                reasons[factor] += " · "+diag["history"]
        listed=published(diag.get("listed_on"))
        if listed and last_session:
            for factor,count in HORIZONS.items():
                dates=sorted(calendar)[-count:]
                if dates and listed.date().isoformat()>dates[0] and not allowed[factor]:
                    reasons[factor]=f"Insufficient listing history · listed {listed.date()} · {count} sessions required"
        filing_reason = " · ".join(diag.get("filings",[])) or "No qualifying issuer filing"
        if not allowed["fundamentals-short"]:
            reasons["fundamentals-short"] = filing_reason
        if not allowed["fundamentals-medium-long"]:
            reasons["fundamentals-medium-long"] = "No comparable financial periods" if docs else filing_reason
        if not refs:
            reasons["cruxx"] = "No dated source for a thesis"
        if stock.get("units") is None:
            reasons["action"] = "Position quantity unavailable"
        price = next((refs[f]["close"] for f in HORIZONS if f in refs),None)
        packets[key] = {"units":stock["units"],"settled":stock.get("settled"),"price":price,"last_session":last_session,
                        "refs":refs,"allowed":allowed,"history_sessions":day_counts,
                        "source_gaps":{k:v for k,v in reasons.items() if not allowed.get(k)},
                        "verified_listing":diag.get("verified_listing",key),"instrument_id":instrument,
                        "price_evidence":receipt,"blocked_close":close_blocked,"identity_conflict":identity_conflict,
                        "blocked_history_factors":sorted(blocked_history - refs.keys())}
    return packets


async def collect_source(awaitable, fallback, name):
    try:
        return await awaitable
    except SOURCE_ERRORS:
        logger.warning("Rebalance %s source unavailable", name, exc_info=True)
        return fallback


async def collect(manifest, username, cached_history=None, *, refresh=False):
    if manifest.get("market") == "us":
        from .rebalance_us import collect as collect_us
        return await collect_us(manifest, cached_history, refresh=refresh)
    cutoff = datetime.fromisoformat(manifest["as_of"])
    recovery_at = datetime.now(timezone.utc) if refresh else None
    stocks = manifest["stocks"]
    try:
        cache = redis_client()
    except RuntimeError:
        cache = None
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=False,
                                     headers={"User-Agent":"Cred-X financial research (https://cred-x.in)","Accept":"*/*"}) as client:
            try:
                master=await technical_instruments(client)
            except (OSError,httpx.HTTPError,ValueError,RuntimeError):
                master={}
            if not master:
                keys = {stock["listing"] for stock in stocks}
                alias_targets = {SWING_IDENTITIES[key][0] for key in keys & SWING_IDENTITIES.keys()}
                if SIEMENS_ALIAS in keys:
                    alias_targets.add(SIEMENS_IDENTITY[0])
                master = await market_archive.read_cached(
                    market_archive.read_india_identities, keys | alias_targets, recovery_at or cutoff, MASTER_TTL,
                )
            resolved=aliases(stocks,master)
            canonical={s["listing"]:resolved.get(s["listing"],s["listing"]) for s in stocks}
            listing_stocks={k:{**s,"listing":k,"symbol":k.split(":",1)[1]} for s in stocks for k in [canonical[s["listing"]]]}
            history_manifest={**manifest,"stocks":list(listing_stocks.values())}
            by_isin=defaultdict(lambda:defaultdict(set))
            for k,meta in master.items():
                if meta.get("isin"):
                    by_isin[meta["isin"]][k[:3]].add(k)
            async def get_reports():
                sem=asyncio.Semaphore(6)
                archive_sem = asyncio.Semaphore(16)
                issuers, saved = {}, {}
                for k in listing_stocks:
                    isin=master.get(k,{}).get("isin")
                    if not isin or listing_stocks[k].get("isin") not in (None, "", isin):
                        continue
                    group=by_isin.get(isin,{})
                    nse=sorted(group.get("NSE",[]))
                    bse=sorted({master[b].get("exchange_token") for b in group.get("BSE",[]) if master[b].get("exchange_token")})
                    issuers[isin]=(isin,k.split(":",1)[1] if k.startswith("NSE:") else nse[0][4:] if len(nse)==1 else None,
                                   bse[0] if len(bse)==1 else None)
                async def fetch(key,info):
                    async with archive_sem:
                        archive = await archived_results(cache, info[0], info[1], cutoff)
                    saved[key] = archive[0]
                    if archive[1] and any(comparable(doc["facts"]) for doc in archive[0]):
                        return archive[0], []
                    async with sem:
                        return await collect_source(issuer_results(client, cache, *info, cutoff, archive_state=archive),
                                                    (archive[0], ["Issuer filings unavailable"]), "issuer filings")
                tasks = {k: asyncio.create_task(fetch(k,v)) for k,v in issuers.items()}
                if not tasks:
                    return {}
                try:
                    await asyncio.wait(tasks.values(), timeout=FILING_DEADLINE_SECONDS)
                finally:
                    for task in tasks.values():
                        if not task.done():
                            task.cancel()
                    completed = await asyncio.gather(*tasks.values(), return_exceptions=True)
                return {key: result if isinstance(result, tuple) else
                        (saved.get(key, []), ["Issuer filing source exceeded the collection deadline"
                                             if isinstance(result, asyncio.CancelledError) else "Issuer filings unavailable"])
                        for key, result in zip(tasks, completed)}
            history, news, reports = await asyncio.gather(
                collect_source(collect_history(history_manifest, username, previous=cached_history, sessions=210,
                                               recovery_as_of=recovery_at, durable=True),
                               {"listings": {}, "calendars": {}, "notices": ["Historical prices unavailable"]}, "India history"),
                collect_source(collect_news(history_manifest), {"notices": ["Exchange notices unavailable"]}, "exchange notices"),
                get_reports(),
            )
            from .rebalance_close import recover_closes
            await collect_source(asyncio.wait_for(
                recover_closes(client, cache, history_manifest, username, history, master,
                               refresh=refresh, upgrade_receipt=True), timeout=18),
                None, "exchange close recovery")
            diagnostics,filings_by_key={},{}
            for k in listing_stocks:
                data,reasons=reports.get(master.get(k,{}).get("isin") or k,([], ["Verified issuer identity unavailable"]))
                filings_by_key[k]=data
                diagnostics[k]={"history":history.get("provider_status",{}).get(k,{}).get("reason"),"filings":reasons,
                                "listed_on":master.get(k,{}).get("listed_on"),"instrument_id":master.get(k,{}).get("isin")}
            packets=build(listing_stocks.values(),history,news,{},filings_by_key,manifest["as_of"],diagnostics,
                          recovery_as_of=datetime.now(timezone.utc) if refresh else None)
            original = {}
            for stock in stocks:
                key = stock["listing"]
                verified = canonical[key]
                packet = packets[verified]
                # An alias may support research, but its receipt remains specific to the actual venue listing.
                original[key] = {**packet, "units": stock["units"], "settled": stock.get("settled"),
                                 "verified_listing": verified, "price_evidence": packet["price_evidence"] if key == verified else None}
            return {"version":4,"readiness_version":1,"as_of":manifest["as_of"],"packets":original,
                    "notices":sorted(set(history["notices"]+news.get("notices",[]))),
                    **({"market_archive": history["market_archive"]} if "market_archive" in history else {})}
    finally:
        if cache is not None:
            await cache.aclose()
