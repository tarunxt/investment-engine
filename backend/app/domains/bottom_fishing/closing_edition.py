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
from . import archive_calendar, close_service_level, issuer_bulk, market, store
from .cloud_score import finish_screen
from .closing_inputs import ClosingInputs, archive_revisions, get_session, recent_calendar, save_session
from .discovery import Discovery, INDEX_SIZES
from .query import compile_query

DELAY = timedelta(minutes=15)
RETRY_DELAY = timedelta(minutes=5)
SCAN_LEASE = timedelta(minutes=15)
ARCHIVE_RECHECK_SESSIONS = 2
PREFIX = "bottom.close.v1:"
log = logging.getLogger(__name__)


def durable_enabled():
    return os.getenv("BOTTOM_FISHING_DURABLE_CLOSE", "1") == "1"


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
            state = {**deepcopy(variant), "screen_query": spec}
            report = state.get("original_results") or {}
            if edition.get("edition_id"):
                ready = state.get("screen_status") == "completed"
                report["edition"] = describe(edition, ready)
                report["publication_service_level"] = close_service_level.describe(
                    edition, stamp, datetime.now(market.INDIA), signature=discovery_key(settings), ready=ready,
                )
            if edition.get("last_verified") and state.get("screen_status") != "completed":
                report["last_verified"] = edition["last_verified"]
            return state
        report = deepcopy(edition["report"])
        report.pop("pending_inputs", None)
        report["error"] = "The closing query matches are available. These discovery filters will be evaluated at the next close."
    else:
        report = dict(at=edition.get("finished_at") or stamp.isoformat(), rows=[], total=0, complete=False,
                      source="Cred-X cloud", closing_edition=True, error=edition.get("error") or
                      "The shared closing screen for this query is not available yet.")
    if edition.get("edition_id"):
        report["edition"] = describe(edition, False)
        report["publication_service_level"] = close_service_level.describe(
            edition, stamp, datetime.now(market.INDIA), signature=discovery_key(settings), ready=False,
        )
    if edition.get("last_verified"):
        report["last_verified"] = edition["last_verified"]
    return dict(original_results=report, market_as_of=stamp.isoformat(), screen_query=spec,
                screen_status="partial", status="partial")


async def read(db, settings, stamp):
    if not settings.get("screen_query"):
        return None
    owner = await publisher(db)
    if owner is None:
        return None
    _, edition = await store.latest(db, owner, ledger_key(stamp, settings), {})
    if edition and durable_enabled():
        current = await archive_revisions(db, stamp.date())
        if await archive_changed(db, stamp, edition, current):
            return dict(status="pending_correction", edition_id=edition.get("edition_id")
                        or f"{stamp.date()}-{query_key(settings)[:12]}",
                        revision=int(edition.get("revision", 0)) + 1,
                        supersedes_revision=edition.get("revision", 0), archive_revisions=current,
                        error="The exchange revised closing data. The closing screen is being recalculated.")
    return edition or None


def describe(edition, ready):
    corrected = "supersedes_revision" in edition
    correction_id = (f'{edition["edition_id"]}-{fingerprint(edition["archive_revisions"])[:12]}'
                     if corrected else None)
    return dict(id=edition["edition_id"], revision=edition.get("revision", 1), ready=ready,
                published_at=edition.get("finished_at"), next_retry_at=edition.get("next_retry_at") if not ready else None,
                supersedes_revision=edition.get("supersedes_revision"),
                replaying=corrected and not ready, correction_id=correction_id)


def verification_key(settings, signature):
    return "bottom.verified.v1:" + fingerprint([query_key(settings), signature])


def previous_view(saved, signature, session):
    view = saved["variants"][signature]
    rows = view.get("original_results", {}).get("rows", [])
    return dict(market_as_of=view.get("market_as_of") or session,
                edition_id=saved.get("edition_id"), revision=saved.get("revision"), total=len(rows),
                qualified=sum(row.get("qualified") is True for row in rows),
                rows=[{k: row[k] for k in ("symbol", "exchange", "name", "qualified") if k in row} for row in rows])


