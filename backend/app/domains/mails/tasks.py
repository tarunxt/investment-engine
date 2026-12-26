from __future__ import annotations

import json
import logging
from datetime import datetime
from html import escape

import redis
from sqlalchemy import select

from app.core.config import settings
from app.core.recovery import SCORECARD_WAKEUP_TASK
from app.domains.auth.models import ActivityLog, User
from app.domains.mails.completion_events import PENDING_ACTION, RESOURCE
from app.domains.mails import scorecard_wakeup
from app.domains.mails.service import MAIL_CATEGORY_RUNS, send_logged_email_sync
from app.infrastructure.database.sync_session import SyncSessionLocal
from app.infrastructure.messaging.celery_app import celery

logger = logging.getLogger(__name__)


def build_completion_email(data):
    if subject := scorecard_wakeup.SUBJECTS.get(data.get("kind")):
        return subject, "<html><body></body></html>", ""
    if data.get("kind") == "auto_rebalance_success":
        from app.domains.runs.tasks import _build_auto_rebalance_success_email

        return _build_auto_rebalance_success_email(
            label=data["workflow_label"], portfolio=data["portfolio"],
            completed_at=datetime.fromisoformat(data["completed_at"]),
            total_cost_inr=data.get("total_cost_inr"), total_llm_time=data.get("total_llm_time"),
            stages_completed=data["stages_completed"],
        )
    segment = {"zerodha": "Zerodha", "indmoney": "IndMoney", "bullpen": "Bullpen"}[data["segment"]]
    label = data["label"].replace(" · ", " - ")
    # Stable, exact subject reserved for the GPT Work clustering trigger.
    subject = ("Cred-X: Bullpen Stage 1 completed" if data["segment"] == "bullpen" and data["stage"] == "scan"
               else f"Cred-X: {segment} {label} completed")
    history = settings.frontend_url.rstrip('/') + (
        "/console/bullpen-ai/history" if data["segment"] == "bullpen" else "/console/runs"
    )
    lines = [subject, f"Run ID: {data['run_id']}", f"Completed at: {data['completed_at']}"]
    if data.get("filtered_count") is not None:
        lines.append(f"Events that passed Filters: {data['filtered_count']}")
    lines.extend([str(data.get("summary") or ""), f"History: {history}"])
    text = "\n".join(lines)
    html = "<html><body>" + "".join(f"<p>{escape(line)}</p>" for line in lines[:-1])
    return subject, html + f'<p><a href="{escape(history)}">Open History</a></p></body></html>', text


def completion_recipients(data, user_email):
    """Route only Bullpen Stage 1 handoffs to the cross-account webhook inbox."""
    if data.get("segment") == "bullpen" and data.get("stage") == "scan":
        recipient = str(settings.bullpen_stage1_completion_recipient or "").strip()
        if recipient:
            return (recipient,)
    return (str(user_email),)


@celery.task(bind=True, max_retries=3, default_retry_delay=60, queue="email",
             soft_time_limit=90, time_limit=120)
def deliver_completion_email(self, event_id):
    return deliver_event(self, event_id, subject_only=False)


@celery.task(bind=True, name=SCORECARD_WAKEUP_TASK, max_retries=3, default_retry_delay=60, queue="email",
             soft_time_limit=90, time_limit=120)
def deliver_scorecard_wakeup(self, event_id):
    return deliver_event(self, event_id, subject_only=True)


def completion_delivery_task(details):
    if json.loads(details or "{}").get("kind") in scorecard_wakeup.SUBJECTS:
        return deliver_scorecard_wakeup
    return deliver_completion_email


def wakeup_details(session, row, data):
    if data["kind"] == scorecard_wakeup.FRESH_SCAN_KIND:
        from app.domains.scorecards import fresh_scan

        waiting = fresh_scan.still_waiting(session, row.user_id, row.resource_id, data["request_id"])
        return waiting, scorecard_wakeup.FRESH_SCAN_ACTION, "Stage 2 Fresh Scan request"
    waiting = scorecard_wakeup.still_waiting(session, row.user_id, row.resource_id, data["base_revision_id"])
    return waiting, scorecard_wakeup.ACTION, "Stage 3 input request"


