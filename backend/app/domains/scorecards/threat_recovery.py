"""Reuse contemporaneous, same-revision evidence in the Indian Threats scan."""
import hashlib
import math
import re
from datetime import date, datetime, timedelta
from sqlalchemy import select

from . import storage


async def saved_inputs(db, revision):
    research = storage.Stage.summary_json["research"]
    # Several partial Technical collections can coexist for the same revision.
    # Exact-listing candles are validated by the consumer against the decision time.
    history = {}
    listings = {}
    packets = await db.execute(select(research["listings"], research["technical"]).where(
        storage.of_kind("packet", revision), research["version"].as_integer()==3
    ).order_by(storage.Stage.id.desc()).limit(5))
    for rows, ledgers in packets:
        for key, candles in (rows or {}).items():
            ledger = (ledgers or {}).get(key) or {}
            source = ledger.get("sources", {}).get("stock", {})
            for candle in candles:
                listings.setdefault(key, []).append((candle, source, ledger.get("canonical_listing", key)))
    history["listings"] = listings
    reports = await db.scalars(select(research["packets"]).where(
        storage.of_kind("packet", revision), research["version"].as_integer()==4
    ).order_by(storage.Stage.id.desc()).limit(4))
    filings = {}
    for packet in reports:
        for key, listing in (packet or {}).items():
            if listing.get("verified_listing", key) != key:
                continue
            for doc in listing.get("refs", {}).values():
                if doc.get("kind") == "results":
                    filings.setdefault(key, {})[doc["url"]] = doc
    history["issuer_filings"] = filings
    return history


def verified_session(row, listing, schedule, cutoff, bases, *, isin=None):
    """Validate archived and live observations with the same identity and cutoff rules."""
    if not isinstance(row, dict) or row.get("kind") != "daily_bar" or row.get("listing") != listing:
        return None
    if row.get("basis") not in bases or isin and row.get("isin") != isin:
        return None
    try:
        day = row["as_of"][:10]
        at = datetime.fromisoformat(row["as_of"])
        if at.tzinfo is None or not row.get("url") or at > cutoff or at != datetime.fromisoformat(schedule[day]):
            return None
        published = row.get("published_at") or row.get("received_at")
        if published:
            stamp = datetime.fromisoformat(published)
            if stamp.tzinfo is None or not at <= stamp <= cutoff:
                return None
        prices = [row[field] for field in ("open", "high", "low", "close", "volume")]
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in prices):
            return None
        op, hi, lo, cl, volume = prices
        if not 0 < lo <= min(op, cl) <= max(op, cl) <= hi or volume < 0:
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return day


def session_document(listing, schedule, rows):
    if len(schedule) != 5 or any(day not in rows for day in schedule):
        return None
    candles = [rows[day] for day in schedule]
    basis = {row["basis"] for row in candles}
    if len(basis) != 1:
        return None
    initial, last = candles[0], candles[-1]
    # An unadjusted venue series can cross a split or capital reorganisation.
    # Withhold comparative ratios when an unexplained change of price basis is possible.
    gap_limit = 1.45
    comparable = last["basis"] != "venue-raw" or not any(
        max(left["close"], right["open"]) / min(left["close"], right["open"]) > gap_limit
        for left, right in zip(candles, candles[1:])
    )
    mean_volume = sum(row["volume"] for row in candles[:-1]) / 4
    highest = max(row["high"] for row in candles)
    lowest = min(row["low"] for row in candles)
    return {
        "kind": "venue_sessions", "listing": listing, "title": "Five completed venue sessions",
        "as_of": last["as_of"], "url": last["url"], "sessions": candles,
        "observations": {
            "sessions": 5, "price_basis": last["basis"], "first_close": initial["close"],
            "last_close": last["close"], "highest_price": highest, "lowest_price": lowest,
            "comparable_price_basis": comparable,
            "close_return_ratio": round(last["close"] / initial["close"] - 1, 6) if comparable else None,
            "high_low_range_over_last_close": round((highest - lowest) / last["close"], 6) if comparable else None,
            "latest_volume": last["volume"], "preceding_mean_volume": mean_volume,
            "latest_volume_ratio": round(last["volume"] / mean_volume, 6) if comparable and mean_volume else None,
        },
    }


