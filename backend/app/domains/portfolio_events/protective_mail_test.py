"""One expressly approved non-trading delivery test, separate from incident mail.

No provider/quote/AI/order dependency, no destination or body supplied by the
caller, no global worker enablement. The authorization expires at midnight IST.
"""
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from functools import partial
from html import escape

from sqlalchemy import func, select

from app.core.protective_mail_approval import APPROVAL_UNTIL, mail_test_authorized
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from app.infrastructure.database.base import Base
from .protective_mail import Delivery, MAX_ATTEMPTS, RETRY_DELAYS, send_private_smtp
from .protective_models import ProtectiveMailTest
from .protective_runtime import uid, utc

CONFIRMATION = "Send one non-trading test email"
log = logging.getLogger(__name__)


def test_message(row, sender, recipient):
    msg = EmailMessage()
    msg["Subject"] = "Cred-X TEST ONLY - protective email delivery"
    msg["From"], msg["To"], msg["Message-ID"] = sender, recipient, row.message_id
    body = ("NON-TRADING EMAIL TEST ONLY. This message does not assess any stock. "
            "No sell recommendation, risk event, active stop or broker order was created.\n"
            f"Test receipt: {row.id}\nEnqueued (UTC): {utc(row.enqueued_at).isoformat()}\n"
            "This tests the existing private email transport only. https://cred-x.in/")
    msg.set_content(body)
    msg.add_alternative("<p>" + escape(body).replace("\n", "<br>") + "</p>", subtype="html")
    return msg


def append_history(row, now, state, code):
    row.history = [*row.history, {"at": now.isoformat(), "state": state, "code": code,
                                 "attempt": row.attempts}]


async def approved_user(db, *, owner, settings, lock=False):
    users = Base.metadata.tables["users"]
    configured_owner, configured_email = settings.protective_mail_owner_id, settings.protective_mail_recipient
    # The test is authorized for the already designated project owner, not a
    # caller-supplied mailbox. With no protective-mail configuration at all,
    # use the established owner identity solely for this one-time test.
    fallback = configured_owner is None and not configured_email
    if not fallback and (owner != configured_owner or not configured_email):
        return None, "Approved protective mailbox owner not configured or not matched"
    expected = OWNER_EMAIL if fallback else configured_email
    query = select(users.c.id, users.c.email, users.c.is_verified, users.c.is_active).where(
        func.lower(users.c.email) == expected.lower())
    if lock:
        query = query.with_for_update()
    matches = (await db.execute(query)).all()
    if len(matches) != 1 or matches[0].id != owner or not matches[0].is_active or not matches[0].is_verified:
        return None, "Registered verified private mailbox not matched"
    if (not settings.smtp_host or settings.smtp_port not in (465, 587)
            or bool(settings.smtp_user) != bool(settings.smtp_password) or not settings.smtp_from_email):
        return None, "SMTP_NOT_QUALIFIED"
    return matches[0].email, None


def public_receipt(row, now, *, blocker=None):
    can_attempt = not blocker and mail_test_authorized(now) and (
        row is None or row.state == "Pending" and row.attempts < MAX_ATTEMPTS
        and utc(row.next_attempt_at) <= now)
    if not blocker and not mail_test_authorized(now):
        blocker = "Outside one-time test authorization window"
    if row is None:
        return {"status": "Blocked" if blocker else "Not enqueued", "can_attempt": bool(can_attempt),
                "blocker": blocker, "test_id": None, "attempts": 0}
    expired_claim = row.state == "Sending" and row.claim_until and utc(row.claim_until) <= now
    return {"status": "Ambiguous" if expired_claim else row.state, "can_attempt": bool(can_attempt), "blocker": blocker, "test_id": row.id,
            "message_id": row.message_id, "enqueued_at": utc(row.enqueued_at).isoformat(),
            "attempts": row.attempts, "code": "SMTP_CLAIM_EXPIRED" if expired_claim else row.last_code,
            "accepted_at": utc(row.accepted_at).isoformat() if row.accepted_at else None,
            "next_attempt_at": utc(row.next_attempt_at).isoformat(), "history": row.history,
            "mailbox_delivery": "Unverified; independent mailbox receipt required"}


async def read_test(db, *, owner, settings, now):
    _, blocker = await approved_user(db, owner=owner, settings=settings)
    row = await db.get(ProtectiveMailTest, owner)
    return public_receipt(row, now, blocker=blocker)


