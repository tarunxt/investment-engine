"""Separate PostgreSQL-backed closing editions for Bottom Fishing Screener 2."""

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import logging

from sqlalchemy import func, select

from app.domains.auth.models import ActivityLog, User
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.scorecards.us_market_sessions import NEW_YORK, session_schedule
from . import archive_calendar, bulk_delivery, bulk_screen_india, bulk_screen_us, closing_edition, store
from .closing_inputs import recent_calendar, save_session
from .evidence_models import BottomFishingSessionInput


SOURCE_ID = "bottom-bulk"
RULE_VERSION = "bottom-bulk-v1"
REQUEST = "screeners.bulk.request.v1"
POLL = timedelta(seconds=45)
TARGET = timedelta(minutes=45)
DEADLINE = timedelta(minutes=90)
RECOVERY_SESSIONS = 10
log = logging.getLogger(__name__)


def resource_type(market):
    return market + "-bottom-bulk"


def kind(market, status):
    return f"bulk-{market}-{status}-v1"


def now_utc():
    return datetime.now(timezone.utc)


async def schedule(db, market, now):
    if market == "us":
        local = now.astimezone(NEW_YORK)
        return tuple(pair for pair in session_schedule(local.date(), lookback_days=450) if pair[1] <= now)
    local = now.astimezone(bulk_screen_india.INDIA)
    events = dict(archive_calendar.reviewed_events())
    current = await recent_calendar(db, local.date())
    events.update(archive_calendar.verified_calendar_events(current))
    if not archive_calendar.has_year(list(events.values()), local.year):
        return ()
    dates = {}
    for venue in ("NSE", "BSE"):
        for day, stamp in session_calendar(local, venue, list(events.values()), 210).items():
            close = archive_calendar.official_close(datetime.fromisoformat(stamp))
            if close <= now:
                dates[day] = max(close, dates.get(day, close))
    return tuple((date.fromisoformat(day), dates[day]) for day in sorted(dates))


def rules(market, settings):
    current = (
        [closing_edition.query_key(settings), closing_edition.discovery_key(settings)]
        if market == "india" else []
    )
    return bulk_delivery.digest([RULE_VERSION, market, current])


async def freeze(db, owner, market, now, *, calendar=None):
    settings = {}
    if market == "india":
        _, saved = await store.read_settings(db, owner)
        settings = {key: saved[key] for key in store.SCREEN_FIELDS}
    dates = await schedule(db, market, now) if calendar is None else calendar
    day, close = dates[-1] if dates else (None, None)
    return dict(session=day.isoformat() if day else None, market_as_of=close.isoformat() if close else None,
                settings=settings, rule_hash=rules(market, settings))


async def remember(db, owner, market, request):
    if market != "india" or not bulk_delivery.configured(market):
        return
    latest = await db.scalar(select(ActivityLog).where(ActivityLog.user_id == owner,
        ActivityLog.action == REQUEST, ActivityLog.resource_type == resource_type(market))
        .order_by(ActivityLog.id.desc()).limit(1))
    if latest is None or json.loads(latest.details)["rule_hash"] != request["rule_hash"] or (
        latest.created_at.replace(tzinfo=timezone.utc) < now_utc() - timedelta(days=7)
    ):
        db.add(ActivityLog(user_id=owner, action=REQUEST, resource_type=resource_type(market),
                           details=json.dumps(request, allow_nan=False)))


def report_inputs(market, request, source=None):
    settings = request["settings"]
    payload = dict(rule_version=RULE_VERSION, rule_hash=request["rule_hash"])
    if market == "india":
        payload.update(query=settings["screen_query"], latest_results=settings["latest_results"])
    else:
        payload["query"] = "Top 100 US equities by market capitalization, evaluated over 21 completed sessions."
    if source:
        payload["source"] = source
    return payload


async def saved_edition(db, market, rule_hash, day, *, verified=False):
    row = BottomFishingSessionInput
    return await db.scalar(select(row.payload).where(
        row.kind == kind(market, "verified" if verified else "edition"),
        row.session <= day if verified else row.session == day,
        row.payload["rule_hash"].as_string() == rule_hash,
    ).order_by(row.session.desc(), row.observed_at.desc(), row.revision.desc()).limit(1))


def earlier_view(payload):
    report = payload["report"]
    return dict(edition_id=report["edition"]["id"], revision=report["edition"]["revision"],
                market_as_of=payload["market_as_of"], total=report["total"],
                qualified=sum(row.get("qualified", True) for row in report["rows"]), rows=report["rows"])


