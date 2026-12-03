"""Run the saved Bottom Fishing query against the owner's Upstox data."""

import ast
import asyncio
import hashlib
import json
import logging
import math
import re
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta

import httpx

from app.domains.scorecards.technical_sources import INDIA, session_calendar
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments

from . import market, upstox_data
from .cloud_screen import listings
from .query import compile_query, evaluate, unresolved_fields
from .query_coverage import LABELS
from .query_evidence import macd


log = logging.getLogger(__name__)
MARKETS = ("NSE", "BSE")
FUNDAMENTALS = frozenset({"cap", "leverage", "roce", "sales_3y", "profit_3y", "operating_cash", "quarter"})
MACD_FIELDS = frozenset({"macd", "previous_macd"})
CACHE_SECONDS = 12 * 60 * 60
COLD_LISTING_LIMIT = 40
CONCURRENCY = 6
WARM_SECONDS = 85
EVIDENCE_REQUEST_INTERVAL = 0.25
WARNINGS = {
    "access": "Upstox denied read access. Check the owner's Analytics Token.",
    "budget": "The Upstox read budget is in use. Some evidence is pending.",
    "rate_limit": "Upstox limited requests. Some evidence is pending.",
    "invalid_response": "Some Upstox evidence had an unexpected format.",
    "unavailable": "Some Upstox evidence could not be retrieved.",
    "deadline": "The evidence retrieval window ended with listings still pending.",
}


class EvidenceGuard:
    """Space cold reads before sharing the account's existing admission budget."""

    def __init__(self, guard):
        self.guard = guard
        self.lock = asyncio.Lock()
        self.next_request = asyncio.get_running_loop().time() + EVIDENCE_REQUEST_INTERVAL

    async def admit(self):
        async with self.lock:
            loop = asyncio.get_running_loop()
            if delay := max(0, self.next_request - loop.time()):
                await asyncio.sleep(delay)
            self.next_request = loop.time() + EVIDENCE_REQUEST_INTERVAL
            return await self.guard.admit()

    async def backoff(self, value):
        await self.guard.backoff(value)


def market_days(now, events, venue):
    schedule = session_calendar(now.replace(hour=23, minute=59), venue, events, 60)
    completed = []
    for day, closes in schedule.items():
        close = datetime.fromisoformat(closes)
        regular_session_open = (close.date() == now.date() and close.time() == time(15, 30)
                                and now.time() >= time(9, 15))
        if close <= now or regular_session_open:
            completed.append(date.fromisoformat(day))
    if not completed:
        return None, None
    return completed[-1], completed[-2] if len(completed) > 1 else None


def valid_quote(quote, market_day, captured):
    try:
        traded = datetime.fromisoformat(quote["price_at"])
    except (KeyError, ValueError, TypeError):
        return {}
    if traded.tzinfo is None or traded > captured or traded.astimezone(INDIA).date() != market_day:
        return {}
    return quote.copy()


