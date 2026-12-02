"""Versioned candidate Rebalance rubric over frozen, dated, listing-specific facts."""

import math
from collections.abc import Mapping
from datetime import date, datetime
from statistics import mean
from urllib.parse import urlsplit

from .technical_v3 import VERIFIED_CLOSE_BASES


RULES_VERSION = "rebalance-rubric-v1"
# Keep the existing relative evidence weights and exclude action, which this
# rubric derives from the same factors. Unknown factors stay explicit.
FACTOR_WEIGHTS = {
    "cruxx": 3,
    "technical-short": 3,
    "technical-medium": 2,
    "technical-long": 1,
    "fundamentals-short": 3,
    "fundamentals-medium-long": 1,
}
TECHNICAL_WINDOWS = {
    "technical-short": (20, .02),
    "technical-medium": (60, .04),
    "technical-long": (200, .08),
}
FINANCIAL_WINDOWS = {"fundamentals-short": (75, 115), "fundamentals-medium-long": (350, 380)}
REVENUE_TAGS = (
    "RevenueFromOperations", "RevenueFromOperationsNet", "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet", "Revenues", "Revenue", "IncomeFromOperations", "InterestEarned", "TotalIncome",
)
PROFIT_TAGS = (
    "NetIncomeLoss", "ProfitLossForPeriod", "ProfitLossForThePeriod", "ProfitLoss", "ProfitLossFromContinuingOperations",
    "OperatingIncomeLoss", "ProfitLossFromOperatingActivities", "ProfitBeforeTax",
)


def _number(raw, *, positive=False):
    if type(raw) not in (int, float):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) and (not positive or value > 0) else None


def _timestamp(raw):
    try:
        value = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo is not None else None


