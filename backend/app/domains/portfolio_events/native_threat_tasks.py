"""Dispatch only private wake-up mail. The native task does the research."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
import logging
from uuid import UUID

from sqlalchemy import or_, select
from fastapi import HTTPException

from app.core.config import settings
from app.core.recovery import NATIVE_THREAT_TASK
from app.domains.mails.scorecard_wakeup import recipient
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from app.infrastructure.messaging.celery_app import celery
from app.domains.scorecards.market_archive import utc_stamp

from . import native_threat as relay
from .native_threat_model import NativeThreatRequest as Request
from .protective_mail import send_private_smtp

log = logging.getLogger(__name__)
TASK = NATIVE_THREAT_TASK
SUBJECT = "Cred-X: Native Threat Analysis requested"


def wake_message(request_id, attempt, inbox):
    message = EmailMessage()
    message["Subject"], message["To"], message["From"] = SUBJECT, inbox, settings.smtp_from_email
    message["Message-ID"] = f"<native-threat-{request_id}-{attempt}@cred-x.in>"
    message.set_content(f"Cred-X native Threat Analysis wake-up\nRequest-ID: {request_id}\n")
    return message


async def retry_ready(request, now):
    """Called under the owner-scoped row lock, before moving the attempt fence.

    A valid GitHub digest indicates proof registration, NOT authenticated claim
    or publication. Give that worker a bounded additional initialization window.
    Probe failure is not proof absence. No token is read or stored here.
    """
    if request.attempts >= relay.MAX_ATTEMPTS:
        return False
    if request.status in {"running", "publishing"}:
        return bool(request.lease_until and utc_stamp(request.lease_until) <= now)
    if not request.wake_attempts or request.wake_status == "Pending":
        return True
    if not settings.native_threat_github_receipts_enabled:
        return request.wake_status == "Accepted"
    from .native_threat_router import repository_digest

    previous = relay.attempt_record(request, request.wake_attempts)
    accepted = previous.get("smtp_at") or previous.get("reserved_at") or previous.get("observed_at")
    # Migration-free legacy handling: give an existing accepted wake-up the
    # same grace from its first observation; do not invent historical times.
    if not accepted:
        relay.attempt_history(request, request.wake_attempts, observed_at=now.isoformat())
        accepted = now.isoformat()
        request.wake_after = min(now + relay.WAKE_GRACE, utc_stamp(request.expires_at))
        return False
    deadline = min(datetime.fromisoformat(accepted) + relay.PROOF_GRACE, utc_stamp(request.expires_at))
    try:
        registered = await repository_digest(UUID(request.id), request.wake_attempts)
    except HTTPException:
        request.wake_after = min(now + timedelta(seconds=45), utc_stamp(request.expires_at))
        return False
    if registered and not previous.get("proof_observed_at"):
        relay.attempt_history(request, request.wake_attempts, proof_observed_at=now.isoformat())
    if registered and now < deadline:
        request.wake_after = deadline
        return False
    return request.wake_status == "Accepted"


async def dispatch_once(owner, *, sessions=AsyncSessionLocal):
    now = datetime.now(UTC)
    request_id = None
    async with sessions() as db:
        user = await relay.relay_owner(db, owner)
        if not user:
            return
        inbox = recipient(user)
        request = await db.scalar(select(Request).where(
            Request.user_id == owner, Request.expires_at > now,
            Request.wake_after <= now, Request.wake_attempts < relay.MAX_ATTEMPTS,
            Request.attempts < relay.MAX_ATTEMPTS,
            or_((Request.status == "queued") & or_(Request.wake_status.is_(None), Request.wake_status.in_(("Pending", "Accepted"))),
                Request.status.in_(("running", "publishing")) & (Request.lease_until <= now)),
        ).order_by(Request.wake_after, Request.id).limit(1).with_for_update(skip_locked=True))
        if request and not await relay.request_is_current(db, request):
            request.status, request.detail = "superseded", "The saved roster or accepted Stage 2 revision changed."
        elif request and await retry_ready(request, now):
            request_id, attempt = request.id, request.wake_attempts + 1
            # New attempt fences every old proof and lease atomically. Retain
            # the old evidence/checkpoints and original request/roster.
            if request.status in {"running", "publishing"}:
                relay.attempt_history(request, request.wake_attempts, lease_expired_at=now.isoformat())
                request.status = "queued"
                request.lease = request.lease_until = None
            # Until the worker can establish acceptance, another worker must
            # not resend a message that SMTP might already have delivered.
            request.wake_attempts, request.wake_status = attempt, "Ambiguous"
            request.wake_after = min(now + relay.WAKE_GRACE, utc_stamp(request.expires_at))
            relay.attempt_history(request, attempt, reserved_at=now.isoformat())
        await db.commit()
    if request_id is None:
        return
    message = wake_message(request_id, attempt, inbox)
    delivery = await asyncio.to_thread(send_private_smtp, message, host=settings.smtp_host, port=settings.smtp_port,
                                       username=settings.smtp_user, password=settings.smtp_password)
    async with sessions() as db:
        request = await db.get(Request, request_id, with_for_update=True)
        if request and request.user_id == owner and request.wake_attempts == attempt and not request.published_at:
            request.wake_status = delivery.state
            finished = datetime.now(UTC)
            relay.attempt_history(request, attempt, smtp_at=finished.isoformat(), smtp_state=delivery.state,
                                  smtp_code=getattr(delivery, "code", None))
            delay = relay.WAKE_GRACE if delivery.state == "Accepted" else timedelta(seconds=45)
            request.wake_after = min(finished + delay, utc_stamp(request.expires_at))
            await db.commit()


async def cycle(*, prepare_periodic):
    owner = settings.native_threat_owner_id
    if not owner or relay.admission(owner):
        return
    try:
        if prepare_periodic:
            async with AsyncSessionLocal() as db:
                if await relay.relay_owner(db, owner):
                    await relay.enqueue_periodic(db, owner, datetime.now(UTC))
                    await db.commit()
        await dispatch_once(owner)
    finally:
        await async_engine.dispose()


@celery.task(name=TASK, soft_time_limit=45, time_limit=50, ignore_result=True)
def dispatch(prepare_periodic=True):
    asyncio.run(cycle(prepare_periodic=prepare_periodic))


def nudge():
    try:
        dispatch.apply_async(kwargs={"prepare_periodic": False}, queue="email", expires=25)
    except Exception:
        log.exception("Immediate native Threat Analysis wake-up unavailable; the outbox will retry")
