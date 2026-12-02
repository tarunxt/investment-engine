"""Measured filing and venue facts kept separate from model downside judgments."""

import math
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from .threat_protocol import dated_source
from .threat_recovery import session_document, verified_session


VERSION = 1
PRICE_BASES = {"venue-raw", "verified-provider", "provider-split-adjusted", "nasdaq-continuous"}
FACT_UNITS = {"shares", "ratio", "percent", "days", "count", "INR", "USD", "CAD", "GBP", "EUR", "JPY", "AUD", "CHF", "CNY", "HKD"}
MEASURES = {
    "sessions": ("Completed sessions", "sessions"),
    "last_close": ("Last completed close", "currency"),
    "latest_volume": ("Last completed volume", "shares"),
    "preceding_mean_volume": ("Prior four-session mean volume", "shares"),
    "close_return_ratio": ("Five-session close change", "ratio"),
    "high_low_range_over_last_close": ("Five-session high–low range relative to close", "ratio"),
    "latest_volume_ratio": ("Last volume relative to preceding mean", "ratio"),
    "comparable_price_basis": ("Comparable price basis", "boolean"),
}
DISCLOSED_EVENTS = {
    "going_concern_statement": ("Going-concern doubt stated in filing", re.compile(
        r"\b(?:there is substantial doubt|substantial doubt exists) about (?:the company['’]s|our) ability to continue as a going concern\b", re.I)),
    "covenant_breach_statement": ("Covenant breach stated in filing", re.compile(
        r"\b(?:we|the company) (?:breached|violated) (?:a|the|our) (?:financial|debt|loan) covenants?\b", re.I)),
}


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        day = date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except ValueError:
        return None


def _reference(document, sid, stamp):
    url = document.get("url")
    try:
        parsed = urlsplit(url) if isinstance(url, str) else None
    except ValueError:
        return None
    if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or not parsed.path.strip("/"):
        return None
    return {"source_id":sid,"source_url":url,"source_as_of":stamp.isoformat()}


def _issuer_matches(stock, document, trace):
    if document.get("kind") != "exchange_notice":
        return False
    listing = stock["listing"]
    isin = stock.get("isin") or trace.get("identity")
    if not isinstance(isin, str) or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", isin):
        isin = None
    cik = stock.get("cik") or trace.get("cik")
    source_isin, source_cik = document.get("issuer_isin"), document.get("cik")
    cik_matches = bool(cik and source_cik and str(cik).lstrip("0") == str(source_cik).lstrip("0"))
    if (isin and source_isin and isin != source_isin) or (cik and source_cik and not cik_matches):
        return False
    return bool(document.get("listing") == listing or (isin and isin == source_isin) or cik_matches)


def _financial_facts(document, reference, cutoff):
    values = []
    facts = document.get("financial_facts")
    for row in facts if isinstance(facts, list) else ():
        if not isinstance(row, dict):
            continue
        concept, value, unit = row.get("concept"), row.get("value"), row.get("unit")
        start, end = _date(row.get("period_start")), _date(row.get("period_end"))
        if (not isinstance(concept, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,95}", concept)
                or not _finite(value) or not isinstance(unit, str) or unit not in FACT_UNITS
                or not end or end > cutoff.date() or (row.get("period_start") is not None and (not start or start > end))):
            continue
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", concept).replace("_", " ")
        values.append({"code":concept,"label":label,"value":value,"unit":unit,"method":"filed_fact",
                       "period_end":end.isoformat(),**({"period_start":start.isoformat()} if start else {}),**reference})
    excerpt = document.get("excerpt")
    if isinstance(excerpt, str):
        for code, (label, pattern) in DISCLOSED_EVENTS.items():
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", excerpt):
                if match := pattern.search(sentence):
                    fragment = sentence[max(0, match.start()-80):match.end()+120]
                    if re.search(r"\b(?:no|not|never|historical|previously|alleviated|cured|waived|risk of|if)\b", fragment, re.I):
                        continue
                    values.append({"code":code,"label":label,"value":True,"unit":"boolean","method":"reported_event",
                                   "quote":match[0],**reference})
                    break
    return values


def _venue_facts(stock, document, reference, cutoff):
    listing = stock["listing"]
    if document.get("kind") != "venue_sessions" or document.get("listing") != listing:
        return []
    candles = document.get("sessions")
    if not isinstance(candles, list) or len(candles) != 5:
        return []
    rows, schedule = {}, {}
    for row in candles:
        if not isinstance(row, dict) or not isinstance(row.get("as_of"), str):
            return []
        stamp = row["as_of"]
        day = stamp[:10]
        if not _date(day) or day in schedule:
            return []
        schedule[day] = stamp
        if not dated_source(row, cutoff.isoformat()) or not verified_session(row, listing, schedule, cutoff, PRICE_BASES,
                                                                              isin=stock.get("isin")):
            return []
        rows[day] = row
    days = sorted(schedule)
    if reference["source_as_of"] != datetime.fromisoformat(schedule[days[-1]]).isoformat():
        return []
    if datetime.fromisoformat(schedule[days[-1]]) < cutoff-timedelta(days=14):
        return []
    verified = session_document(listing, dict(sorted(schedule.items())), rows)
    if not verified:
        return []
    currency = "INR" if listing.split(":", 1)[0] in {"NSE", "BSE"} else "USD"
    observations = verified["observations"]
    if not observations["comparable_price_basis"]:
        observations.pop("preceding_mean_volume", None)
    return [{"code":code,"label":label,"value":observations[code],
             "unit":currency if unit == "currency" else unit,"method":"venue_window",
             "period_start":days[0],"period_end":days[-1],**reference}
            for code,(label,unit) in MEASURES.items()
            if isinstance(observations.get(code), bool) or _finite(observations.get(code))]


def measured(stock, packets, as_of):
    """Return deterministic reference facts. An observed metric does not verify risk."""
    try:
        cutoff = datetime.fromisoformat(as_of)
    except (TypeError, ValueError):
        return {}
    if cutoff.utcoffset() is None:
        return {}
    key = stock["listing"]
    result = {}
    for category in ("C6", "C8"):
        values, used = [], set()
        for packet in reversed(packets):
            # A newer, explicit prices gap supersedes any older window for this listing.
            if category == "C8" and key in packet.get("history_gaps", {}):
                break
            for sid in packet.get("matrix", {}).get(key, {}).get(category, ()):
                if sid in used:
                    continue
                used.add(sid)
                source = packet.get("sources", {}).get(sid)
                stamp = dated_source(source, as_of) if isinstance(source, dict) else None
                ref = _reference(source, sid, stamp) if stamp else None
                if not ref:
                    continue
                if category == "C8":
                    values.extend(_venue_facts(stock, source, ref, cutoff))
                    if values:
                        break
                elif _issuer_matches(stock, source, packet.get("issuer_trace", {}).get(key, {})):
                    values.extend(_financial_facts(source, ref, cutoff))
            if category == "C8" and values:
                break
        if values:
            unique = {}
            for value in sorted(values, key=lambda fact:datetime.fromisoformat(fact["source_as_of"]), reverse=True):
                unique.setdefault((value["code"], value.get("period_start"), value.get("period_end"), value["unit"]), value)
            result[category] = list(unique.values())[:24]
    return result
