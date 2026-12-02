"""Comparable SEC observations available at the scorecard's decision time."""
from datetime import date, datetime
from math import isfinite
import re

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
IFRS_REBALANCE_TAGS = {
    "sales": ("Revenue",),
    "profit": ("ProfitLoss",),
    "operating": ("ProfitLossFromOperatingActivities",),
}


def observations(issuer, cutoff, *, taxonomy="us-gaap", currency="USD", tags=TAGS):
    facts = issuer.get("facts", {}).get(taxonomy, {})
    index = {row["accession"]: row["as_of"] for row in issuer.get("index", [])}
    current_day = cutoff.astimezone(NEW_YORK).date()
    results = {}
    for field, concepts in tags.items():
        rows = {}
        for tag in concepts:
            for row in facts.get(tag, {}).get("units", {}).get(currency, []):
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
                if not available or end > filed or (start and start > end) or not isfinite(value):
                    continue
                key = (start, end)
                priority = concepts.index(tag)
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


def _comparable_annual_facts(facts):
    for values in facts.values():
        periods = duration(values, 350, 380)
        if not periods:
            continue
        latest = periods[0]
        if any(350 <= (latest[1] - past[1]).days <= 380 and past[1] < latest[0]
               and values[past][2] == values[latest][2] for past in periods[1:]):
            return True
    return False


def _report_facts(issuer, cutoff, taxonomy, currency, tags):
    facts = observations(issuer, cutoff, taxonomy=taxonomy, currency=currency, tags=tags)
    periods = {}
    accessions = {}
    for field in ("sales", "profit", "operating"):
        windows = duration(facts[field], 75, 105)[:6] + duration(facts[field], 350, 380)[:3]
        for period in windows:
            value, accession, concept = facts[field][period]
            periods.setdefault(period, {})[concept] = [value, currency]
            if accession:
                accessions.setdefault(period,set()).add(accession)
    if not periods:
        return []
    filing_accessions = {accession for group in accessions.values() for accession in group}
    index = [item for item in issuer.get("index", []) if item["accession"] in filing_accessions]
    if not index:
        return []
    newest = max(index, key=lambda filing: datetime.fromisoformat(filing["as_of"]))
    return [{**newest, "kind": "results", "facts_url": issuer.get("facts_url"), "scope": "consolidated",
             "taxonomy": taxonomy, "reporting_currency": currency,
             "medium_long_comparable": _comparable_annual_facts(facts),
             "facts": [{"period": [d.isoformat() for d in period], "values": values, "accessions": sorted(accessions.get(period, ()))}
                       for period, values in sorted(periods.items(), key=lambda item: item[0][1], reverse=True)]}]


def rebalance_reports(issuer, cutoff):
    for taxonomy, tags in (("us-gaap", TAGS), ("ifrs-full", IFRS_REBALANCE_TAGS)):
        facts = issuer.get("facts", {}).get(taxonomy, {})
        currencies = {unit for field in ("sales", "profit", "operating") for concept in tags[field]
                      for unit in facts.get(concept, {}).get("units", {}) if re.fullmatch(r"[A-Z]{3}", unit)}
        reports = [report for currency in sorted(currencies)
                   for report in _report_facts(issuer, cutoff, taxonomy, currency, tags)]
        if reports:
            return [max(reports, key=lambda report: (
                len(report["facts"]), sum(len(row["values"]) for row in report["facts"]),
                report["reporting_currency"] == "USD",
            ))]
    return []
