"""Save account-scoped analysis snapshots and claim Celery deliveries once."""

from datetime import UTC, datetime, timedelta
import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import load_only

from app.domains.auth.models import User
from app.infrastructure.database.session import AsyncSessionLocal

from .models import SwingPlaybooksRun, SwingPlaybooksSettings
from .schemas import Settings

log = logging.getLogger(__name__)
ACTIVE = ("queued", "running")
MAX_RUN_AGE = timedelta(minutes=6)
WORKER_TIMEOUT = "The worker did not finish within the run deadline. Start a fresh analysis."
QUEUE_FAILURE = "The analysis worker could not be reached. Start a fresh analysis."

_RUN_COLUMNS = (
    SwingPlaybooksRun.id, SwingPlaybooksRun.status, SwingPlaybooksRun.stage,
    SwingPlaybooksRun.created_at, SwingPlaybooksRun.updated_at, SwingPlaybooksRun.cutoff,
    SwingPlaybooksRun.settings, SwingPlaybooksRun.summary, SwingPlaybooksRun.error,
)


async def read_settings(db, owner: int) -> Settings:
    record = await db.get(SwingPlaybooksSettings, owner)
    return Settings.model_validate({**record.settings, "revision": record.revision}) if record else Settings()


async def _lock_owner(db, owner: int) -> None:
    await db.scalar(select(User.id).where(User.id == owner).with_for_update(key_share=True))


async def save_settings(db, owner: int, settings: Settings) -> Settings:
    await _lock_owner(db, owner)
    record = await db.get(SwingPlaybooksSettings, owner, populate_existing=True)
    actual_revision = record.revision if record else 0
    if settings.revision != actual_revision:
        raise HTTPException(409, "Swing Playbooks settings changed. Reload the current revision.")
    updated = settings.model_copy(update={"revision": actual_revision + 1})
    if record is None:
        record = SwingPlaybooksSettings(owner_id=owner)
        db.add(record)
    record.settings = updated.model_dump(exclude={"revision"}, mode="json")
    record.revision = updated.revision
    await db.commit()
    return updated


def _utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def project(row: SwingPlaybooksRun, *, detail: bool) -> dict:
    expired = row.status in ACTIVE and datetime.now(UTC) - _utc(row.created_at) >= MAX_RUN_AGE
    data = {
        "id": row.id,
        "status": "failed" if expired else row.status,
        "stage": row.stage,
        "createdAt": _utc(row.created_at),
        "updatedAt": _utc(row.updated_at),
        "cutoff": _utc(row.cutoff),
        "settings": row.settings,
        "summary": row.summary,
        "error": WORKER_TIMEOUT if expired else row.error,
    }
    if detail:
        data["result"] = row.result
    return data


def run_fields(detail: bool):
    return load_only(*_RUN_COLUMNS, *((SwingPlaybooksRun.result,) if detail else ()), raiseload=True)


async def recent_runs(db, owner: int, limit: int, *, detail: bool = False):
    return (await db.scalars(select(SwingPlaybooksRun)
        .where(SwingPlaybooksRun.owner_id == owner)
        .options(run_fields(detail))
        .order_by(SwingPlaybooksRun.created_at.desc(), SwingPlaybooksRun.id.desc())
        .limit(limit))).all()


async def create_run(db, owner: int, settings_revision: int | None, now: datetime):
    await _lock_owner(db, owner)
    settings = await read_settings(db, owner)
    if settings_revision is not None and settings.revision != settings_revision:
        raise HTTPException(409, "Swing Playbooks settings changed. Reload the current revision.")

    await db.execute(update(SwingPlaybooksRun)
        .where(SwingPlaybooksRun.owner_id == owner, SwingPlaybooksRun.status.in_(ACTIVE),
               SwingPlaybooksRun.created_at <= now - MAX_RUN_AGE)
        .values(status="failed", error=WORKER_TIMEOUT, updated_at=now))

    existing = await db.scalar(select(SwingPlaybooksRun)
        .where(SwingPlaybooksRun.owner_id == owner, SwingPlaybooksRun.status.in_(ACTIVE))
        .options(run_fields(True)).order_by(SwingPlaybooksRun.created_at.desc()).limit(1))
    if existing is not None:
        await db.commit()
        return existing, False

    saved = SwingPlaybooksRun(
        id=uuid4().hex, owner_id=owner, status="queued", stage="queued", cutoff=now,
        created_at=now, updated_at=now, settings=settings.model_dump(mode="json"),
        inputs=None, result=None, summary=None, error=None,
    )
    db.add(saved)
    await db.commit()
    return saved, True


async def dispatch_analysis(run_id: str) -> None:
    import asyncio

    from .tasks import execute_run

    try:
        # The row is already committed. A broker redelivery is fenced by claim_run.
        await asyncio.to_thread(execute_run.apply_async, args=[run_id], task_id=run_id, retry=True,
            retry_policy={"max_retries": 2, "interval_start": 0.2, "interval_step": 0.2, "interval_max": 0.4})
    except Exception:
        log.exception("Unable to dispatch Swing Playbooks run %s", run_id)
        async with AsyncSessionLocal.begin() as db:
            await db.execute(update(SwingPlaybooksRun).where(
                SwingPlaybooksRun.id == run_id, SwingPlaybooksRun.status == "queued",
            ).values(status="failed", error=QUEUE_FAILURE, updated_at=datetime.now(UTC)))


async def claim_run(sessions, run_id: str) -> tuple[int, str, datetime, dict] | None:
    now = datetime.now(UTC)
    async with sessions.begin() as db:
        # Compare-and-set protects costly review from duplicate broker delivery.
        row = (await db.execute(update(SwingPlaybooksRun).where(
            SwingPlaybooksRun.id == run_id,
            SwingPlaybooksRun.status == "queued",
            SwingPlaybooksRun.created_at > now - MAX_RUN_AGE,
        ).values(status="running", stage="collecting_inputs", updated_at=now)
         .returning(SwingPlaybooksRun.owner_id, SwingPlaybooksRun.cutoff, SwingPlaybooksRun.settings))).one_or_none()
        if row is None:
            return None
        username = await db.scalar(select(User.username).where(User.id == row.owner_id, User.is_active.is_(True)))
        if username is None:
            await db.execute(update(SwingPlaybooksRun).where(SwingPlaybooksRun.id == run_id)
                .values(status="failed", error="The run account is inactive.", updated_at=now))
            return None
        return row.owner_id, username, _utc(row.cutoff), row.settings


async def save_progress(sessions, run_id: str, **values) -> bool:
    async with sessions.begin() as db:
        now = datetime.now(UTC)
        changed = await db.execute(update(SwingPlaybooksRun).where(
            SwingPlaybooksRun.id == run_id,
            SwingPlaybooksRun.status == "running",
            SwingPlaybooksRun.created_at > now - MAX_RUN_AGE,
        ).values(updated_at=now, **values))
        return changed.rowcount == 1
