"""Publish and recover shared Bottom Fishing results for a closed exchange session."""
import ast
import asyncio
import hashlib
import json
import logging
import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from redis.exceptions import RedisError
from sqlalchemy import select

from app.domains.auth.models import ActivityLog, User
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import equity_analysis_configured_for
from . import market, store
from .cloud_score import finish_screen
from .discovery import Discovery, INDEX_SIZES
from .issuer import COOLDOWN
from .query import compile_query

DELAY = timedelta(minutes=15)
RETRY_DELAY = timedelta(minutes=5)
SCAN_LEASE = timedelta(minutes=15)
PREFIX = "bottom.close.v1:"
log = logging.getLogger(__name__)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def query_key(settings):
    return fingerprint([ast.dump(compile_query(settings["screen_query"])), bool(settings.get("latest_results"))])


def discovery_key(settings):
    return fingerprint(Discovery.model_validate(settings.get("discovery", {})).model_dump())


def at_close(stamp, calendar):
    return calendar.get(stamp.date().isoformat()) == stamp.isoformat()


async def publisher(db):
    return await db.scalar(select(User.id).where(User.email == OWNER_EMAIL))


def ledger_key(stamp, settings):
    return PREFIX + stamp.date().isoformat() + ":" + query_key(settings)


def state_for(settings, stamp, edition=None):
    edition = edition or {}
    spec = dict(text=settings["screen_query"], latest_results=bool(settings.get("latest_results")))
    if edition.get("status") == "published":
        if variant := edition["variants"].get(discovery_key(settings)):
            return {**deepcopy(variant), "screen_query": spec}
        report = deepcopy(edition["report"])
        report.pop("pending_inputs", None)
        report["error"] = "The closing query matches are available. These discovery filters will be evaluated at the next close."
    else:
        report = dict(at=edition.get("finished_at") or stamp.isoformat(), rows=[], total=0, complete=False,
                      source="Cred-X cloud", closing_edition=True, error=edition.get("error") or
                      "The shared closing screen for this query is not available yet.")
    return dict(original_results=report, market_as_of=stamp.isoformat(), screen_query=spec,
                screen_status="partial", status="partial")


async def read(db, settings, stamp):
    if not settings.get("screen_query"):
        return None
    owner = await publisher(db)
    if owner is None:
        return None
    _, edition = await store.latest(db, owner, ledger_key(stamp, settings), {})
    return edition or None


async def closed_market_stamp():
    from .review import candle_cutoff

    now = datetime.now(market.INDIA)
    try:
        async with redis_client() as cache:
            raw = await cache.get(f"bottom:calendar:{now.year}")
        if isinstance(raw, (str, bytes)):
            stamp, calendar = candle_cutoff(now, json.loads(raw))
            if at_close(stamp, calendar):
                return stamp
    except (RedisError, OSError, RuntimeError, ValueError):
        return None
    return None


async def dashboard_edition(db, owner, version, settings):
    stamp = await closed_market_stamp()
    if stamp is None:
        return None
    key = store.closing_export.ledger_key(stamp.date().isoformat())
    _, private = await store.latest(db, owner, key, {})
    if store.closing_export.same_query(private, settings):
        return None
    edition = await read(db, settings, stamp)
    return dict(mode="Shared closing screen", version=version, finished_at=(edition or {}).get("finished_at"),
                settings=settings, state=state_for(settings, stamp, edition))


def complete(edition, signatures):
    variants = edition.get("variants", {})
    return edition.get("report", {}).get("complete", False) and all(
        variants.get(signature, {}).get("screen_status") == "completed" for signature in signatures
    )


async def claim(db, owner, key, now, signatures, cooldown):
    await store.lock(db, owner)
    row_id, prior = await store.latest(db, owner, key, {})
    if complete(prior, signatures):
        return None, True
    started = prior.get("started_at")
    if started and now < datetime.fromisoformat(started) + SCAN_LEASE:
        return None, False
    finished = prior.get("finished_at")
    if ((finished and now < datetime.fromisoformat(finished) + RETRY_DELAY)
            or (prior and cooldown and not prior.get("report", {}).get("complete"))):
        return None, False

    token = uuid4().hex
    running = {"status": "running", **prior, "started_at": now.isoformat(), "token": token}
    if row_id:
        row = await db.get(ActivityLog, row_id)
        row.details = json.dumps(running, allow_nan=False)
    else:
        row = store.append(db, owner, key, running)
        await db.flush()
        row_id = row.id
    await db.commit()
    return (row_id, token, prior), False


