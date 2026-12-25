"""Versioned shadow support hypotheses over verified daily OHLCV only.

These are new candidate structures, not the original purchase thesis, active
stop levels, or trade signals. No calibration, tick or buffer is invented.
"""
from datetime import datetime
from decimal import Decimal
from statistics import mean

from .protective_math import Bar, MIN_BARS, wilder_atr

VERSION = "protective-setup-shadow-v1"
CARDS = ("csv-scorecard", "trend-pullback-scorecard", "tight-base-scorecard", "base-reclaim-scorecard")


def missing(card, listing, identity, reason):
    return {"policy": VERSION, "card": card, "listing": listing, "identity": identity,
            "status": "Unverified", "applicability": "Unknown", "reason": reason,
            "support": None, "support_date": None, "resistance": None, "atr14": None,
            "proposed_stop": None, "buffer": None, "calibration_revision": None,
            "confidence": "Unverified", "confirmation": "Not activated", "review_only": True}


def candidates(market, listing, identity, observation, *, cutoff):
    """Adapters must validate identity, calendar, price basis and receipt times.

    The archive supplies contiguous regular-session bars, with verified
    corporate-action normalization. Never use a current intraday candle.
    """
    from app.domains.scorecards.og_chart_advice import base_reclaim, tight_base

    result = {card: missing(card, listing, identity, "60 verified adjusted completed sessions required")
              for card in CARDS}
    for row in result.values():
        row.update(market=market, currency="INR" if market == "india" else "USD")
    if not observation:
        return result
    bars = observation.get("bars", ())
    session_times = observation.get("session_times", {})
    if (len(bars) < MIN_BARS or not identity or not all(observation.get(key) for key in ("source", "decision_at", "received_at"))
            or market == "us" and observation.get("basis") != "provider-split-adjusted"):
        return result
    try:
        stamps = [datetime.fromisoformat(session_times[day]) if isinstance(session_times[day], str)
                  else session_times[day] for day, _ in bars]
        volume_verified = all(len(row) == 5 and row[4] is not None and row[4] > 0 for _, row in bars)
        if not volume_verified:
            raise ValueError("Verified volume required for structural setups")
        atr = wilder_atr(tuple(Bar(at, Decimal(str(row[1])), Decimal(str(row[2])), Decimal(str(row[3])))
                               for at, (_, row) in zip(stamps, bars, strict=True)),
                        cutoff=cutoff, adjusted_verified=True)
        if atr <= 0:
            raise ValueError("Degenerate volatility")
    except (KeyError, TypeError, ValueError, ArithmeticError):
        for row in result.values():
            row["reason"] = "Verified OHLCV, corporate-action basis or session coverage is incomplete."
        return result
    prices = [row for _, row in bars]
    dates = [day for day, _ in bars]
    # Confirm pivots with two later completed bars; the decision candle does
    # not establish or lower its own reference support.
    pivots = [i for i in range(max(2, len(prices)-41), len(prices)-3)
              if prices[i][2] < min(prices[j][2] for j in (i-2, i-1, i+1, i+2))]
    evidence = {
        "market": market, "currency": "INR" if market == "india" else "USD",
        "timeframe": "completed daily", "atr_method": "Wilder ATR14, at least 60 contiguous bars",
        "atr14": str(atr), "bar_count": len(bars),
        "decision_at": observation["decision_at"], "received_at": observation["received_at"],
        "source_url": observation["source"], "basis": observation.get("basis"),
        "action_sources": observation.get("action_sources", []),
        "history_sources": observation.get("history_sources", []),
        "confidence": "Verified inputs; policy uncalibrated",
        "resistance": max(row[1] for row in prices[-21:-1]),
        "last_completed_close": prices[-1][3],
        "confirmation": "No active level. First fresh verified trade at/below a future calibrated stop is an initial breach; closing confirmation is separate.",
    }
    for row in result.values():
        row.update(evidence)

    def support(card, kind, level, ref, reason):
        result[card].update(status="Shadow support", applicability="Applicable",
            setup=kind, support=level, support_date=ref, reason=reason,
            invalidation="Structural support breaks; calibrated protective buffer is not yet approved.",
            structural_status="Completed close at/below support" if prices[-1][3] <= level else "Completed close above support")

    def not_applicable(card, reason):
        result[card].update(status="N/A", applicability="Not applicable", reason=reason)

    if pivots:
        index = min(pivots, key=lambda i: prices[i][2])
        support(CARDS[0], "Major structural swing", prices[index][2], dates[index],
                "Lowest confirmed pivot in the prior 40 completed sessions; separate from the numeric CSV score.")
        result[CARDS[0]]["resistance"] = max(row[1] for row in prices[-41:-1])
    else:
        not_applicable(CARDS[0], "No confirmed structural pivot in the prior 40 sessions.")

    prior_ma = mean(row[3] for row in prices[-56:-6])
    current_ma = mean(row[3] for row in prices[-51:-1])
    if len(pivots) >= 2 and prices[pivots[-1]][2] > prices[pivots[-2]][2] and current_ma > prior_ma:
        index = pivots[-1]
        support(CARDS[1], "Trend and pullback higher low", prices[index][2], dates[index],
                "Latest confirmed higher low with a rising 50-session average.")
    else:
        not_applicable(CARDS[1], "No confirmed higher-low structure with a rising 50-session average.")

    base = tight_base(bars)
    if base["status"] == "Fits":
        index = min(range(len(prices)-8, len(prices)-1), key=lambda i: prices[i][2])
        support(CARDS[2], "Tight base floor", prices[index][2], dates[index],
                "Verified seven-session consolidation floor; the decision candle is excluded.")
        result[CARDS[2]]["resistance"] = max(row[1] for row in prices[-8:-1])
    elif base["status"] in ("Does not fit", "Partial"):
        not_applicable(CARDS[2], "; ".join(base["reasons"]))
    else:
        result[CARDS[2]]["reason"] = "; ".join(base["reasons"])

    reclaim = base_reclaim(bars)
    if reclaim["status"] == "Reclaim held":
        metrics = reclaim["metrics"]
        support(CARDS[3], "Confirmed reclaimed support", metrics["cross_level"], metrics["cross_date"],
                "Completed reclaim held for at least two closes with a retest or higher low.")
        result[CARDS[3]]["resistance"] = metrics.get("resistance")
    elif reclaim["status"] in ("Rebound only", "Reclaim in progress"):
        not_applicable(CARDS[3], "; ".join(reclaim["reasons"]))
    else:
        result[CARDS[3]]["reason"] = "; ".join(reclaim["reasons"])

    # Require separately calibrated multiplier, ticks, buffer bounds, entry
    # thesis and a persistent monotonic revision before a stop can be active.
    return result
