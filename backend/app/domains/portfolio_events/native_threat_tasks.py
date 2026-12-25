"""Dispatch only private wake-up mail. The native task does the research."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
import logging

from sqlalchemy import or_, select

from app.core.config import settings
from app.domains.mails.scorecard_wakeup import recipient
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from app.infrastructure.messaging.celery_app import celery

from . import native_threat as relay
from .native_threat_model import NativeThreatRequest as Request
from .protective_mail import send_private_smtp

log = logging.getLogger(__name__)
TASK = "app.domains.portfolio_events.native_threat_tasks.dispatch"
SUBJECT = "Cred-X: Native Threat Analysis requested"


def wake_message(request_id, attempt, inbox):
    message = EmailMessage()
    message["Subject"], message["To"], message["From"] = SUBJECT, inbox, settings.smtp_from_email
    message["Message-ID"] = f"<native-threat-{request_id}-{attempt}@cred-x.in>"
    message.set_content(f"Cred-X native Threat Analysis wake-up\nRequest-ID: {request_id}\n")
    return message


async def dispatch_once(owner, *, sessions=AsyncSessionLocal):
    now = datetime.now(UTC)
    request_id = None
    async with sessions() as db:
        user = await relay.relay_owner(db, owner)
        if not user:
            return
        inbox = recipient(user)
        request = await db.scalar(select(Request).where(
            Request.user_id == owner, Request.trigger == "stage2", Request.expires_at > now,
            Request.wake_after <= now, Request.wake_attempts < relay.MAX_ATTEMPTS,
            or_(Request.wake_status.is_(None), Request.wake_status.in_(("Pending", "Accepted"))),
            or_(Request.status == "queued", (Request.status == "running") & (Request.lease_until <= now)),
        ).order_by(Request.wake_after, Request.id).limit(1).with_for_update(skip_locked=True))
        if request and not await relay.request_is_current(db, request):
            request.status, request.detail = "superseded", "The saved roster or accepted Stage 2 revision changed."
        elif request:
            request_id, attempt = request.id, request.wake_attempts + 1
            # Until the worker can establish acceptance, another worker must
            # not resend a message that SMTP might already have delivered.
            request.wake_attempts, request.wake_status = attempt, "Ambiguous"
        await db.commit()
    if request_id is None:
        return
    message = wake_message(request_id, attempt, inbox)
    delivery = await asyncio.to_thread(send_private_smtp, message, host=settings.smtp_host, port=settings.smtp_port,
                                       username=settings.smtp_user, password=settings.smtp_password)
    async with sessions() as db:
        request = await db.get(Request, request_id, with_for_update=True)
        if request and request.wake_attempts == attempt:
            request.wake_status = delivery.state
            delay = timedelta(minutes=4) if delivery.state == "Accepted" else timedelta(seconds=45)
            request.wake_after = datetime.now(UTC) + delay
            await db.commit()


async def cycle(*, prepare_periodic):
    owner = settings.native_threat_owner_id
    if not owner or relay.admission(owner):
        return
    try:
        await dispatch_once(owner)
        if prepare_periodic:
            async with AsyncSessionLocal() as db:
                if await relay.relay_owner(db, owner):
                    await relay.enqueue_periodic(db, owner, datetime.now(UTC))
                    await db.commit()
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
