"""Prepare shared closing evidence in bounded, independently paced jobs."""

import asyncio
import ast
from datetime import date, datetime, timedelta
import logging
import os

import httpx
from sqlalchemy import select

from app.domains.scorecards.filing_archive import consolidated_filing_signals
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments
from . import archive_calendar, closing_edition, issuer_bulk, market, store
from .closing_inputs import ClosingInputs, ISSUER_FIELDS, observation
from .evidence_models import BottomFishingSessionInput
from .issuer import COOLDOWN, IssuerRateLimited, issuer
from .query import compile_query
from .query_evidence import daily_closes

log = logging.getLogger(__name__)
BAR_HISTORY_SESSIONS = 400


def rotated(items, now, width, step_seconds):
    if not items:
        return []
    index = (int(now.timestamp()) // step_seconds * width) % len(items)
    return (items[index:] + items[:index])[:width]


async def warm_issuers(client, cache, inputs, master, universe, fields, now):
    if await cache.exists(COOLDOWN):
        return
    listings_by_isin = {master[listing]["isin"]: listing for listing in universe}
    saved = await inputs.issuers(listings_by_isin, now)
    signals = await consolidated_filing_signals(cache, now)
    priority = {}
    missing = []
    for isin, listing in listings_by_isin.items():
        found = saved.get(isin, {})
        observed = found.get("statement_observed_at")
        filed = signals.get(isin)
        if filed and (not observed or observed < filed):
            priority[listing] = filed
        elif not fields <= found.get("values", {}).keys() or not observed or now - observed > timedelta(days=1):
            missing.append(listing)
    # Reserve capacity for incomplete coverage even during busy filing periods.
    urgent = rotated(list(priority), now, 8, 60)
    batch = urgent + rotated(missing, now, 16 - len(urgent), 60)
    records = []
    try:
        async with asyncio.timeout(22):
            for listing in batch:
                instrument = master[listing]
                marker = f"bottom:issuer-prep:v1:{instrument['isin']}"
                filed = priority.get(listing)
                if filed:
                    marker += f":filing:{filed.isoformat()}"
                if not await cache.set(marker, "1", nx=True, ex=1800):
                    continue
                try:
                    key = listing if listing.startswith("NSE:") else "BSE:" + instrument["exchange_token"]
                    values, metadata = await issuer(client, cache, key, isin=instrument["isin"], observed_since=filed)
                    known = datetime.fromisoformat(metadata["observed"])
                    if known.tzinfo is None or (filed and known < filed):
                        continue
                    # Live market ratios do not belong to a pre-close statement observation.
                    statements = {name: values[name] for name in ISSUER_FIELDS & values.keys()}
                    record = observation(instrument["isin"], statements, known, None,
                                         metadata.get("source") or "screener.in")
                except IssuerRateLimited:
                    await cache.delete(marker)
                    break
                except (httpx.HTTPError, AttributeError, ValueError, TypeError, KeyError, IndexError):
                    continue
                if record:
                    records.append(record)
    except TimeoutError:
        pass
    await inputs.save_issuers(records)


async def warm_histories(client, cache, inputs, master, universe, owner, now):
    history_days = [day for day in inputs.calendar if day < inputs.day.isoformat()]
    if not history_days:
        return
    previous = max(history_days)
    identities = [key[:3] + "_EQ|" + master[key]["isin"] for key in universe]
    saved = await inputs.available_histories(previous)
    missing = sorted(set(identities) - saved)
    guard = QuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-close-prep", [])
    records = {}
    try:
        async with asyncio.timeout(22):
            for instrument in rotated(missing, now, 16, 60):
                if not await cache.set(f"bottom:history-prep:v1:{instrument}:{previous}", "1", nx=True, ex=1800):
                    continue
                try:
                    closes = await daily_closes(client, cache, guard, instrument, inputs.stamp, previous, inputs.calendar)
                except (httpx.HTTPError, KeyError, TypeError, ValueError):
                    continue
                if closes:
                    records[instrument] = closes
    except TimeoutError:
        pass
    await inputs.save_histories(records, previous)


async def warm_archive(client, cache, inputs, master, now, *, calendars=None):
    from sqlalchemy import func
    from app.domains.scorecards.india_tight_base_identity import archive_identities_on
    from app.domains.scorecards.market_archive import utc_stamp
    from .archive_readiness import ATTEMPT_KIND, verified_bars
    from .closing_inputs import save_session

    venues = ("NSE", "BSE")
    schedules = calendars if calendars is not None else dict.fromkeys(venues, inputs.calendar)
    completed = {}
    for venue in venues:
        eligible = [(day, close) for day, stamp in sorted(schedules[venue].items())
                    if archive_calendar.available_at(close := datetime.fromisoformat(stamp)) <= now]
        completed[venue] = dict(eligible[-BAR_HISTORY_SESSIONS:])
    days = [close.date() for closes in completed.values() for close in closes.values()]
    if not days:
        return
    model = BottomFishingSessionInput
    ranked = select(
        model.session, model.kind, model.revision, model.observed_at,
        model.payload["bar_rows"].label("bar_rows"), model.payload["status"].as_string().label("status"),
        model.payload["receipt_revision"].as_string().label("receipt_revision"),
        func.row_number().over(partition_by=(model.session, model.kind),
                               order_by=(model.observed_at.desc(), model.revision)).label("rank"),
    ).where(
        model.kind.in_(tuple(f"{prefix}{venue}" for prefix in ("close:", ATTEMPT_KIND) for venue in venues)),
        model.session.between(min(days), max(days)),
    ).subquery()
    async with inputs.sessions() as db:
        current = {(row.kind, row.session): row for row in await db.execute(select(ranked).where(ranked.c.rank == 1))}
    for venue in venues:
        identity = {key: row["isin"] for key, row in master.items() if key.startswith(venue + ":")}
        schedule = completed[venue]
        if not identity or not schedule:
            continue
        newest = max(schedule)
        venue_inputs = inputs if calendars is None else ClosingInputs(inputs.sessions, inputs.stamp, schedules[venue])
        kind = f"{ATTEMPT_KIND}{venue}"
        pending = []
        for day, close in schedule.items():
            receipt = current.get((f"close:{venue}", close.date()))
            attempt = current.get((kind, close.date()))
            if receipt and (type(receipt.bar_rows) is int and receipt.bar_rows > 0 or
                            attempt and attempt.status == "bars_verified" and attempt.receipt_revision == receipt.revision):
                continue
            last_attempt = utc_stamp(attempt.observed_at).timestamp() if attempt else float("-inf")
            pending.append((day != newest or receipt is not None, last_attempt, -close.timestamp(), day, receipt))
        # Keep the newest unsaved close first. Other dates get one pass before retries.
        for _, _, _, day, receipt in sorted(pending):
            if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=1800):
                continue
            close = schedule[day]

            async def has_verified_bar():
                query = verified_bars(venue, {day: close.isoformat()}, utc_stamp(datetime.now(market.INDIA)))
                async with inputs.sessions() as db:
                    return await db.scalar(query.limit(1)) is not None

            status = "archive_unavailable"
            if receipt and await has_verified_bar():
                status = "bars_verified"
            else:
                archive = await venue_inputs.venue(client, venue, archive_identities_on(identity, schedule, day),
                                                   day=close.date(), force=receipt is not None)
                if archive:
                    status = "bars_verified" if receipt and await has_verified_bar() else "archive_received"
            observed = datetime.now(market.INDIA)
            async with inputs.sessions.begin() as db:
                await save_session(db, close.date(), kind, {
                    "venue": venue, "session": day, "status": status, "observed_at": observed.isoformat(),
                    "receipt_revision": receipt.revision if receipt else None,
                }, observed)
            break


