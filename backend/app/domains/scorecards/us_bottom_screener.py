"""Deterministic Stage 2 discovery from US exchange listings and completed daily closes."""
import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from statistics import mean
from urllib.parse import quote

import httpx
from lxml import etree, html

from app.domains.dashboard.distribution_prices import VENUES
from app.domains.dashboard.distribution_reference import NASDAQ_HEADERS, number, us_directory, us_ticker
from app.domains.dashboard.distribution_us import common_equity, sec_directory
from app.domains.indmoney_us.alpaca_quotes import MIC
from .research import NEW_YORK, download

UNIVERSE_LIMIT = 100
SESSIONS = 21
VENUE_SET = {"NASDAQ", "NYSE", "NYSEAMERICAN"}
SUMMARY = "Find potential reversals among the 100 largest eligible US equities by market cap using completed daily closes."
METHOD = "Looks for a close at least 12% below its prior 20-session high and within 12% of its prior 20-session low, with a gain on the latest session and a close back above its prior five-session average. The previous close must be at or below its own prior five-session average. Minimum closing price $5."
SOURCE = "Nasdaq and SEC listing directories · Nasdaq or Yahoo Finance daily closes"
log = logging.getLogger(__name__)
PUBLIC_ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OSError, OverflowError, etree.LxmlError)


def eligible_listings(directory, issuers, today):
    rows = []
    for group in directory.values():
        # If a provider-normalized ticker is ambiguous, never pick a share class by guesswork.
        if len(group) != 1:
            continue
        row = group[0]
        venue, symbol = row["venue"], row["symbol"]
        if (venue not in VENUE_SET or not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or not common_equity(row)
                or not 0 <= (today - date.fromisoformat(row["as_of"])).days <= 7
                or not (cik := issuers.get(f"{venue}:{us_ticker(symbol)}"))):
            continue
        rows.append({**row, "identity": {
            "instrument": f"{venue}:{symbol}", "symbol": symbol, "listing_mic": MIC[venue],
            "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol,
        }})
    return sorted(rows, key=lambda row: (-row["cap"], row["venue"], row["symbol"]))[:UNIVERSE_LIMIT]


def daily_closes(result, venue, ticker, end):
    meta = result["meta"]
    if (meta.get("symbol") != ticker or meta.get("currency") != "USD"
            or meta.get("exchangeName") not in VENUES[venue]
            or meta.get("instrumentType") != "EQUITY"):
        return {}
    dates = result["timestamp"]
    raw = result["indicators"]["quote"][0]["close"]
    adjusted = result["indicators"]["adjclose"][0]["adjclose"]
    return {day: (close, comparable) for stamp, close, comparable in zip(dates, raw, adjusted, strict=True)
            if (day := datetime.fromtimestamp(stamp, NEW_YORK).date()) <= end and day.weekday() < 5}


def nasdaq_closes(data, ticker, end):
    if us_ticker(data["symbol"]) != us_ticker(ticker):
        return {}
    result = {}
    for row in data["tradesTable"]["rows"]:
        day = datetime.strptime(row["date"], "%m/%d/%Y").date()
        if day <= end and day.weekday() < 5:
            result[day] = number(row["close"].replace("$", ""))
    prices = [result[day] for day in sorted(result)[-SESSIONS:]]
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
                result[day] = (number(cells[4]), number(cells[5]))
            if len(result) >= 50:
                break
        return result
    return {}


@lru_cache(maxsize=128)
def session_schedule(today):
    from exchange_calendars import get_calendar

    calendar = get_calendar("XNYS")
    return [(session.date(), calendar.session_close(session).to_pydatetime().astimezone(NEW_YORK))
            for session in calendar.sessions_in_range(today - timedelta(days=45), today)]


def completed_sessions(now):
    local = now.astimezone(NEW_YORK)
    completed = [(day, close) for day, close in session_schedule(local.date()) if close <= local]
    return tuple(day for day, _ in completed[-SESSIONS:]), completed[-1][1]


def usable_days(prices, sessions):
    return sum(
        day in prices and all(number(value) is not None for value in prices[day])
        for day in sessions
    )