def record_workflow_delivery(session, row, data, status, *, error_type=None):
    """Link only explicitly identified stock workflow notifications."""
    workflow_id = data.get("workflow_id")
    if "workflow_sequence" not in data or not isinstance(workflow_id, int):
        return
    if row.resource_id is not None and row.resource_id != workflow_id:
        return
    from app.domains.runs.models import AutoRebalanceWorkflow
    from app.domains.runs.workflow_events import record
    from app.domains.mails.completion_preferences import stock_segment
    workflow = session.get(AutoRebalanceWorkflow, workflow_id)
    if (workflow is None or workflow.user_id != row.user_id or workflow.sequence != data["workflow_sequence"]
            or stock_segment(workflow.portfolio) != data.get("segment")):
        return
    record(session, workflow.id, "notification.delivery", data.get("stage"),
           record_id=row.id, status=status, delivery_id=data.get("delivery_id"), error_type=error_type)


def deliver_event(task, event_id, *, subject_only):
    # Prevent parallel beat recovery/redelivery from racing the SMTP reservation.
    client = redis.from_url(settings.redis_url)
    lock = client.lock(f"completion-email:{event_id}", timeout=180, blocking_timeout=0)
    acquired = False
    try:
        acquired = lock.acquire(blocking=False)
        if not acquired:
            raise task.retry(countdown=30)
        with SyncSessionLocal() as session:
            row = session.get(ActivityLog, event_id)
            if not row or row.action != PENDING_ACTION or row.resource_type != RESOURCE:
                return
            data = json.loads(row.details)
            if (data.get("kind") in scorecard_wakeup.SUBJECTS) != subject_only:
                return
            user = session.get(User, row.user_id)
            if not user or not user.email:
                row.action = "completion.failed"
                data["error"] = "Completion email recipient is unavailable"
                row.details = json.dumps(data)
                record_workflow_delivery(session, row, data, "failed", error_type="RecipientUnavailable")
                session.commit()
                logger.error("Completion %s has no recipient", event_id)
                return
            subject, html, text = build_completion_email(data)
            if subject_only:
                inbox = scorecard_wakeup.recipient(user)
                waiting, action, trigger = wakeup_details(session, row, data)
                if not inbox or not waiting:
                    row.action = "completion.processed"
                    data["delivery_status"] = "skipped"
                    row.details = json.dumps(data)
                    session.commit()
                    return
                preference = scorecard_wakeup.PREFERENCE
                recipients = (inbox,)
                run_id = None
            else:
                action = "mail.auto_rebalance_success" if data.get("kind") == "auto_rebalance_success" else "mail.stage_completion"
                trigger = f"{data['segment']} {data['label']}"
                preference = f"completion.{data['segment']}.{data['stage']}"
                recipients = completion_recipients(data, user.email)
                run_id = data["run_id"]
            delivery = send_logged_email_sync(
                session, user_id=row.user_id,
                action=action, trigger=trigger, category=MAIL_CATEGORY_RUNS, completion_preference=preference,
                recipients=recipients, subject=subject, html_content=html,
                text_content=text, remarks="Automatic completion notification from committed workflow output.",
                idempotency_key=f"completion:{event_id}", run_id=run_id,
            )
            data["delivery_id"] = delivery.history_id
            data["delivery_status"] = delivery.details.get("status")
            row.action = "completion.processed" if delivery.result.sent else "completion.failed"
            if not delivery.result.sent:
                data["error"] = delivery.result.summary
                logger.error("Completion email %s failed: %s", event_id, delivery.result.summary)
            row.details = json.dumps(data)
            record_workflow_delivery(session, row, data, "completed" if delivery.result.sent else "failed",
                                     error_type=None if delivery.result.sent else "DeliveryFailed")
            session.commit()
    except Exception as exc:
        logger.exception("Completion email task failed for %s", event_id)
        raise task.retry(exc=exc)
    finally:
        if acquired:
            try:
                lock.release()
            except redis.exceptions.LockError:
                logger.warning("Completion email lock expired for %s", event_id)
        client.close()


@celery.task(queue="beat", soft_time_limit=30, time_limit=45)
def recover_completion_emails():
    with SyncSessionLocal() as session:
        pending = session.execute(select(ActivityLog.id, ActivityLog.details).where(
            ActivityLog.action == PENDING_ACTION, ActivityLog.resource_type == RESOURCE,
        ).order_by(ActivityLog.id).limit(100)).all()
    for event_id, details in pending:
        completion_delivery_task(details).delay(event_id)

