"""Deterministic India five-candle grades for read-only comparison."""
from collections.abc import Mapping
from datetime import date, datetime
from math import isfinite

from .scoring import favorable
from .technical_v3 import normalise
from .universe import digest

VERSION = "india-five-candle-atr-v1"


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def _session(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def candidate(research, listing, ledger):
    """Grade only the five frozen exchange closes on a common split and bonus basis."""
    from .research import INDIA
    from .technical_sources import archive_url, eligible_vintage
    from .us_technical import candle_trend

    identity = {"version": VERSION, "input_hash": ledger.get("input_hash"), "vintage": ledger.get("vintage")}

    def missing(reason):
        return {**identity, "status": "Unavailable", "score": None, "reason": reason}

    if not identity["input_hash"] or ledger.get("listing") != listing:
        return missing("Frozen input identity unavailable")
    venue = listing.partition(":")[0]
    calendar = research.get("calendars", {}).get(venue, {})
    cutoff = _timestamp(ledger.get("as_of"))
    observed = _timestamp(ledger.get("observed_at"))
    if venue not in {"NSE", "BSE"} or not isinstance(calendar, Mapping) or cutoff is None or observed is None:
        return missing("Frozen decision calendar or observation time unavailable")
    session = ledger.get("session")
    if not _session(session):
        return missing("Frozen decision session unavailable")
    sessions = sorted(day for day in calendar if _session(day) and day <= session)[-5:]
    if len(sessions) != 5 or sessions[-1] != session:
        return missing("Five expected exchange sessions unavailable")
    closes = [(day, _timestamp(calendar[day])) for day in sessions]
    if any(close is None or close > cutoff or close.astimezone(INDIA).date().isoformat() != day for day, close in closes):
        return missing("Invalid exchange close for an expected session")

    sources = ledger.get("sources")
    stock = sources.get("stock") if isinstance(sources, Mapping) else None
    if not isinstance(stock, Mapping):
        return missing("Verified instrument unavailable")
    instrument = stock.get("instrument")
    actions = stock.get("actions")
    if not instrument:
        return missing("Verified instrument unavailable")
    if not stock.get("action_url") or not isinstance(actions, list) or any(
        not isinstance(action, Mapping) or not _session(action.get("date")) for action in actions
    ):
        return missing("Verified corporate-action ledger unavailable")
    window_actions = [action for action in actions if sessions[0] < action["date"] <= sessions[-1]]
    if not all(isinstance(action.get("kind"), str) and action["kind"] for action in window_actions) or len({
        (action["date"], action["kind"]) for action in window_actions
    }) != len(window_actions):
        return missing("Conflicting corporate-action records")

    archive = research.get("listings", {}).get(listing, [])
    if not isinstance(archive, list):
        return missing("Frozen exchange bars unavailable")
    deadline = min(cutoff, observed) if identity["vintage"] == "prospective" else observed
    window = []
    for day, close in closes:
        url = archive_url(venue, day)
        bars = [bar for bar in archive if isinstance(bar, Mapping) and bar.get("kind") == "daily_bar"
                and bar.get("url") == url and bar.get("basis") == "venue-raw"]
        if any(bar.get("isin") != instrument or _timestamp(bar.get("as_of")) != close for bar in bars):
            return missing("Exchange bar identity or close conflicts with the frozen session")
        trusted = [bar for bar in bars if close <= deadline and eligible_vintage(bar, deadline)]
        if not trusted:
            return missing("Exact exchange bar unavailable at the frozen observation time")
        if any(isinstance(bar.get(field), bool) for bar in trusted for field in ("open", "high", "low", "close", "volume")):
            return missing("Invalid exchange price or volume")
        window.extend(trusted)

    prices, faults = normalise(window, sessions, window_actions, ledger["as_of"])
    if faults or len(prices) != 5 or any(not price[4] for price in prices.values()):
        return missing("Five traded candles on a common price basis unavailable")
    candles = [dict(zip(("open", "high", "low", "close"), prices[day][:4])) for day in sessions]
    try:
        grade, move, unit = candle_trend(candles)
    except (OverflowError, ValueError):
        return missing("Candle range outside supported numeric bounds")
    if not isfinite(move) or not isfinite(unit):
        return missing("Candle range outside supported numeric bounds")
    return {**identity, "status": "Scored", "score": favorable(grade), "grade": grade,
            "sessions": sessions, "decision_at": ledger["as_of"], "basis": "venue-raw adjusted for corporate actions",
            "evidence_hash": digest([VERSION, listing, instrument, ledger["as_of"], sessions, candles]),
            "net_move": move, "mean_true_range": unit}
