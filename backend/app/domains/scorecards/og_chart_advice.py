"""Deterministic advisory rules over verified, completed, contiguous daily bars."""

from statistics import mean

POLICY = "og-chart-advice-v1"
TIGHT_BASE = "tight-base"
BASE_RECLAIM = "base-reclaim"
BASE_RECLAIM_MA_WINDOW = 60
SETUPS = (TIGHT_BASE, BASE_RECLAIM)
TIGHT_BASE_SESSIONS = 28
TIGHT_BASE_WIDTH_SESSIONS = 8  # Seven completed sessions before the decision candle.
TIGHT_BASE_MAX_WIDTH = 0.08
TIGHT_BASE_CHANNEL_POLICY = "tight-base-bottom-channel-v1"
CHANNEL_SESSIONS = 126
CHANNEL_POSITION_FIELD = f"{CHANNEL_SESSIONS} day channel position"
CHANNEL_HISTORY_SESSIONS = max(TIGHT_BASE_SESSIONS, CHANNEL_SESSIONS + 1)
CHANNEL_BOTTOM_PERCENT = 25


def fit(setup, status, *reasons, metrics=None):
    return {"setup": setup, "policy": POLICY, "status": status, "reasons": list(reasons), "metrics": metrics or {}}


def range_width(bars):
    return (max(bar[1] for bar in bars) - min(bar[2] for bar in bars)) / mean(bar[3] for bar in bars)


def true_range(previous, current):
    return max(current[1] - current[2], abs(current[1] - previous[3]), abs(current[2] - previous[3]))


def ratio(current, prior):
    return current / prior if prior > 0 else None


def exceeds_tight_base_width(bars):
    if len(bars) < TIGHT_BASE_WIDTH_SESSIONS:
        return False
    recent = [bar for _, bar in bars[-TIGHT_BASE_WIDTH_SESSIONS:-1]]
    return range_width(recent) > TIGHT_BASE_MAX_WIDTH


def tight_base(bars):
    if len(bars) < TIGHT_BASE_SESSIONS:
        return fit(TIGHT_BASE, "Unverified", "28 consecutive completed sessions are required.")
    # Both seven-session windows end before the decision candle. The 20-day volume
    # baseline also excludes the more recent seven to avoid diluting the comparison.
    prices = [bar for _, bar in bars[-TIGHT_BASE_SESSIONS:]]
    previous, recent = prices[-15:-8], prices[-8:-1]
    width = range_width(recent)
    range_ratio = ratio(width, range_width(previous))
    changes = [true_range(a, b) for a, b in zip(prices[-16:-2], prices[-15:-1], strict=True)]
    true_range_ratio = ratio(mean(changes[7:]), mean(changes[:7]))
    volumes = [bar[4] for bar in prices[:-1]]
    volume_ratio = ratio(mean(volumes[-7:]), mean(volumes[:20])) if None not in volumes else None
    metrics = {"width_pct": 100 * width, "range_ratio": range_ratio,
               "true_range_ratio": true_range_ratio, "volume_ratio": volume_ratio}
    if volume_ratio is None:
        return fit(TIGHT_BASE, "Unverified", "Comparable volume across both windows is unavailable.", metrics=metrics)
    if range_ratio is None or true_range_ratio is None:
        return fit(TIGHT_BASE, "Unverified", "The prior price range has no usable baseline.", metrics=metrics)
    width_pass = width <= TIGHT_BASE_MAX_WIDTH
    compression_pass = width <= 0.04 or min(range_ratio, true_range_ratio) <= 0.80
    volume_pass = volume_ratio <= 0.95
    if width_pass and compression_pass and volume_pass:
        return fit(TIGHT_BASE, "Fits", "Price compression and volume meet the thresholds.", metrics=metrics)
    reasons = []
    if not width_pass:
        reasons.append("The seven-session range exceeds 8%.")
    if not compression_pass:
        reasons.append("Neither the range nor true range contracted by 20%, and width exceeds 4%.")
    if not volume_pass:
        reasons.append("Base volume exceeds 0.95× its preceding 20-session average.")
    return fit(TIGHT_BASE, "Partial" if width_pass and compression_pass else "Does not fit", *reasons, metrics=metrics)


def tight_base_channel(bars):
    if len(bars) < CHANNEL_HISTORY_SESSIONS:
        return None
    result = tight_base(bars)
    if result["status"] == "Unverified":
        return None
    # The decision candle supplies the close only. A breakdown cannot lower its own support.
    prior = [bar for _, bar in bars[-CHANNEL_SESSIONS - 1:-1]]
    low = min(bar[2] for bar in prior)
    high = max(bar[1] for bar in prior)
    if high <= low:
        return None
    result["metrics"].update(channel_low=low, channel_high=high,
                             channel_position_pct=100 * (bars[-1][1][3] - low) / (high - low))
    return {**result, "policy": TIGHT_BASE_CHANNEL_POLICY}


def eligible_tight_base_channel(chart):
    if not chart or chart.get("policy") != TIGHT_BASE_CHANNEL_POLICY or chart.get("status") != "Fits":
        return False
    position = chart.get("metrics", {}).get("channel_position_pct")
    return isinstance(position, (float, int)) and 0 <= position <= CHANNEL_BOTTOM_PERCENT


