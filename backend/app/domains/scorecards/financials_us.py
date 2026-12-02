"""Comparable SEC observations available at the scorecard's decision time."""
from datetime import date, datetime, time, timedelta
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
# Version 2 is an opt-in evidence policy until the resulting rankings are reviewed.
BOTTOM_FINANCIAL_EVIDENCE_VERSION = 2
IFRS_REBALANCE_TAGS = {
    "sales": ("Revenue",),
    "profit": ("ProfitLoss",),
    "operating": ("ProfitLossFromOperatingActivities",),
}
IFRS_BOTTOM_TAGS = {
    **IFRS_REBALANCE_TAGS,
    "assets": ("Assets",),
    "current_liabilities": ("CurrentLiabilities",),
    "equity": ("Equity",),
    "current_debt": ("CurrentBorrowings",),
    "long_debt": ("NoncurrentBorrowings",),
    "short_borrowings": (),
}
BOTTOM_RATIOS = ("sales", "profit", "roce", "leverage")


def observations(issuer, cutoff, *, taxonomy="us-gaap", currency="USD", tags=TAGS, evidence_version=1):
    facts = issuer.get("facts", {}).get(taxonomy, {})
    index = {row["accession"]: row["as_of"] for row in issuer.get("index", [])}
    revised = evidence_version == BOTTOM_FINANCIAL_EVIDENCE_VERSION
    if revised:
        index.update(issuer.get("fact_acceptances", {}))
    current_day = cutoff.astimezone(NEW_YORK).date()
    results = {}
    for field, concepts in tags.items():
        rows = {}
        for tag in concepts:
            for row in facts.get(tag, {}).get("units", {}).get(currency, []):
                form = row.get("form")
                if (not isinstance(form, str) or (form.removesuffix("/A") if revised else form) not in FORMS
                        or isinstance(row.get("val"), bool)):
                    continue
                try:
                    end = date.fromisoformat(row["end"])
                    start = date.fromisoformat(row["start"]) if row.get("start") else None
                    filed = date.fromisoformat(row["filed"])
                    value = float(row["val"])
                    exact_time = index.get(row.get("accn"))
                    accepted = datetime.fromisoformat(exact_time) if exact_time else None
                    available = accepted <= cutoff if accepted else filed < current_day
                except (TypeError, ValueError, KeyError, OverflowError):
                    continue
                if not available or end > filed or (start and start > end) or not isfinite(value):
                    continue
                key = (start, end)
                priority = concepts.index(tag)
                existing = rows.get(key)
                rank = (priority, -filed.toordinal())
                if revised:
                    known_at = accepted or datetime.combine(filed, time.min, NEW_YORK)
                    rank = (priority, -known_at.timestamp(), not form.endswith("/A"))
                if existing is None or rank < existing[0]:
                    rows[key] = (rank, value, row.get("accn"), tag)
        results[field] = {period: fields[1:] for period, fields in rows.items()}
    return results


def duration(rows, lo, hi):
    return sorted((period for period in rows if period[0] and lo <= (period[1]-period[0]).days <= hi),
                  key=lambda period: period[1], reverse=True)


def _accepted_before(issuer, cutoff):
    receipts = [(item.get("accession"), item.get("as_of")) for item in issuer.get("index", ())]
    receipts.extend(issuer.get("fact_acceptances", {}).items())
    accepted, disputed = {}, set()
    for accession, stamp in receipts:
        if not accession:
            continue
        try:
            instant = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if instant.utcoffset() is None:
            continue
        if accession in accepted and accepted[accession] != instant:
            disputed.add(accession)
        accepted[accession] = instant
    return {accession: instant for accession, instant in accepted.items()
            if accession not in disputed and instant <= cutoff}


