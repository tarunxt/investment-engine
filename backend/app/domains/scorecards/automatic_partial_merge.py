"""No-cost terminal partial merge using the existing normal screener sweep.

The intent is separate from immutable source receipts and ordinary job queues.
Recovery containment disables this sweep; the exact authenticated saved-source
route remains available. No provider, broker, or model dispatch is introduced.
"""
import json
import logging

from fastapi import HTTPException
from sqlalchemy import select

from app.core.recovery import recovery_mode
from app.domains.auth.models import ActivityLog, User
from app.domains.bottom_fishing.store import lock
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.runs.workflow_events import record
from . import storage

log = logging.getLogger(__name__)
PENDING = "scorecards.partial_merge_auto.pending"
FINISHED = "scorecards.partial_merge_auto.finished"
RESOURCE = "og-partial-merge"


def enqueue(db, owner, workflow_id):
    db.add(ActivityLog(user_id=owner, resource_id=workflow_id, resource_type=RESOURCE,
                       action=PENDING, details=json.dumps({"status": "waiting_for_terminal_sources"})))


async def consume(sessions, record_id, owner, workflow_id):
    """Serialize with reservations, route retries and other workers."""
    from .degraded_stage2 import ensure_terminal_replay_drained, recover
    from .screener_parameters_routes import latest_workflow

    async with sessions() as db:
        await lock(db, owner)
        parent = await db.get(AutoRebalanceWorkflow, workflow_id, with_for_update=True)
        marker = await db.get(ActivityLog, record_id, with_for_update=True)
        if not marker or marker.action != PENDING or marker.user_id != owner or marker.resource_id != workflow_id:
            return
        user = await db.get(User, owner)
        reason, result, skipped = None, None, False
        if (not parent or parent.user_id != owner or not user or not user.is_active
                or parent.status not in {"failed", "interrupted"}
                or parent.completed_at is None or not await latest_workflow(db, parent)):
            reason = "Workflow cancelled, complete, superseded, or owner unavailable."
            skipped = True
        else:
            try:
                await ensure_terminal_replay_drained(db, parent)
            except HTTPException:
                # A detached source is still active. Do not fabricate terminal
                # evidence or mark the intent finished before the next sweep.
                return
            existing = await db.scalar(select(storage.Stage).where(
                storage.Stage.workflow_id == workflow_id, storage.of_kind("revision")
            ).order_by(storage.Stage.id.desc()).limit(1))
            if existing and not storage.Document(existing).manifest.get("analysis_only"):
                reason = "Verified standard merge already exists."
                skipped = True
            else:
                try:
                    result = await recover(db, user, parent)
                except HTTPException as exc:
                    # The merger may have staged work before rejecting it.
                    # Roll back before saving the explicit refusal receipt.
                    await db.rollback()
                    reason = str(exc.detail)
        marker = await db.get(ActivityLog, record_id, with_for_update=True)
        if marker and marker.action == PENDING:
            marker.action = FINISHED
            status = "completed" if result else "skipped" if skipped else "blocked"
            marker.details = json.dumps({"status": status,
                                         **({"revision_id": result["revision_id"], "final_id": result["final_id"]}
                                            if result else {"error": reason})})
            record(db, workflow_id, "merge.automatic_recovery", "merge",
                   status=status, reason=reason,
                   revision_id=result["revision_id"] if result else None)
            await db.commit()


async def sweep(sessions):
    if recovery_mode():
        return
    async with sessions() as db:
        rows = (await db.execute(select(ActivityLog.id, ActivityLog.user_id, ActivityLog.resource_id)
            .join(AutoRebalanceWorkflow, AutoRebalanceWorkflow.id == ActivityLog.resource_id)
            .where(ActivityLog.action == PENDING, ActivityLog.resource_type == RESOURCE,
                   AutoRebalanceWorkflow.status.in_(("failed", "interrupted", "cancelled", "completed", "partial")))
            .order_by(ActivityLog.id).limit(8))).all()
    for record_id, owner, workflow_id in rows:
        try:
            await consume(sessions, record_id, owner, workflow_id)
        except Exception:
            # An unexpected DB failure leaves the intent eligible for retry.
            log.exception("Automatic partial merge intent %s awaits retry", record_id)
