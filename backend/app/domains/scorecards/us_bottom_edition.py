"""Durable, shared US Bottom Fishing closing editions."""

import asyncio
from datetime import datetime, time, timedelta, timezone
import logging
from uuid import uuid4

import httpx
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.domains.bottom_fishing import close_service_level
from app.domains.bottom_fishing.closing_inputs import get_session, save_session
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.zerodha.upstox_quote_guard import redis_client
from . import us_bottom_screener as screener
from .us_market_sessions import completed_sessions, session_schedule

UNIVERSE_KIND = "us-bottom-universe-v1"
EDITION_KIND = "us-bottom-edition-v1"
VERIFIED_KIND = "us-bottom-verified-v1"
CLAIM_KIND = "us-bottom-claim-v1"
CLAIM_REVISION = "lease"
DELAY = timedelta(minutes=15)
RETRY = timedelta(minutes=5)
LATE_RETRY = timedelta(minutes=30)
LEASE = timedelta(minutes=4)
log = logging.getLogger(__name__)


def ready(data, signatures=()):
    report = data.get("report", {})
    coverage = report.get("query_coverage", {})
    return (data.get("status") == "completed" and not report.get("stale")
            and coverage.get("universe") == coverage.get("accounted") == screener.UNIVERSE_LIMIT
            and coverage.get("unresolved") == 0
            and coverage.get("matched", -1) + coverage.get("rejected", -1) == screener.UNIVERSE_LIMIT)


def edition_key(close):
    return f"us-close-{close.date()}"


def blank(close, error):
    return dict(status="partial", market_as_of=close.isoformat(), error=error,
                report=dict(rows=[], assessments=[], source=screener.SOURCE, summary=screener.SUMMARY,
                            methodology=screener.METHOD, total=0))


def verification_view(data):
    report = data["report"]
    return dict(edition_id=data["edition_id"], market_as_of=data["market_as_of"], revision=data["revision"],
                total=report["total"], qualified=report["total"],
                rows=[{key: row[key] for key in ("exchange", "symbol", "name")} for row in report["rows"]])


async def prior_verification(db, day):
    model = BottomFishingSessionInput
    return await db.scalar(select(model.payload).where(model.kind == VERIFIED_KIND, model.session < day)
                           .order_by(model.session.desc(), model.observed_at.desc(), model.revision.desc()).limit(1))


async def project(db, close, now, current):
    first_attempt = close + DELAY
    data = current or blank(close, "Awaiting verified US closing evidence.")
    verified = ready(data)
    retry_at = data.get("next_retry_at") or (first_attempt.isoformat() if now < first_attempt else None)
    report = dict(data["report"], closing_edition=True, complete=verified,
                  edition=dict(id=edition_key(close), revision=data.get("revision", 0), ready=verified,
                               published_at=data.get("finished_at"), next_retry_at=retry_at),
                  publication_service_level=close_service_level.describe(
                      data, close, now, signature=EDITION_KIND, ready=verified))
    if not verified:
        if previous := await prior_verification(db, close.date()):
            report["last_verified"] = previous
    return {key: data[key] for key in ("status", "market_as_of", "error", "finished_at") if key in data} | {"report": report}


async def read_current(db, now):
    _, close = completed_sessions(now, screener.SESSIONS)
    receipt = await get_session(db, close.date(), EDITION_KIND)
    return await project(db, close, now, receipt.payload if receipt else None)


def due(data, close, now):
    retry = data.get("next_retry_at")
    return not ready(data) and now >= close + DELAY and not (retry and now < datetime.fromisoformat(retry))


def next_window(close):
    schedule = session_schedule(close.date() + timedelta(days=10))
    day, next_close = next((day, stamp) for day, stamp in schedule if day > close.date())
    return datetime.combine(day, time(9, 30), screener.NEW_YORK), next_close + DELAY


async def frozen_universe(client, cache, sessions, close, now, next_open):
    loop = asyncio.get_running_loop()
    started = loop.time()
    today = now.astimezone(screener.NEW_YORK).date()
    candidates, absent = await screener.current_universe(client, cache, today, earliest=close.date())
    captured_at = now + timedelta(seconds=loop.time() - started)
    if captured_at >= next_open:
        raise ValueError("A US listing manifest was unavailable before the next market open.")
    if absent:
        raise ValueError("US closing listing directory unavailable for " + ", ".join(sorted(absent)) + ".")
    if len(candidates) != screener.UNIVERSE_LIMIT:
        raise ValueError(f"Only {len(candidates)} of {screener.UNIVERSE_LIMIT} required US equities were verified.")
    payload = dict(candidates=candidates, missing_venues=[], market_as_of=close.isoformat(),
                   captured_at=captured_at.isoformat())
    async with sessions.begin() as db:
        await save_session(db, close.date(), UNIVERSE_KIND, payload, captured_at)
    return payload


