"""Exchange calendars and the auction cutoff used for final archive collection."""

from datetime import date, time, timedelta
from functools import lru_cache
import json
from pathlib import Path

from sqlalchemy import extract, func, select

from app.domains.scorecards.technical_sources import verified_calendar_events
from .evidence_models import BottomFishingSessionInput


@lru_cache(maxsize=1)
def reviewed_events():
    path = Path(__file__).resolve().parents[3] / "data" / "india-equity-calendar-2025-2026.json"
    return verified_calendar_events(json.loads(path.read_text(encoding="utf-8")))


def has_year(events, year):
    return any(day[:4] == str(year) for day in verified_calendar_events(events))


def reviewed_for_year(year):
    events = list(reviewed_events().values())
    return events if has_year(events, year) else None


async def observed_events(db, through, as_of, since):
    """Latest durable published calendar receipts known at the decision cutoff.

    A prior-year receipt may contain the next year's dated publication. Read
    one revision per receipt year; the caller filters by actual event year.
    """
    row = BottomFishingSessionInput
    ranked = select(row.payload, func.row_number().over(
        partition_by=extract("year", row.session), order_by=(row.observed_at.desc(), row.revision),
    ).label("position")).where(
        row.kind == "calendar", row.session >= since - timedelta(days=366),
        row.session <= through, row.observed_at <= as_of,
    ).subquery()
    calendar = {}
    for payload in await db.scalars(select(ranked.c.payload).where(ranked.c.position == 1)):
        if isinstance(payload, dict):
            calendar.update(verified_calendar_events(payload.get("events")))
    return calendar


async def events(sessions, through, current):
    calendar = dict(reviewed_events())
    if through.year >= 2027:
        row = BottomFishingSessionInput
        # The closing publisher retains current-year calendars every year so a
        # Redis eviction cannot erase next year's historical bootstrap.
        ranked = select(row.payload, func.row_number().over(
            partition_by=extract("year", row.session), order_by=(row.observed_at.desc(), row.revision),
        ).label("position")).where(
            row.kind == "calendar", row.session >= through.date() - timedelta(days=800),
            row.session <= through.date(),
        ).subquery()
        async with sessions() as db:
            for payload in await db.scalars(select(ranked.c.payload).where(ranked.c.position == 1)):
                calendar.update(verified_calendar_events(payload.get("events")))
    calendar.update(verified_calendar_events(current))
    return list(calendar.values())


def official_close(stamp):
    # Keep the continuous candle timestamp used by saved queries and bars.
    # Regular cash closing-auction prices become final later on both venues.
    if stamp.time() != time(15, 30) or stamp.date() < date(2026, 8, 3):
        return stamp
    return stamp.replace(minute=45 if stamp.date() >= date(2026, 12, 7) else 35)


def available_at(stamp):
    return max(stamp + timedelta(minutes=15), official_close(stamp) + timedelta(minutes=5))