async def locked_test_row(db, *, owner, now):
    row = await db.scalar(select(ProtectiveMailTest).where(ProtectiveMailTest.user_id == owner).with_for_update())
    if row is None:
        test_id = uid()
        row = ProtectiveMailTest(user_id=owner, id=test_id, message_id=f"<protective-test-{test_id}@cred-x.in>",
            state="Pending", enqueued_at=now, attempts=0, next_attempt_at=now, history=[])
        db.add(row)
        append_history(row, now, "Pending", "TEST_ENQUEUED")
        await db.flush()
    return row


async def enqueue_test(db, *, owner, settings, now):
    """Persist receipt and release all locks before the response/SMTP attempt."""
    _, blocker = await approved_user(db, owner=owner, settings=settings, lock=True)
    if blocker or not mail_test_authorized(now):
        return public_receipt(await db.get(ProtectiveMailTest, owner), now, blocker=blocker)
    row = await locked_test_row(db, owner=owner, now=now)
    receipt = public_receipt(row, now)
    await db.commit()
    return receipt


async def dispatch_test_background(owner):
    """One request-triggered attempt of the durable test row, no periodic job."""
    from app.core.config import settings
    from app.infrastructure.database.session import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            await run_test(db, owner=owner, settings=settings, now=datetime.now(UTC))
    except Exception:
        # The row remains recoverable; an expired claimed attempt is ambiguous.
        log.exception("Non-incident protective SMTP test attempt failed")


async def run_test(db, *, owner, settings, now, transport=None, clock=lambda: datetime.now(UTC)):
    """Serialize the one receipt by owner; durable outbox claim precedes SMTP.

    Repeated POST never duplicates an accepted or ambiguous submission. Retry
    only explicit/pre-send failure and only within the time-bounded approval.
    """
    recipient, blocker = await approved_user(db, owner=owner, settings=settings, lock=True)
    if blocker or not mail_test_authorized(now):
        return public_receipt(await db.get(ProtectiveMailTest, owner), now, blocker=blocker)
    row = await locked_test_row(db, owner=owner, now=now)
    if row.state == "Sending" and row.claim_until and utc(row.claim_until) <= now:
        row.state, row.last_code = "Ambiguous", "SMTP_CLAIM_EXPIRED"
        row.claim, row.claim_until = None, None
        append_history(row, now, row.state, row.last_code)
        result = public_receipt(row, now)
        await db.commit()
        return result
    if not public_receipt(row, now)["can_attempt"]:
        return public_receipt(row, now)
    row.state, row.claim, row.claim_until = "Sending", uid(), now + timedelta(minutes=2)
    row.attempts += 1
    append_history(row, now, "Sending", "SMTP_ATTEMPT")
    token = row.claim
    message = test_message(row, settings.smtp_from_email, recipient)
    await db.commit()
    if transport is None:
        transport = partial(send_private_smtp, host=settings.smtp_host, port=settings.smtp_port,
                            username=settings.smtp_user, password=settings.smtp_password)
    try:
        delivery = await asyncio.to_thread(transport, message)
    except Exception:
        delivery = Delivery("Ambiguous", "SMTP_TRANSPORT_OUTCOME_UNKNOWN")
    finished = clock()
    # Reacquire durable row; a concurrent receipt or expired claim cannot be overwritten.
    row = await db.scalar(select(ProtectiveMailTest).where(ProtectiveMailTest.user_id == owner)
                          .with_for_update().execution_options(populate_existing=True))
    if row and row.claim == token and row.state == "Sending":
        state = delivery.state if delivery.state in ("Pending", "Failed", "Accepted", "Ambiguous", "Blocked") else "Ambiguous"
        row.state, row.last_code = state, delivery.code
        row.claim, row.claim_until = None, None
        if state == "Accepted":
            row.accepted_at = finished
        elif state == "Pending":
            if row.attempts >= MAX_ATTEMPTS:
                row.state = "Failed"
            else:
                row.next_attempt_at = finished + timedelta(seconds=RETRY_DELAYS[row.attempts - 1])
        append_history(row, finished, row.state, row.last_code)
        result = public_receipt(row, finished)
        await db.commit()
        return result
    return public_receipt(row, finished)