async def fetch_closes(client, venue, symbol, sessions):
    end = sessions[-1]
    ticker = us_ticker(symbol)
    yahoo = quote(ticker, safe="")
    nasdaq = quote(symbol, safe="")
    start_epoch = int(datetime.combine(sessions[0], datetime.min.time(), NEW_YORK).timestamp())
    end_epoch = int(datetime.combine(end + timedelta(days=1), datetime.min.time(), NEW_YORK).timestamp())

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
            params={"assetclass": "stocks", "fromdate": sessions[0].isoformat(),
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
                                     params={"period1": start_epoch, "period2": end_epoch, "interval": "1d"})
                if usable_days(prices, sessions) == len(sessions) or host == "query2":
                    return prices
            except PUBLIC_ERRORS:
                if host == "query2":
                    raise

    sources = (("Yahoo Finance chart", fetch_yahoo_chart), ("Nasdaq", fetch_nasdaq),
               ("Yahoo Finance history", fetch_yahoo_page))
    gaps = {}
    for source, fetch_prices in sources:
        try:
            prices = await fetch_prices()
            covered = usable_days(prices, sessions)
            if covered == len(sessions):
                return prices, source, {}
            gaps[source] = f"{covered}/{len(sessions)} verified closes"
        except httpx.HTTPStatusError as exc:
            gaps[source] = f"HTTP {exc.response.status_code}"
        except (TimeoutError, httpx.TimeoutException):
            gaps[source] = "Request timed out"
        except PUBLIC_ERRORS as exc:
            gaps[source] = f"Unusable response ({type(exc).__name__})"
    return {}, None, gaps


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


async def discover(client, cache, now):
    sessions, close = await asyncio.to_thread(completed_sessions, now)
    key = f"screeners:us-bottom:v2:{sessions[-1]}"
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    async with cache.lock(key + ":lock", timeout=245, blocking_timeout=200):
        saved = json.loads(await cache.get(key) or "{}")
        result = saved.get("result")
        if result and (result["status"] == "completed" or saved["retry_after"] > now.timestamp() + loop.time() - started_at):
            return result
        result = await scan(client, cache, now.astimezone(NEW_YORK).date(), sessions, close,
                            previous=result)
        retry_after = now.timestamp() + loop.time() - started_at + 60
        await cache.set(key, json.dumps({"result": result, "retry_after": retry_after},
                                        allow_nan=False), ex=3600)
        return result


async def scan(client, cache, today, sessions, close, *, previous=None):
    directory, issuers = await asyncio.gather(us_directory(client, cache, today), sec_directory(client, cache, today))
    if not directory or not issuers:
        raise ValueError("The Nasdaq or SEC US listing directory is unavailable.")
    candidates = eligible_listings(directory, issuers, today)
    if not candidates:
        raise ValueError("No current US equities could be verified against both listing directories.")
    gate = asyncio.Semaphore(12)

    async def check(row):
        async with gate:
            prices, source, errors = await fetch_closes(client, row["venue"], row["symbol"], sessions)
        if not source:
            return {"outcome": "unassessed", "provider_errors": errors}
        values = evaluate(prices, sessions)
        return {**values, "outcome": "matched" if all(values["filters"].values()) else "excluded",
                "price_source": source}

    def listing(row):
        return row["identity"]["instrument"]

    recovered = {listing(row): row for row in (previous or {}).get("report", {}).get("assessments", [])
                 if row["outcome"] != "unassessed"}
    assessed = {}
    for row in candidates:
        prior = recovered.get(listing(row))
        if prior and prior["identity"] == row["identity"]:
            assessed[listing(row)] = prior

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
            assessed[listing(row)] = recorded(row, await check(row))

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

    assessments = [assessed[listing(row)] for row in candidates]
    unknown = sum(row["outcome"] == "unassessed" for row in assessments)
    matches = sorted((row for row in assessments if row["outcome"] == "matched"),
                     key=lambda row: (-row["drawdown_percent"], row["exchange"], row["symbol"]))
    covered_venues = {row["venue"] for group in directory.values() for row in group
                      if 0 <= (today - date.fromisoformat(row["as_of"])).days <= 7}
    absent = VENUE_SET - covered_venues
    issues = []
    if absent:
        issues.append("Listing directory unavailable for " + ", ".join(sorted(absent)) + ".")
    if unknown:
        issues.append(f"{unknown} listings lack a verified 21-session price history through {sessions[-1]}.")
        log.warning("US Bottom Fishing session %s assessed %s/%s listings",
                    sessions[-1], len(candidates) - unknown, len(candidates))
    return {
        "status": "failed" if unknown == len(candidates) else "partial" if issues else "completed",
        "market_as_of": close.isoformat(),
        "report": {"rows": matches, "assessments": assessments, "total": len(matches),
                   "universe_size": len(candidates), "unknown": unknown, "source": SOURCE,
                   "summary": SUMMARY, "methodology": METHOD},
        **({"error": " ".join(issues)} if issues else {}),
    }