def technical_sessions(records, key, days, cutoff):
    """Return unambiguous same-venue raw observations and a reason for every missing day."""
    candidates, reasons = {}, {}
    for item in records:
        row, source, canonical = item if isinstance(item, tuple) else (item, {}, key)
        day = str(row.get("as_of", ""))[:10]
        if row.get("kind") != "daily_bar" or day not in days:
            continue
        try:
            if canonical.split(":")[0] != key.split(":")[0] or row.get("isin") and source.get("instrument") and row["isin"] != source["instrument"]:
                raise ValueError("instrument mismatch")
            if not row.get("url") or datetime.fromisoformat(row["as_of"]) > cutoff:
                raise ValueError("missing source or post-cutoff session")
            vintage = row.get("published_at") or row.get("received_at")
            if vintage and datetime.fromisoformat(vintage) > cutoff:
                raise ValueError("observation after cutoff")
            if row.get("basis") not in (None, "venue-raw"):
                if (row.get("basis") != "unverified-provider" or not vintage or not source.get("instrument")
                        or not source.get("action_url") or not isinstance(source.get("actions"), list)
                        or any(days[0] < a["date"] <= days[-1] for a in source["actions"])):
                    raise ValueError("price basis unverified")
            values = tuple(float(row[k]) for k in ("open", "high", "low", "close", "volume"))
            op, hi, lo, cl, vol = values
            if not all(map(math.isfinite, values)) or not 0 < lo <= min(op, cl) <= max(op, cl) <= hi or vol < 0:
                raise ValueError("invalid price or volume")
            candidates.setdefault(day, {})[values] = row
        except (ValueError, TypeError, KeyError) as error:
            reasons[day] = str(error) if isinstance(error, ValueError) else "incomplete observation"
    accepted = {}
    for day in days:
        options = candidates.get(day, {})
        if len(options) == 1:
            accepted[day] = next(iter(options.values()))
            reasons.pop(day, None)
        elif options:
            reasons[day] = "conflicting observations"
        else:
            reasons.setdefault(day, "no saved Technical observation")
    return accepted, reasons


def filing_facts(doc, cutoff):
    """Present an individual filing's reported figures with period, unit and source."""
    from .threat_sources import public_document
    if not public_document(doc.get("url", "")) or doc.get("comparison_source"):
        return None
    try:
        published = datetime.fromisoformat(doc["as_of"])
        if not published.tzinfo or not cutoff-timedelta(days=90) <= published <= cutoff:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    lines, typed = [], []
    rupee_scales = {"INR": 1, "INR lakh": 100_000, "INR crore": 10_000_000, "INR million": 1_000_000}
    for fact in doc.get("facts", []):
        try:
            start, end = fact["period"]
            if not date.fromisoformat(start) <= date.fromisoformat(end) <= published.date():
                continue
        except (KeyError, TypeError, ValueError):
            continue
        for label, fields in fact.get("values", {}).items():
            if not isinstance(fields, (tuple, list)) or len(fields) != 2:
                continue
            value, unit = fields
            if type(value) not in (int, float) or not math.isfinite(value) or not isinstance(unit, str) or not unit:
                continue
            lines.append(f"{start} to {end}: {label} = {value} {unit}")
            if unit in rupee_scales and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,95}", label):
                typed.append({"concept":label,"value":value * rupee_scales[unit],"unit":"INR",
                              "period_start":start,"period_end":end,"reported_value":value,"reported_unit":unit})
    if not lines:
        return None
    body = "\n".join(lines)[:1800]
    return {"kind":"exchange_notice", "title":"Filed financial results", "as_of":doc["as_of"],
            "url":doc["url"], "excerpt":body, "financial_facts":typed[:24],
            "document_hash":hashlib.sha256(body.encode()).hexdigest()}
