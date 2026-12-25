"""Uncalibrated, immutable shadow sensitivity; never consumed by activation."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR, InvalidOperation

VERSION = "protective-research-grid-v1"
MULTIPLIERS = tuple(Decimal(k) for k in ("0.5", "1", "1.5", "2"))
FORMULA = "floor((support - max(k * Wilder daily ATR14, tick)) / tick) * tick"
TICK_MAX_AGE = timedelta(hours=6)  # Existing Upstox master TTL; no assumed current tick.


def stamp(value):
    try:
        result = datetime.fromisoformat(value)
        return result.astimezone(timezone.utc) if result.utcoffset() is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def positive(value):
    try:
        v = Decimal(str(value))
        return v if v.is_finite() and v > 0 else None
    except (ValueError, InvalidOperation):
        return None


def research_grid(card, *, market, listing, identity, cutoff, master=None, master_source=None):
    """Require exact archived chart evidence; no inferred tick or selected stop.

    The grid is a predeclared sensitivity experiment, not a calibrated rule.
    Unrounded numbers have no executable meaning. No active level is returned.
    """
    out = {"policy": VERSION, "review_only": True, "status": "Evidence Pending",
           "formula": FORMULA, "tick": None, "tick_source": None, "tick_observed_at": None,
           "scenarios": [], "blocker": card.get("reason") or "Verified setup unavailable."}
    if card.get("status") == "N/A":
        return {**out, "status": "N/A"}
    if (card.get("status") != "Shadow support" or card.get("applicability") != "Applicable"
            or not identity or (card.get("market"), card.get("listing"), card.get("identity"), card.get("currency"))
            != (market, listing, identity, "INR" if market == "india" else "USD")
            or not all(card.get(key) for key in ("bar_revision", "source_url", "support_date", "basis"))):
        return out
    support, atr = positive(card.get("support")), positive(card.get("atr14"))
    limit, decision, received = stamp(cutoff), stamp(card.get("decision_at")), stamp(card.get("received_at"))
    if (not support or not atr or not limit or not decision or not received
            or not decision <= received <= limit
            or market == "us" and card.get("basis") != "provider-split-adjusted"):
        return {**out, "blocker": "Invalid support, volatility, completed-session timing or price basis."}
    tick = None
    if market == "india" and master and master_source and master.get("isin") == identity:
        observed = stamp(master.get("observed_at"))
        if observed and limit - TICK_MAX_AGE <= observed <= limit:
            tick = positive(master.get("tick"))
            if tick:
                out.update(tick=str(tick), tick_source=master_source,
                           tick_observed_at=master["observed_at"])
    for k in MULTIPLIERS:
        raw = support - k * atr
        rounded = None
        if tick:
            raw_tick = support - max(k * atr, tick)
            if raw_tick > 0:
                rounded = (raw_tick / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
                if rounded <= 0:
                    rounded = None
        out["scenarios"].append({"k": str(k), "unrounded": str(raw) if raw > 0 else None,
                                 "rounded_shadow": str(rounded) if rounded is not None else None,
                                 "buffer": str(support-rounded) if rounded is not None else None,
                                 "validation": ("Shadow arithmetic only" if rounded is not None else
                                                "Tick unverified" if tick is None and raw > 0 else "Nonpositive level")})
    if tick and any(x["rounded_shadow"] is not None for x in out["scenarios"]):
        out.update(status="Shadow scenarios", blocker="No calibrated multiplier/buffer, entry thesis or active lifecycle admission.")
    else:
        out.update(status="Unrounded sensitivity only",
                   blocker="Exact decision-time tick missing or no positive rounded scenario; not an executable stop.")
    return out


def exact_membership_units(rows, gaps, membership):
    """A single exact positive listing/identity/quantity must survive the capture resolver."""
    matched = [row for row in rows if row.listing == membership.listing]
    if len(matched) != 1 or any(row.get("listing") == membership.listing for row in gaps):
        return False
    row = matched[0]
    return (row.identity == membership.identity and positive(row.units) is not None
            and positive(row.units) == positive(membership.units))