async def read_with_review(db, settings, stamp):
    edition = await read(db, settings, stamp)
    signature = discovery_key(settings)
    if complete(edition or {}, [signature]):
        return edition
    owner = await publisher(db)
    if owner is None:
        return edition
    day = stamp.date().isoformat()
    _, verified = await store.latest(db, owner, verification_key(settings, signature), {})
    previous_day = verified.get("market_as_of", "")[:10]
    correcting = "supersedes_revision" in (edition or {})
    if verified and (previous_day == day if correcting else previous_day < day):
        return {**(edition or {}), "last_verified": verified}
    start = ledger_key(stamp - timedelta(days=31), settings)
    end = ledger_key(stamp, settings)
    upper = ActivityLog.action <= end if correcting else ActivityLog.action < end
    history = await db.execute(select(ActivityLog.action, ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action >= start, upper,
        ActivityLog.action.like(f"{PREFIX}%:{query_key(settings)}"),
    ).order_by(ActivityLog.action.desc(), ActivityLog.id.desc()).limit(32))
    for action, raw in history:
        previous_session = action.removeprefix(PREFIX).split(":", 1)[0]
        saved = json.loads(raw)
        if not complete(saved, [signature]):
            continue
        return {**(edition or {}), "last_verified": previous_view(saved, signature, previous_session)}
    return {**(edition or {}), "last_verified": verified} if verified and previous_day < day else edition


async def closed_market_stamp(db=None):
    from .review import candle_cutoff

    now = datetime.now(market.INDIA)
    try:
        async with asyncio.timeout(0.8), redis_client() as cache:
            raw = await cache.get(f"bottom:calendar:{now.year}")
    except (RedisError, OSError, RuntimeError, ValueError, TimeoutError):
        raw = None
    try:
        cached = json.loads(raw) if isinstance(raw, (str, bytes)) else None
    except (TypeError, ValueError):
        cached = None
    events = cached if archive_calendar.has_year(cached, now.year) else None
    if events is None and db is not None and durable_enabled():
        events = await recent_calendar(db, now.date())
    events = events or archive_calendar.reviewed_for_year(now.year)
    if events is None:
        return None
    try:
        stamp, calendar = candle_cutoff(now, events)
        if at_close(stamp, calendar):
            return stamp
    except (TypeError, ValueError, KeyError):
        log.warning("Stored Bottom Fishing session calendar could not be read", exc_info=True)
    return None


async def dashboard_edition(db, owner, version, settings):
    state, edition = await shared_state(db, owner, settings)
    if state is None:
        return None
    return dict(mode="Shared closing screen", version=version, finished_at=(edition or {}).get("finished_at"),
                settings=settings, state=state)


async def shared_state(db, owner, settings):
    stamp = await closed_market_stamp(db)
    if stamp is None or not settings.get("screen_query"):
        return None, None
    key = store.closing_export.ledger_key(stamp.date().isoformat())
    _, private = await store.latest(db, owner, key, {})
    if store.closing_export.same_query(private, settings):
        return None, None
    edition = await read_with_review(db, settings, stamp)
    return state_for(settings, stamp, edition), edition


def complete(edition, signatures):
    variants = edition.get("variants", {})
    return edition.get("report", {}).get("complete", False) and all(
        variants.get(signature, {}).get("screen_status") == "completed" for signature in signatures
    )


async def archive_changed(db, stamp, edition, current):
    if "archive_revisions" in edition:
        return current != edition["archive_revisions"]
    if not (finished := edition.get("finished_at")):
        return False
    # Legacy editions recorded only venues used by the query.
    original = await archive_revisions(db, stamp.date(), before=datetime.fromisoformat(finished))
    original.update(edition.get("report", {}).get("market_revisions", {}))
    return current != original


async def claim(db, owner, key, now, signatures, stamp, *, correction_only=False):
    await store.lock(db, owner)
    row_id, prior = await store.latest(db, owner, key, {})
    versions = await archive_revisions(db, stamp.date()) if durable_enabled() else {}
    corrected = durable_enabled() and await archive_changed(db, stamp, prior, versions)
    if not corrected:
        if complete(prior, signatures) or correction_only and "supersedes_revision" not in prior:
            return None, True
    started = prior.get("started_at")
    if started and now < datetime.fromisoformat(started) + SCAN_LEASE:
        return None, False
    finished = prior.get("finished_at")
    if not corrected and finished and now < datetime.fromisoformat(finished) + RETRY_DELAY:
        return None, False

    if corrected:
        # The existing row remains an immutable audit record. No old matching,
        # rejection or discovery decisions carry over to new exchange evidence.
        row_id = None
        revision = int(prior.get("revision", 0))
        replay = prior.get("replay") or {}
        report = prior.get("report", {})
        if not replay and report.get("complete") and finished:
            replay = dict(finished_at=finished, issuer_as_of=report.get("issuer_evidence_as_of") or finished,
                          bulk=report.get("bulk_issuer_shadow", {}))
        prior = {"revision": revision, "supersedes_revision": revision, "archive_revisions": versions,
                 "error": "The exchange revised closing data. The closing screen is being recalculated.",
                 "replay": replay}
    token = uuid4().hex
    running = {"status": "running", **prior, "started_at": now.isoformat(), "token": token}
    if durable_enabled():
        settings = next(iter(signatures.values()))
        running["edition_id"] = f"{stamp.date()}-{query_key(settings)[:12]}"
        running["settings_by_discovery"] = {
            signature: {field: filters[field] for field in store.SCREEN_FIELDS if field in filters}
            for signature, filters in signatures.items()
        }
    if row_id:
        row = await db.get(ActivityLog, row_id)
        row.details = json.dumps(running, allow_nan=False)
    else:
        row = store.append(db, owner, key, running)
        await db.flush()
        row_id = row.id
    await db.commit()
    return (row_id, token, prior, versions), False


