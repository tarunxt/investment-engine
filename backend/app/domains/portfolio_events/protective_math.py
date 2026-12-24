"""Deterministic protective-exit calculations for shadow validation only.

No investor-specific policy, default ATR multiplier, persistence, provider call,
order, notification or schedule lives here. A caller must supply independently
verified observations and an explicitly versioned calibration.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, localcontext
from typing import Literal

PERIOD = 14
MIN_BARS = 60


def decimal(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a price")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Invalid decimal") from exc
    if not result.is_finite():
        raise ValueError("Non-finite decimal")
    return result


def positive(value):
    number = decimal(value)
    if number <= 0:
        raise ValueError("Positive number required")
    return number


def aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class Bar:
    at: datetime
    high: Decimal
    low: Decimal
    close: Decimal


def wilder_atr(bars: tuple[Bar, ...], *, cutoff: datetime, adjusted_verified: bool):
    """Wilder RMA, using 14 true ranges to seed and at least 60 completed bars.

    Data adapter must independently verify exchange calendar continuity,
    listing, corporate-action basis, and completed-bar receipt before calling.
    """
    if not adjusted_verified or not aware(cutoff) or len(bars) < MIN_BARS:
        raise ValueError("Verified completed adjusted history required")
    ranges = []
    previous_at, previous_close = None, None
    for bar in bars:
        if not aware(bar.at) or bar.at > cutoff or (previous_at is not None and bar.at <= previous_at):
            raise ValueError("Unordered, duplicate or future bar")
        high, low, close = map(positive, (bar.high, bar.low, bar.close))
        if not low <= close <= high:
            raise ValueError("OHLC inconsistency")
        if previous_close is not None:
            ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
        previous_at, previous_close = bar.at, close
    with localcontext() as ctx:
        ctx.prec = 34
        atr = sum(ranges[:PERIOD], Decimal(0)) / PERIOD
        for tr in ranges[PERIOD:]:
            atr = (atr * (PERIOD - 1) + tr) / PERIOD
        return atr


@dataclass(frozen=True)
class Calibration:
    revision: str
    multiplier: Decimal
    minimum_buffer_ticks: int
    maximum_buffer_fraction: Decimal


def candidate_level(*, support, atr, tick, calibration: Calibration):
    """Floor to tick; reject excessive buffers rather than silently tightening.

    Support selection and verification belong to the setup-specific scorecard.
    Neither this function nor a caller may infer support from a numeric score.
    """
    support, atr, tick = map(positive, (support, atr, tick))
    multiplier = positive(calibration.multiplier)
    cap = positive(calibration.maximum_buffer_fraction)
    minimum = calibration.minimum_buffer_ticks
    if (not isinstance(calibration.revision, str) or not calibration.revision.strip()
            or type(minimum) is not int or minimum < 1 or cap >= 1):
        raise ValueError("Versioned bounded calibration required")
    with localcontext() as ctx:
        ctx.prec = 34
        buffer = max(multiplier * atr, tick * minimum)
        level = ((support - buffer) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
        if level <= 0 or support - level > cap * support:
            raise ValueError("Buffer exceeds calibrated bounds after tick rounding")
        return level


def monotonic_level(previous, proposed):
    """A normal proposal can keep or tighten, never lower the active level.

    Split adjustment and exceptional review require a separate audited path.
    This function does NOT choose the support or activate a stop.
    """
    new = positive(proposed)
    return new if previous is None else max(positive(previous), new)


@dataclass(frozen=True)
class Quote:
    listing: str
    currency: str
    price: Decimal
    observed_at: datetime
    received_at: datetime
    verified_trade: bool


@dataclass(frozen=True)
class Evaluation:
    status: Literal["Unverified", "Outside session", "Breach", "Near level", "Above level"]
    distance_percent: Decimal | None = None


def evaluate_quote(*, quote: Quote, listing: str, currency: str, level, now: datetime,
                   session_open: datetime, session_close: datetime, maximum_age: timedelta,
                   near_fraction: Decimal):
    """Shadow classification only. A first trade below a level is a breach.

    Caller must supply an authoritative regular-session calendar, exact listing
    membership, corporate-action reconciliation, and authenticated trade receipt.
    No midpoint, stale last close, or unverified venue may trigger a breach.
    """
    try:
        stop, price = map(positive, (level, quote.price))
        near = decimal(near_fraction)
    except ValueError:
        return Evaluation("Unverified")
    stamps = (now, session_open, session_close, quote.observed_at, quote.received_at)
    if (not listing or currency not in {"INR", "USD"} or not all(map(aware, stamps))
            or not isinstance(maximum_age, timedelta) or maximum_age <= timedelta(0)
            or not 0 <= near < 1 or session_open >= session_close):
        return Evaluation("Unverified")
    if not session_open <= now < session_close:
        return Evaluation("Outside session")
    if (quote.listing != listing or quote.currency != currency or quote.verified_trade is not True
            or not session_open <= quote.observed_at <= quote.received_at <= now
            or now - quote.observed_at > maximum_age):
        return Evaluation("Unverified")
    with localcontext() as ctx:
        ctx.prec = 34
        distance = (price - stop) / stop
        status = "Breach" if distance <= 0 else "Near level" if distance <= near else "Above level"
        return Evaluation(status, distance * 100)