def _fact_receipt(series, period, fact, accepted, forms):
    value, accession, _ = fact
    at = accepted.get(accession)
    if at is None or at.astimezone(NEW_YORK).date() < period[1]:
        return None
    start, end = (day.isoformat() if day else None for day in period)
    rows = [item for item in series if isinstance(item, dict) and item.get("accn") == accession
            and item.get("start") == start and item.get("end") == end]
    if not rows:
        return None
    labels = {item.get("form") for item in rows if isinstance(item.get("form"), str)}
    if len(labels) != 1:
        return None
    for item in rows:
        try:
            comparable = (not isinstance(item.get("val"), bool) and float(item["val"]) == value
                          and item["form"].removesuffix("/A") in forms
                          and not item.get("segment") and not item.get("dimensions"))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            return None
        if not comparable:
            return None
    return {"accession": accession, "accepted_at": at.isoformat(), "form": next(iter(labels)),
            "period": [start, end], "value": value}


def _derived_quarters(rows, concepts, currency, accepted):
    derived = {}
    direct_ends = {end for _, end in duration(rows, 75, 105)}
    annual_forms = {"10-K", "20-F", "40-F"}
    for annual in duration(rows, 350, 380):
        if annual[1] in direct_ends:
            continue
        year_value, year_accession, concept = rows[annual]
        matches = []
        for nine in duration(rows, 255, 290):
            start = nine[1] + timedelta(days=1)
            if (nine[0] == annual[0] and rows[nine][2] == concept
                    and 75 <= (annual[1] - start).days <= 105):
                matches.append((nine, start))
        if len(matches) != 1:
            continue
        nine, start = matches[0]
        nine_value, nine_accession, _ = rows[nine]
        if (year_accession not in accepted or nine_accession not in accepted
                or accepted[year_accession] < accepted[nine_accession]):
            continue
        series = concepts[concept]["units"][currency]
        year_receipt = _fact_receipt(series, annual, rows[annual], accepted, annual_forms)
        nine_forms = annual_forms if year_accession == nine_accession else {"10-Q", "6-K"}
        nine_receipt = _fact_receipt(series, nine, rows[nine], accepted, nine_forms)
        value = year_value - nine_value
        if year_receipt is None or nine_receipt is None or not isfinite(value):
            continue
        if year_receipt["form"].endswith("/A") and year_accession != nine_accession:
            # A restated annual total may change the earlier quarters. Use the
            # restatement only when it supplies both cumulative figures.
            continue
        derived[(start, annual[1])] = (value, (year_accession, nine_accession), concept, {
            "period": [start.isoformat(), annual[1].isoformat()], "concept": concept,
            "annual": year_receipt, "nine_month": nine_receipt,
        })
    return derived


def _accessions(*facts):
    return list(dict.fromkeys(accession for fact in facts for accession in (
        fact[1] if isinstance(fact[1], tuple) else (fact[1],)
    ) if accession))


