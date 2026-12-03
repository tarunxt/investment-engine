"""Evaluate authorized US bulk evidence without consulting live price sources."""

from collections import Counter
from datetime import date, datetime
from math import isfinite
import re

from app.domains.dashboard.distribution_reference import number, us_ticker
from app.domains.dashboard.distribution_us import common_equity
from app.domains.scorecards import us_bottom_screener as screener
from app.domains.scorecards.us_market_sessions import session_schedule


PRICE_BASIS = "split_dividend_adjusted"


def validate_cutoff(document, session):
    schedule = session_schedule(session)
    if not schedule or schedule[-1][0] != session:
        raise ValueError("The US bulk snapshot must identify a completed exchange session.")
    close = schedule[-1][1]
    try:
        source_close = datetime.fromisoformat(document["market_as_of"])
        available_at = datetime.fromisoformat(document["available_at"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("The US bulk snapshot requires dated close and receipt evidence.") from exc
    if source_close != close or available_at.tzinfo is None or available_at < close:
        raise ValueError("The US bulk snapshot timestamps do not match the regular-session close.")
    if (document.get("price_basis") != PRICE_BASIS
            or document.get("actions_as_of") != session.isoformat()):
        raise ValueError("The US bulk snapshot requires point-in-time split and dividend adjustments.")
    return tuple(day for day, _ in schedule[-screener.SESSIONS:])


def ranked_listings(document, session):
    rows = document.get("rows")
    counts = document.get("venue_counts")
    if (not isinstance(rows, list) or not isinstance(counts, dict) or counts.keys() != screener.VENUE_SET
            or any(type(count) is not int or count < 1 for count in counts.values())):
        raise ValueError("The US bulk snapshot requires listing counts for Nasdaq, NYSE and NYSE American.")
    directory = {}
    issuers = {}
    seen = Counter()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("The US bulk snapshot contains an invalid listing row.")
        venue, symbol, name, cik = (row.get(key) for key in ("venue", "symbol", "name", "cik"))
        if (not isinstance(venue, str) or venue not in counts
                or not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or not isinstance(name, str) or not name.strip() or type(cik) is not int or cik <= 0
                or not common_equity(row)):
            raise ValueError("The US bulk snapshot contains invalid common-equity listing evidence.")
        ticker = us_ticker(symbol)
        if ticker in directory:
            raise ValueError("The US bulk snapshot contains an ambiguous listing symbol.")
        directory[ticker] = [{**row, "cap": number(row["cap"]), "as_of": session.isoformat()}]
        issuers[f"{venue}:{ticker}"] = cik
        seen[venue] += 1
    if seen != counts:
        raise ValueError("The US bulk snapshot listing counts do not reconcile to the venue manifest.")
    ranked = screener.eligible_listings(directory, issuers, session, earliest=session)
    if len(ranked) != screener.UNIVERSE_LIMIT:
        raise ValueError(f"The US bulk snapshot requires {screener.UNIVERSE_LIMIT} eligible listings.")
    return ranked


def price_window(listing, required):
    bars = listing.get("prices")
    if not isinstance(bars, list) or len(bars) != len(required):
        return None
    prices = {}
    for bar in bars:
        if not isinstance(bar, dict):
            return None
        day = bar.get("session")
        if not isinstance(day, str) or day not in required or required[day] in prices:
            return None
        raw, adjusted = number(bar.get("close")), number(bar.get("adjusted_close"))
        if raw is None or adjusted is None:
            return None
        prices[required[day]] = (raw, adjusted)
    return prices


def assess(listing, sessions, required, source):
    details = {
        "exchange": listing["venue"], "symbol": listing["symbol"], "name": listing["name"],
        "market_cap": listing["cap"], "identity": listing["identity"],
    }
    if listing.get("price_identity") != listing["identity"]["security_id"]:
        return {**details, "outcome": "unassessed", "reason": "price_identity_unverified"}
    prices = price_window(listing, required)
    if prices is None:
        return {**details, "outcome": "unassessed", "reason": "verified_price_window_missing"}
    values = screener.evaluate(prices, sessions)
    if any(not isfinite(value) for key, value in values.items() if key != "filters"):
        return {**details, "outcome": "unassessed", "reason": "verified_price_window_missing"}
    return {
        **details, **values, "price_source": source,
        "outcome": "matched" if all(values["filters"].values()) else "excluded",
    }


def evaluate(document, settings, session):
    """Rank the reconciled eligible listing universe and evaluate its first 100 names."""
    if isinstance(session, str):
        session = date.fromisoformat(session)
    if (not isinstance(document, dict) or document.get("schema_version") != 1
            or document.get("market") != "us" or document.get("session") != session.isoformat()):
        raise ValueError("The US bulk snapshot does not match the requested session.")
    source = document.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("The US bulk snapshot requires an evidence source.")
    sessions = validate_cutoff(document, session)
    ranked = ranked_listings(document, session)
    required = {day.isoformat(): day for day in sessions}
    assessments = [assess(row, sessions, required, source) for row in ranked]
    matches = sorted(
        (row for row in assessments if row["outcome"] == "matched"),
        key=lambda row: (-row["drawdown_percent"], row["exchange"], row["symbol"]),
    )
    reasons = Counter(row["reason"] for row in assessments if row["outcome"] == "unassessed")
    unknown = sum(reasons.values())
    coverage = {
        "universe": len(ranked), "matched": len(matches), "rejected": len(ranked) - len(matches) - unknown,
        "unresolved": unknown, "accounted": len(assessments),
    }
    return {
        "rows": matches if not unknown else [], "total": len(matches) if not unknown else 0,
        "universe_size": len(ranked), "unknown": unknown, "complete": not unknown,
        "assessments": assessments, "source": source, "summary": screener.SUMMARY, "methodology": screener.METHOD,
        "query_coverage": coverage, "reason_counts": dict(reasons),
        "discovery_coverage": {"qualified": len(matches), "rejected": coverage["rejected"], "unresolved": unknown},
        **({"error": f"{unknown} listings lack verified raw and adjusted 21-session prices."} if unknown else {}),
    }