async def publish(sessions, client, cache, owner, stamp, calendar, settings_by_discovery, now, *, correction_only=False):
    from .cloud_screen import query_context, query_matches
    from .display_worker import overlay

    settings = next(iter(settings_by_discovery.values()))
    key = ledger_key(stamp, settings)
    async with sessions() as db:
        claimed, settled = await claim(db, owner, key, now, settings_by_discovery, stamp,
                                       correction_only=correction_only)
        if not claimed:
            return settled
    row_id, token, prior, versions = claimed
    saved = prior.get("report", {})
    variants = {}
    inputs = (ClosingInputs(sessions, stamp, calendar, archive_versions=versions, replay=prior.get("replay"))
              if durable_enabled() else None)
    context = {"closing_inputs": inputs} if inputs else {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SCAN_LEASE.total_seconds() - 20
    try:
        async with asyncio.timeout(130):
            if saved.get("complete"):
                # Recovery of discovery evidence does not rerun a complete query.
                report = deepcopy(saved)
                _, _, instruments, guard = await query_context(client, cache, owner, **context)
                variants = {signature: view for signature, view in prior["variants"].items()
                            if view["screen_status"] == "completed"}
            else:
                query_settings = {name: settings[name] for name in ("screen_query", "latest_results")}
                report, instruments, guard = await query_matches(client, cache, owner, query_settings, stamp, calendar,
                                                                 prior=saved or None, closing_publication=True, **context)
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
        public_report = {field: value for field, value in report.items()
                         if field not in ("pending_inputs", "query_rejected", "bulk_issuer_decisions")}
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
                options = {"closing_inputs": inputs} if inputs and inputs.manifest_revision else {}
                async with asyncio.timeout(min(120, remaining)):
                    screen = await finish_screen(client, cache, guard, instruments, filters, stamp, calendar,
                                                 variant, {}, screen_only=True, **options)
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
    finished = datetime.now(market.INDIA)
    output["finished_at"] = finished.isoformat()
    if inputs:
        output["edition_id"] = f"{stamp.date()}-{query_key(settings)[:12]}"
        output["revision"] = int(prior.get("revision", 0)) + 1
        output["archive_revisions"] = {**versions, **inputs.market_revisions}
        output["settings_by_discovery"] = {
            signature: {field: filters[field] for field in store.SCREEN_FIELDS if field in filters}
            for signature, filters in settings_by_discovery.items()
        }
        if "supersedes_revision" in prior:
            output["supersedes_revision"] = prior["supersedes_revision"]
        if replay := prior.get("replay"):
            output["replay"] = replay
        close_service_level.record(output, prior, stamp, finished, settings_by_discovery, complete)
        if not complete(output, settings_by_discovery):
            output["next_retry_at"] = (finished + RETRY_DELAY).isoformat()
            if finished >= archive_calendar.official_close(stamp) + close_service_level.TARGET and (not prior.get("delay_alerted")
                    or output.get("report", {}).get("unknown") != prior.get("report", {}).get("unknown")):
                counts = output.get("report", {}).get("query_coverage", {})
                log.warning("Bottom Fishing close delayed edition=%s revision=%d coverage=%s",
                            output["edition_id"], output["revision"], counts)
                output["delay_alerted"] = True
            elif prior.get("delay_alerted"):
                output["delay_alerted"] = True
    async with sessions() as db:
        await store.lock(db, owner)
        latest = await db.scalar(select(ActivityLog.id).where(
            ActivityLog.user_id == owner, ActivityLog.action == key,
        ).order_by(ActivityLog.id.desc()).limit(1))
        if row_id != latest:
            return False
        row = await db.get(ActivityLog, row_id)
        if json.loads(row.details).get("token") != token:
            return False
        row.details = json.dumps(output, allow_nan=False)
        if inputs:
            if parity := output.get("report", {}).get("bulk_issuer_shadow"):
                query = query_key(settings)
                await save_session(db, stamp.date(), issuer_bulk.parity_key(query), {**parity, "query": query}, finished)
            for signature in settings_by_discovery:
                if complete(output, [signature]) and not complete(prior, [signature]):
                    verified = previous_view(output, signature, stamp.date().isoformat())
                    verification = verification_key(settings, signature)
                    _, preceding = await store.latest(db, owner, verification, {})
                    if preceding.get("market_as_of", "") <= verified["market_as_of"]:
                        store.append(db, owner, verification, verified)
        await db.commit()
    if not complete(output, settings_by_discovery):
        return False
    if inputs:
        async with sessions() as db:
            return output["archive_revisions"] == await archive_revisions(db, stamp.date())
    return True


async def reconcile_session(sessions, client, cache, stamp, calendar, now, *, correction_only=False):
    from .worker import owners

    durable = durable_enabled()
    async with sessions() as db:
        manifest = await get_session(db, stamp.date(), "universe", first=True) if durable else None
    if correction_only and not manifest:
        return
    if manifest:
        calendar = manifest.payload["calendar"]
        stamp = datetime.fromisoformat(calendar[stamp.date().isoformat()])
        if now < archive_calendar.available_at(stamp):
            return
        inputs = ClosingInputs(sessions, stamp, calendar)
        master = manifest.payload["instruments"]
        await asyncio.gather(*(inputs.revalidate(client, cache, venue, {
            key: row["isin"] for key, row in master.items() if key.startswith(venue + ":")
        }) for venue in ("NSE", "BSE")))
    async with sessions() as db:
        versions = await archive_revisions(db, stamp.date()) if durable else {}
    completed = f"bottom:closing-edition-schedule:v3:{stamp.date()}:{fingerprint(versions)}"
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
        if durable:
            prefix = f"{PREFIX}{stamp.date()}:"
            records = await db.execute(select(ActivityLog.action, ActivityLog.details).where(
                ActivityLog.user_id == owner, ActivityLog.action.startswith(prefix),
            ).order_by(ActivityLog.id.desc()))
            saved_groups = {}
            for action, raw in records:
                query = action.removeprefix(prefix)
                if query not in saved_groups:
                    saved_groups[query] = json.loads(raw)
            for query, saved in saved_groups.items():
                if frozen := saved.get("settings_by_discovery"):
                    groups[query] = frozen
            if correction_only:
                groups = {query: group for query, group in groups.items() if query in saved_groups
                          and ("supersedes_revision" in saved_groups[query]
                               or await archive_changed(db, stamp, saved_groups[query], versions))}
    results = []
    for group in groups.values():
        args = (sessions, client, cache, owner, stamp, calendar, group, now)
        results.append(await publish(*args, correction_only=True) if correction_only else await publish(*args))
    if all(results):
        # A first evaluation may have downloaded archives that were absent
        # when the worker started. The next tick observes their exact versions.
        await cache.set(completed, "1", ex=3 * 86400)


async def tick(sessions, now):
    from .review import candle_cutoff

    async with redis_client() as cache, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        holidays = await market.calendar(client, cache, now, sessions=sessions)
        stamp, calendar = candle_cutoff(now, holidays)
        calendar_key = f"bottom:calendar:durable:{now.date()}"
        if durable_enabled() and not await cache.exists(calendar_key):
            async with sessions.begin() as db:
                await save_session(db, now.date(), "calendar", {"events": holidays}, now)
            await cache.set(calendar_key, "1", ex=3600)
        closing = at_close(stamp, calendar) and now >= archive_calendar.available_at(stamp)
        if closing:
            await reconcile_session(sessions, client, cache, stamp, calendar, now)
        if durable_enabled():
            recent = sorted((datetime.fromisoformat(close) for close in calendar.values()
                             if archive_calendar.available_at(datetime.fromisoformat(close)) <= now), reverse=True)
            for target in recent[:ARCHIVE_RECHECK_SESSIONS]:
                if not closing or target != stamp:
                    await reconcile_session(sessions, client, cache, target, calendar, now, correction_only=True)


async def serve(sessions):
    while True:
        try:
            if os.getenv("UPSTOX_ANALYTICS_TOKEN"):
                await tick(sessions, datetime.now(market.INDIA))
        except Exception:
            log.exception("Shared Bottom Fishing closing schedule failed")
        await asyncio.sleep(20)
