"""Owner-only closing watchlists. Shared screeners never query these receipts."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import re
from uuid import uuid4

from sqlalchemy import JSON, cast, select, type_coerce

from app.domains.auth.models import ActivityLog, User
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from . import bulk_delivery, bulk_screen, private_india, private_us, store


SETTINGS = "screeners.private-bfs2.watchlist.v1"
JOB = "screeners.private-bfs2.close.v1"
RULE = "private-reversal-v1"
MAX_SYMBOLS = 20
DELAY = timedelta(minutes=20)
RETRY = timedelta(minutes=30)
LEASE = timedelta(minutes=3)
MAX_ATTEMPTS = 4
POLL_SECONDS = 45
MARKETS = {"india": private_india, "us": private_us}
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.&_-]{0,31}")
VENUES = {"india": {"NSE", "BSE"}, "us": {"NASDAQ", "NYSE", "NYSEAMERICAN", "NYSEARCA"}}
log = logging.getLogger(__name__)


def eligible(user):
    return user.is_active and user.email == OWNER_EMAIL


def now_utc():
    return datetime.now(timezone.utc)


def encode(payload):
    return json.dumps(payload, allow_nan=False)


def resource(market):
    return "private-bfs2-" + market


def records(owner, market, action):
    row = ActivityLog
    return select(row).where(row.user_id == owner, row.resource_type == resource(market),
                             row.resource_id.is_(None), row.action == action)


def data_column(db):
    column = ActivityLog.details
    if db.get_bind().dialect.name == "sqlite":
        return type_coerce(column, JSON)
    return cast(column, JSON)


def normalize_symbols(market, symbols):
    if not 1 <= len(symbols) <= MAX_SYMBOLS:
        raise ValueError(f"Enter 1 to {MAX_SYMBOLS} distinct symbols.")
    normalized = []
    for value in symbols:
        value = value.strip().upper()
        prefix, delimiter, symbol = value.rpartition(":")
        if not SYMBOL.fullmatch(symbol) or (delimiter and prefix not in VENUES[market]):
            raise ValueError("Enter valid symbols for this market.")
        if market == "india" and not delimiter:
            value = "NSE:" + symbol
        normalized.append(value)
    if len(set(normalized)) != len(normalized):
        raise ValueError("Enter each listing only once.")
    return sorted(normalized)


async def watchlist(db, owner, market):
    saved = await db.scalar(records(owner, market, SETTINGS).order_by(ActivityLog.id.desc()).limit(1))
    if saved:
        return json.loads(saved.details)["symbols"]
    if market == "india":
        return sorted(private_india.DEFAULT_SYMBOLS)
    return sorted(private_us.available_symbols(owner))[:8]


async def update_watchlist(db, owner, market, symbols):
    normalized = normalize_symbols(market, symbols)
    await store.lock(db, owner)
    if market == "us" and private_us.available_symbols(owner):
        normalized = private_us.canonical_symbols(owner, normalized)
    if normalized != await watchlist(db, owner, market):
        db.add(ActivityLog(user_id=owner, action=SETTINGS, resource_type=resource(market),
                           details=encode({"symbols": normalized})))
        await db.flush()


async def context(db, owner, market, now):
    calendar = await bulk_screen.schedule(db, market, now)
    stamp = calendar[-1][1] if calendar else None
    symbols = await watchlist(db, owner, market)
    signature = bulk_delivery.digest([RULE, market, symbols])
    ready_at = stamp + DELAY if stamp else None
    window_error = None
    if market == "us" and ready_at is not None and ready_at <= now:
        try:
            private_us.session_window(stamp, now)
        except private_us.DataUnavailable as exc:
            ready_at, window_error = None, str(exc)
    return dict(symbols=symbols, signature=signature, stamp=stamp,
                ready_at=ready_at, window_error=window_error,
                session=stamp.date().isoformat() if stamp else None,
                configured=bool(MARKETS[market].configured_for(owner)))


async def close_record(db, owner, market, inputs):
    fields = data_column(db)
    return await db.scalar(records(owner, market, JOB).where(
        fields["signature"].as_string() == inputs["signature"],
        fields["session"].as_string() == inputs["session"],
    ).order_by(ActivityLog.id.desc()).limit(1))


def due(data, inputs, now):
    if not inputs["configured"] or not inputs["symbols"] or not inputs["ready_at"] or now < inputs["ready_at"]:
        return False
    if data.get("status") == "completed" or data.get("attempts", 0) >= MAX_ATTEMPTS:
        return False
    if postpone := data.get("resume_at"):
        return datetime.fromisoformat(postpone) <= now
    return True


def metadata(symbols, *, can_run=False, ready_at=None, status=None):
    return dict(symbols=symbols, max_symbols=MAX_SYMBOLS, can_run=can_run,
                ready_at=ready_at.isoformat() if ready_at else None, status=status)


def result_inputs(market):
    return dict(rule_version=RULE, query="Private watchlist · 21-session price reversal",
                discovery=("Cash equities with observed daily closes and no verified corporate action in the window."
                           if market == "india" else "Verified US listing identities and delayed, adjusted closing bars."))


def view(row, market, data):
    return {
        "id": row.id, "status": data["status"], "market_as_of": data["market_as_of"],
        "finished_at": data.get("finished_at"), "error": data.get("error"),
        "report": data.get("report"), "private": metadata(data["symbols"], status=data["status"]),
        "inputs": result_inputs(market),
    }


async def prior_view(db, owner, market, inputs):
    if not inputs["session"]:
        return None
    fields = data_column(db)
    row = await db.scalar(records(owner, market, JOB).where(
        fields["signature"].as_string() == inputs["signature"],
        fields["status"].as_string() == "completed",
        fields["session"].as_string() < inputs["session"],
    ).order_by(fields["session"].as_string().desc(), ActivityLog.id.desc()).limit(1))
    if not row:
        return None
    data = json.loads(row.details)
    report = data["report"]
    edition = report["edition"]
    return dict(edition_id=edition["id"], revision=edition["revision"], market_as_of=data["market_as_of"],
                qualified=report["total"], total=report["total"], rows=report["rows"])


async def current(db, owner, market, now, *, inputs=None, row=None):
    if inputs is None:
        inputs = await context(db, owner, market, now)
    if row is None and inputs["session"]:
        row = await close_record(db, owner, market, inputs)
    data = json.loads(row.details) if row else {}
    can_run = due(data, inputs, now) or (inputs["configured"] and data.get("status") == "completed")
    if row:
        output = view(row, market, data)
        if data["status"] == "running" and datetime.fromisoformat(data["resume_at"]) <= now:
            output["status"] = "queued"
    else:
        stamp = inputs["stamp"]
        message = None
        if not inputs["configured"]:
            message = ("Connect your own free Upstox Analytics Token to run the private India watchlist."
                       if market == "india" else "The owner’s Alpaca data connection is unavailable.")
        elif not inputs["symbols"]:
            message = "No verified US listings are available for the private watchlist."
        elif stamp is None:
            message = "The verified exchange calendar is unavailable."
        elif not can_run:
            message = inputs["window_error"] or "Waiting for the closing data window."
        output = dict(status="awaiting_data", error=message, market_as_of=stamp.isoformat() if stamp else None,
                      inputs=result_inputs(market))
    if output["status"] != "completed":
        report = output.get("report") or {}
        if previous := await prior_view(db, owner, market, inputs):
            output["report"] = {**report, "last_verified": previous}
    private = metadata(inputs["symbols"], can_run=can_run, ready_at=inputs["ready_at"], status=output["status"])
    if market == "us":
        private["available_symbols"] = private_us.available_symbols(owner)
    output.update(enabled=inputs["configured"], can_run=can_run,
                  private=private)
    return output


async def enqueue(db, owner, market, now):
    await store.lock(db, owner)
    inputs = await context(db, owner, market, now)
    row = await close_record(db, owner, market, inputs) if inputs["session"] else None
    if row is None and due({}, inputs, now):
        data = dict(symbols=inputs["symbols"], session=inputs["session"], signature=inputs["signature"],
                    market_as_of=inputs["stamp"].isoformat(), status="queued", attempts=0)
        row = ActivityLog(user_id=owner, action=JOB, resource_type=resource(market), details=encode(data))
        db.add(row)
        await db.flush()
    return inputs, row


def project_report(raw, size, market, session, record_id, attempt, now):
    fields = ("exchange", "symbol", "name", "drawdown_percent", "day_change_percent")
    matched = [dict({key: item[key] for key in fields if key in item}, qualified=True)
               for item in raw.get("rows", [])]
    coverage = raw.get("query_coverage", {})
    rejected = coverage.get("rejected", -1)
    complete = (raw.get("complete") is True and coverage.get("universe") == size
                and coverage.get("unresolved") == 0 and type(rejected) is int and rejected >= 0
                and coverage.get("matched") == len(matched) and len(matched) + rejected == size)
    edition = dict(id=f"private-{market}-{session}-{record_id}", ready=complete,
                   revision=f"run-{record_id}-{attempt}", published_at=now.isoformat(),
                   next_retry_at=(now + RETRY).isoformat() if not complete and attempt < MAX_ATTEMPTS else None)
    return dict(closing_edition=True, complete=complete, review_only=not complete,
                rows=matched if complete else [], total=len(matched) if complete else None,
                universe_size=size, edition=edition, source=raw.get("source"),
                query_coverage=coverage, discovery_coverage=raw.get("discovery_coverage"),
                reason_counts=raw.get("reason_counts", {}))


async def work(sessions, owner, market, now):
    async with sessions.begin() as db:
        inputs, row = await enqueue(db, owner, market, now)
        if row is None:
            return
        data = json.loads(row.details)
        if (data["status"] == "running" and data["attempts"] >= MAX_ATTEMPTS
                and datetime.fromisoformat(data["resume_at"]) <= now):
            data.pop("token", None)
            data.update(status="partial", finished_at=now.isoformat(), error="Closing data collection was interrupted.",
                        report=project_report({}, len(data["symbols"]), market, data["session"], row.id,
                                              data["attempts"], now))
            row.details = encode(data)
            return
        if not due(data, inputs, now):
            return
        token = uuid4().hex
        attempt = data["attempts"] + 1
        row_id = row.id
        data.update(status="running", token=token, attempts=attempt, resume_at=(now + LEASE).isoformat())
        row.details = encode(data)

    try:
        async with asyncio.timeout(95):
            raw = await MARKETS[market].evaluate(sessions, owner, inputs["stamp"], data["symbols"])
        finished = now_utc()
        report = project_report(raw, len(data["symbols"]), market, data["session"], row_id, attempt, finished)
        error = raw.get("error") or "The provider did not verify every watchlist listing."
    except Exception as exc:
        log.warning("Private Screener 2 %s collection failed (%s)", market, type(exc).__name__)
        finished = now_utc()
        report = project_report({}, len(data["symbols"]), market, data["session"], row_id, attempt, finished)
        error = "The provider’s closing evidence was temporarily unavailable."
    async with sessions.begin() as db:
        row = await db.get(ActivityLog, row_id, with_for_update=True)
        if row is None or json.loads(row.details).get("token") != token:
            return
        ready = report["complete"]
        data.pop("token", None)
        data.update(status="completed" if ready else "partial", report=report, finished_at=finished.isoformat(),
                    error=None if ready else error, resume_at=(finished + RETRY).isoformat())
        row.details = encode(data)


async def serve(sessions, wake):
    while True:
        wake.clear()
        try:
            async with sessions() as db:
                owner = await db.scalar(select(User.id).where(User.email == OWNER_EMAIL, User.is_active.is_(True)))
            if owner is not None:
                await asyncio.gather(*(work(sessions, owner, market, now_utc()) for market in MARKETS))
        except Exception as exc:
            log.warning("Private Screener 2 scheduler could not run (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(wake.wait(), POLL_SECONDS)
        except TimeoutError:
            pass