def _last_cross(prices, basis):
    closes = [bar[3] for bar in prices]
    for index in range(len(prices) - 1, len(prices) - 11, -1):
        if index < 11 or basis == "50 DMA" and index < 50:
            break
        previous = prices[index - 11:index - 1]
        prior_high, prior_low = max(bar[1] for bar in previous), min(bar[2] for bar in previous)
        if prior_low > 0.95 * prior_high:
            continue
        if basis == "50 DMA":
            level = mean(closes[index - 49:index + 1])
            old_level = mean(closes[index - 50:index])
        else:
            level = old_level = prior_high
        if closes[index - 1] <= old_level and closes[index] > level:
            return index, level, basis
    return None


def base_reclaim(bars):
    if len(bars) < 21:
        return fit(BASE_RECLAIM, "Unverified", "At least 21 completed sessions are required for a local pivot.")
    prices = [bar for _, bar in bars]
    full_ma_window = len(bars) >= BASE_RECLAIM_MA_WINDOW
    close = prices[-1][3]
    prior_highs = [bar[1] for bar in prices[-21:-1] if bar[1] > close]
    metrics = {"decision_close": close, "sma50": mean(bar[3] for bar in prices[-50:]) if len(prices) >= 50 else None,
               "ma_window_verified": full_ma_window, "resistance": min(prior_highs, default=None)}
    if not (cross := (_last_cross(prices, "50 DMA") if full_ma_window else None) or _last_cross(prices, "Local pivot")):
        if not full_ma_window:
            return fit(BASE_RECLAIM, "Unverified", "No verified pivot reclaim. 60 sessions are needed for the full 50 DMA test.", metrics=metrics)
        return fit(BASE_RECLAIM, "Rebound only", "No completed cross after a 5% pullback in the last ten sessions.", metrics=metrics)
    index, level, basis = cross
    later = prices[index + 1:]
    retest = next((bars[index + 1 + offset][0] for offset, bar in enumerate(later)
                   if level * 0.99 <= bar[2] <= level * 1.02 and bar[3] >= level), None)
    higher_low = next((bars[index + offset + 2][0] for offset, (previous, low, following) in
                       enumerate(zip(later, later[1:], later[2:]))
                       if level <= low[2] < min(previous[2], following[2])
                       and low[2] > prices[index][2]), None)
    holding = all(bar[3] >= level for bar in later)
    metrics.update({"cross_date": bars[index][0], "cross_level": level, "cross_basis": basis,
                    "follow_through_closes": len(later), "retest_date": retest, "higher_low_date": higher_low})
    if not holding:
        return fit(BASE_RECLAIM, "Rebound only", "A later close lost the reclaimed level.", metrics=metrics)
    if len(later) >= 2 and (retest or higher_low):
        return fit(BASE_RECLAIM, "Reclaim held", "At least two closes held after the cross, with a retest or higher low.", metrics=metrics)
    return fit(BASE_RECLAIM, "Reclaim in progress", "Wait for two closes above the level and a retest or higher low.", metrics=metrics)


def setup_fit(setup, bars):
    return tight_base(bars) if setup == TIGHT_BASE else base_reclaim(bars)


def _wilder(values):
    result = mean(values[:14])
    for value in values[14:]:
        result = (13 * result + value) / 14
    return result


def _exit_review(close, previous_close, low, older_low, high, atr, rvol, breakout):
    buffer = max(.1 * atr, .001 * close)
    if previous_close < older_low - buffer and close < older_low - buffer:
        return "Chart exit supported", older_low, "Two completed closes broke the same prior support."
    if close < low - buffer:
        if rvol is not None and rvol >= 1.3:
            return "Chart exit supported", low, "The completed close broke support on at least 1.3× relative volume."
        return "Confirm downside", low, "Price broke support. Volume or a second close has yet to confirm."
    if breakout:
        return "Review breakout", high, "The completed close broke resistance with confirmation."
    return "Allocation-led", low, "The completed chart has no confirmed support break."


def chart_summary(bars):
    if len(bars) < 22:
        return {"exit_status": "Unverified", "reason": "22 consecutive completed sessions are required."}
    prices = [bar for _, bar in bars]
    closes = [bar[3] for bar in prices]
    changes = [right - left for left, right in zip(closes, closes[1:])]
    gain = _wilder([max(move, 0) for move in changes])
    loss = _wilder([max(-move, 0) for move in changes])
    atr = _wilder([true_range(prev, current) for prev, current in zip(prices, prices[1:])])
    rsi = 100 * gain / (gain + loss) if gain or loss else 50
    close, previous = closes[-1], closes[-2]
    bounds, older = prices[-21:-1], prices[-22:-2]
    high, low = max(bar[1] for bar in bounds), min(bar[2] for bar in bounds)
    if high <= low or atr <= 0:
        return {"exit_status": "Unverified", "reason": "The recent price range or true range is degenerate."}
    base_volume = [bar[4] for bar in bounds]
    rvol = ratio(prices[-1][4], mean(base_volume)) if prices[-1][4] is not None and None not in base_volume else None
    older_high, older_low = max(bar[1] for bar in older), min(bar[2] for bar in older)
    one_close = close > high and rvol is not None and rvol >= 1.3
    two_closes = previous > older_high and close > older_high
    breakout = one_close or two_closes
    exit_status, level, reason = _exit_review(
        close, previous, low, older_low, high if one_close else older_high, atr, rvol, breakout,
    )
    return {"policy": POLICY, "close": close, "prior_high": high, "prior_low": low,
            "atr14": atr, "rsi14": rsi, "sma20": mean(closes[-20:]),
            "prior_sma20": mean(closes[-25:-5]) if len(closes) >= 25 else None,
            "sma50": mean(closes[-50:]) if len(closes) >= 50 else None, "relative_volume": rvol,
            "breakout_confirmed": breakout, "exit_status": exit_status, "exit_level": level, "exit_reason": reason}
