"""Point-in-time session windows and downside rules for holdings already owned."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from statistics import mean

from app.domains.scorecards import market_archive, technical_sources
from app.domains.scorecards.research import INDIA, NEW_YORK
from app.domains.scorecards.us_market_sessions import session_schedule

POLICY = "portfolio-risk-v1"
LOOKBACK = 23
VOLUME_CONFIRMATION = 1.3
PREOPEN_MINUTES = {"india": (time(8, 55),), "us": (time(9, 15), time(9, 25))}


@dataclass(frozen=True)
class Check:
    market: str
    kind: str
    scheduled: datetime
    open_at: datetime | None
    close_at: datetime

    @property
    def slot(self):
        return self.scheduled.strftime("%H:%M")


def check_due(market, at, holidays=()):
    local = at.astimezone(INDIA if market == "india" else NEW_YORK)
    day = local.date()
    if market == "india":
        schedule = technical_sources.session_calendar(local.replace(hour=23, minute=59), "NSE", list(holidays), 1)
        stamp = schedule.get(day.isoformat())
        close = market_archive.timestamp(stamp)
        if close is None:
            return None
        close = close.astimezone(INDIA)
        override = technical_sources.verified_calendar_events(list(holidays)).get(day.isoformat(), {})
        special = day.weekday() >= 5 or day.strftime("%m-%d") in technical_sources.SPECIAL_2026 and day.year == 2026
        special |= bool(override.get("open_exchanges"))
        opening = None if special else datetime.combine(day, time(9), INDIA)
    else:
        close = dict(session_schedule(day, 0)).get(day)
        if close is None:
            return None
        opening = datetime.combine(day, time(9, 30), NEW_YORK)
    windows = [("close", close + timedelta(minutes=30), None)]
    if opening:
        windows.extend(("preopen", datetime.combine(day, stamp, local.tzinfo), opening)
                       for stamp in PREOPEN_MINUTES[market])
    for kind, start, earliest in windows:
        if start <= local < start + timedelta(minutes=5):
            return Check(market, kind, start, earliest, close)
    return None


def candidate_risk_windows(at):
    """Cheap nomination only. The worker checks the current Indian venue calendar before collecting."""
    return tuple(check for market in ("india", "us") if (check := check_due(market, at)) is not None)


def held_review(listing, bars, *, identity, adjusted, cutoff):
    """Use only the validated, ordered completed closing series from the archive."""
    base = {"listing": listing, "identity": identity, "cutoff": cutoff.isoformat()}
    if len(bars) != LOOKBACK or not adjusted:
        return {**base, "status": "Unverified", "reason": "Comparable completed price history unavailable"}
    previous, last = bars[-2:]
    closes = [bar["close"] for bar in bars]
    ma20 = mean(closes[-20:])
    prior_ma20 = mean(closes[-23:-3])
    support = min(bar["low"] for bar in bars[-22:-2])
    last_close = last["close"]
    true_ranges = [max(now["high"]-now["low"], abs(now["high"]-before["close"]),
                       abs(now["low"]-before["close"])) for before, now in zip(bars[-15:-1], bars[-14:])]
    atr = mean(true_ranges)
    buffer = max(.10 * atr, .001 * last_close)
    last_five = last_close / closes[-6] - 1
    weak = sum(closes[i] < closes[i-1] for i in range(len(closes)-5, len(closes)))
    volumes = [bar.get("volume") for bar in bars[-21:]]
    relative_volume = volumes[-1] / mean(volumes[:-1]) if all(volumes) else None
    if last_close < support - buffer:
        twice = previous["close"] < support - buffer
        if twice or (relative_volume is not None and relative_volume >= VOLUME_CONFIRMATION):
            status = "Confirmed support break"
            reason = "Two closes below the same support" if twice else "Close below support with elevated volume"
        else:
            status, reason = "Watch", "Support broke once. Wait for volume or a second close to confirm."
    elif last_close < ma20 < prior_ma20 and weak >= 3 and last_close - support <= max(atr, .03 * support):
        status = "Review size" if last_five <= -.07 else "Watch"
        reason = "Price is near support after several weak sessions below a falling 20-day average"
    else:
        status, reason = "No alert", "No qualifying support warning in the completed sessions"
    return {
        **base, "status": status, "reason": reason, "support": support, "close": last_close, "dma20": ma20,
        "volume_ratio": relative_volume, "five_session_return": last_five,
        "as_of": last["as_of"], "received_at": last["received_at"], "source_url": last["url"],
        "bar_revision": market_archive.version(bars),
    }