async def publish(sessions, client, cache, owner, stamp, calendar, settings_by_discovery, now):
    from .cloud_screen import query_context, query_matches
    from .display_worker import overlay

    settings = next(iter(settings_by_discovery.values()))
    key = ledger_key(stamp, settings)
    cooldown = await cache.exists(COOLDOWN)
    async with sessions() as db:
        claimed, settled = await claim(db, owner, key, now, settings_by_discovery, cooldown)
        if not claimed:
            return settled
    row_id, token, prior = claimed
    saved = prior.get("report", {})
    variants = {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SCAN_LEASE.total_seconds() - 20
    try:
        async with asyncio.timeout(130):
            if saved.get("complete"):
                # Recovery of discovery evidence does not rerun a complete query.
                report = deepcopy(saved)
                _, _, instruments, guard = await query_context(client, cache, owner)
                variants = {signature: view for signature, view in prior["variants"].items()
                            if view["screen_status"] == "completed"}
            else:
                query_settings = {name: settings[name] for name in ("screen_query", "latest_results")}
                report, instruments, guard = await query_matches(client, cache, owner, query_settings, stamp, calendar,
                                                                 prior=saved or None, closing_publication=True)
        report["closing_edition"] = True
        report["history_day"] = stamp.date().isoformat()
        try:
            await overlay(cache, report, stamp.isoformat())
        except (RedisError, OSError):
            log.warning("Cached display columns unavailable for %s", key, exc_info=True)
        for row in report["rows"]:
            row.pop("column_status", None)
            if row["exchange"] == "BSE":
                row.pop("universe", None)
        pending = report.get("pending_inputs", {})
        if pending:
            report["pending_sample"] = {listing: row["missing"] for listing, row in list(pending.items())[:12]}
        public_report = {field: value for field, value in report.items() if field != "pending_inputs"}
        for signature, filters in settings_by_discovery.items():
            if signature in variants:
                continue
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                variant = deepcopy(public_report)
                rules = Discovery.model_validate(filters["discovery"])
                bse_member = rules.check("universe", **{f"nifty_{n}_member": 0 for n in INDEX_SIZES},
                                         nse_equity=0, isin_match=1)
                for row in variant["rows"]:
                    if row["exchange"] == "BSE":
                        row["universe"] = bse_member
                async with asyncio.timeout(min(120, remaining)):
                    screen = await finish_screen(client, cache, guard, instruments, filters, stamp, calendar,
                                                 variant, {}, screen_only=True)
                screen.pop("screen_query", None)
                variants[signature] = screen
            except Exception:
                log.exception("Closing discovery could not be completed for %s", key)
        output = dict(status="published", report=report, variants=variants)
    except Exception as exc:
        log.exception("Shared closing screen failed for %s", key)
        output = {field: value for field, value in prior.items() if field not in ("started_at", "token")}
        if prior.get("status") != "published":
            output.update(status="failed", error=f"The shared closing screen could not be built ({type(exc).__name__}).")
    output["finished_at"] = datetime.now(market.INDIA).isoformat()
    async with sessions() as db:
        await store.lock(db, owner)
        row = await db.get(ActivityLog, row_id)
        if json.loads(row.details).get("token") != token:
            return False
        row.details = json.dumps(output, allow_nan=False)
        await db.commit()
    return complete(output, settings_by_discovery)


async def tick(sessions, now):
    from .review import candle_cutoff
    from .worker import owners

    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        stamp, calendar = candle_cutoff(now, await market.calendar(client, cache, now))
        closing = at_close(stamp, calendar)
        if not closing or now < stamp + DELAY:
            return
        completed = f"bottom:closing-edition-schedule:v2:{stamp.date().isoformat()}"
        if await cache.exists(completed):
            return
        groups = {}
        eligible = await owners(sessions)
        freeze_at = stamp.astimezone(timezone.utc).replace(tzinfo=None)
        async with sessions() as db:
            owner = await publisher(db)
            if owner is None:
                return
            for user in await db.scalars(select(User).where(User.id.in_(eligible | {owner}))):
                if not equity_analysis_configured_for(user.id, user.username):
                    continue
                _, settings = await store.read_settings(db, user.id, before=freeze_at)
                settings = {name: settings[name] for name in store.SCREEN_FIELDS}
                groups.setdefault(query_key(settings), {})[discovery_key(settings)] = settings
        results = [await publish(sessions, client, cache, owner, stamp, calendar, group, now) for group in groups.values()]
        if all(results):
            await cache.set(completed, "1", ex=3 * 86400)


async def serve(sessions):
    while True:
        try:
            if os.getenv("UPSTOX_ANALYTICS_TOKEN"):
                await tick(sessions, datetime.now(market.INDIA))
        except Exception:
            log.exception("Shared Bottom Fishing closing schedule failed")
        await asyncio.sleep(20)
