"""Versioned admission criteria; separate from legacy advisory results.

All inputs are completed, same-listing daily bars in ascending session order.
The caller verifies coverage, corporate actions and price/volume basis.
"""
from math import isfinite
from statistics import mean

from .og_chart_advice import (
    BASE_RECLAIM, CHANNEL_HISTORY_SESSIONS, TIGHT_BASE, base_reclaim,
    eligible_tight_base_channel, tight_base_channel,
)

POLICY = "og-setup-gates-v2"
TREND_PULLBACK = "trend-pullback"
TREND_PRICE_SESSIONS = 21
TREND_MAX_CORRECTION_PCT = 10
TREND_DEPTH_REASON = "Pullback is not a contained 3–10% correction."
SCANS = (TREND_PULLBACK, TIGHT_BASE, BASE_RECLAIM)
FIELDS = {scan: f"{scan.replace('-', ' ')} verified setup" for scan in SCANS}
REQUIREMENTS = {
    TREND_PULLBACK: "Verified 3–10% pullback, contracted volume, support and bounce/higher low",
    TIGHT_BASE: "Verified bottom 25% of prior 126-session channel, compression, drying volume and stable support",
    BASE_RECLAIM: "Verified held reclaim after a pullback; no more than 5% above reclaimed level",
}


def result(scan, status, reasons, metrics=None):
    return dict(setup=scan, policy=POLICY, status=status, reasons=reasons, metrics=metrics or {})


def trend_price_pattern(prices):
    # Swing high precedes the completed pullback and the decision candle.
    index = max(range(len(prices) - TREND_PRICE_SESSIONS, len(prices) - 3), key=lambda i: prices[i][1])
    high = prices[index][1]
    correction = prices[index + 1:]
    low = min(bar[2] for bar in correction)
    close = prices[-1][3]
    higher_low = any(b[2] < min(a[2], c[2]) and b[2] > low
                     for a, b, c in zip(correction[-5:], correction[-5:][1:], correction[-5:][2:]))
    return index, dict(swing_high=high, pullback_low=low, pullback_pct=100 * (1 - low / high),
                       decision_drawdown_pct=100 * (1 - close / high), higher_low=higher_low,
                       bounce=close > prices[-2][3] and close >= low * 1.01)


def trend_price_checks(metrics):
    depth, drawdown = metrics["pullback_pct"], metrics["decision_drawdown_pct"]
    return (
        (3 <= depth <= TREND_MAX_CORRECTION_PCT and 0 < drawdown <= TREND_MAX_CORRECTION_PCT,
         TREND_DEPTH_REASON),
        (drawdown >= 1 and (metrics["bounce"] or metrics["higher_low"]),
         "No confirmed stabilization away from the swing high."),
    )


def valid_chart_bars(bars):
    return all(all(isinstance(x, (float, int)) and isfinite(x) and x > 0 for x in bar[:4])
               and bar[2] <= min(bar[0], bar[3]) <= max(bar[0], bar[3]) <= bar[1]
               and (bar[4] is None or isinstance(bar[4], (float, int)) and isfinite(bar[4]) and bar[4] >= 0)
               for _, bar in bars)


def short_trend_rejection(bars):
    """A failed price condition cannot be repaired by older candles or missing volume."""
    if not TREND_PRICE_SESSIONS <= len(bars) < CHANNEL_HISTORY_SESSIONS:
        return []
    tail = bars[-TREND_PRICE_SESSIONS:]
    if not valid_chart_bars(tail):
        return []
    _, metrics = trend_price_pattern([bar for _, bar in tail])
    return [reason for passed, reason in trend_price_checks(metrics) if not passed]


