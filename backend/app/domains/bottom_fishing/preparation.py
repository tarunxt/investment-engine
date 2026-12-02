"""Prepare shared closing evidence in bounded, independently paced jobs."""

import asyncio
import ast
from datetime import datetime, timedelta
import logging
import os

import httpx
from sqlalchemy import select

from app.domains.scorecards.technical_sources import session_calendar
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments
from . import closing_edition, issuer_bulk, market, store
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
    saved = await inputs.issuers((master[k]["isin"] for k in universe), now)
    missing = []
    for key in universe:
        found = saved.get(master[key]["isin"], {})
        observed = found.get("observed_at")
        if not fields <= found.get("values", {}).keys() or not observed or now - observed > timedelta(days=1):
            missing.append(key)
    records = []
    try:
        async with asyncio.timeout(22):
            for listing in rotated(missing, now, 16, 60):
                instrument = master[listing]
                marker = f"bottom:issuer-prep:v1:{instrument['isin']}"
                if not await cache.set(marker, "1", nx=True, ex=1800):
                    continue
                try:
                    key = listing if listing.startswith("NSE:") else "BSE:" + instrument["exchange_token"]
                    values, metadata = await issuer(client, cache, key, isin=instrument["isin"])
                except IssuerRateLimited:
                    break
                except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
                    continue
                known = datetime.fromisoformat(metadata["observed"]) if metadata.get("observed") else None
                # Pre-close HTML contains live market ratios. Only issuer-statement
                # fields can be carried forward from this preparation pass.
                if known and (record := observation(instrument["isin"], values, known, None,
                                                    metadata.get("source") or "screener.in")):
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


async def warm_archive(client, cache, inputs, master, now):
    model = BottomFishingSessionInput
    async with inputs.sessions() as db:
        seen = set((await db.execute(select(model.session, model.kind).where(
            model.kind.in_(("close:NSE", "close:BSE")),
            model.session >= now.date() - timedelta(days=700),
        ))).all())
    for venue in ("NSE", "BSE"):
        identity = {key: row["isin"] for key, row in master.items() if key.startswith(venue + ":")}
        schedule = inputs.calendar
        for day, stamp in reversed(schedule.items()):
            session = datetime.fromisoformat(stamp)
            if session + timedelta(minutes=15) > now or (session.date(), f"close:{venue}") in seen:
                continue
            if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=1800):
                continue
            await inputs.venue(client, venue, identity, day=session.date())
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
        holidays = await market.calendar(client, cache, now)
        calendar = session_calendar(now + timedelta(days=8), "NSE", holidays, BAR_HISTORY_SESSIONS)
        upcoming = next((datetime.fromisoformat(close) for close in calendar.values()
                         if datetime.fromisoformat(close) > now), None)
        if upcoming is None:
            return
        inputs = ClosingInputs(sessions, upcoming, calendar)
        master = await technical_instruments(client)
        universe = sorted(listings(master))
        tasks = [warm_archive(client, cache, inputs, master, now), issuer_bulk.ingest(sessions, calendar, now)]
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
