"""Public classification and peer data. Cache only public issuer facts."""

import asyncio
import csv
import io
import json
import logging
import math
import os
import re
from datetime import date, timedelta
from statistics import median
from zipfile import BadZipFile, ZipFile
from urllib.parse import quote

import httpx
from lxml import etree, html

from app.domains.bottom_fishing import screen_ratios
from app.domains.scorecards.research import download

ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError, etree.LxmlError)
log = logging.getLogger(__name__)
NASDAQ_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://www.nasdaq.com/market-activity/stocks/screener",
    "Origin": "https://www.nasdaq.com",
    "Accept": "application/json,text/plain,*/*",
}


def number(value):
    try:
        n = float(str(value).strip().replace(",", ""))
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError):
        return None


def us_ticker(value):
    return re.sub(r"[./]", "-", value.upper())


def industry_group(name):
    value = name.lower()
    for pattern, group in [
        (r"\bbanks?\b|major banks|commercial bank", "Banks"),
        (r"semiconductor", "Semiconductors"),
        (r"pharma|drug manufact", "Pharmaceuticals"),
        (
            r"software|it services|computers? .*(software|programming)",
            "Software and IT services",
        ),
        (r"aerospace|defen[cs]e", "Aerospace and defence"),
        (
            r"oil.*(production|exploration)|exploration.*production",
            "Oil and gas exploration",
        ),
    ]:
        if re.search(pattern, value):
            return group
    return name.strip()


def relative(own, peers, metric):
    peers = [n for v in peers if (n := number(v)) is not None]
    multiple = number(own)
    if multiple is None or len(peers) < 5:
        return {}
    benchmark = median(peers)
    ratio = multiple / benchmark
    return dict(
        valuation=(
            "Discount" if ratio < 0.8 else "Premium" if ratio > 1.2 else "In line"
        ),
        multiple=multiple,
        median=benchmark,
        peers=len(peers),
        metric=metric,
    )


def parse_amfi(data):
    # The AMFI workbook publishes one worksheet. Use its column references so
    # omitted blank cells cannot shift an ISIN, symbol or classification.
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        with ZipFile(io.BytesIO(data)) as book:
            def xml(name):
                if book.getinfo(name).file_size > 32 * 1024 * 1024:
                    raise ValueError("Oversized AMFI worksheet")
                return etree.fromstring(book.read(name), parser)
            strings = []
            if "xl/sharedStrings.xml" in book.namelist():
                strings = ["".join(si.itertext()) for si in xml("xl/sharedStrings.xml").findall("{*}si")]
            sheet = xml("xl/worksheets/sheet1.xml")
    except (BadZipFile, KeyError, etree.XMLSyntaxError) as exc:
        raise ValueError("Invalid AMFI workbook") from exc

    columns = None
    result = {}
    for row in sheet.iterfind(".//{*}sheetData/{*}row"):
        cells = {}
        for cell in row.iterfind("{*}c"):
            col = re.fullmatch(r"([A-Z]+)[0-9]+", cell.get("r", ""))
            if col is None:
                continue
            kind, value = cell.get("t"), cell.findtext("{*}v", "")
            if kind == "s":
                value = strings[int(value)]
            elif kind == "inlineStr":
                value = "".join(cell.itertext())
            cells[col[1]] = value.strip()
        if columns is None:
            if "ISIN" in cells.values():
                labels = {v: k for k, v in cells.items()}
                category = next((k for k,v in cells.items() if v.lower().startswith(("categori", "category"))), None)
                if category is None or "NSE Symbol" not in labels:
                    raise ValueError("AMFI classification columns missing")
                columns = (labels["ISIN"], labels["NSE Symbol"], category)
            continue
        isin, symbol, cap = (cells.get(k, "") for k in columns)
        cap = cap.capitalize()
        if re.fullmatch("IN[A-Z0-9]{10}", isin) and cap in {"Large cap", "Mid cap", "Small cap"}:
            result[isin] = [cap, symbol]
    if not result:
        raise ValueError("Empty AMFI list")
    return result


