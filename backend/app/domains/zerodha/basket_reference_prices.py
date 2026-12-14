"""Official closing prices for India basket estimates."""
import asyncio
from datetime import date, datetime, timezone
import math

import httpx
from redis.exceptions import RedisError

from app.domains.bottom_fishing import archive_calendar
from app.domains.bottom_fishing.closing_inputs import get_session, recent_calendar
from app.domains.bottom_fishing.query_evidence import exchange_close
from app.domains.scorecards.market_archive import india_bar_sources, identity_matches, utc_stamp
from app.domains.scorecards.technical_sources import INDIA, session_calendar
from .upstox_quote_guard import redis_client
from .upstox_quotes import technical_instruments


async def latest_published_close(client, cache, venue, sessions, retained):
    saved = next(((sessions[day], quotes) for day, quotes in retained.items()), (None, {}))
    try:
        async with asyncio.timeout(7):
            return await newest_close(client, cache, venue, sessions, retained)
    except TimeoutError:
        return saved


async def newest_close(client, cache, venue, sessions, retained):
    for day, close in sessions.items():
        quotes = retained.get(day)
        if quotes is None:
            try:
                quotes = await exchange_close(client, cache, venue, day)
            except (RedisError, ValueError):
                quotes = await exchange_close(client, None, venue, day)
        if quotes:
            return close, quotes
    return None, {}


async def reference_prices(db, instruments, now=None):
    now = now or datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=4) as client:
        try:
            async with asyncio.timeout(6):
                master = await technical_instruments(client)
        except (httpx.HTTPError, TimeoutError, OSError, ValueError):
            return []
        listings = {key: master[key]["isin"] for key in instruments if key in master
                    and identity_matches("india", key, master[key].get("isin"))}
        if not listings:
            return []

        today = now.astimezone(INDIA).date()
        events = archive_calendar.reviewed_for_year(today.year) or await recent_calendar(db, today)
        if not events:
            return [{"instrument": key, "isin": isin} for key, isin in listings.items()]
        venues = sorted({key.split(":", 1)[0] for key in listings})
        schedules, saved = {}, {}
        for venue in venues:
            schedules[venue], saved[venue] = {}, {}
            for day, stamp in reversed(session_calendar(now, venue, events, sessions=3).items()):
                continuous_close = datetime.fromisoformat(stamp)
                if now < archive_calendar.available_at(continuous_close):
                    continue
                schedules[venue][day] = archive_calendar.official_close(continuous_close).isoformat()
                receipt = await get_session(db, date.fromisoformat(day), "close:" + venue)
                if (receipt and utc_stamp(receipt.observed_at) <= now
                        and receipt.payload.get("source") in india_bar_sources(venue, day)
                        and isinstance(receipt.payload.get("quotes"), dict) and receipt.payload["quotes"]):
                    saved[venue][day] = receipt.payload["quotes"]
                    break
        try:
            cache = redis_client()
        except RuntimeError:
            cache = None
        try:
            prices = await asyncio.gather(*(latest_published_close(client, cache, venue, schedules[venue], saved[venue])
                                            for venue in venues))
        finally:
            if cache is not None:
                await cache.aclose()
    closes = dict(zip(venues, prices, strict=True))
    rows = []
    for listing, isin in listings.items():
        venue = listing.split(":", 1)[0]
        as_of, quotes = closes[venue]
        quote = quotes.get(f"{venue}_EQ|{isin}")
        price = quote.get("price") if isinstance(quote, dict) else None
        row = {"instrument": listing, "isin": isin}
        if as_of and type(price) in (float, int) and math.isfinite(price) and price > 0:
            row.update(price=price, as_of=as_of, source=f"{venue} official closing price")
        rows.append(row)
    return rows