def _https_url(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None and parsed.password is None
    except ValueError:
        return False


def _source(packet, ref, cutoff):
    source = packet.get("refs", {}).get(ref)
    if not isinstance(source, Mapping) or cutoff is None or not _https_url(source.get("url")):
        return None
    published = _timestamp(source.get("as_of"))
    return source if published and published <= cutoff else None


def _history(packet, key, cutoff):
    sessions, noise_floor = TECHNICAL_WINDOWS[key]
    for ref in packet.get("allowed", {}).get(key, ()):
        source = _source(packet, ref, cutoff)
        if not source or source.get("kind") != "history" or source.get("sessions") != sessions:
            continue
        stamp = _timestamp(source.get("as_of"))
        if not packet.get("last_session") or stamp.date().isoformat() != packet["last_session"]:
            continue
        values = [_number(source.get(name), positive=True) for name in
                  ("start", "close", "mean_close", "low_close", "high_close")]
        if any(value is None or not 1e-9 <= value <= 1e10 for value in values):
            continue
        start, close, average, low, high = values
        if not low <= min(start, close) <= max(start, close) <= high or not low - .0005 <= average <= high + .0005:
            continue
        return {"ref": ref, "source": source, "sessions": sessions, "noise": noise_floor,
                "start": start, "close": close, "mean": average, "low": low, "high": high}
    return None


def _direction(value, threshold):
    return int(value >= threshold) - int(value <= -threshold)


def _component(score, rationale, ref, source, method):
    return {"score": score, "why": rationale, "ref": ref, "url": source["url"],
            "as_of": source["as_of"], "method": method}


def _technical(history):
    start, close, average = (history[k] for k in ("start", "close", "mean"))
    move, mean_gap = close / start - 1, close / average - 1
    noise = history["noise"]
    # The move has twice the weight of the position relative to the mean.
    score = 2 * _direction(move, noise) + _direction(mean_gap, noise / 2)
    rationale = f"{history['sessions']}-session price change {move:+.1%}. Close {mean_gap:+.1%} versus its mean."
    return _component(score, rationale, history["ref"], history["source"], "dated adjusted closes")


def _facts_for_window(source, bounds):
    records = []
    published = _timestamp(source.get("as_of"))
    for fact in source.get("facts", ()):
        if not isinstance(fact, Mapping):
            continue
        try:
            start, end = map(date.fromisoformat, fact.get("period", ()))
        except (TypeError, ValueError):
            continue
        values = fact.get("values")
        length = (end - start).days + 1
        if published and end <= published.date() and bounds[0] <= length <= bounds[1] and isinstance(values, Mapping):
            records.append((end, length, values))
    return sorted(records, key=lambda x: (x[0], x[1]), reverse=True)


def _unit_value(values, tag):
    item = values.get(tag)
    if not isinstance(item, (tuple, list)) or len(item) != 2 or not isinstance(item[1], str) or not item[1].strip():
        return None
    value = _number(item[0])
    return (value, item[1]) if value is not None and abs(value) <= 1e25 else None


def _matched_changes(records):
    for end, length, values in records:
        for last_end, last_length, last_values in records:
            if not 350 <= (end - last_end).days <= 380 or abs(length - last_length) > 8:
                continue
            changes = []
            for label, tags in (("Revenue", REVENUE_TAGS), ("Profit", PROFIT_TAGS)):
                for tag in tags:
                    present, prior = _unit_value(values, tag), _unit_value(last_values, tag)
                    if present and prior and present[1] == prior[1] and (label != "Revenue" or min(present[0], prior[0]) >= 0):
                        changes.append((label, present[0], prior[0]))
                        break
            if changes:
                return end, changes
    return None


def _change_grade(value, base):
    # Symmetric scaling also treats changes in losses and zero bases explicitly.
    ratio = (value - base) / max(abs(value), abs(base), 1e-12)
    return sum(_direction(ratio, limit) for limit in (.05, .15, .30))


def _reported_change(label, value, base):
    change = value / base - 1 if value >= 0 and base > 0 else None
    if change is not None and math.isfinite(change):
        return f"{label} {change:+.1%}"
    return f"{label} {value:.6g} versus {base:.6g} in reported units"


def _fundamental(packet, field, cutoff):
    best = None
    for ref in packet.get("allowed", {}).get(field, ()):
        source = _source(packet, ref, cutoff)
        if not source or source.get("kind") != "results":
            continue
        matched = _matched_changes(_facts_for_window(source, FINANCIAL_WINDOWS[field]))
        if matched is None:
            continue
        end, changes = matched
        if best is None or end > best[0] or (end == best[0] and len(changes) > len(best[1])):
            best = (end, changes, ref, source)
    if best is None:
        return None
    end, changes, ref, source = best
    composite = mean(_change_grade(value, base) for _, value, base in changes)
    score = int(math.copysign(math.floor(abs(composite) + .5), composite))
    parts = [_reported_change(label, value, base) for label, value, base in changes]
    period = "Quarter" if field == "fundamentals-short" else "Financial year"
    return _component(score, f"{period} ended {end} versus prior year. {'. '.join(parts)}.", ref, source, "matched-period filing metrics")


def _thesis(packet, thesis, cutoff):
    if not isinstance(thesis, Mapping) or type(thesis.get("score")) is not int or not -3 <= thesis["score"] <= 3:
        return None
    ref, why = thesis.get("ref"), thesis.get("why")
    if not isinstance(ref, str) or ref not in packet.get("allowed", {}).get("cruxx", ()) or not isinstance(why, str) or not why.strip():
        return None
    source = _source(packet, ref, cutoff)
    # A purely quantitative thesis would duplicate the rubric and belongs in a
    # numeric component. Only a dated issuer disclosure or filing supports this.
    if not source or source.get("kind") not in ("results", "exchange_notice"):
        return None
    return _component(thesis["score"], why.strip()[:600], ref, source, "source-linked model thesis")


def _levels(short_history, price_evidence):
    if short_history is None or price_evidence is None:
        return None
    close, low, high = (short_history[k] for k in ("close", "low", "high"))
    span = high - low
    if span <= 0:
        return None
    position = (close - low) / span
    setup = "Upper close range" if position >= .8 else "Lower close range" if position <= .2 else "Mid close range"
    half = min(.10 * span, .02 * close)
    entry_low, entry_high = max(low, close - half), min(high, close + half)
    # Treat the recent close range as a volatility proxy. Cap the review risk
    # at 8% of the reference close and require two risk units from the top entry.
    risk = min(.08 * close, max(.02 * close, .25 * span))
    stop = entry_high - risk
    levels = [round(value, 6) for value in (entry_low, entry_high, stop, entry_high + 2 * risk)]
    entry_low, entry_high, stop, target = levels
    if not 0 < stop < entry_low < entry_high < target:
        return None
    return {"setup": setup, "entry_low": entry_low, "entry_high": entry_high, "stop": stop, "target": target,
            "reference_price": price_evidence["price"], "price_as_of": price_evidence["as_of"],
            "price_source": price_evidence["url"], "price_listing": price_evidence["listing"],
            "basis": price_evidence["basis"], "method": "20-session close range, capped review risk, 2R target"}


def _price(packet, histories, listing, currency, cutoff):
    if not listing or cutoff is None or currency not in ("INR", "USD"):
        return None
    market = "india" if currency == "INR" else "us"
    if "price_evidence" in packet:
        typed = packet["price_evidence"]
        if not isinstance(typed, Mapping) or typed.get("kind") != "verified-close":
            return None
        at, close = _timestamp(typed.get("as_of")), _number(typed.get("price"), positive=True)
        source = typed.get("source_url")
        observed_at = _timestamp(typed.get("observed_at"))
        vintage = typed.get("vintage")
        instrument, basis = typed.get("instrument_id"), typed.get("adjustment_basis")
        if (typed.get("listing") != listing or typed.get("currency") != currency or not _https_url(source)
                or typed.get("market") != market or not isinstance(instrument, str) or not instrument
                or instrument != packet.get("instrument_id") or not isinstance(basis, str) or basis not in VERIFIED_CLOSE_BASES[market]
                or at is None or at > cutoff or at.date().isoformat() != typed.get("session")
                or typed.get("session") != packet.get("last_session")
                or vintage not in ("point_in_time", "later_recovery")
                or observed_at is None or observed_at < at or (observed_at > cutoff) != (vintage == "later_recovery")
                or close is None or not 1e-9 <= close <= 1e10):
            return None
        if any(not math.isclose(history["close"], close, abs_tol=1e-9, rel_tol=1e-9) for history in histories.values()):
            return None
        return {**typed, "url": source, "basis": basis, "price": close}
    if not histories or packet.get("verified_listing") != listing:
        return None
    preferred = next(iter(histories.values()))
    close = _number(packet.get("price"), positive=True)
    if not close or any(not math.isclose(history["close"], close, abs_tol=1e-9, rel_tol=1e-9) for history in histories.values()):
        return None
    source = preferred["source"]
    recovered = source.get("close_recovered_at")
    return {"kind": "verified-close", "listing": listing, "price": close, "as_of": source["as_of"],
            "session": packet["last_session"], "currency": currency, "url": source["url"], "source_url": source["url"],
            "basis": "verified completed-session close", "adjustment_basis": "verified completed-session close",
            "market": market, "instrument_id": packet.get("instrument_id"),
            "vintage": "later_recovery" if recovered else "historical_replay", "observed_at": recovered}


def _action(score, weight, packet, plan):
    units = _number(packet.get("units"))
    if units is None or units < 0 or weight < 5:
        return None
    if score >= 65 and plan:
        return "Add more" if units else "Buy New"
    settled = _number(packet.get("settled"), positive=True)
    if units > 0 and settled and score <= 35:
        return "Sell All" if score <= 20 and settled == units else "Trim"
    return "Hold"


def assess(packet, as_of, thesis=None, *, listing=None, currency=None):
    """Calculate review-only components and indicative levels from one frozen packet."""
    cutoff = _timestamp(as_of)
    verified_listing = packet.get("verified_listing")
    identity_conflict = bool(packet.get("identity_conflict") or listing and verified_listing and listing != verified_listing)
    if identity_conflict:
        # Avoid borrowing a venue series or issuer statement from the wrong
        # listing. Frozen source recovery can resolve the identity separately.
        packet = {}
    histories = {factor: history for factor in TECHNICAL_WINDOWS if (history := _history(packet, factor, cutoff))}
    factors = {factor: _technical(history) for factor, history in histories.items()}
    for factor in FINANCIAL_WINDOWS:
        if component := _fundamental(packet, factor, cutoff):
            factors[factor] = component
    theses = thesis if isinstance(thesis, (list, tuple)) else (thesis,)
    if component := next((value for item in theses if (value := _thesis(packet, item, cutoff))), None):
        factors["cruxx"] = component

    price = _price(packet, histories, listing or packet.get("verified_listing"), currency or packet.get("currency"), cutoff)
    plan = _levels(histories.get("technical-short"), price)
    observed = sum(FACTOR_WEIGHTS[factor] for factor in factors)
    expected = sum(FACTOR_WEIGHTS.values())
    subtotal = sum(FACTOR_WEIGHTS[factor] * component["score"] for factor, component in factors.items())
    # Shrink partial assessments toward the neutral center using the full
    # denominator. The available weight is preserved for coverage and audits.
    score = round(50 + 50 * subtotal / (3 * expected), 4) if observed else None
    action = _action(score, observed, packet, plan) if score is not None else None
    complete = observed == expected and action is not None and price is not None and price.get("vintage") == "point_in_time"
    source_gaps = packet.get("source_gaps", {})
    gaps = {factor: source_gaps.get(factor) or "Comparable verified evidence unavailable"
            for factor in FACTOR_WEIGHTS if factor not in factors}
    if "cruxx" in gaps:
        gaps["cruxx"] = "Dated issuer evidence or accepted qualitative thesis unavailable"
    if price is None:
        gaps["price"] = "Exact listing completed-session price unavailable"
    elif price.get("vintage") != "point_in_time":
        gaps["price"] = "Completed-session price is available for review only"
    if action is None:
        gaps["action"] = "Position quantity or minimum supporting factor weight unavailable"
    if identity_conflict:
        gaps["identity"] = "Frozen evidence belongs to a different listing"
    return {"rubric_version": RULES_VERSION, "score": score, "available_weight": observed, "expected_weight": expected,
            "action": action, "coverage": "Complete" if complete else "Partial" if observed else "Unassessed",
            "factor_sources": factors, "rubric_gaps": gaps, "price_evidence": price, "rule_plan": plan}
