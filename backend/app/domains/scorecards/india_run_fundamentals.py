"""Reuse dated, issuer-verified quarterly disclosures for missing India inputs."""
import asyncio
from datetime import date, timedelta
import logging
from math import isfinite

import httpx
from redis.exceptions import RedisError

from app.domains.zerodha.upstox_quote_guard import redis_client
from .csv_scorecard_schema import INPUTS
from .rebalance_filings import issuer_results

log = logging.getLogger(__name__)
NET_PROFIT = ("ProfitLossForPeriod", "ProfitLossForThePeriod", "ProfitLoss")
REVENUE = ("RevenueFromOperations", "RevenueFromOperationsNet")
POSITIONS = {key: (index, header) for index, (key, header, _) in enumerate(INPUTS)}
QUARTER_FIELDS = ("net profit latest quarter", "net profit preceding quarter",
                  "yoy quarterly sales growth", "yoy quarterly profit growth")


def missing_quarter_inputs(row):
    values = row.get("values", ())
    return {key for key in QUARTER_FIELDS if POSITIONS[key][0] >= len(values)
            or values[POSITIONS[key][0]] is None}


def quarter_inputs(document):
    if document.get("scope") not in ("consolidated", "standalone"):
        return {}
    facts = []
    for fact in document["facts"]:
        start, end = map(date.fromisoformat, fact["period"])
        if 84 <= (end - start).days <= 101:
            facts.append((end, start, fact["values"]))
    if not facts:
        return {}
    end, start, latest = max(facts, key=lambda fact: fact[:2])
    preceding = next((values for prior, _, values in facts if prior == start - timedelta(days=1)), {})
    annual = next((values for prior, _, values in facts if 363 <= (end - prior).days <= 367), {})
    output = {}
    for field, concepts in (("profit", NET_PROFIT), ("sales", REVENUE)):
        tag = next((tag for tag in concepts if latest.get(tag, (None, None))[1] in ("INR", "iso4217:INR")), None)
        if not tag:
            continue
        value, unit = latest[tag]
        if field == "profit":
            output["net profit latest quarter"] = (value, "INR")
            previous, prior_unit = preceding.get(tag, (None, None))
            if prior_unit == unit:
                output["net profit preceding quarter"] = (previous, "INR")
        year_ago, annual_unit = annual.get(tag, (None, None))
        if annual_unit == unit and year_ago > 0:
            growth = (value / year_ago - 1) * 100
            if isfinite(growth):
                output[f"yoy quarterly {field} growth"] = (growth, "%")
    return output


async def recover_fundamentals(rows, listings, master, cutoff):
    needed = {listing: (canonical, isin) for listing, (canonical, isin) in listings.items()
              if missing_quarter_inputs(rows[listing])
              and master.get(canonical, {}).get("isin") == isin}
    if not needed:
        return rows

    issuers = {}
    for canonical, isin in needed.values():
        nse = canonical[4:] if canonical.startswith("NSE:") else None
        bse = master[canonical].get("exchange_token") if canonical.startswith("BSE:") else None
        available = issuers.get(isin, (None, None))
        issuers[isin] = (nse or available[0], bse or available[1])
    results = {}
    semaphore = asyncio.Semaphore(4)
    try:
        async with redis_client() as cache, httpx.AsyncClient(timeout=6) as client:
            async def fetch(isin, nse, bse):
                async with semaphore:
                    try:
                        docs, _ = await issuer_results(client, cache, isin, nse, bse, cutoff)
                        for doc in docs:
                            if values := quarter_inputs(doc):
                                results[isin] = (doc, values)
                                return
                    except (TimeoutError, RedisError, OSError, httpx.HTTPError, ValueError, TypeError, KeyError):
                        # One unavailable issuer must not cancel every other
                        # independent filing request in the same batch.
                        log.info("Issuer filing unavailable during India parameter recovery", exc_info=True)

            async with asyncio.timeout(28):
                async with asyncio.TaskGroup() as tasks:
                    for isin, (nse, bse) in issuers.items():
                        tasks.create_task(fetch(isin, nse, bse))
    except (TimeoutError, RedisError, OSError, ExceptionGroup):
        log.info("Some issuer filings were unavailable during run parameter recovery", exc_info=True)

    for listing, (_, isin) in needed.items():
        if isin not in results:
            continue
        doc, facts = results[isin]
        row = rows[listing]
        values, units = list(row["values"]), list(row["units"])
        headers = []
        for key, (value, unit) in facts.items():
            index, header = POSITIONS[key]
            if values[index] is None:
                values[index], units[index] = value, unit
                headers.append(header)
        if headers:
            rows[listing] = {**row, "values": values, "units": units, "issuer_backfill": {
                "isin": isin, "source": doc["url"], "as_of": doc["as_of"], "scope": doc["scope"],
                "headers": headers, "comparison_source": doc.get("comparison_source"),
            }}
    return rows
