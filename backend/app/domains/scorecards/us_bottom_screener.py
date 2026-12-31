"""Deterministic Stage 2 discovery from US exchange listings and completed daily closes."""
import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta
from statistics import mean
from urllib.parse import quote

import httpx
from lxml import etree, html

from app.domains.dashboard.distribution_prices import VENUES
from app.domains.dashboard.distribution_reference import NASDAQ_HEADERS, number, us_directory, us_ticker
from app.domains.dashboard.distribution_us import common_equity, sec_directory
from app.domains.indmoney_us.alpaca_quotes import MIC
from .research import NEW_YORK, download
from .us_market_sessions import completed_sessions, session_schedule

UNIVERSE_LIMIT = 100
SESSIONS = 21
FALLBACK_SESSIONS = 5
VENUE_SET = {"NASDAQ", "NYSE", "NYSEAMERICAN"}
SUMMARY = "Find potential reversals among the 100 largest eligible US equities by market cap using completed daily closes."
METHOD = "Looks for a close at least 12% below its prior 20-session high and within 12% of its prior 20-session low, with a gain on the latest session and a close back above its prior five-session average. The previous close must be at or below its own prior five-session average. Minimum closing price $5."
SOURCE = "Nasdaq and SEC listing directories · Nasdaq or Yahoo Finance daily closes"
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
    "Accept": "application/json",
}
log = logging.getLogger(__name__)
PUBLIC_ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OSError, OverflowError, etree.LxmlError)


def eligible_listings(directory, issuers, today, *, earliest=None, limit=UNIVERSE_LIMIT):
    rows = []
    for group in directory.values():
        # If a provider-normalized ticker is ambiguous, never pick a share class by guesswork.
        if len(group) != 1:
            continue
        row = group[0]
        venue, symbol = row["venue"], row["symbol"]
        as_of = date.fromisoformat(row["as_of"])
        if (venue not in VENUE_SET or not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or not common_equity(row)
                or not 0 <= (today - as_of).days <= 7 or (earliest is not None and as_of < earliest)
                or not (cik := issuers.get(f"{venue}:{us_ticker(symbol)}"))):
            continue
        rows.append({**row, "identity": {
            "instrument": f"{venue}:{symbol}", "symbol": symbol, "listing_mic": MIC[venue],
            "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol,
        }})
    return sorted(rows, key=lambda row: (-row["cap"], row["venue"], row["symbol"]))[:limit]


def daily_closes(result, venue, ticker, end):
    meta = result["meta"]
    if (meta.get("symbol") != ticker or meta.get("currency") != "USD"
            or meta.get("exchangeName") not in VENUES[venue]
            or meta.get("instrumentType") != "EQUITY"):
        return {}
    if any(datetime.fromtimestamp(event["date"], NEW_YORK).date() > end
           for event in result.get("events", {}).get("splits", {}).values()):
        # A later split can rewrite adjusted prices in an earlier window.
        return {}
    dates = result["timestamp"]
    raw = result["indicators"]["quote"][0]["close"]
    adjusted = result["indicators"]["adjclose"][0]["adjclose"]
    prices = {}
    for stamp, close, comparable in zip(dates, raw, adjusted, strict=True):
        day = datetime.fromtimestamp(stamp, NEW_YORK).date()
        if day <= end and day.weekday() < 5:
            if day in prices:
                return {}
            prices[day] = (close, comparable)
    return prices


def nasdaq_closes(data, ticker, end):
    if us_ticker(data["symbol"]) != us_ticker(ticker):
        return {}
    result = {}
    for row in data["tradesTable"]["rows"]:
        day = datetime.strptime(row["date"], "%m/%d/%Y").date()
        if day <= end and day.weekday() < 5:
            if day in result:
                return {}
            result[day] = number(row["close"].replace("$", ""))
    prices = [result[day] for day in sorted(result)[-(SESSIONS + FALLBACK_SESSIONS):]]
    # Require a corporate-action-adjusted feed for large discontinuities.
    if any(p is None for p in prices) or any(abs(after / before - 1) >= .12 for before, after in zip(prices, prices[1:])):
        return {}
    return {day: (price, price) for day, price in result.items()}


