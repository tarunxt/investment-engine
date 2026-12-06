"""Trading dates for broker captures and dashboard comparisons."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from app.domains.scorecards.technical_sources import session_calendar
from app.domains.scorecards.us_market_sessions import session_schedule

INDIA = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")


def session_open(market: str, day: date, close: datetime) -> datetime:
    if market == "india" and close.time() != time(15, 30):
        # The Indian calendar supplies only the close for special sessions.
        return close
    opening = time(9, 15) if market == "india" else time(9, 30)
    return datetime.combine(day, opening, close.tzinfo)


def latest_started_session(
    market: str, stamp: datetime, closes: dict[date, datetime]
) -> date | None:
    return max(
        (day for day, close in closes.items() if session_open(market, day, close) <= stamp),
        default=None,
    )


def kite_capture_session(stamp: datetime) -> date | None:
    stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    local = stamp.astimezone(INDIA)
    sessions = session_calendar(
        local.replace(hour=23, minute=59, second=59), "NSE", (), sessions=2
    )
    closes = {date.fromisoformat(day): datetime.fromisoformat(close) for day, close in sessions.items()}
    return latest_started_session("india", local, closes)


def indmoney_suggested_session(stamp: datetime) -> date | None:
    stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    local = stamp.astimezone(NEW_YORK)
    closes = dict(session_schedule(local.date(), 14))
    return latest_started_session("us", local, closes)


def indmoney_capture_session(stamp: datetime, confirmed: date | None = None) -> date | None:
    stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    local = stamp.astimezone(NEW_YORK)
    if confirmed is None:
        # Older pastes can corroborate their own US day, while a paste on a
        # closed day could contain data from any earlier trading session.
        confirmed = local.date()
    if confirmed > local.date():
        return None
    close = dict(session_schedule(confirmed, 0)).get(confirmed)
    if close is not None and session_open("us", confirmed, close) <= local:
        return confirmed
    return None
