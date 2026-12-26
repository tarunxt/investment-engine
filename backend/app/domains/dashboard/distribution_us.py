"""Peer multiples from published US market capitalizations and SEC financials."""

import asyncio
import json
import logging
import math
import os
import re
from datetime import date, timedelta
from xml.etree import ElementTree

import httpx

from app.domains.scorecards.research import SEC_NAMES, download
from app.domains.zerodha.upstox_quote_guard import retry_after_seconds
from .distribution_reference import ERRORS, industry_group, number, relative, us_ticker

log = logging.getLogger(__name__)
DAY = 86400
REQUEST_INTERVAL_MS = 200
ECB_RATES = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
# SEC exchange registry / EDGAR codes identify these as the same registered
# NYSE American exchange. Keep aliases exact; never map NYSE Arca, OTC or
# unknown venues. Cross-venue issuer/coverage gates still apply.
SEC_VENUES = {"Nasdaq": "NASDAQ", "NYSE": "NYSE", "NYSE American": "NYSEAMERICAN",
              "AMEX": "NYSEAMERICAN", "NYSEAMER": "NYSEAMERICAN",
              "NYSE American LLC": "NYSEAMERICAN", "NYSE MKT": "NYSEAMERICAN",
              "NYSE MKT LLC": "NYSEAMERICAN", "NYSE Amex": "NYSEAMERICAN"}
FORMS = {"10-K", "10-Q", "20-F", "40-F", "6-K"}
TAGS = {
    "P/E": (
        ("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss"),
        ("ifrs-full", "ProfitLossAttributableToOwnersOfParent"), ("ifrs-full", "ProfitLoss"),
    ),
    "P/S": (
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
        ("us-gaap", "Revenues"), ("us-gaap", "SalesRevenueNet"), ("ifrs-full", "Revenue"),
    ),
    "P/B": (("us-gaap", "StockholdersEquity"), ("ifrs-full", "EquityAttributableToOwnersOfParent")),
}


def financial_periods(entries, today, *, instant=False):
    periods = {}
    for entry in entries:
        try:
            end, filed = (date.fromisoformat(entry[k]) for k in ("end", "filed"))
            start = None if instant else date.fromisoformat(entry["start"])
            value = entry["val"]
            if (
                entry["form"].removesuffix("/A") not in FORMS
                or not today - timedelta(days=900) <= end <= filed <= today
                or start is not None and start > end
                or instant and "start" in entry
                or type(value) not in (int, float) or not math.isfinite(value)
            ):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        # Later filings can restate the same period. Prefer framed facts when tied.
        rank = (filed, bool(entry.get("frame")))
        key = (start, end)
        if key not in periods or rank > periods[key][0]:
            periods[key] = (rank, value)
    return {k: v[1] for k, v in periods.items()}


def trailing_year(periods):
    results = {}
    for (start, end), value in periods.items():
        days = (end - start).days + 1
        if 350 <= days <= 380:
            results[end] = value
        elif 75 <= days <= 300:
            # Reported fiscal-year result plus current YTD less comparable prior YTD.
            prior_end = start - timedelta(days=1)
            for (old_start, old_end), annual in periods.items():
                if old_end != prior_end or not 350 <= (old_end - old_start).days + 1 <= 380:
                    continue
                match = min(
                    (old_day for s, old_day in periods if s == old_start and old_day <= old_end),
                    key=lambda d: abs((d - old_start).days + 1 - days),
                )
                if abs((match - old_start).days + 1 - days) <= 8:
                    results[end] = annual + value - periods[(old_start, match)]

    # Use four contiguous fiscal quarters when the comparative YTD tag is missing.
    quarters = {end: (start, value) for (start, end), value in periods.items()
                if 75 <= (end - start).days + 1 <= 105}
    for end in quarters.keys() - results.keys():
        cursor, total = end, 0
        for _ in range(4):
            if cursor not in quarters:
                break
            start, value = quarters[cursor]
            cursor, total = start - timedelta(days=1), total + value
        else:
            if 350 <= (end - cursor).days <= 380:
                results[end] = total
    return results


def financials(payload, today, currency="USD"):
    result = {}
    facts = payload["facts"]
    for metric, tags in TAGS.items():
        latest = None
        for taxonomy, tag in tags:
            observations = facts.get(taxonomy, {}).get(tag, {}).get("units", {}).get(currency, [])
            periods = financial_periods(observations, today, instant=metric == "P/B")
            values = {end: v for (_, end), v in periods.items()} if metric == "P/B" else trailing_year(periods)
            if values:
                end = max(values)
                if latest is None or end > latest[0]:
                    latest = (end, values[end])
        if latest is not None:
            result[metric] = [latest[0].isoformat(), latest[1]]
    return result