def required_quarter(market_day):
    quarter_start = market_day.replace(month=(market_day.month - 1) // 3 * 3 + 1, day=1)
    return (quarter_start - timedelta(days=1)).strftime("%b %Y")


def decision(query, values, quarter):
    answer = evaluate(query, values)
    if quarter and answer is not False:
        reported = values.get("quarter")
        if not reported:
            return None
        if reported != quarter:
            return False
    return answer


def missing_fields(query, values, quarter):
    fields = unresolved_fields(query, values)
    return fields | {"quarter"} if quarter and not values.get("quarter") else fields


def apply_fundamentals(values, facts, market_day):
    values.update({field: value for field, value in facts.items() if field in FUNDAMENTALS - {"cap"}})
    shares = facts.get("shares")
    if type(shares) in (int, float) and math.isfinite(shares) and shares > 0:
        try:
            period = date.fromisoformat(facts["shares_period"])
            verified = date.fromisoformat(facts["shares_as_of"])
        except (KeyError, TypeError, ValueError):
            return
        if market_day is None or not period <= market_day <= verified:
            return
        capitalisation = values["price"] * (shares / 10_000_000)
        if math.isfinite(capitalisation):
            values["cap"] = capitalisation


def decode(raw, default):
    try:
        result = json.loads(raw) if raw else default
    except (TypeError, ValueError):
        return default
    return result if isinstance(result, type(default)) else default


async def cached_values(cache, keys, default):
    found = {}
    for offset in range(0, len(keys), 250):
        batch = keys[offset:offset + 250]
        found.update(zip(batch, (decode(raw, default) for raw in await cache.mget(batch)), strict=True))
    return found


async def warm_missing(client, cache, guard, token, rows, query, scope, issues, *, comparison=False):
    fund_keys = {listing: f"{scope}:facts:{row['instrument'].partition('|')[2]}" for listing, row in rows.items()
                 if row["values"] and missing_fields(query, row['values'], row['quarter']) & FUNDAMENTALS}
    history_keys = {listing: f"{scope}:macd:{row['instrument']}:{row['prior']}" for listing, row in rows.items()
                    if row["values"] and row['prior'] and missing_fields(query, row['values'], row['quarter']) & MACD_FIELDS}
    saved_facts, saved_histories = await asyncio.gather(
        cached_values(cache, list(fund_keys.values()), {}), cached_values(cache, list(history_keys.values()), []),
    )
    for listing, row in rows.items():
        values, quarter = row["values"], row["quarter"]
        if not values:
            continue
        if listing in fund_keys:
            apply_fundamentals(values, saved_facts[fund_keys[listing]], row["day"])
        if listing in history_keys and decision(query, values, quarter) is None:
            values.update(macd(saved_histories[history_keys[listing]], values["price"]))

    pending = []
    for listing in sorted(fund_keys.keys() | history_keys.keys()):
        row = rows[listing]
        values, quarter = row["values"], row["quarter"]
        if decision(query, values, quarter) is not None:
            continue
        fields = missing_fields(query, values, quarter)
        if (listing in fund_keys and fields & FUNDAMENTALS) or (listing in history_keys and fields & MACD_FIELDS):
            pending.append(listing)
    if not pending:
        return 0, 0
    cursor_key = f"{scope}:cursor"
    if comparison:
        digest = hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()
        cursor_key += f":comparison:{digest}"
    offset = bisect_right(pending, await cache.get(cursor_key) or "")
    batch = (pending[offset:] + pending[:offset])[:COLD_LISTING_LIMIT]
    evidence_guard = EvidenceGuard(guard)

    async def fill(listing):
        row = rows[listing]
        values, quarter, instrument = row["values"], row["quarter"], row["instrument"]
        fields = missing_fields(query, values, quarter)
        if listing in fund_keys and fields & FUNDAMENTALS:
            key = fund_keys[listing]
            try:
                fresh = await upstox_data.fundamentals(client, evidence_guard, token, instrument.partition("|")[2],
                                                       fields, as_of=row["day"])
                if fresh:
                    now = datetime.now(INDIA).timestamp()
                    expiry = min(saved_facts[key].get("expires_at", now + CACHE_SECONDS), now + CACHE_SECONDS)
                    facts = {**saved_facts[key], **fresh, "expires_at": expiry}
                    apply_fundamentals(values, facts, row["day"])
                    # Merging a new field cannot prolong the older fields' freshness.
                    await cache.set(key, json.dumps(facts, allow_nan=False), ex=max(1, int(expiry - now)))
            except upstox_data.UpstoxUnavailable as exc:
                issues.add(exc.code)
                if exc.code in upstox_data.STOP_CODES:
                    return
        if (listing in history_keys and decision(query, values, quarter) is None
                and missing_fields(query, values, quarter) & MACD_FIELDS):
            try:
                previous = row["prior"]
                dated = await upstox_data.history(client, evidence_guard, token, instrument, previous)
                closes = [dated[day] for day in sorted(dated) if day <= previous] if previous in dated else []
                if indicators := macd(closes, values["price"]):
                    values.update(indicators)
                    await cache.set(history_keys[listing], json.dumps(closes, allow_nan=False), ex=CACHE_SECONDS)
            except upstox_data.UpstoxUnavailable as exc:
                issues.add(exc.code)

    attempted = 0
    try:
        async with asyncio.timeout(WARM_SECONDS):
            for start in range(0, len(batch), CONCURRENCY):
                if issues & upstox_data.STOP_CODES:
                    break
                chunk = batch[start:start + CONCURRENCY]
                attempted += len(chunk)
                await asyncio.gather(*(fill(listing) for listing in chunk))
    except TimeoutError:
        issues.add("deadline")
    if attempted:
        await cache.set(cursor_key, batch[attempted - 1], ex=CACHE_SECONDS)
    return attempted, len(pending)


def build_report(query, rows, days, captured, issues, attempted, waiting):
    markets = {venue: dict(universe=0, matched=0, rejected=0, unresolved=0) for venue in MARKETS}
    gaps = Counter()
    matches = []
    for listing, row in rows.items():
        venue, symbol = listing.split(":", 1)
        coverage = markets[venue]
        coverage["universe"] += 1
        values, quarter = row["values"], row["quarter"]
        if not values:
            coverage["unresolved"] += 1
            gaps["Current-session quote"] += 1
            continue
        answer = decision(query, values, quarter)
        if answer is None:
            coverage["unresolved"] += 1
            missing = missing_fields(query, values, quarter)
            gaps.update([LABELS[field] for field in missing] or ["Query expression"])
        elif answer is False:
            coverage["rejected"] += 1
        else:
            coverage["matched"] += 1
            matches.append({"symbol": symbol, "exchange": venue, "name": row["name"],
                            **{key: values[key] for key in ("price", "price_at", "roce", "day_return", "macd")
                               if key in values}})

    summary = {field: sum(entry[field] for entry in markets.values()) for field in markets["NSE"]}
    warnings = [WARNINGS[issue] for issue in sorted(issues) if issue in WARNINGS]
    if summary["unresolved"] and attempted < waiting:
        warnings.append("Additional listings await cached evidence. Another run can continue loading them.")
    sessions = {venue: day.isoformat() if day else None for venue, (day, _) in days.items()}
    return {**summary, "as_of": captured.isoformat(), "market_session": sessions["NSE"],
            "market_sessions": sessions, "markets": markets, "rows": matches, "warnings": warnings,
            "evidence_gaps": dict(gaps), "cold_listings_attempted": attempted, "cold_listings_waiting": waiting}


def comparison_listings(master, eligible, codes):
    wanted = set(codes)
    matches = {code: set() for code in codes}
    for key, stock in master.items():
        venue, symbol = key.split(":", 1)
        if venue not in MARKETS:
            continue
        aliases = {key, symbol}
        if venue == "BSE" and (exchange_code := stock.get("exchange_token")):
            aliases.update({exchange_code, f"BSE:{exchange_code}"})
        for alias in aliases & wanted:
            matches[alias].add(stock["isin"])
    canonical = {master[key]["isin"]: key for key in eligible}
    return {code: canonical.get(next(iter(isins))) if len(isins) == 1 else None for code, isins in matches.items()}


def rejected_filters(query, values, quarter):
    if evaluate(query, values) is False:
        if isinstance(query, ast.BoolOp):
            return [reason for child in query.values for reason in rejected_filters(child, values, None)]
        expression = re.sub(r"\b_([a-z0-9_]+)\b", lambda field: LABELS[field[1]], ast.unparse(query))
        return [f"{expression} (values {evaluate(query.left, values):.10g}, "
                f"{evaluate(query.comparators[0], values):.10g})"]
    if quarter and (reported := values.get("quarter")) and reported != quarter:
        return [f"Latest reported quarter {reported} differs from {quarter}"]
    return []


def comparison_rows(query, rows, comparison):
    decisions = []
    for code, key in comparison.items():
        if key is None:
            decisions.append(dict(code=code, status="unmapped", reasons=["No unique eligible Upstox listing"]))
            continue
        row = rows[key]
        values, quarter = row["values"], row["quarter"]
        answer = decision(query, values, quarter) if values else None
        status = {True: "matched", False: "rejected", None: "unresolved"}[answer]
        reasons = []
        if not values:
            reasons = ["Current-session quote"]
        elif answer is False:
            reasons = rejected_filters(query, values, quarter)
        elif answer is None:
            reasons = sorted(LABELS[field] for field in missing_fields(query, values, quarter)) or ["Query expression"]
        decisions.append(dict(code=code, listing=key, name=row["name"], status=status, reasons=reasons))
    return decisions


async def run_scan(sessions, client, cache, *, owner, token, query_text, latest_results, now, codes=()):
    query = compile_query(query_text)
    master, events = await asyncio.gather(technical_instruments(client), market.calendar(client, cache, now, sessions=sessions))
    eligible = listings(master)
    if not eligible:
        raise ValueError("Upstox returned no eligible NSE or BSE equity listings.")
    comparison = comparison_listings(master, eligible, codes) if codes else {}
    if comparison:
        eligible = sorted(set(comparison.values()) - {None})

    days = {venue: market_days(now, events, venue) for venue in MARKETS}
    if not any(day for day, _ in days.values()):
        raise ValueError("No verified NSE or BSE trading session is available.")
    instruments = {listing: f"{listing[:3]}_EQ|{master[listing]['isin']}" for listing in eligible}
    guard = QuoteGuard(cache, owner, "bottom-fishing-upstox-v1", instruments.values())
    issues = set()
    try:
        quotes = await upstox_data.quotes(client, guard, token, instruments.values())
    except upstox_data.UpstoxUnavailable as exc:
        quotes = {}
        issues.add(exc.code)
    captured = datetime.now(INDIA)
    rows = {}
    for listing, instrument in instruments.items():
        day, prior = days[listing[:3]]
        rows[listing] = {"instrument": instrument, "name": master[listing].get("name") or listing,
                         "values": valid_quote(quotes.get(instrument, {}), day, captured), "day": day, "prior": prior,
                         "quarter": required_quarter(day) if latest_results and day else None}

    # Keep the evidence and resume cursor isolated to the credential and its owner.
    private_hash = hashlib.sha256(f"{owner}:{token}".encode()).hexdigest()
    scope = f"bottom:upstox-screen:v1:{private_hash}"
    attempted, waiting = await warm_missing(client, cache, guard, token, rows, query, scope, issues,
                                           comparison=bool(comparison))
    result = build_report(query, rows, days, captured, issues, attempted, waiting)
    if comparison:
        result["comparison"] = comparison_rows(query, rows, comparison)
    return result


async def scan(sessions, *, owner, query_text, latest_results=False, codes=()):
    token = upstox_data.owner_token(owner)
    if not token:
        raise ValueError("Connect your own Upstox Analytics Token to run this screener.")
    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        result = await run_scan(sessions, client, cache, owner=owner, token=token, query_text=query_text,
                                latest_results=latest_results, now=datetime.now(INDIA), codes=codes)
    if result["warnings"]:
        log.info("Private Upstox scan reported %s unresolved listings and %s warnings",
                 result["unresolved"], len(result["warnings"]))
    return result
