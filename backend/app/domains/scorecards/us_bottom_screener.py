"""Deterministic Stage 2 discovery from US exchange listings and completed daily closes."""
import asyncio
import json
import re
from datetime import date, datetime, time, timedelta
from statistics import mean
from urllib.parse import quote

import httpx
from lxml import etree, html

from app.domains.dashboard.distribution_prices import VENUES
from app.domains.dashboard.distribution_reference import number, us_directory, us_ticker
from app.domains.dashboard.distribution_us import common_equity, sec_directory
from app.domains.indmoney_us.alpaca_quotes import MIC
from .research import NEW_YORK, download

UNIVERSE_LIMIT = 100
SESSIONS = 21
VENUE_SET = {"NASDAQ", "NYSE", "NYSEAMERICAN"}
SUMMARY = "Find potential reversals among the 100 largest eligible US equities by market cap using completed daily closes."
METHOD = "Looks for a close at least 12% below its prior 20-session high and within 12% of its prior 20-session low, with a gain on the latest session and a close back above its prior five-session average. Minimum closing price $5."
SOURCE = "Nasdaq and SEC listing directories · Nasdaq or Yahoo Finance daily closes"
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


def daily_closes(result, venue, ticker, end, *, benchmark=False):
    meta = result["meta"]
    if (meta.get("symbol") != ticker or meta.get("currency") != "USD"
            or meta.get("exchangeName") not in VENUES[venue]
            or meta.get("instrumentType") != ("ETF" if benchmark else "EQUITY")):
        return {}
    dates = result["timestamp"]
    raw = result["indicators"]["quote"][0]["close"]
    adjusted = result["indicators"]["adjclose"][0]["adjclose"]
    return {day: (close, comparable) for stamp, close, comparable in zip(dates, raw, adjusted, strict=True)
            if (day := datetime.fromtimestamp(stamp, NEW_YORK).date()) <= end and day.weekday() < 5}


def nasdaq_closes(data, ticker, end):
    if us_ticker(data["symbol"]) != ticker:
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


async def fetch_closes(client, venue, ticker, end, *, benchmark=False):
    # The exchange and SEC directories have already agreed on venue and ticker.
    best = {}
    try:
        url = f"https://api.nasdaq.com/api/quote/{quote(ticker, safe='')}/historical"
        params = {"assetclass": "etf" if benchmark else "stocks", "fromdate": (end - timedelta(days=45)).isoformat(),
                  "todate": (end + timedelta(days=1)).isoformat(), "limit": 50}
        response = await download(client, url, 350_000, params=params, timeout=5)
        prices = nasdaq_closes(json.loads(response)["data"], ticker, end)
        if len(prices) >= SESSIONS and end in prices:
            return prices
        best = prices
    except PUBLIC_ERRORS:
        pass
    try:
        url = f"https://finance.yahoo.com/quote/{quote(ticker, safe='')}/history/"
        response = await download(client, url, 3_000_000, headers={"Accept": "text/html"}, timeout=6)
        prices = await asyncio.to_thread(yahoo_history, response, url, end)
        if len(prices) >= SESSIONS and max(prices) >= max(best, default=date.min):
            return prices
    except PUBLIC_ERRORS:
        pass
    for host in ("query1", "query2"):
        try:
            url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}"
            response = await download(client, url, 350_000, params={"range": "3mo", "interval": "1d"}, timeout=5)
            result = json.loads(response)["chart"]["result"][0]
            prices = daily_closes(result, venue, ticker, end, benchmark=benchmark)
            if len(prices) >= SESSIONS and max(prices) >= max(best, default=date.min):
                return prices
        except PUBLIC_ERRORS:
            continue
    return best


def evaluate(prices, sessions):
    if any(day not in prices for day in sessions):
        return None
    latest = number(prices[sessions[-1]][0])
    closes = [number(prices[day][1]) for day in sessions]
    if latest is None or None in closes:
        return None
    close, prior = closes[-1], closes[:-1]
    high, low = max(prior), min(prior)
    drawdown = 1 - close / high
    matched = (latest >= 5 and drawdown >= .12 and close <= 1.12 * low
               and close > prior[-1] and prior[-1] <= mean(prior[-6:-1]) and close > mean(prior[-5:]))
    return {"close": round(latest, 2), "drawdown_percent": round(100 * drawdown, 2)} if matched else {}


async def discover(client, cache, now):
    local = now.astimezone(NEW_YORK)
    today = local.date()
    end = today if local.time() >= time(16) else today - timedelta(days=1)
    while end.weekday() >= 5:
        end -= timedelta(days=1)
    key = f"screeners:us-bottom:v1:{end}"
    async with cache.lock(key + ":lock", timeout=230, blocking_timeout=200):
        saved = await cache.get(key)
        if saved:
            return json.loads(saved)
        result = await scan(client, cache, today, end)
        if result["status"] != "failed":
            full = result["status"] == "completed" and result["market_as_of"][:10] == end.isoformat()
            await cache.set(key, json.dumps(result, allow_nan=False), ex=3600 if full else 300)
        return result


async def scan(client, cache, today, end):
    directory, issuers, benchmark = await asyncio.gather(
        us_directory(client, cache, today),
        sec_directory(client, cache, today),
        fetch_closes(client, "NASDAQ", "QQQ", end, benchmark=True),
    )
    sessions = sorted(day for day, (raw, _) in benchmark.items() if raw is not None)[-SESSIONS:]
    if len(sessions) != SESSIONS or (end - sessions[-1]).days > 4:
        raise ValueError("US completed-session history is unavailable from the price provider.")
    if not directory or not issuers:
        raise ValueError("The Nasdaq or SEC US listing directory is unavailable.")
    candidates = eligible_listings(directory, issuers, today)
    if not candidates:
        raise ValueError("No current US equities could be verified against both listing directories.")
    gate = asyncio.Semaphore(8)

    async def check(row):
        async with gate:
            prices = await fetch_closes(client, row["venue"], us_ticker(row["symbol"]), sessions[-1])
        match = evaluate(prices, sessions)
        if not match:
            return match
        return {"exchange": row["venue"], "symbol": row["symbol"], "name": row["name"] or row["symbol"],
                "identity": row["identity"], **match}

    matches = await asyncio.gather(*(check(row) for row in candidates))
    unknown = matches.count(None)
    if unknown == len(candidates):
        raise ValueError("No US listing returned an exact, complete 21-session price series.")
    rows = sorted((row for row in matches if row), key=lambda row: (-row["drawdown_percent"], row["exchange"], row["symbol"]))
    covered_venues = {row["venue"] for group in directory.values() for row in group
                      if 0 <= (today - date.fromisoformat(row["as_of"])).days <= 7}
    absent = VENUE_SET - covered_venues
    error = ("Listing directory unavailable for " + ", ".join(sorted(absent)) + ".") if absent else None
    return {
        "status": "partial" if unknown or absent else "completed",
        "market_as_of": datetime.combine(sessions[-1], time(16), NEW_YORK).isoformat(),
        "report": {"rows": rows, "total": len(rows), "universe_size": len(candidates), "unknown": unknown,
                   "error": error, "source": SOURCE},
    }
