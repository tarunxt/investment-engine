"""Independent worker entry points. Both opt-ins default false.

Existing recovery containment deliberately denies these named tasks. Nothing
in this module changes egress, broker controls, recovery relays or paid jobs.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import logging

from sqlalchemy import and_, select

from app.core.config import settings
from app.core.recovery import recovery_mode
from app.infrastructure.messaging.celery_app import celery
from .protective_contract import Membership, QualifiedPolicy
from .protective_math import Calibration
from .protective_research import exact_membership_units
from .protective_models import ProtectiveLevelRevision, ProtectivePosition
from .protective_monitor import Target, run_cycle
from .protective_runtime import mark_unverified, uid, utc
from .protective_sources import SessionReceipt

log = logging.getLogger(__name__)


def target_from_level(pos, level):
    admission = level.evidence.get("runtime_admission")
    if not admission:
        return None
    try:
        d = datetime.fromisoformat
        if admission["owner"] != pos.user_id or admission["capture_key"] != pos.capture_key:
            return None
        m = Membership(pos.user_id, pos.market, pos.listing, pos.identity, pos.lifecycle, pos.currency,
                       pos.denomination, Decimal(admission["units"]), pos.capture_key,
                       d(admission["captured_at"]), d(admission["membership_until"]), admission["membership_receipt"])
        p = QualifiedPolicy(pos.user_id, pos.market,
            Calibration(level.policy_revision, Decimal(admission["multiplier"]), admission["minimum_ticks"],
                        Decimal(admission["maximum_buffer_fraction"])),
            level.evidence["validation_receipt"], level.evidence["entitlement_receipt"],
            admission["feed"], d(admission["valid_from"]), d(admission["valid_until"]),
            timedelta(seconds=admission["max_age_seconds"]), Decimal(admission["near_fraction"]))
        session = SessionReceipt(pos.market, pos.listing.split(":", 1)[0], d(admission["session_open"]),
            d(admission["session_close"]), admission["calendar_receipt"], d(admission["calendar_known_at"]), True)
        return Target(m, p, session, tuple(admission["eligible_iex_conditions"]))
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


async def admitted_targets(db, now):
    from .risk_service import CAPTURE_MODELS, capture_key, valid_capture
    from .exit_read import saved_roster
    rows = (await db.execute(select(ProtectivePosition, ProtectiveLevelRevision).join(
        ProtectiveLevelRevision, and_(ProtectiveLevelRevision.position_id == ProtectivePosition.id,
                                    ProtectiveLevelRevision.revision == ProtectivePosition.active_revision)).where(
        ProtectivePosition.closed_at.is_(None), ProtectivePosition.membership_until > now
    ).order_by(ProtectivePosition.user_id, ProtectivePosition.market, ProtectivePosition.id).limit(201))).all()
    if len(rows) > 200:
        log.error("Protective target capacity exceeded; no partial roster treated as complete")
        return []
    captures = {}
    rosters = {}
    targets = []
    for pos, level in rows:
        target = target_from_level(pos, level)
        if not target or not target.policy.valid(target.membership, now) or not target.session.valid(target.membership, now):
            continue
        key = pos.user_id, pos.market
        if key not in captures:
            model = CAPTURE_MODELS[pos.market]
            captures[key] = await db.scalar(select(model).where(model.user_id == pos.user_id)
                .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
        current = captures[key]
        # No quote on an outdated or replaced membership receipt. This is
        # independent of a rebalance, but does require trusted broker captures.
        if (current is None or not valid_capture(current, pos.market)
                or capture_key(current, pos.market) != pos.capture_key
                or utc(current.captured_at) != utc(pos.captured_at)):
            await mark_unverified(db, target.membership, now, "Current saved membership capture requires renewal")
            continue
        if key not in rosters:
            holdings, gaps, _ = await saved_roster(db, pos.user_id, pos.market, current)
            rosters[key] = holdings, gaps
        holdings, gaps = rosters[key]
        if not exact_membership_units(holdings, gaps, target.membership):
            log.warning("Protective membership rejected for stored position %s: listing, identity or units differ",
                        pos.id)
            await mark_unverified(db, target.membership, now, "Current saved listing, identity or units require reconciliation")
            continue
        targets.append(target)
    return targets


async def check_once():
    if not settings.protective_monitor_enabled or recovery_mode():
        return {"status": "Blocked", "reason": "Independent worker admission disabled"}
    import app.models  # noqa: F401
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from app.domains.zerodha.upstox_quote_guard import RELEASE, redis_client
    token = uid()
    acquired = False
    try:
        # Single cycle reservation across worker processes; no queued backlog.
        async with redis_client() as redis:
            acquired = bool(await redis.set("protective:cycle:v1:lock", token, nx=True, ex=55))
        if not acquired:
            return {"status": "Busy"}
        async with AsyncSessionLocal() as db:
            targets = await admitted_targets(db, datetime.now(UTC))
            await db.commit()
        return await run_cycle(AsyncSessionLocal, targets, allowed=True)
    finally:
        if acquired:
            try:
                async with redis_client() as redis:
                    await redis.eval(RELEASE, 1, "protective:cycle:v1:lock", token)
            except Exception:
                log.warning("Protective cycle lease release deferred to TTL")
        await async_engine.dispose()


async def mail_once():
    if (not settings.protective_mail_enabled or recovery_mode() or not settings.protective_mail_owner_id
            or not settings.protective_mail_recipient):
        return "Blocked: private recipient/worker admission disabled"
    import app.models  # noqa: F401
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from .protective_mail import dispatch_one, send_private_smtp
    from functools import partial
    transport = partial(send_private_smtp, host=settings.smtp_host, port=settings.smtp_port,
                        username=settings.smtp_user, password=settings.smtp_password)
    try:
        return await dispatch_one(AsyncSessionLocal, owner=settings.protective_mail_owner_id,
            approved_recipient=settings.protective_mail_recipient, sender=settings.smtp_from_email,
            transport=transport, now=datetime.now(UTC))
    finally:
        await async_engine.dispose()


@celery.task(name="app.domains.portfolio_events.protective_tasks.check", soft_time_limit=45,
             time_limit=50, ignore_result=True)
def check():
    return asyncio.run(check_once())


@celery.task(name="app.domains.portfolio_events.protective_tasks.mail", soft_time_limit=80,
             time_limit=90, ignore_result=True)
def mail():
    return asyncio.run(mail_once())