def blank(request, message, *, enabled=False, now=None):
    close = datetime.fromisoformat(request["market_as_of"]) if request["market_as_of"] else None
    report = dict(rows=[], total=0, complete=False, review_only=True, closing_edition=True)
    if close and enabled:
        report["edition"] = dict(id=f"{SOURCE_ID}-{request['session']}-{request['rule_hash'][:12]}",
                                 ready=False, next_retry_at=(now + POLL).isoformat())
        report["publication_service_level"] = service_level(close, now)
    return dict(status="awaiting_data", market_as_of=request["market_as_of"], report=report,
                enabled=enabled, can_run=False, error=message)


def service_level(close, now, first=None):
    target, deadline = close + TARGET, close + DEADLINE
    if first:
        verified = datetime.fromisoformat(first)
        phase = "on_time" if verified <= target else "recovered" if verified <= deadline else "late"
    else:
        phase = "deadline_missed" if now >= deadline else "retrying" if now >= target else "collecting"
    return dict(phase=phase, target_at=target.isoformat(),
                deadline_at=deadline.isoformat(), first_verified_at=first)


async def current(db, market, request, now):
    delivery = bulk_delivery.configured(market)
    enabled = bool(delivery and delivery.active)
    day = date.fromisoformat(request["session"]) if request["session"] else None
    latest = await saved_edition(db, market, request["rule_hash"], day) if day and delivery else None
    if not enabled:
        output = blank(request, "Awaiting an authorized, qualified bulk data feed for this market.")
    elif day is None:
        output = blank(request, "The verified exchange calendar is unavailable.", enabled=True, now=now)
    elif latest is None or latest["source"] not in delivery.sources:
        output = blank(request, "Awaiting the bulk closing delivery for this session.", enabled=True, now=now)
    else:
        output = latest["output"]
        complete = output["status"] == "completed"
        output = {**output, "enabled": True, "can_run": complete}
        if not complete:
            close = datetime.fromisoformat(request["market_as_of"])
            report = output["report"]
            output["report"] = {**report, "publication_service_level": service_level(close, now),
                                "edition": {**report["edition"], "next_retry_at": (now + POLL).isoformat()}}
    if enabled and day and not output["can_run"]:
        previous = await saved_edition(db, market, request["rule_hash"], day, verified=True)
        if previous:
            output["report"] = {**output["report"], "last_verified": earlier_view(previous["output"])}
    source = latest["source"] if latest and output["can_run"] else None
    return {**output, "inputs": report_inputs(market, request, source)}


def choose_delivery(delivery, market, request, calendar, close, now, current_source, current_checksum):
    evaluator = bulk_screen_india if market == "india" else bulk_screen_us
    first_partial = None
    for source in delivery.sources:
        approved = delivery.active and bulk_delivery.is_qualified(
            delivery, market, source, request["rule_hash"], close, calendar,
        )
        path = delivery.root / market / close.date().isoformat() / (source + ".sha256")
        try:
            with path.open(encoding="ascii") as handle:
                advertised = handle.read(67).strip()
            if approved and source == current_source and advertised == current_checksum:
                return None
            document, checksum = bulk_delivery.load_snapshot(delivery, market, source, close, now)
            kwargs = {"close": close} if market == "india" else {}
            report = evaluator.evaluate(document, request["settings"], close.date(), **kwargs)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            log.warning("Rejected bulk closing evidence for %s/%s source %s", market, close.date(), source)
            continue
        choice = (source, checksum, document["available_at"], approved, report)
        if approved and report.get("complete"):
            return choice
        if first_partial is None or approved and not first_partial[3]:
            first_partial = choice
    return first_partial