async def tick(sessions, now):
    from .cloud_screen import listings

    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        if not await cache.set("bottom:closing-prep:v1", "1", nx=True, ex=55):
            return
        async with sessions() as db:
            owner = await closing_edition.publisher(db)
            if owner is None:
                return
            _, settings = await store.read_settings(db, owner)
        fields = {node.id[1:] for node in ast.walk(compile_query(settings["screen_query"])) if isinstance(node, ast.Name)}
        holidays = await market.calendar(client, cache, now, sessions=sessions)
        calendar = session_calendar(now + timedelta(days=8), "NSE", holidays, BAR_HISTORY_SESSIONS)
        upcoming = next((datetime.fromisoformat(close) for close in calendar.values()
                         if datetime.fromisoformat(close) > now), None)
        if upcoming is None:
            return
        inputs = ClosingInputs(sessions, upcoming, calendar)
        master = await technical_instruments(client)
        universe = sorted(listings(master))

        async def prepare_archive():
            from app.domains.scorecards.india_tight_base_archive import warm_action_history
            from app.domains.scorecards.og_chart_advice import CHANNEL_HISTORY_SESSIONS

            events = await archive_calendar.events(sessions, now, holidays)
            schedules = {venue: session_calendar(now, venue, events, BAR_HISTORY_SESSIONS + 1)
                         for venue in ("NSE", "BSE")}
            completed = [date.fromisoformat(day) for day, stamp in sorted(schedules["NSE"].items())
                         if archive_calendar.available_at(datetime.fromisoformat(stamp)) <= now]
            tasks = [warm_archive(client, cache, inputs, master, now, calendars=schedules)]
            if completed:
                recent = completed[-CHANNEL_HISTORY_SESSIONS:]
                tasks.append(warm_action_history(sessions, client, cache, recent[0], recent[-1], now))
            for result in await asyncio.gather(*tasks, return_exceptions=True):
                if isinstance(result, Exception):
                    log.error("Exchange history preparation failed", exc_info=result)

        tasks = [prepare_archive(), issuer_bulk.ingest(sessions, calendar, now)]
        issuer_fields = fields & ISSUER_FIELDS
        if settings.get("latest_results"):
            issuer_fields.add("quarter")
        if issuer_fields:
            tasks.append(warm_issuers(client, cache, inputs, master, universe, issuer_fields, now))
        if fields & {"macd", "previous_macd"}:
            tasks.append(warm_histories(client, cache, inputs, master, universe, owner, now))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for failure in results:
            if isinstance(failure, Exception):
                log.error("Bottom Fishing evidence preparation failed", exc_info=failure)


async def serve(sessions):
    while True:
        try:
            if closing_edition.durable_enabled() and os.getenv("UPSTOX_ANALYTICS_TOKEN"):
                async with asyncio.timeout(55):
                    await tick(sessions, datetime.now(market.INDIA))
        except Exception:
            log.exception("Bottom Fishing preparation schedule failed")
        await asyncio.sleep(60)
