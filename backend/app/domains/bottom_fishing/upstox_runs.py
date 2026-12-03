"""Account-owned on-demand screener receipts and bounded delivery to Celery."""

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.domains.auth.models import ActivityLog, User
from app.domains.auth.sidebar_visibility import OWNER_EMAIL

from . import private_india, store

JOB = "bottom_fishing.upstox_run.v1"
ACTIVE = {"queued", "running"}
PUBLISH_LEASE = 45
RUN_TIMEOUT = 220
MAX_DISPATCHES = 3
log = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat()


def enabled(user):
    return bool(user and user.is_active and user.email == OWNER_EMAIL and private_india.configured_for(user.id))


def owned(owner):
    return select(ActivityLog).where(ActivityLog.user_id == owner, ActivityLog.action == JOB)


async def latest(db, owner):
    return await db.scalar(owned(owner).order_by(ActivityLog.id.desc()).limit(1))


async def locked(db, owner, run_id):
    return await db.scalar(owned(owner).where(ActivityLog.id == run_id).with_for_update())


def save(row, data):
    row.details = json.dumps(data, allow_nan=False)


def public(row):
    if not row:
        return {"enabled": True, "status": "idle"}
    data = json.loads(row.details)
    fields = ("status", "error", "as_of", "query", "requested_at", "finished_at", "report")
    return {"enabled": True, "id": row.id, **{key: data[key] for key in fields if key in data}}


async def enqueue(db, owner):
    await store.lock(db, owner)
    row = await latest(db, owner)
    if row and json.loads(row.details)["status"] in ACTIVE:
        return row
    _, settings = await store.read_settings(db, owner)
    row = store.append(db, owner, JOB, {
        "status": "queued", "requested_at": now(), "query": settings["screen_query"],
        "latest_results": settings["latest_results"],
    })
    await db.flush()
    return row


async def dispatch(sessions, owner, run_id):
    from .tasks import run_upstox_screen

    async with sessions() as db:
        row = await locked(db, owner, run_id)
        if row is None:
            return
        data = json.loads(row.details)
        current = time.time()
        if data["status"] not in ACTIVE or data.get("lease_until", 0) > current:
            return
        count = data.get("dispatches", 0)
        if count >= MAX_DISPATCHES:
            data.update(status="failed", finished_at=now(), error="The Upstox worker timed out. Run the scan again.")
            save(row, data)
            await db.commit()
            return
        lease = uuid4().hex
        data.update(status="queued", lease=lease, lease_until=current + PUBLISH_LEASE, dispatches=count + 1)
        save(row, data)
        await db.commit()

    try:
        await asyncio.to_thread(run_upstox_screen.apply_async, (owner, run_id, lease),
                                expires=PUBLISH_LEASE, retry=False)
    except Exception:
        log.exception("Upstox scan delivery deferred for run %s", run_id)


async def execute(sessions, owner, run_id, lease):
    from .upstox_screen import scan

    async with sessions() as db:
        row = await locked(db, owner, run_id)
        if row is None:
            return
        data = json.loads(row.details)
        if data["status"] != "queued" or data.get("lease") != lease or data["lease_until"] <= time.time():
            return
        user = await db.get(User, owner)
        if not enabled(user):
            data.update(status="unavailable", finished_at=now(), error="The owner's Upstox connection is unavailable.")
            save(row, data)
            await db.commit()
            return
        data.update(status="running", lease_until=time.time() + RUN_TIMEOUT + 30)
        save(row, data)
        await db.commit()

    try:
        async with asyncio.timeout(RUN_TIMEOUT):
            report = await scan(sessions, owner=owner, query_text=data["query"], latest_results=data["latest_results"])
        output = {"report": report, "as_of": report["as_of"],
                  "status": "partial" if report["unresolved"] else "completed"}
    except TimeoutError:
        output = {"status": "failed", "error": "Upstox evidence collection timed out. Run the scan again."}
        log.warning("Upstox scan %s reached its time limit", run_id)
    except Exception:
        output = {"status": "failed", "error": "Upstox could not complete the scan. Check the data connection and retry."}
        # Provider exception details can include request metadata. Persist and log only a safe summary.
        log.error("Upstox scan %s failed", run_id)

    async with sessions() as db:
        row = await locked(db, owner, run_id)
        if row is None:
            return
        current = json.loads(row.details)
        if current["status"] != "running" or current.get("lease") != lease:
            return
        save(row, {**current, **output, "finished_at": now()})
        await db.commit()


async def serve(sessions, wake):
    """Deliver persisted jobs even if the requesting browser or API worker closes."""
    while True:
        wake.clear()
        try:
            async with sessions() as db:
                owner = await db.scalar(select(User.id).where(User.email == OWNER_EMAIL, User.is_active.is_(True)))
                row = await latest(db, owner) if owner is not None else None
                run_id = row.id if row is not None and json.loads(row.details)["status"] in ACTIVE else None
            if run_id is not None:
                await dispatch(sessions, owner, run_id)
        except Exception:
            log.exception("Upstox screener dispatch sweep failed")
        try:
            await asyncio.wait_for(wake.wait(), timeout=10)
        except TimeoutError:
            pass