def yahoo_history(data, url, end):
    document = html.fromstring(data)
    if (document.xpath('string(//link[@rel="canonical"]/@href)') != url
            or not document.xpath('//*[normalize-space(text())="Currency in USD"]')):
        return {}
    for table in document.xpath("//table[thead//th]"):
        headers = [" ".join(cell.text_content().split()) for cell in table.xpath("./thead//th")]
        if len(headers) != 7 or headers[0] != "Date" or not headers[5].startswith("Adj Close"):
            continue
        result = {}
        for row in table.xpath("./tbody/tr"):
            cells = [cell.text_content().strip() for cell in row.xpath("./td")]
            if len(cells) != 7:
                continue  # Non-price rows include corporate action notices.
            day = datetime.strptime(cells[0], "%b %d, %Y").date()
            if day <= end and day.weekday() < 5:
                if day in result:
                    return {}
                result[day] = (number(cells[4]), number(cells[5]))
            if len(result) >= 50:
                break
        return result
    return {}


def usable_days(prices, sessions):
    return sum(
        day in prices and all(number(value) is not None for value in prices[day])
        for day in sessions
    )


def prior_windows(days):
    return tuple(days[end - SESSIONS:end] for end in range(len(days), SESSIONS - 1, -1))


def latest_verified_window(prices, windows):
    return next((days for days in windows if usable_days(prices, days) == SESSIONS), ())


async def fetch_closes(client, venue, symbol, sessions, *, prior_sessions=()):
    end = sessions[-1]
    ticker = us_ticker(symbol)
    yahoo = quote(ticker, safe="")
    nasdaq = quote(symbol, safe="")
    start = (prior_sessions or sessions)[0]
    windows = prior_windows(prior_sessions)

    def chart(response):
        return daily_closes(json.loads(response)["chart"]["result"][0], venue, ticker, end)

    async def fetch(url, parser, *, limit=350_000, **options):
        async with asyncio.timeout(4):
            response = await download(client, url, limit, timeout=4, **options)
            return await asyncio.to_thread(parser, response)

    async def fetch_nasdaq():
        return await fetch(
            f"https://api.nasdaq.com/api/quote/{nasdaq}/historical",
            lambda response: nasdaq_closes(json.loads(response)["data"], symbol, end),
            headers=NASDAQ_HEADERS,
            params={"assetclass": "stocks", "fromdate": start.isoformat(),
                    "todate": (end + timedelta(days=1)).isoformat(), "limit": 50},
        )

    async def fetch_yahoo_page():
        url = f"https://finance.yahoo.com/quote/{yahoo}/history/"
        return await fetch(url, lambda response: yahoo_history(response, url, end),
                           limit=3_000_000, headers={"Accept": "text/html"})

    async def fetch_yahoo_chart():
        for host in ("query1", "query2"):
            try:
                prices = await fetch(f"https://{host}.finance.yahoo.com/v8/finance/chart/{yahoo}", chart,
                                     params={"range": "3mo", "interval": "1d", "events": "splits"})
                if usable_days(prices, sessions) == len(sessions) or host == "query2":
                    return prices
            except PUBLIC_ERRORS:
                if host == "query2":
                    raise

    sources = (("Yahoo Finance chart", fetch_yahoo_chart), ("Nasdaq", fetch_nasdaq),
               ("Yahoo Finance history", fetch_yahoo_page))
    gaps = {}
    prior_prices, prior_source, prior_day = {}, None, date.min
    for source, fetch_prices in sources:
        try:
            prices = await fetch_prices()
            covered = usable_days(prices, sessions)
            if covered == len(sessions):
                return prices, source, {}
            missing = [day.isoformat() for day in sessions if not usable_days(prices, (day,))]
            listed = ", ".join(missing[:3]) + ("…" if len(missing) > 3 else "")
            gaps[source] = f"{covered}/{len(sessions)} verified closes (missing {listed})"
            verified = latest_verified_window(prices, windows)
            if verified and verified[-1] > prior_day:
                prior_prices, prior_source, prior_day = prices, source, verified[-1]
        except httpx.HTTPStatusError as exc:
            gaps[source] = f"HTTP {exc.response.status_code}"
        except (TimeoutError, httpx.TimeoutException):
            gaps[source] = "Request timed out"
        except PUBLIC_ERRORS as exc:
            gaps[source] = f"Unusable response ({type(exc).__name__})"
    return prior_prices, prior_source, gaps