def sparse_trend_rejection(sessions, prices):
    """Observed highs bound the drawdown even if missing bars set a higher swing."""
    if len(sessions) != TREND_PRICE_SESSIONS or not (decision := prices.get(sessions[-1])):
        return []
    observed = [(day, prices[day]) for day in sessions if day in prices]
    if not valid_chart_bars(observed) or decision[4] == 0:
        return []
    lower_bound_high = max((prices[day][1] for day in sessions[:-3] if day in prices), default=None)
    if lower_bound_high is None:
        return []
    # The last three dates always follow the selected swing high. Their
    # observed lows can only bound the actual correction from below.
    observed_low = min(prices[day][2] for day in sessions[-3:] if day in prices)
    lower_bound = 100 * (1 - min(decision[3], observed_low) / lower_bound_high)
    return [TREND_DEPTH_REASON] if lower_bound > TREND_MAX_CORRECTION_PCT else []


def trend_pullback(bars):
    prices = [bar for _, bar in bars]
    index, metrics = trend_price_pattern(prices)
    support = mean(bar[3] for bar in prices[-50:])
    volumes = [bar[4] for bar in prices[index - 20:index]]
    pullback_volumes = [bar[4] for bar in prices[index + 1:-1]]
    if None in volumes or None in pullback_volumes or mean(volumes) <= 0:
        return result(TREND_PULLBACK, "Unverified", ["Comparable pullback volume unavailable."])
    contraction = mean(pullback_volumes) / mean(volumes)
    metrics.update(swing_high_date=bars[index][0], sma50=support, volume_ratio=contraction)
    depth_check, stabilization_check = trend_price_checks(metrics)
    checks = [
        depth_check,
        (contraction <= .95, "Pullback volume has not contracted."),
        (.97 * support <= metrics["pullback_low"] <= 1.05 * support and
         all(bar[3] >= .98 * support for bar in prices[-2:]), "50 DMA support is not intact or nearby."),
        stabilization_check,
    ]
    reasons = [message for passed, message in checks if not passed]
    return result(TREND_PULLBACK, "Does not fit" if reasons else "Fits", reasons or ["Controlled pullback with support and stabilization."], metrics)


def chart_gate(scan, bars):
    if len(bars) < CHANNEL_HISTORY_SESSIONS:
        return result(scan, "Unverified", ["127 verified consecutive completed sessions required."])
    bars = bars[-CHANNEL_HISTORY_SESSIONS:]
    if not valid_chart_bars(bars):
        return result(scan, "Unverified", ["Invalid price or volume observation."])
    if scan == TREND_PULLBACK:
        return trend_pullback(bars)
    if scan == TIGHT_BASE:
        channel = tight_base_channel(bars)
        if not channel:
            return result(scan, "Unverified", ["Comparable channel and volume unavailable."])
        prices = [bar for _, bar in bars[-8:]]
        old_floor = min(bar[2] for bar in prices[:4])
        recent_floor = min(bar[2] for bar in prices[4:-1])
        # No fresh material low in the second half or on the decision candle.
        stable = recent_floor >= .99 * old_floor and prices[-1][2] >= .99 * min(old_floor, recent_floor)
        metrics = {**channel["metrics"], "base_support": old_floor, "recent_floor": recent_floor,
                   "support_stable": stable}
        reasons = []
        if not eligible_tight_base_channel(channel):
            reasons.append("Price compression, volume or bottom-quarter channel test failed.")
        if not stable:
            reasons.append("Support is still deteriorating.")
        return result(scan, "Does not fit" if reasons else "Fits", reasons or ["Compressed, low-volume base at stable lower-channel support."], metrics)
    if scan == BASE_RECLAIM:
        chart = base_reclaim(bars)
        metrics = chart["metrics"].copy()
        if chart["status"] == "Unverified":
            return result(scan, "Unverified", chart["reasons"], metrics)
        level = metrics.get("cross_level")
        extension = 100 * (metrics["decision_close"] / level - 1) if level else None
        metrics["extension_pct"] = extension
        if chart["status"] != "Reclaim held":
            return result(scan, "Does not fit", chart["reasons"], metrics)
        if extension is None or not 0 <= extension <= 5:
            return result(scan, "Does not fit", ["Price is extended more than 5% above reclaimed level."], metrics)
        return result(scan, "Fits", chart["reasons"], metrics)
    raise ValueError(f"Unknown chart setup: {scan}")
