"""Durable dispatch and scoped evidence recovery for native Bottom Fishing."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import time
from uuid import uuid4

from sqlalchemy import func, select

from . import bottom_rows, storage

log = logging.getLogger(__name__)
LEASE_SECONDS = 300
MAX_DISPATCHES = 3
MAX_RECOVERIES = 2
_progress = ContextVar("bottom_scorecard_progress", default=None)


@contextmanager
def checkpointing(save):
    token = _progress.set(save)
    try:
        yield
    finally:
        _progress.reset(token)


async def publish_progress(rows):
    if (save := _progress.get()) is not None and rows:
        await save(rows)


def lease_active(attempt):
    return attempt.data.get("lease_until", 0) > time.time()


async def save_checkpoint(db, owner, portfolio, attempt_id, revision_id, lease, rows):
    attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
    if (not attempt or attempt.row.status != "processing" or attempt.result_json
            or attempt.data.get("revision_id") != revision_id or attempt.data.get("lease") != lease
            or attempt.data.get("running_lease") != lease or not lease_active(attempt)):
        return
    existing = {row["listing"]: row for row in attempt.data.get("checkpoint_rows", ())}
    before = len(existing)
    for row in rows:
        if row["setup_state"] in bottom_rows.TERMINAL:
            existing.setdefault(row["listing"], row)
    if before != len(existing):
        attempt.row.summary_json = {**attempt.data, "checkpoint_rows": list(existing.values())}
        await db.commit()


async def dispatch(db, owner, portfolio, attempt_id, *, first_table_ready_ms=None):
    from . import bottom, tasks

    attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
    if not attempt or attempt.row.status != "processing" or attempt.data.get("work_version") != 1:
        await db.rollback()
        return
    now = time.time()
    data = attempt.data
    if data.get("lease_until", 0) > now:
        await db.rollback()
        return
    revision_id = data["revision_id"]
    count = data.get("dispatches", 0)
    if count >= MAX_DISPATCHES:
        pending = await bottom.pending_result(db, owner, portfolio, attempt)
        message = "Bottom Fishing worker did not finish within its recovery window"
        rows = [bottom_rows.present({**row, "origin": row.get("source")}, state="failed", reason=message, code="worker_unavailable")
                if row["setup_state"] == "pending" else row for row in pending["rows"]]
        attempt.row.status = "failed"
        attempt.row.summary_json = {**data, "result": bottom.payload(attempt, rows, status="failed", error=message)}
        await db.commit()
        return
    lease = uuid4().hex
    observations = {}
    if first_table_ready_ms is not None and "first_table_ready_ms" not in data:
        observations["first_table_ready_ms"] = first_table_ready_ms
    attempt.row.summary_json = {**data, **observations, "lease": lease,
                                "lease_until": now + LEASE_SECONDS, "dispatches": count + 1}
    await db.commit()

    try:
        task = tasks.run_india_bottom_scorecard if portfolio == "india" else tasks.run_us_bottom_scorecard
        await asyncio.to_thread(task.apply_async, (owner, attempt_id, revision_id, lease), retry=False)
    except Exception:
        log.exception("Could not dispatch Bottom Fishing attempt %s", attempt_id)
        latest = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, lock=True)
        if latest and latest.row.status == "processing" and latest.data.get("lease") == lease:
            latest.row.summary_json = {**latest.data, "lease_until": time.time() + 30 * (count + 1)}
        await db.commit()


async def queue_recovery(db, parent, rows):
    generation = parent.data.get("generation", 0)
    if generation >= MAX_RECOVERIES or not any(row["setup_state"] not in bottom_rows.TERMINAL for row in rows):
        return
    revision_id = parent.data["revision_id"]
    identity = f"bottom/recovery-{parent.id}"
    if await storage.by_key(db, "attempt", identity, workflow_id=parent.row.workflow_id, revision_id=revision_id):
        return
    await storage.append(db, parent.row.workflow_id, "attempt", identity,
                         {"card": "bottom", "work_version": 1, "input_count": len(rows),
                          "settings": parent.data["settings"], "configuration_version": parent.data["configuration_version"],
                          "recovered_from": parent.id, "generation": generation + 1,
                          "lease_until": time.time() + 90 * (generation + 1)}, revision_id=revision_id)


async def serve(sessions):
    stage, workflow = storage.Stage, storage.Workflow
    while True:
        try:
            async with sessions() as db:
                due = (await db.execute(select(stage.id, workflow.user_id, workflow.portfolio).join(workflow)
                    .where(storage.of_kind("attempt"), stage.status == "processing", workflow.status != "cancelled",
                           stage.summary_json["work_version"].as_integer() == 1,
                           func.coalesce(stage.summary_json["lease_until"].as_float(), 0) <= time.time())
                    .order_by(stage.id).limit(30))).all()
            for attempt_id, owner, portfolio in due:
                async with sessions() as db:
                    await dispatch(db, owner, portfolio, attempt_id)
        except Exception:
            log.exception("Bottom Fishing dispatch sweep failed")
        await asyncio.sleep(10)
