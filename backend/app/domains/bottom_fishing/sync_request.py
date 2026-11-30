"""Resume a manual review's read-only broker task across queue waits/restarts."""
import asyncio
from datetime import datetime, timedelta

from celery.exceptions import TimeoutError as ResultTimeout


class SyncPending(Exception):
    pass


async def resume(owner, job, persist, now):
    from app.domains.zerodha.tasks import sync_portfolio_snapshot_task
    if not job.get("sync_task_id"):
        task = await asyncio.to_thread(sync_portfolio_snapshot_task.delay, owner, "bottom_fishing")
        job.update(sync_task_id=task.id, sync_queued_at=now.isoformat())
        await persist(job)
    else:
        task = sync_portfolio_snapshot_task.AsyncResult(job["sync_task_id"])
    try:
        result = await asyncio.to_thread(task.get, timeout=5)
    except ResultTimeout:
        if now - datetime.fromisoformat(job["sync_queued_at"]) >= timedelta(minutes=15):
            raise ValueError("Kite sync is still waiting after 15 minutes. Check the analysis worker and Zerodha sync history.")
        raise SyncPending() from None
    from .review import kite_sync_result
    return kite_sync_result(result)
