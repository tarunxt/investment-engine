"""Recent US equity sessions using the NYSE cash-market holiday rules."""

from datetime import date, datetime, time, timedelta
from functools import lru_cache

from dateutil.easter import easter

from .research import NEW_YORK

# The current NYSE cash-equity schedule, including the announced shortened sessions:
# https://www.nyse.com/trade/hours-calendars
EXTRAORDINARY_CLOSURES = {date(2025, 1, 9)}  # National day of mourning for Jimmy Carter.


def first_weekday(day, weekday):
    return day + timedelta(days=(weekday - day.weekday()) % 7)


def nearest_weekday(day):
    return day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))


@lru_cache(maxsize=8)
def market_holidays(year):
    new_year = date(year, 1, 1)
    thanksgiving = first_weekday(date(year, 11, 22), 3)
    may_end = date(year, 5, 31)
    holidays = {
        new_year + timedelta(days=1) if new_year.weekday() == 6 else new_year,
        first_weekday(date(year, 1, 15), 0),
        first_weekday(date(year, 2, 15), 0),
        easter(year) - timedelta(days=2),
        may_end - timedelta(days=may_end.weekday()),
        nearest_weekday(date(year, 6, 19)),
        nearest_weekday(date(year, 7, 4)),
        first_weekday(date(year, 9, 1), 0),
        thanksgiving,
        nearest_weekday(date(year, 12, 25)),
    }
    shortened = {date(year, 7, 3), thanksgiving + timedelta(days=1), date(year, 12, 24)}
    return holidays | EXTRAORDINARY_CLOSURES, shortened


@lru_cache(maxsize=128)
def session_schedule(today, lookback_days=45):
    schedule = []
    for offset in range(lookback_days, -1, -1):
        day = today - timedelta(days=offset)
        holidays, shortened = market_holidays(day.year)
        if day.weekday() < 5 and day not in holidays:
            close = datetime.combine(day, time(13 if day in shortened else 16), NEW_YORK)
            schedule.append((day, close))
    return tuple(schedule)


def completed_sessions(now, count):
    local = now.astimezone(NEW_YORK)
    eligible = [(day, close) for day, close in session_schedule(local.date()) if close <= local]
    if len(eligible) < count:
        raise ValueError(f"Fewer than {count} completed sessions are available in the US equity calendar.")
    return tuple(day for day, _ in eligible[-count:]), eligible[-1][1]