async def amfi(client, cache, today):
    for year in range(today.year, today.year - 2, -1):
        for month, day in ((12, 31), (6, 30)):
            end = date(year, month, day)
            if end >= today:
                continue
            key = f"distribution:amfi:2:{end}"
            saved = await cache.get(key)
            if saved:
                return json.loads(saved), end.isoformat()
            url = f"https://portal.amfiindia.com/spages/AverageMarketCapitalization{end:%d%b%Y}.xlsx"
            try:
                records = await asyncio.to_thread(
                    parse_amfi, await download(client, url)
                )
            except ERRORS:
                continue
            await cache.set(key, json.dumps(records), ex=86400 * 30)
            return records, end.isoformat()
    return {}, None


async def india_issuer(client, cache, symbol, today):
    # Public, verified issuer facts (not holdings or account data) can be reused
    # across snapshots and owners on the same source date.
    issuer_key = f"distribution:issuer:1:{today}:{symbol}"
    cached = await cache.get(issuer_key)
    if cached:
        return json.loads(cached)
    url = "https://www.screener.in/company/" + quote(symbol, safe="") + "/consolidated/"
    root = html.fromstring(await download(client, url))
    ref = screen_ratios.source(root)
    if not ref:
        return {}
    # Verify the page belongs to the requested listing before applying its industry.
    from app.domains.bottom_fishing.issuer import verify_issuer

    verify_issuer(root, symbol)
    name = root.xpath('string(//section[@id="peers"]//a[@title="Industry"])').strip()
    if not name:
        return {}
    industry = industry_group(name)
    facts = dict(
        industry=industry,
        source_industry=name,
        industry_source="Screener",
        industry_asof=today.isoformat(),
    )
    metric = "Price to book value" if industry == "Banks" else "Price to Earning"
    key = f"distribution:peers:1:{today}:{ref['industry']}:{metric}"
    saved = await cache.get(key)
    if saved:
        values = json.loads(saved)
    else:
        values = {}
        for page in range(1, 41):
            url = (
                "https://www.screener.in"
                + ref["industry"]
                + "?sort="
                + quote(metric.lower())
                + f"&page={page}"
            )
            try:
                result = screen_ratios.parse_page(
                    await download(client, url), metric, page
                )
            except ERRORS:
                return facts
            values.update({k: v[metric] for k, v in result["rows"].items()})
            if not result["more"]:
                break
        else:
            return facts
        await cache.set(key, json.dumps(values), ex=86400)
    valuation = relative(
        values.get(ref["id"]),
        [v for k, v in values.items() if k != ref["id"]],
        "P/B" if industry == "Banks" else "P/E",
    )
    if valuation:
        facts.update(
            valuation,
            valuation_source="Screener industry peers",
            valuation_asof=today.isoformat(),
        )
        await cache.set(issuer_key, json.dumps(facts, allow_nan=False), ex=86400)
    return facts


async def us_directory(client, cache, today, *, refresh_venues=()):
    legacy = {}
    for day in (today, today - timedelta(days=1)):
        previous = await cache.get(f"distribution:nasdaq:1:{day}")
        if previous:
            for symbol, rows in json.loads(previous).items():
                for row in rows:
                    legacy.setdefault(row["venue"], []).append({**row, "symbol": symbol, "as_of": day.isoformat()})
            break

    async def exchange_records(venue):
        key = f"distribution:nasdaq:2:{venue}"
        saved = json.loads(await cache.get(key) or "{}")
        exchange = "NYSEAMERICAN" if venue == "amex" else venue.upper()
        if saved.get("as_of") == today.isoformat() and exchange not in refresh_venues:
            return saved["rows"]
        url = f"https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&exchange={venue}&download=true"
        try:
            payload = json.loads(await download(client, url, 12_000_000, headers=NASDAQ_HEADERS, timeout=16))["data"]
            rows = payload["rows"]
            if not rows or len(rows) < int(payload.get("totalrecords") or 0):
                raise ValueError("Incomplete exchange directory")
            records = [
                {
                    "symbol": row["symbol"].strip().upper(),
                    "venue": exchange,
                    "industry": row.get("industry"),
                    "sector": row.get("sector"),
                    "cap": number(row.get("marketCap")),
                    "name": row.get("name"),
                    "as_of": today.isoformat(),
                }
                for row in rows if row.get("symbol")
            ]
        except ERRORS as exc:
            # A stale cached directory may identify listings but cannot supply
            # capitalization for a newer decision. Preserve the provider failure
            # instead of presenting this as a successful metadata refresh.
            log.warning("Nasdaq directory refresh failed exchange=%s requested=%s cached=%s error=%s",
                        exchange, today, saved.get("as_of"), type(exc).__name__)
            earlier = legacy.get(exchange, [])
            if earlier and earlier[0]["as_of"] > saved.get("as_of", ""):
                return earlier
            return saved.get("rows", [])
        await cache.set(key, json.dumps(dict(as_of=today.isoformat(), rows=records)), ex=86400 * 7)
        return records

    result = {}
    for rows in await asyncio.gather(*(exchange_records(v) for v in ("nasdaq", "nyse", "amex"))):
        for row in rows:
            result.setdefault(us_ticker(row["symbol"]), []).append(row)
    return result