def _bottom_factors(issuer, cutoff, facts, evidence_version, *, basis=None, accepted=None, alternate=False):
    result = {"source": issuer.get("facts_url")}
    revised = evidence_version == BOTTOM_FINANCIAL_EVIDENCE_VERSION
    current_day = cutoff.astimezone(NEW_YORK).date()
    traces, derivations = {}, {}
    stale = []
    for field in ("sales", "profit"):
        quarters = facts[field]
        if basis:
            taxonomy, currency = basis
            derived = _derived_quarters(quarters, issuer.get("facts", {}).get(taxonomy, {}), currency, accepted)
            quarters = {**quarters, **derived}
        periods = duration(quarters, 75, 105)
        if periods:
            latest = periods[0]
            comparable = next((p for p in periods[1:] if 357 <= (latest[1]-p[1]).days <= 374
                               and quarters[p][2] == quarters[latest][2]
                               and (not basis or abs((p[1]-p[0]).days-(latest[1]-latest[0]).days) <= 8)), None)
            if revised and (current_day-latest[1]).days > 200:
                stale.append(field)
            elif comparable and quarters[comparable][0] > 0:
                result[field] = 100 * (quarters[latest][0] / quarters[comparable][0] - 1)
                sources = [quarters[latest], quarters[comparable]]
                traces[field] = _accessions(*sources) if basis else [item[1] for item in sources]
                used_derivations = [item[3] for item in sources if len(item) == 4]
                if used_derivations:
                    derivations[field] = used_derivations
    for period in duration(facts["operating"], 350, 380)[:1]:
        instant = (None, period[1])
        assets, current = (facts[field].get(instant) for field in ("assets", "current_liabilities"))
        if revised and (current_day-period[1]).days > 550:
            stale.append("roce")
        elif (assets and current and assets[0] > current[0]
              and (not alternate or assets[1] == current[1] == facts["operating"][period][1])):
            operating = facts["operating"][period]
            result["roce"] = 100 * operating[0] / (assets[0] - current[0])
            traces["roce"] = [operating[1], assets[1], current[1]]
    fields = ("equity", "current_debt", "long_debt")
    periods = set.intersection(*(set(facts[field]) for field in fields))
    if revised:
        periods = {period for period in periods if period[0] is None}
    if periods:
        instant = max(periods, key=lambda period: period[1])
        equity, current, long = (facts[field][instant] for field in fields)
        if revised and (current_day-instant[1]).days > 200:
            stale.append("leverage")
        elif (equity[0] > 0 and min(current[0], long[0]) >= 0
              and (not alternate or equity[1] == current[1] == long[1])):
            short = facts["short_borrowings"].get(instant) if current[2] != "DebtCurrent" else None
            if not short or (short[0] >= 0 and (not alternate or short[1] == equity[1])):
                result["leverage"] = (current[0] + long[0] + (short[0] if short else 0)) / equity[0]
                traces["leverage"] = [equity[1], current[1], long[1], *([short[1]] if short else [])]
    if basis:
        result["reporting_basis"] = {"taxonomy": basis[0], "currency": basis[1]}
        for field in BOTTOM_RATIOS:
            if field in result and not isfinite(result[field]):
                result.pop(field)
                traces.pop(field, None)
                derivations.pop(field, None)
        if derivations:
            result["derived_quarters"] = derivations
    return {**result, "accessions": traces, **({"stale_factors": stale} if stale else {})}


def bottom_facts(issuer, cutoff, *, evidence_version=1, comparability_trial=False):
    facts = observations(issuer, cutoff, evidence_version=evidence_version)
    if evidence_version != BOTTOM_FINANCIAL_EVIDENCE_VERSION or not comparability_trial:
        return _bottom_factors(issuer, cutoff, facts, evidence_version)

    accepted = _accepted_before(issuer, cutoff)
    primary = ("us-gaap", "USD")
    baseline = _bottom_factors(issuer, cutoff, facts, evidence_version, basis=primary, accepted=accepted)
    baseline_count = sum(field in baseline for field in BOTTOM_RATIOS)
    if baseline_count == len(BOTTOM_RATIOS):
        return baseline

    alternatives = []
    for taxonomy, tags in (("us-gaap", TAGS), ("ifrs-full", IFRS_BOTTOM_TAGS)):
        concepts = issuer.get("facts", {}).get(taxonomy, {})
        currencies = {unit for field in ("sales", "profit", "operating", "equity") for concept in tags[field]
                      for unit in concepts.get(concept, {}).get("units", {}) if re.fullmatch(r"[A-Z]{3}", unit)}
        for currency in sorted(currencies):
            basis = (taxonomy, currency)
            if basis == primary:
                continue
            exact = observations(issuer, cutoff, taxonomy=taxonomy, currency=currency, tags=tags,
                                 evidence_version=evidence_version)
            exact = {field: {period: item for period, item in rows.items()
                             if _fact_receipt(concepts[item[2]]["units"][currency], period, item, accepted, FORMS)}
                     for field, rows in exact.items()}
            candidate = _bottom_factors(issuer, cutoff, exact, evidence_version, basis=basis, accepted=accepted,
                                        alternate=True)
            terms = sum(field in candidate for field in BOTTOM_RATIOS)
            if terms > baseline_count:
                alternatives.append((terms, candidate))
    if not alternatives:
        return baseline
    best = max(terms for terms, _ in alternatives)
    winners = [candidate for terms, candidate in alternatives if terms == best]
    return winners[0] if len(winners) == 1 else {**baseline, "basis_issue": "Ambiguous comparable reporting basis"}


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