def evaluate(prices, sessions):
    latest = number(prices[sessions[-1]][0])
    closes = [number(prices[day][1]) for day in sessions]
    close, prior = closes[-1], closes[:-1]
    high, low = max(prior), min(prior)
    average, previous_average = mean(prior[-5:]), mean(prior[-6:-1])
    drawdown = 1 - close / high
    filters = {
        "minimum_price": latest >= 5,
        "drawdown": drawdown >= .12,
        "near_low": close <= 1.12 * low,
        "up_day": close > prior[-1],
        "reclaimed_average": prior[-1] <= previous_average and close > average,
    }
    return {
        "close": round(latest, 2), "drawdown_percent": round(100 * drawdown, 2),
        "prior_high": round(high, 2), "prior_low": round(low, 2),
        "prior_average": round(average, 2), "day_change_percent": round(100 * (close / prior[-1] - 1), 2),
        "filters": filters,
    }


async def discover(client, cache, now, *, sessions=None):
    if sessions is not None:
        from . import us_bottom_edition

        return await us_bottom_edition.discover(client, cache, sessions, now)
    calendar_days, close = completed_sessions(now, SESSIONS + FALLBACK_SESSIONS)
    prior_sessions, sessions = calendar_days[:-1], calendar_days[-SESSIONS:]
    today = now.astimezone(NEW_YORK).date()
    key = f"screeners:us-bottom:v4:{sessions[-1]}"
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    async with cache.lock(key + ":lock", timeout=245, blocking_timeout=200):
        saved = json.loads(await cache.get(key) or "{}")
        result = saved.get("result")
        if result and (result["status"] == "completed" or saved["retry_after"] > now.timestamp() + loop.time() - started_at):
            return result
        result = await scan(client, cache, today, sessions, close, previous=result,
                            prior_sessions=prior_sessions)
        retry_after = now.timestamp() + loop.time() - started_at + 60
        await cache.set(key, json.dumps({"result": result, "retry_after": retry_after},
                                        allow_nan=False), ex=3600)
        return result


async def read_current(db, now):
    from . import us_bottom_edition

    return await us_bottom_edition.read_current(db, now)


async def serve(sessions):
    from . import us_bottom_edition

    await us_bottom_edition.serve(sessions)


async def current_universe(client, cache, today, *, earliest=None, limit=UNIVERSE_LIMIT, refresh_venues=(),
                           receipt=None, cutoff=None, retained_only=False):
    if receipt is not None:
        from .us_rule_directory import acquire

        return await acquire(client, cache, cutoff, earliest, limit=limit, receipt=receipt,
                             refresh=bool(refresh_venues), prefer_cached=True, retained_only=retained_only)
    directory_read = (us_directory(client, cache, today, refresh_venues=refresh_venues)
                      if refresh_venues else us_directory(client, cache, today))
    directory, issuers = await asyncio.gather(directory_read, sec_directory(client, cache, today))
    if not directory or not issuers:
        raise ValueError("The Nasdaq or SEC US listing directory is unavailable.")
    candidates = eligible_listings(directory, issuers, today, earliest=earliest, limit=limit)
    if not candidates:
        raise ValueError("No current US equities could be verified against both listing directories.")
    oldest = earliest or today - timedelta(days=7)
    venues = {row["venue"] for group in directory.values() for row in group
              if oldest <= date.fromisoformat(row["as_of"]) <= today}
    return candidates, VENUE_SET - venues