async def take_claim(sessions, day, now):
    token = uuid4().hex
    model = BottomFishingSessionInput
    async with sessions.begin() as db:
        build = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        statement = build(model).values(session=day, kind=CLAIM_KIND, revision=CLAIM_REVISION,
                                        observed_at=now, payload={"token": token})
        acquired = await db.scalar(statement.on_conflict_do_update(
            index_elements=[model.session, model.kind, model.revision],
            set_=dict(observed_at=statement.excluded.observed_at, payload=statement.excluded.payload),
            where=model.observed_at <= now - LEASE).returning(model.revision))
    return token if acquired else None


async def release_claim(sessions, day, now, token):
    model = BottomFishingSessionInput
    async with sessions.begin() as db:
        await db.execute(update(model).where(model.session == day, model.kind == CLAIM_KIND,
            model.revision == CLAIM_REVISION, model.payload["token"].as_string() == token)
            .values(observed_at=now - LEASE, payload={}))


async def advance(client, cache, sessions, now, days, close, previous, token):
    loop = asyncio.get_running_loop()
    started = loop.time()
    next_open, following_close = next_window(close)
    retry_at = None
    async with sessions() as db:
        existing_universe = await get_session(db, close.date(), UNIVERSE_KIND, first=True)
    if existing_universe is None and now >= next_open:
        result = blank(close, "A US listing manifest was unavailable before the next market open.")
        retry_at = following_close
    else:
        try:
            async with asyncio.timeout(205):
                manifest = (existing_universe.payload if existing_universe else
                            await frozen_universe(client, cache, sessions, close, now, next_open))
                result = await screener.scan(client, cache, close.date(), days, close, previous=previous, manifest=manifest)
        except ValueError as exc:
            result = {**(previous or blank(close, str(exc))), "error": str(exc)}
        except (TimeoutError, httpx.HTTPError, RedisError, OSError, KeyError, TypeError) as exc:
            log.warning("US Bottom Fishing closing inputs unavailable for %s", close.date(), exc_info=True)
            error = f"US closing evidence is temporarily unavailable ({type(exc).__name__})."
            result = {**(previous or blank(close, error)), "error": error}

    finished = now + timedelta(seconds=loop.time() - started)
    result.update(edition_id=edition_key(close), revision=previous.get("revision", 0) + 1, finished_at=finished.isoformat())
    if ready(result):
        result.pop("next_retry_at", None)
    else:
        delay = LATE_RETRY if finished >= close + close_service_level.DEADLINE else RETRY
        result.update(status="partial", next_retry_at=(retry_at or (finished + delay)).isoformat())
    close_service_level.record(result, previous, close, finished, [EDITION_KIND], ready)
    async with sessions.begin() as db:
        lease = await db.get(BottomFishingSessionInput, (close.date(), CLAIM_KIND, CLAIM_REVISION), with_for_update=True)
        if lease is None or lease.payload.get("token") != token:
            return  # An expired worker cannot overwrite a replacement's receipt.
        await save_session(db, close.date(), EDITION_KIND, result, finished)
        if ready(result):
            await save_session(db, close.date(), VERIFIED_KIND, verification_view(result), finished)


async def discover(client, cache, sessions, now):
    days, close = completed_sessions(now, screener.SESSIONS)
    async with sessions() as db:
        saved = await get_session(db, close.date(), EDITION_KIND)
        if not due(saved.payload if saved else {}, close, now):
            return await project(db, close, now, saved.payload if saved else None)
    if token := await take_claim(sessions, close.date(), now):
        try:
            async with sessions() as db:
                saved = await get_session(db, close.date(), EDITION_KIND)
                previous = saved.payload if saved else {}
            if due(previous, close, now):
                await advance(client, cache, sessions, now, days, close, previous, token)
        finally:
            await release_claim(sessions, close.date(), now, token)
    # A caller arriving during provenance recovery can use the last durable
    # revision immediately, including when Redis is unavailable.
    async with sessions() as db:
        return await read_current(db, now)


async def serve(sessions):
    async with httpx.AsyncClient(timeout=8, headers=screener.REQUEST_HEADERS) as client:
        while True:
            try:
                async with redis_client() as cache:
                    await discover(client, cache, sessions, datetime.now(timezone.utc))
            except Exception:
                log.exception("US Bottom Fishing closing edition could not be recovered")
            await asyncio.sleep(30)
