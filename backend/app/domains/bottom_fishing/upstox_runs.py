"""Account-owned screener receipts and bounded market-data work."""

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
CLAIM_LEASE = 45
RUN_TIMEOUT = 220
MAX_DISPATCHES = 3
log = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat()


def owner_access(user):
    return bool(getattr(user, "email", None) == OWNER_EMAIL and user.is_active)


def enabled(user):
    return owner_access(user) and private_india.configured_for(user.id)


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
    fields = ("status", "error", "as_of", "query", "requested_at", "finished_at", "report", "codes")
    return {"enabled": True, "id": row.id, **{key: data[key] for key in fields if key in data}}


async def enqueue(db, owner, *, codes=()):
    await store.lock(db, owner)
    row = await latest(db, owner)
    if row and json.loads(row.details)["status"] in ACTIVE:
        return row
    _, settings = await store.read_settings(db, owner)
    row = store.append(db, owner, JOB, {
        "status": "queued", "requested_at": now(), "query": settings["screen_query"],
        "latest_results": settings["latest_results"], **({"codes": list(codes)} if codes else {}),
    })
    await db.flush()
    return row


async def dispatch(sessions, owner, run_id):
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
        data.update(status="queued", lease=lease, lease_until=current + CLAIM_LEASE, dispatches=count + 1)
        save(row, data)
        await db.commit()

    await execute(sessions, owner, run_id, lease)


async def scan_output(sessions, owner, data, run_id):
    from .upstox_screen import scan

    try:
        async with asyncio.timeout(RUN_TIMEOUT):
            report = await scan(sessions, owner=owner, query_text=data["query"], latest_results=data["latest_results"],
                                codes=data.get("codes", ()))
        pending = report["unresolved"] or any(row["status"] == "unmapped" for row in report.get("comparison", ()))
        return {"report": report, "as_of": report["as_of"], "status": "partial" if pending else "completed"}
    except TimeoutError:
        log.warning("Upstox scan %s reached its time limit", run_id)
        return {"status": "failed", "error": "Upstox evidence collection timed out. Run the scan again."}
    except Exception:
        # Provider exceptions can include request metadata.
        log.error("Upstox scan %s failed", run_id)
        return {"status": "failed", "error": "Upstox could not complete the scan. Check the data connection and retry."}


async def execute(sessions, owner, run_id, lease):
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

    output = await scan_output(sessions, owner, data, run_id)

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
    """Resume persisted scans in the service that owns the Upstox connection."""
    while True:
        wake.clear()
        try:
            async with sessions() as db:
                owner = await db.scalar(select(User.id).where(User.email == OWNER_EMAIL, User.is_active.is_(True)))
                row = await latest(db, owner) if owner is not None and private_india.configured_for(owner) else None
                run_id = row.id if row is not None and json.loads(row.details)["status"] in ACTIVE else None
            if run_id is not None:
                await dispatch(sessions, owner, run_id)
        except Exception:
            log.exception("Upstox screener dispatch sweep failed")
        try:
            await asyncio.wait_for(wake.wait(), timeout=10)
        except TimeoutError:
            pass