async def publish(sessions, delivery, market, request, calendar, now):
    day, close = calendar[-1]
    rule_hash = request["rule_hash"]
    async with sessions.begin() as db:
        if db.get_bind().dialect.name == "postgresql":
            lock_id = int(bulk_delivery.digest([SOURCE_ID, market, day.isoformat(), rule_hash])[:15], 16)
            if not await db.scalar(select(func.pg_try_advisory_xact_lock(lock_id))):
                return
        before = await saved_edition(db, market, rule_hash, day)
        proven = before if before and before["output"]["status"] == "completed" else {}
        choice = await asyncio.to_thread(
            choose_delivery, delivery, market, request, calendar, close, now,
            proven.get("source"), proven.get("input_sha256"),
        )
        if choice is None:
            if not proven and now >= close + DEADLINE:
                await log_missed_close(db, market, request, now, day)
            return
        source, checksum, available, approved, extracted = choice
        if proven and source != proven["source"] and not (approved and extracted.get("complete")):
            return
        if before and before["source"] == source and datetime.fromisoformat(available) < datetime.fromisoformat(before["available_at"]):
            return
        ready = approved and extracted.get("complete") is True
        revision = bulk_delivery.digest([rule_hash, checksum, ready])
        if before and before["revision"] == revision:
            if not ready and now >= close + DEADLINE:
                await log_missed_close(db, market, request, now, day)
            return
        edition_id = f"{SOURCE_ID}-{market}-{day}-{rule_hash[:12]}"
        finished = now_utc()
        previous_verified = await saved_edition(db, market, rule_hash, day, verified=True)
        previously_verified = previous_verified and previous_verified["output"]["report"]["edition"]["id"] == edition_id
        first = previous_verified["first_verified_at"] if previously_verified else (finished.isoformat() if ready else None)
        edition = dict(id=edition_id, revision=revision, ready=ready, published_at=finished.isoformat(),
                       next_retry_at=None if ready else (finished + POLL).isoformat())
        report = dict(extracted, closing_edition=True, edition=edition, complete=ready, review_only=not ready,
                      publication_service_level=service_level(close, finished, first if ready else None))
        if not ready:
            report.update(rows=[], total=0)
        message = (None if ready else "Bulk closing evidence is incomplete." if approved
                   else "Bulk source is awaiting independent shadow qualification.")
        output = dict(status="completed" if ready else "partial", market_as_of=close.isoformat(),
                      finished_at=finished.isoformat(), report=report, error=message)
        payload = dict(rule_hash=rule_hash, revision=revision, first_verified_at=first, source=source,
                       settings=request["settings"],
                       input_sha256=checksum, available_at=available, output=output)
        await save_session(db, day, kind(market, "edition"), payload, finished, revision=revision)
        if ready:
            await save_session(db, day, kind(market, "verified"), payload, finished, revision=revision)
        elif finished >= close + DEADLINE:
            await log_missed_close(db, market, request, finished, day)


async def log_missed_close(db, market, request, now, day):
    row = BottomFishingSessionInput
    key = request["rule_hash"]
    status = kind(market, "alert")
    if await db.get(row, (day, status, key)) is None:
        log.warning("Bulk screener verification overdue for %s %s (%s)", market, day, key[:12])
        await save_session(db, day, status, {"rule_hash": key}, now, revision=key)


async def workflow_output(sessions, owner, market, data):
    async with sessions() as db:
        result = await current(db, market, data, now_utc())
    if result["can_run"]:
        return result
    return {**result, "status": "partial", "report": {**result["report"], "deferred": True}}


async def tick(sessions, delivery, market, now):
    async with sessions() as db:
        calendar = await schedule(db, market, now)
        if not calendar:
            return
        owner = await closing_edition.publisher(db)
        if owner is None and market == "india":
            return
        default = await freeze(db, owner, market, now, calendar=calendar)
        requests = {default["rule_hash"]: default}
        row = BottomFishingSessionInput
        recent = calendar[-RECOVERY_SESSIONS:]
        historical = {}
        receipts = (await db.execute(select(row.session, row.payload).where(
            row.kind == kind(market, "edition"), row.session >= recent[0][0], row.session < recent[-1][0],
        ).order_by(row.observed_at.desc()))).all()
        for day, saved in receipts:
            settings, key = saved.get("settings"), saved["rule_hash"]
            if settings is not None and key == rules(market, settings):
                historical.setdefault((day, key), settings)
        if market == "india":
            records = await db.scalars(select(ActivityLog.details).join(User, User.id == ActivityLog.user_id)
                .where(ActivityLog.action == REQUEST, User.is_active.is_(True),
                       ActivityLog.resource_type == resource_type(market),
                       ActivityLog.created_at >= now - timedelta(days=14))
                .order_by(ActivityLog.id.desc()).limit(100))
            for details in records:
                saved = json.loads(details)
                if saved.get("rule_hash") == rules(market, saved.get("settings", {})):
                    requests.setdefault(saved["rule_hash"], {**default, "rule_hash": saved["rule_hash"],
                                                              "settings": saved["settings"]})
    for request in requests.values():
        await publish(sessions, delivery, market, request, calendar, now)
    for index, (day, close) in enumerate(calendar[:-1]):
        if day >= recent[0][0]:
            for (saved_day, key), settings in historical.items():
                if saved_day == day:
                    await publish(sessions, delivery, market, {
                        "session": day.isoformat(), "market_as_of": close.isoformat(),
                        "rule_hash": key, "settings": settings,
                    }, calendar[:index + 1], now)


async def serve(sessions):
    while True:
        for market in bulk_delivery.MARKETS:
            if delivery := bulk_delivery.configured(market):
                try:
                    await tick(sessions, delivery, market, now_utc())
                except Exception:
                    log.exception("Bulk closing publisher failed for %s", market)
        await asyncio.sleep(POLL.total_seconds())
