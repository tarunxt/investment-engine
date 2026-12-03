"""Report India Bottom Fishing archive coverage and optionally collect missing dates."""

import argparse
import asyncio
from datetime import date, datetime, timedelta
import json
from pathlib import Path


async def technical_calendar(cache, through, target_sessions):
    from app.domains.scorecards.technical_sources import verified_calendar_events

    first_year = (through - timedelta(days=target_sessions * 2)).year
    keys = [f"tech3:calendar-year:v1:{year}" for year in range(first_year, through.year + 1)]
    events = {}
    for payload in await cache.mget(keys):
        if payload:
            try:
                events.update(verified_calendar_events(json.loads(payload)))
            except ValueError:
                continue
    return events


async def run(args, reviewed_events):
    import httpx
    from redis.exceptions import RedisError

    import app.models  # noqa: F401 - register mapped relationship targets
    from app.domains.bottom_fishing import market
    from app.domains.bottom_fishing.archive_readiness import BAR_HISTORY_SESSIONS, catch_up, readiness
    from app.domains.zerodha.upstox_quote_guard import redis_client
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine

    try:
        calendar = {}
        try:
            async with asyncio.timeout(3), redis_client() as cache:
                calendar = await technical_calendar(cache, args.through, BAR_HISTORY_SESSIONS)
        except (RedisError, OSError, RuntimeError, TimeoutError):
            pass  # Retained exchange calendars in the database still apply.
        cached_years = sorted({day[:4] for day in calendar})
        context = dict(cached_events=list(calendar.values()), extra_events=reviewed_events)
        report, identities = await readiness(AsyncSessionLocal, args.through, datetime.now(market.INDIA), **context)
        if args.collect:
            async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                result = await catch_up(AsyncSessionLocal, client, cache, report, identities, args.collect)
            report, _ = await readiness(AsyncSessionLocal, args.through, datetime.now(market.INDIA), **context)
            report["collection"] = result
        report["calendar_inputs"] = {"technical_cache_years": cached_years, "reviewed_file": bool(args.calendar)}
        return report
    finally:
        await async_engine.dispose()


def main():
    from zoneinfo import ZoneInfo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, required=True, help="India exchange date, inclusive")
    parser.add_argument("--calendar", type=Path, help="Reviewed exchange calendar event list in Upstox JSON format")
    parser.add_argument("--collect", type=int, default=0, metavar="N", help="Attempt up to N missing venue dates (1-16)")
    parser.add_argument("--require-ready", action="store_true", help="Exit 2 when archive coverage is incomplete")
    args = parser.parse_args()
    if args.through > datetime.now(ZoneInfo("Asia/Kolkata")).date():
        parser.error("--through cannot be a future date")
    if not 0 <= args.collect <= 16:
        parser.error("--collect must be between 0 and 16")
    events = None
    if args.calendar:
        try:
            events = json.loads(args.calendar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            parser.error(f"Cannot read calendar JSON ({type(error).__name__})")
        if not isinstance(events, list) or not events or not all(isinstance(event, dict) for event in events):
            parser.error("--calendar must contain a JSON list of reviewed event objects")
        from app.domains.scorecards.technical_sources import verified_calendar_events

        if not verified_calendar_events(events):
            parser.error("--calendar contains no dated NSE or BSE events")
    report = asyncio.run(run(args, events))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 2 if args.require_ready and not report["archive_ready"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