def us_classification(row, today):
    as_of = row.get("as_of") or today.isoformat()
    facts = dict(
        industry_source="Nasdaq stock screener", industry_asof=as_of
    )
    industry = row.get("industry")
    if industry and industry.strip().lower() not in {"n/a", "na", "unknown", "-"}:
        facts.update(industry=industry_group(industry), source_industry=industry)
    cap = number(row.get("cap"))
    if cap:
        facts.update(
            cap=(
                "Large cap" if cap >= 1e10 else "Mid cap" if cap >= 2e9 else "Small cap"
            ),
            cap_source="Nasdaq USD market cap",
            cap_asof=as_of,
        )
    return facts


async def fmp_valuation(client, cache, symbol, today):
    key = os.getenv("FMP_API_KEY")
    if not key:
        return {}

    async def fetch(path, **params):
        response = await client.get(
            "https://financialmodelingprep.com/stable/" + path,
            params={**params, "apikey": key},
        )
        response.raise_for_status()
        return response.json()

    profiles = await fetch("profile", symbol=symbol)
    if not profiles:
        return {}
    profile = profiles[0]
    if (
        profile.get("symbol") != symbol
        or profile.get("currency") != "USD"
        or profile.get("isEtf")
        or profile.get("isFund")
    ):
        return {}
    industry = profile.get("industry")
    if not industry:
        return {}
    facts = us_classification(
        {"industry": industry, "cap": profile.get("marketCap")}, today
    )
    facts.update(
        industry_source="FMP company profile", cap_source="FMP company profile"
    )
    metric = (
        "priceToBookRatioTTM"
        if industry_group(industry) == "Banks"
        else "priceToEarningsRatioTTM"
    )
    cached_key = f"distribution:fmp:1:{today}:{industry}:{metric}"
    saved = await cache.get(cached_key)
    if saved:
        multiples = json.loads(saved)
    else:
        # Match exchange, industry and statement currency before comparing multiples.
        peers = await fetch(
            "company-screener",
            industry=industry,
            isEtf="false",
            isFund="false",
            isActivelyTrading="true",
            limit=10000,
        )
        candidates = sorted(
            {
                r["symbol"]
                for r in peers
                if r.get("industry") == industry
                and r.get("exchangeShortName", r.get("exchange"))
                in {"NYSE", "NASDAQ", "AMEX"}
            }
        )
        if not candidates or len(candidates) >= 10000:
            return facts
        # The bulk ratios endpoint returns CSV; cache its public universe once per day.
        bulk_key = f"distribution:fmp:bulk:1:{today}"
        bulk = await cache.get(bulk_key)
        if bulk:
            ratios = json.loads(bulk)
        else:
            response = await client.get(
                "https://financialmodelingprep.com/stable/ratios-ttm-bulk",
                params={"apikey": key},
            )
            response.raise_for_status()
            ratios = {
                r["symbol"]: [
                    number(r.get("priceToEarningsRatioTTM")),
                    number(r.get("priceToBookRatioTTM")),
                ]
                for r in csv.DictReader(io.StringIO(response.text))
                if r.get("symbol")
            }
            if not ratios:
                return facts
            await cache.set(bulk_key, json.dumps(ratios), ex=86400)
        index = int(metric == "priceToBookRatioTTM")
        multiples = {s: ratios[s][index] for s in candidates if s in ratios}
        await cache.set(cached_key, json.dumps(multiples), ex=86400)
    values = relative(
        multiples.get(symbol),
        [v for s, v in multiples.items() if s != symbol],
        "P/B" if metric == "priceToBookRatioTTM" else "P/E",
    )
    if values:
        facts.update(
            values,
            valuation_source="FMP trailing ratios · US-listed industry peers",
            valuation_asof=today.isoformat(),
        )
    return facts
