"""Comparable SEC observations available at the scorecard's decision time."""
from datetime import date, datetime
from math import isfinite

from .research import NEW_YORK

TAGS = {
    "sales": ("RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "Revenues"),
    "profit": ("NetIncomeLoss", "ProfitLoss"),
    "operating": ("OperatingIncomeLoss",),
    "assets": ("Assets",),
    "current_liabilities": ("LiabilitiesCurrent",),
    "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    "current_debt": ("DebtCurrent", "LongTermDebtAndFinanceLeaseObligationsCurrent", "LongTermDebtCurrent"),
    "short_borrowings": ("ShortTermBorrowings", "CommercialPaper"),
    "long_debt": ("LongTermDebtAndFinanceLeaseObligationsNoncurrent", "LongTermDebtNoncurrent"),
}
FORMS = {"10-Q", "10-K", "20-F", "40-F", "6-K"}


def observations(issuer, cutoff):
    facts = issuer.get("facts", {}).get("us-gaap", {})
    index = {row["accession"]: row["as_of"] for row in issuer.get("index", [])}
    current_day = cutoff.astimezone(NEW_YORK).date()
    results = {}
    for field, tags in TAGS.items():
        rows = {}
        for tag in tags:
            for row in facts.get(tag, {}).get("units", {}).get("USD", []):
                if row.get("form") not in FORMS:
                    continue
                try:
                    end = date.fromisoformat(row["end"])
                    start = date.fromisoformat(row["start"]) if row.get("start") else None
                    filed = date.fromisoformat(row["filed"])
                    value = float(row["val"])
                    exact_time = index.get(row.get("accn"))
                    available = datetime.fromisoformat(exact_time) <= cutoff if exact_time else filed < current_day
                except (TypeError, ValueError, KeyError, OverflowError):
                    continue
                if not available or end > filed or not isfinite(value):
                    continue
                key = (start, end)
                priority = tags.index(tag)
                existing = rows.get(key)
                if existing is None or (priority, -filed.toordinal()) < existing[0]:
                    rows[key] = ((priority, -filed.toordinal()), value, row.get("accn"), tag)
        results[field] = {period: fields[1:] for period, fields in rows.items()}
    return results


def duration(rows, lo, hi):
    return sorted((period for period in rows if period[0] and lo <= (period[1]-period[0]).days <= hi),
                  key=lambda period: period[1], reverse=True)


def bottom_facts(issuer, cutoff):
    facts = observations(issuer, cutoff)
    result = {"source": issuer.get("facts_url")}
    traces = {}
    for field in ("sales", "profit"):
        periods = duration(facts[field], 75, 105)
        if periods:
            latest = periods[0]
            comparable = next((p for p in periods[1:] if 357 <= (latest[1]-p[1]).days <= 374
                               and facts[field][p][2] == facts[field][latest][2]), None)
            if comparable and facts[field][comparable][0] > 0:
                result[field] = 100 * (facts[field][latest][0] / facts[field][comparable][0] - 1)
                traces[field] = [facts[field][latest][1], facts[field][comparable][1]]
    for period in duration(facts["operating"], 350, 380)[:1]:
        instant = (None, period[1])
        assets, current = (facts[field].get(instant) for field in ("assets", "current_liabilities"))
        if assets and current and assets[0] > current[0]:
            operating = facts["operating"][period]
            result["roce"] = 100 * operating[0] / (assets[0] - current[0])
            traces["roce"] = [operating[1], assets[1], current[1]]
    fields = ("equity", "current_debt", "long_debt")
    periods = set.intersection(*(set(facts[field]) for field in fields))
    if periods:
        instant = max(periods, key=lambda period: period[1])
        equity, current, long = (facts[field][instant] for field in fields)
        if equity[0] > 0 and min(current[0], long[0]) >= 0:
            short = facts["short_borrowings"].get(instant) if current[2] != "DebtCurrent" else None
            if short and short[0] < 0:
                return {**result, "accessions": traces}
            result["leverage"] = (current[0] + long[0] + (short[0] if short else 0)) / equity[0]
            traces["leverage"] = [equity[1], current[1], long[1], *([short[1]] if short else [])]
    return {**result, "accessions": traces}


def rebalance_reports(issuer, cutoff):
    facts = observations(issuer, cutoff)
    periods = {}
    accessions = {}
    for field in ("sales", "profit", "operating"):
        windows = duration(facts[field], 75, 105)[:6] + duration(facts[field], 350, 380)[:3]
        for period in windows:
            value, accession, concept = facts[field][period]
            periods.setdefault(period, {})[concept] = [value, "USD"]
            if accession:
                accessions.setdefault(period,set()).add(accession)
    if not periods:
        return []
    filing_accessions = {accession for group in accessions.values() for accession in group}
    index = [item for item in issuer.get("index", []) if item["accession"] in filing_accessions]
    if not index:
        return []
    return [{**index[0], "kind": "results", "facts_url": issuer["facts_url"], "scope": "consolidated",
             "facts": [{"period": [d.isoformat() for d in period], "values": values, "accessions": sorted(accessions.get(period, ()))}
                       for period, values in sorted(periods.items(), key=lambda item: item[0][1], reverse=True)]}]
