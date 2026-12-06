"""Collect live inputs and persist an immutable staged portfolio preview in the worker."""

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime

from celery.exceptions import SoftTimeLimitExceeded
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import DBAPIError

from app.core.recovery import SWING_PLAYBOOKS_TASK
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from app.infrastructure.messaging.celery_app import celery

from .service import claim_run, save_progress

log = logging.getLogger(__name__)


async def advance(sessions, run_id: str) -> None:
    from .engine import evaluate_playbooks
    from .evidence import review_shortlist
    from .inputs import collect_inputs

    claim = await claim_run(sessions, run_id)
    if claim is None:
        return
    owner, username, cutoff, settings = claim

    try:
        async with asyncio.timeout(140), sessions() as db:
            collected = await collect_inputs(db, owner_id=owner, username=username, cutoff=cutoff, settings=settings)
        inputs = jsonable_encoder({
            **collected, "cutoff": cutoff.isoformat(), "settings": settings, "evidence": [],
            "executionAsOf": datetime.now(UTC).isoformat(),
        })
        ranked = evaluate_playbooks(inputs)
        if not await save_progress(sessions, run_id, stage="reviewing_evidence", summary=ranked["summary"]):
            return
        reviews, receipt = await review_shortlist(
            inputs, ranked, owner_id=owner, username=username, run_id=run_id, cutoff=cutoff,
        )
        inputs.update(evidence=reviews, executionAsOf=datetime.now(UTC).isoformat())
        if not await save_progress(sessions, run_id, stage="preparing_actionables"):
            return
        result = evaluate_playbooks(inputs)
        result.update({
            "savedRunId": run_id,
            "settingsRevision": settings["revision"],
            "sourceIssues": inputs.get("sourceIssues", []),
            "sourceLineage": inputs.get("sourceLineage", {}),
            "evidenceReview": receipt,
            "inputHash": hashlib.sha256(json.dumps(inputs, sort_keys=True, allow_nan=False,
                                                   separators=(",", ":")).encode()).hexdigest(),
        })
        await save_progress(sessions, run_id, stage="actionables_ready", status="completed",
                            inputs=inputs, summary=result["summary"], result=result)
    except (TimeoutError, SoftTimeLimitExceeded):
        log.exception("Swing Playbooks run %s reached its execution deadline", run_id)
        await save_progress(sessions, run_id, status="failed",
                            error="Market data or evidence did not finish before the analysis deadline.")
    except Exception:
        log.exception("Swing Playbooks run %s failed", run_id)
        await save_progress(sessions, run_id, status="failed",
                            error="The analysis could not be completed. Start a fresh run.")


@celery.task(name=SWING_PLAYBOOKS_TASK, bind=True, max_retries=2, soft_time_limit=261,
             time_limit=275, ignore_result=True)
def execute_run(self, run_id: str) -> None:
    async def execute() -> None:
        try:
            await advance(AsyncSessionLocal, run_id)
        finally:
            await async_engine.dispose()

    try:
        asyncio.run(execute())
    except DBAPIError as exc:
        # Before a claim this retries the read. After a claim, a redelivery
        # never repeats source/model work. An unrecoverable lease expires.
        raise self.retry(exc=exc, countdown=8)
