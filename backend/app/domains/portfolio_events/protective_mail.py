"""Private protective email outbox. SMTP ambiguity never triggers a blind resend."""
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from html import escape
import smtplib
import ssl

from sqlalchemy import select

from .protective_models import ProtectiveEvent, ProtectiveMail, ProtectivePosition
from .protective_runtime import uid, utc

MAX_ATTEMPTS = 5
RETRY_DELAYS = (30, 120, 300, 900)


@dataclass(frozen=True)
class Delivery:
    state: str
    code: str


def message_for(event, position, recipient, sender, message_id):
    triggered = event.trigger
    # All facts come from the immutable initial trigger; never render model advice.
    values = (
        ("Event ID", event.id), ("Listing", position.listing), ("Market", position.market),
        ("Observed trade", f"{triggered['currency']} {triggered['price']}"),
        ("Active protective level", f"{triggered['currency']} {triggered['level']}"),
        ("Distance to exit (%)", triggered["distance_percent"]),
        ("Trigger exchange time (UTC)", triggered["observed_at"]),
        ("Feed", triggered["feed"]), ("Source entitlement receipt", triggered["source_receipt"]),
        ("Level revision", str(triggered["level_revision"])),
    )
    url = "https://cred-x.in/console/" + ("zerodha" if position.market == "india" else "indmoney-us") + "#exit-scans"
    body = "At risk — urgent manual exit review. A qualified observed trade reached or crossed the saved protective level. No broker order was placed.\n"
    if triggered["feed"] == "alpaca-iex-trade":
        body += "IEX venue observation only; not consolidated market coverage.\n"
    body += "\n".join(f"{label}: {value}" for label, value in values) + "\n" + url
    msg = EmailMessage()
    msg["Subject"] = f"Cred-X urgent risk review: {position.listing}"
    msg["From"], msg["To"], msg["Message-ID"] = sender, recipient, message_id
    msg.set_content(body)
    msg.add_alternative("<p>" + escape(body).replace("\n", "<br>") + "</p>", subtype="html")
    return msg


def send_private_smtp(msg, *, host, port, username, password):
    """Strict TLS. Only errors known to precede DATA can automatically retry.

    SMTP acceptance is not mailbox delivery. A timeout or disconnect during
    send_message is ambiguous, even if the provider has accepted the message.
    """
    if not host or port not in (465, 587) or bool(username) != bool(password):
        return Delivery("Blocked", "SMTP_NOT_QUALIFIED")
    server = None
    sending = False
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            server.ehlo()
            if not server.has_extn("STARTTLS"):
                return Delivery("Blocked", "SMTP_TLS_UNAVAILABLE")
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        if username:
            server.login(username, password)
        sending = True
        refused = server.send_message(msg)
        if refused:
            return Delivery("Failed", "SMTP_RECIPIENT_REJECTED")
        return Delivery("Accepted", "SMTP_ACCEPTED")
    except smtplib.SMTPAuthenticationError:
        return Delivery("Blocked", "SMTP_AUTHENTICATION_FAILED")
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused):
        return Delivery("Failed", "SMTP_ADDRESS_REJECTED")
    except smtplib.SMTPDataError as exc:
        # An explicit 4xx/5xx negative DATA response is not acceptance.
        return Delivery("Pending" if 400 <= exc.smtp_code < 500 else "Failed", "SMTP_DATA_REJECTED")
    except (OSError, smtplib.SMTPException):
        return Delivery("Ambiguous" if sending else "Pending",
                        "SMTP_ACCEPTANCE_UNKNOWN" if sending else "SMTP_PRE_SEND_FAILURE")
    finally:
        if server is not None:
            try:
                server.close()
            except (OSError, smtplib.SMTPException):
                pass  # Never turn known acceptance into a retry.


async def claim_one(db, *, now, owner):
    """Commit the claim before network I/O. Lease expiry is ambiguous, not retry."""
    query = select(ProtectiveMail).join(ProtectiveEvent).join(ProtectivePosition).where(
        ProtectivePosition.user_id == owner, ProtectiveMail.state == "Sending",
        ProtectiveMail.claim_until <= now).with_for_update(of=ProtectiveMail, skip_locked=True)
    for expired in (await db.scalars(query)).all():
        expired.state, expired.last_code = "Ambiguous", "SMTP_CLAIM_EXPIRED"
        expired.claim, expired.claim_until = None, None
    row = await db.scalar(select(ProtectiveMail).join(ProtectiveEvent).join(ProtectivePosition).where(
        ProtectivePosition.user_id == owner, ProtectiveMail.state == "Pending",
        ProtectiveMail.next_attempt_at <= now, ProtectiveMail.attempts < MAX_ATTEMPTS
    ).order_by(ProtectiveMail.next_attempt_at, ProtectiveMail.event_id).limit(1).with_for_update(of=ProtectiveMail, skip_locked=True))
    if row:
        row.state, row.claim, row.claim_until = "Sending", uid(), now + timedelta(minutes=2)
        row.attempts += 1
    return row


async def finish(db, *, event_id, claim, delivery: Delivery, now):
    row = await db.scalar(select(ProtectiveMail).where(ProtectiveMail.event_id == event_id).with_for_update())
    if not row or row.state != "Sending" or row.claim != claim:
        return False
    if delivery.state not in ("Pending", "Failed", "Accepted", "Ambiguous", "Blocked"):
        raise ValueError("Invalid delivery state")
    row.state, row.last_code = delivery.state, delivery.code
    row.claim, row.claim_until = None, None
    if delivery.state == "Accepted":
        row.accepted_at = now
    elif delivery.state == "Pending":
        if row.attempts >= MAX_ATTEMPTS:
            row.state = "Failed"
        else:
            row.next_attempt_at = now + timedelta(seconds=RETRY_DELAYS[row.attempts - 1])
    return True


async def dispatch_one(session_factory, *, owner, approved_recipient, sender, transport, now):
    """One approved owner/mailbox only. No dispatch by public route.

    Existing SMTP configuration is used only by a separately admitted worker.
    Check verified owner email again before transport; changed/unverified
    recipient remains blocked. No arbitrary recipient argument enters from UI.
    """
    from app.infrastructure.database.base import Base
    users = Base.metadata.tables["users"]
    async with session_factory() as db:
        user = (await db.execute(select(users.c.email, users.c.is_verified, users.c.is_active)
                                 .where(users.c.id == owner))).first()
        if not user or not user.is_verified or not user.is_active or user.email != approved_recipient:
            return "Recipient not verified or not approved"
        row = await claim_one(db, now=now, owner=owner)
        if row is None:
            await db.commit()
            return "No due email"
        event = await db.get(ProtectiveEvent, row.event_id)
        position = await db.get(ProtectivePosition, event.position_id)
        token, event_id = row.claim, event.id
        message = message_for(event, position, approved_recipient, sender, row.message_id)
        await db.commit()
    # A crash here will cause the claim to be marked ambiguous, never resent.
    try:
        import asyncio
        result = await asyncio.to_thread(transport, message)
    except Exception:
        result = Delivery("Ambiguous", "SMTP_TRANSPORT_OUTCOME_UNKNOWN")
    from datetime import UTC, datetime
    async with session_factory() as db:
        await finish(db, event_id=event_id, claim=token, delivery=result, now=datetime.now(UTC))
        await db.commit()
    return result.state
