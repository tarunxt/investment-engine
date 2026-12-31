"""Versioned admission criteria; separate from legacy advisory results.

All inputs are completed, same-listing daily bars in ascending session order.
The caller verifies coverage, corporate actions and price/volume basis.
"""
from math import isfinite
from statistics import mean

from .og_chart_advice import (
    BASE_RECLAIM, BASE_RECLAIM_MA_WINDOW, CHANNEL_HISTORY_SESSIONS, TIGHT_BASE,
    TIGHT_BASE_WIDTH_SESSIONS, base_reclaim, eligible_tight_base_channel, tight_base_channel,
)

POLICY = "og-setup-gates-v2"
TREND_PULLBACK = "trend-pullback"
PULLBACK_SESSIONS = 21
PULLBACK_HIGH_END = -3
MAX_PULLBACK_PCT = 10
TREND_MA_WINDOW = 50
SHORT_REJECTION_SESSIONS = {TREND_PULLBACK: TREND_MA_WINDOW, BASE_RECLAIM: BASE_RECLAIM_MA_WINDOW}
SCANS = (TREND_PULLBACK, TIGHT_BASE, BASE_RECLAIM)
FIELDS = {scan: f"{scan.replace('-', ' ')} verified setup" for scan in SCANS}
REQUIREMENTS = {
    TREND_PULLBACK: "Verified 3–10% pullback, contracted volume, support and bounce/higher low",
    TIGHT_BASE: "Verified bottom 25% of prior 126-session channel, compression, drying volume and stable support",
    BASE_RECLAIM: "Verified held reclaim after a pullback; no more than 5% above reclaimed level",
}


def result(scan, status, reasons, metrics=None):
    return dict(setup=scan, policy=POLICY, status=status, reasons=reasons, metrics=metrics or {})


def pullback_depth_floor(prices, sessions):
    """Bound the regular gate's depth using observed highs and subsequent lows."""
    days = sessions[-PULLBACK_SESSIONS:]
    if len(days) < PULLBACK_SESSIONS:
        return None
    peak_days = days[:PULLBACK_HIGH_END]
    observed = [index for index, day in enumerate(peak_days) if day in prices]
    if not observed:
        return None
    # The regular gate picks the first highest bar. A later peak is possible
    # only at an unobserved session where the high could exceed the known one.
    peak = max(observed, key=lambda index: prices[peak_days[index]][1])
    last_missing = max((index for index, day in enumerate(peak_days) if day not in prices), default=peak)
    latest_peak = max(peak, last_missing)
    high = prices[peak_days[peak]][1]
    low = min((prices[day][2] for day in days[latest_peak + 1:] if day in prices), default=None)
    return 100 * (1 - low / high) if high and low is not None else None


def tight_base_width_floor(prices, sessions):
    days = sessions[-TIGHT_BASE_WIDTH_SESSIONS:-1]
    observed = [prices[day] for day in days if day in prices]
    if len(sessions) < TIGHT_BASE_WIDTH_SESSIONS or not observed:
        return None
    # The full range can only be wider. Its mean closing price cannot exceed
    # its maximum high, even if the missing sessions all set new highs.
    high = max(bar[1] for bar in observed)
    low = min(bar[2] for bar in observed)
    return 100 * (1 - low / high)


def trend_pullback(bars):
    prices = [bar for _, bar in bars]
    # Swing high precedes the completed pullback and the decision candle.
    index = max(range(len(prices) - PULLBACK_SESSIONS, len(prices) + PULLBACK_HIGH_END),
                key=lambda i: prices[i][1])
    high = prices[index][1]
    correction = prices[index + 1:]
    low = min(bar[2] for bar in correction)
    close = prices[-1][3]
    support = mean(bar[3] for bar in prices[-TREND_MA_WINDOW:])
    depth = 100 * (1 - low / high)
    last_drawdown = 100 * (1 - close / high)
    volumes = [bar[4] for bar in prices[index - 20:index]]
    pullback_volumes = [bar[4] for bar in correction[:-1]]
    if None in volumes or None in pullback_volumes or mean(volumes) <= 0:
        return result(TREND_PULLBACK, "Unverified", ["Comparable pullback volume unavailable."])
    contraction = mean(pullback_volumes) / mean(volumes)
    # Two most recent closes hold the support area, with a rising close
    # or a three-candle higher-low pivot preceding the decision.
    higher_low = any(b[2] < min(a[2], c[2]) and b[2] > low
                     for a, b, c in zip(correction[-5:], correction[-5:][1:], correction[-5:][2:]))
    bounce = close > prices[-2][3] and close >= low * 1.01
    metrics = dict(swing_high=high, swing_high_date=bars[index][0], pullback_low=low,
                   pullback_pct=depth, decision_drawdown_pct=last_drawdown, sma50=support,
                   volume_ratio=contraction, higher_low=higher_low, bounce=bounce)
    checks = [
        (3 <= depth <= MAX_PULLBACK_PCT and 0 < last_drawdown <= MAX_PULLBACK_PCT,
         "Pullback is not a contained 3–10% correction."),
        (contraction <= .95, "Pullback volume has not contracted."),
        (.97 * support <= low <= 1.05 * support and
         all(bar[3] >= .98 * support for bar in prices[-2:]), "50 DMA support is not intact or nearby."),
        (last_drawdown >= 1 and (bounce or higher_low), "No confirmed stabilization away from the swing high."),
    ]
    reasons = [message for passed, message in checks if not passed]
    return result(TREND_PULLBACK, "Does not fit" if reasons else "Fits", reasons or ["Controlled pullback with support and stabilization."], metrics)


def valid_chart_bars(bars):
    return all(all(isinstance(x, (float, int)) and isfinite(x) and x > 0 for x in bar[:4])
               and bar[2] <= min(bar[0], bar[3]) <= max(bar[0], bar[3]) <= bar[1]
               and (bar[4] is None or (isinstance(bar[4], (float, int)) and isfinite(bar[4]) and bar[4] >= 0))
               for _, bar in bars)


def reclaim_gate(bars):
    chart = base_reclaim(bars)
    metrics = chart["metrics"].copy()
    if chart["status"] == "Unverified":
        return result(BASE_RECLAIM, "Unverified", chart["reasons"], metrics)
    level = metrics.get("cross_level")
    extension = 100 * (metrics["decision_close"] / level - 1) if level else None
    metrics["extension_pct"] = extension
    if chart["status"] != "Reclaim held":
        return result(BASE_RECLAIM, "Does not fit", chart["reasons"], metrics)
    if extension is None or not 0 <= extension <= 5:
        return result(BASE_RECLAIM, "Does not fit", ["Price is extended more than 5% above reclaimed level."], metrics)
    return result(BASE_RECLAIM, "Fits", chart["reasons"], metrics)


def _verified_short_rejection(bars, size, evaluate):
    """Prove a failure using the full lookback of the underlying setup checks."""
    window = bars[-size:]
    if len(window) != size or not valid_chart_bars(window) or any(bar[4] == 0 for _, bar in window):
        return None
    gate = evaluate(window)
    if gate["status"] != "Does not fit":
        return None
    return {"short_rejection": True, "reasons": gate["reasons"],
            "rejection_session_start": window[0][0], "rejection_session_end": window[-1][0]}


def verified_reclaim_rejection(bars):
    return _verified_short_rejection(bars, BASE_RECLAIM_MA_WINDOW, reclaim_gate)


def verified_trend_rejection(bars):
    return _verified_short_rejection(bars, TREND_MA_WINDOW, trend_pullback)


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
        return reclaim_gate(bars)
    raise ValueError(f"Unknown chart setup: {scan}")