async def scan(client, cache, today, sessions, close, *, previous=None, prior_sessions=(), manifest=None):
    if manifest is None:
        candidates, absent = await current_universe(client, cache, today)
    else:
        candidates, absent = manifest["candidates"], manifest.get("missing_venues", ())
    gate = asyncio.Semaphore(12)
    windows = prior_windows(prior_sessions)
    schedule = dict(session_schedule(today)) if windows else {}
    prior_closes = {days[-1]: schedule[days[-1]] for days in windows}

    def outcome(prices, dates, source):
        values = evaluate(prices, dates)
        return {**values, "outcome": "matched" if all(values["filters"].values()) else "excluded",
                "price_source": source}

    def listing(row):
        return row["identity"]["instrument"]

    previous = previous or {}
    recovered = {listing(row): row for row in previous.get("report", {}).get("assessments", [])}
    assessed, fallback = {}, {}
    prior_saved_day = next((day for day, stamp in prior_closes.items()
                            if previous.get("market_as_of") == stamp.isoformat()), None)
    for row in candidates:
        saved = recovered.get(listing(row))
        if not saved or saved["identity"] != row["identity"]:
            continue
        if previous.get("market_as_of") == close.isoformat():
            assessed[listing(row)] = saved
        elif prior_saved_day and saved["outcome"] != "unassessed":
            fallback.setdefault(prior_saved_day, {})[listing(row)] = saved

    async def run_pending():
        pending = [row for row in candidates
                   if assessed.get(listing(row), {}).get("outcome") not in {"matched", "excluded"}]
        # Start with listings the first attempt did not have time to finish.
        pending.sort(key=lambda row: "Scan" not in assessed.get(listing(row), {}).get("provider_errors", {}))

        def recorded(row, outcome):
            return {
                "exchange": row["venue"], "symbol": row["symbol"], "name": row["name"] or row["symbol"],
                "market_cap": row["cap"], "identity": row["identity"], **outcome,
            }

        async def save_outcome(row):
            key = listing(row)
            async with gate:
                prices, source, errors = await fetch_closes(
                    client, row["venue"], row["symbol"], sessions, prior_sessions=prior_sessions)
            if source and not errors:
                assessed[key] = recorded(row, outcome(prices, sessions, source))
            else:
                assessed[key] = recorded(row, {"outcome": "unassessed", "provider_errors": errors})
                if source:
                    for days in windows:
                        if usable_days(prices, days) == SESSIONS:
                            by_listing = fallback.setdefault(days[-1], {})
                            by_listing[key] = recorded(row, outcome(prices, days, source))

        try:
            async with asyncio.timeout(80):
                async with asyncio.TaskGroup() as group:
                    for row in pending:
                        group.create_task(save_outcome(row))
        except TimeoutError:
            for row in pending:
                if listing(row) not in assessed:
                    assessed[listing(row)] = recorded(row, {
                        "outcome": "unassessed",
                        "provider_errors": {"Scan": "Price retrieval exceeded the attempt window"},
                    })

    await run_pending()
    if any(row["outcome"] == "unassessed" for row in assessed.values()):
        await asyncio.sleep(2)
        await run_pending()

    latest = [assessed[listing(row)] for row in candidates]
    latest_unknown = sum(row["outcome"] == "unassessed" for row in latest)
    fallback_day = max(fallback, default=None) if latest_unknown == len(latest) else None
    if fallback_day is not None:
        # Keep a single cutoff for every result in a report.
        verified = fallback[fallback_day]
        assessments = [{**row, **verified.get(listing(row), {}), "provider_errors": row["provider_errors"]}
                       for row in latest]
    else:
        assessments = latest
    unknown = sum(row["outcome"] == "unassessed" for row in assessments)
    matches = sorted((row for row in assessments if row["outcome"] == "matched"),
                     key=lambda row: (-row["drawdown_percent"], row["exchange"], row["symbol"]))
    issues = []
    if absent:
        issues.append("Listing directory unavailable for " + ", ".join(sorted(absent)) + ".")
    if latest_unknown:
        issues.append(f"{latest_unknown} listings lack a verified 21-session price history through {sessions[-1]}.")
        log.warning("US Bottom Fishing session %s assessed %s/%s listings",
                    sessions[-1], len(candidates) - latest_unknown, len(candidates))
    if fallback_day is not None:
        issues.append(f"Showing verified {fallback_day} matches for review. Current Stage 2 receives no Bottom Fishing matches.")
    return {
        "status": "failed" if unknown == len(candidates) else "partial" if issues else "completed",
        "market_as_of": (prior_closes[fallback_day] if fallback_day is not None else close).isoformat(),
        "report": {"rows": matches, "assessments": assessments, "total": len(matches),
                   "universe_size": len(candidates), "unknown": unknown, "source": SOURCE,
                   "summary": SUMMARY, "methodology": METHOD,
                   "query_coverage": {"universe": len(candidates), "matched": len(matches),
                                      "rejected": len(assessments) - len(matches) - unknown,
                                      "unresolved": unknown, "accounted": len(assessments)},
                   **({"stale": True, "expected_session": sessions[-1].isoformat()} if fallback_day is not None else {})},
        **({"error": " ".join(issues)} if issues else {}),
    }