def reporting_currencies(payload):
    facts = payload["facts"]
    return {
        unit for tags in TAGS.values() for taxonomy, tag in tags
        for unit in facts.get(taxonomy, {}).get(tag, {}).get("units", {})
        if unit != "USD" and re.fullmatch(r"[A-Z]{3}", unit)
    }


def usd_reference_rates(xml, today):
    for group in ElementTree.fromstring(xml).iter():
        stamp = group.get("time")
        if stamp is None or not 0 <= (today - date.fromisoformat(stamp)).days <= 7:
            continue
        eur_rates = {row.get("currency"): number(row.get("rate")) for row in group}
        if usd := eur_rates.get("USD"):
            return {"as_of": stamp, "rates": {"EUR": usd, **{c: usd / rate for c, rate in eur_rates.items() if c and rate}}}
    return {}


async def ecb_rates(client, cache, today):
    key = f"distribution:ecb-rates:1:{today}"
    saved = await cache.get(key)
    if saved:
        return json.loads(saved)
    try:
        values = usd_reference_rates(await download(client, ECB_RATES, 32_000), today)
    except ERRORS + (ElementTree.ParseError,) as exc:
        log.warning("Dashboard ECB rates unavailable (%s)", type(exc).__name__)
        return {}
    if values:
        await cache.set(key, json.dumps(values), ex=DAY)
    return values


def normalize_financials(payload, today, domestic, foreign, reference):
    result = dict(domestic)
    rates = reference["rates"]
    for currency in sorted(foreign & rates.keys()):
        for metric, (period, value) in financials(payload, today, currency).items():
            if metric not in result or period > result[metric][0]:
                result[metric] = [period, value * rates[currency], currency, reference["as_of"]]
    return result


async def sec_download(client, cache, url, limit, *, decode=True):
    if await cache.get("distribution:sec:cooldown"):
        raise ValueError("SEC rate limit cooldown")
    while not await cache.set("distribution:sec:request", "1", nx=True, px=REQUEST_INTERVAL_MS):
        await asyncio.sleep(REQUEST_INTERVAL_MS / 1000)
        if await cache.get("distribution:sec:cooldown"):
            raise ValueError("SEC rate limit cooldown")
    try:
        agent = os.getenv("SEC_USER_AGENT") or "Cred-X Portfolio Research (https://cred-x.in)"
        data = await download(client, url, limit, headers={"User-Agent": agent})
        return json.loads(data) if decode else data
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            delay = retry_after_seconds(exc.response.headers.get("Retry-After"))
            await cache.set("distribution:sec:cooldown", "1", ex=delay)
        raise


async def sec_directory(client, cache, today):
    key = "distribution:sec:listings:1"
    saved = json.loads(await cache.get(key) or "{}")
    if saved.get("as_of") == today.isoformat():
        return saved["listings"]
    try:
        data = await sec_download(client, cache, SEC_NAMES, 4_000_000)
        index = {}
        for raw in data["data"]:
            row = dict(zip(data["fields"], raw))
            venue = SEC_VENUES.get(row.get("exchange"))
            if venue and row.get("ticker"):
                key_name = f"{venue}:{us_ticker(row['ticker'])}"
                index.setdefault(key_name, set()).add(int(row["cik"]))
        listings = {name: ciks.pop() for name, ciks in index.items() if len(ciks) == 1}
        if not listings:
            raise ValueError("Empty SEC listing directory")
    except ERRORS as exc:
        log.warning("Dashboard SEC directory unavailable (%s)", type(exc).__name__)
        return saved.get("listings", {})
    await cache.set(key, json.dumps(dict(as_of=today.isoformat(), listings=listings)), ex=DAY * 7)
    return listings


def common_equity(row, *, require_cap=True):
    name = row.get("name") or ""
    # Nasdaq abbreviates this NYSE-listed Comcast debt issue to "Comcast Holdings ZONES".
    if name.strip().casefold() == "comcast holdings zones":
        return False
    return (not require_cap or number(row.get("cap")) is not None) and not re.search(
        r"\b(?:ETF|ETN|warrants?|depositary shares|preferred (?:stock|shares)|senior notes|subordinated notes|debentures?)\b|\b(?:units|rights)$",
        name, re.IGNORECASE,
    )


def is_bank(row):
    return industry_group(row.get("industry") or "") == "Banks"


class SecPeers:
    def __init__(self, client, cache, today, directory):
        self.client = client
        self.cache = cache
        self.today = today
        self.directory = [r for rows in directory.values() for r in rows if common_equity(r)]
        self.listings = None
        self.reference_rates = None
        self.requests = {}
        self.gate = asyncio.Semaphore(5)

    async def __aenter__(self):
        self.listings = asyncio.create_task(sec_directory(self.client, self.cache, self.today))
        return self

    async def __aexit__(self, *_):
        tasks = [self.listings, *self.requests.values()]
        if self.reference_rates is not None:
            tasks.append(self.reference_rates)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _load(self, cik):
        key = f"distribution:sec:financials:1:{cik}"
        saved = json.loads(await self.cache.get(key) or "{}")
        if saved.get("as_of") == self.today.isoformat() and saved.get("valuation_fx_checked", bool(saved["values"])):
            return saved["values"]
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json"
        try:
            async with self.gate:
                data = await sec_download(self.client, self.cache, url, 20_000_000)
            if int(data.get("cik") or 0) != cik:
                raise ValueError("Unexpected SEC filing company")
            values = await asyncio.to_thread(financials, data, self.today)
            currencies = reporting_currencies(data)
            rates = None
            if currencies:
                if self.reference_rates is None:
                    self.reference_rates = asyncio.create_task(ecb_rates(self.client, self.cache, self.today))
                rates = await asyncio.shield(self.reference_rates)
                if rates:
                    values = await asyncio.to_thread(normalize_financials, data, self.today, values, currencies, rates)
        except ERRORS as exc:
            log.info("Dashboard SEC financials unavailable for CIK %d (%s)", cik, type(exc).__name__)
            return saved.get("values", {})
        await self.cache.set(key, json.dumps(dict(as_of=self.today.isoformat(), values=values,
                                                 valuation_fx_checked=not currencies or bool(rates))), ex=DAY * 7)
        return values

    async def _facts(self, cik):
        if cik not in self.requests:
            self.requests[cik] = asyncio.create_task(self._load(cik))
        return await asyncio.shield(self.requests[cik])

    def _multiple(self, row, facts, metric):
        if metric not in facts:
            return None
        period, value = facts[metric][:2]
        denominator = number(value)
        age = (self.today - date.fromisoformat(period)).days
        # Foreign and annual-only filings can still be compared within their reporting cycle.
        return row["cap"] / denominator if denominator and 0 <= age <= 460 else None

    async def valuation(self, subject):
        if not common_equity(subject) or not subject.get("industry"):
            return {"valuation_reason": "No verified industry or common-equity market capitalization"}
        listings = await asyncio.shield(self.listings)

        def issuer(row):
            return listings.get(f"{row['venue']}:{us_ticker(row['symbol'])}")

        cik = issuer(subject)
        if cik is None:
            return {"valuation_reason": "No matching SEC issuer for this listing"}
        own = await self._facts(cik)
        metrics = ("P/B",) if is_bank(subject) else ("P/E", "P/S")
        multiples = {m: self._multiple(subject, own, m) for m in metrics}
        if not any(multiples.values()):
            return {"valuation_reason": "No recent, positive filing multiple in a supported currency"}

        own_size = math.log(subject["cap"])
        nearest = sorted(self.directory, key=lambda r: abs(math.log(r["cap"]) - own_size))
        for group in ("industry", "sector"):
            if not subject.get(group):
                continue
            peers = {}
            for row in nearest:
                if row.get(group) != subject[group] or is_bank(row) != is_bank(subject):
                    continue
                peer = issuer(row)
                if peer and peer != cik:
                    peers.setdefault(peer, row)
                if len(peers) == 12:
                    break
            if len(peers) < 5:
                continue
            observations = await asyncio.gather(*(self._facts(peer) for peer in peers))
            for metric in metrics:
                compared = [(multiple, row["as_of"]) for row, value in zip(peers.values(), observations, strict=True)
                            if (multiple := self._multiple(row, value, metric)) is not None]
                result = relative(multiples[metric], [multiple for multiple, _ in compared], metric)
                if result:
                    source = f"SEC filings and Nasdaq market caps · {subject[group]} {group} peers by size"
                    if len(own[metric]) == 4:
                        _, _, currency, fx_day = own[metric]
                        source += f" · {currency} converted to USD at the ECB reference rate on {fx_day}"
                    return {
                        **result,
                        "valuation_source": source,
                        "valuation_asof": min(subject["as_of"], *(when for _, when in compared)),
                        "valuation_period": own[metric][0],
                    }
        return {"valuation_reason": "Fewer than five comparable US peers with a verified multiple"}
