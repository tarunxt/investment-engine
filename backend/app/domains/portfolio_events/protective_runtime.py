"""Transactional level and incident lifecycle. Called by trusted server adapters only.

No public request accepts a price, calibration, membership, or feed attestation.
Caller owns the transaction; a breach and its one initial email commit together.
"""
from datetime import UTC
import hashlib
from uuid import uuid4

from sqlalchemy import select

from .protective_contract import Membership, QualifiedPolicy, TradeReceipt, plan_from_shadow
from .protective_math import Quote, aware, evaluate_quote, positive
from .protective_models import (ProtectiveEvent, ProtectiveEventUpdate, ProtectiveLevelRevision,
                                ProtectiveMail, ProtectivePosition)


def uid():
    return str(uuid4())


def utc(stamp):
    # Aware in production; SQLite test backend round-trips a naive UTC column.
    return stamp if aware(stamp) else stamp.replace(tzinfo=UTC)


def scope(m: Membership):
    return (ProtectivePosition.user_id == m.owner, ProtectivePosition.market == m.market,
            ProtectivePosition.listing == m.listing, ProtectivePosition.identity == m.identity)


async def position_for(db, membership, *, lock=True):
    query = select(ProtectivePosition).where(*scope(membership),
                                             ProtectivePosition.lifecycle == membership.lifecycle)
    return await db.scalar(query.with_for_update() if lock else query)


async def active_level(db, pos):
    return await db.scalar(select(ProtectiveLevelRevision).where(
        ProtectiveLevelRevision.position_id == pos.id, ProtectiveLevelRevision.revision == pos.active_revision))


def admission_payload(membership, policy, session, now, eligible_iex_conditions):
    if (session.market != membership.market or session.listing_venue != membership.listing.split(":", 1)[0]
            or not session.receipt or session.regular is not True
            or not all(map(aware, (session.opens, session.closes, session.known_at)))
            or not session.known_at <= now < session.closes
            or session.opens >= session.closes):
        raise ValueError("Verified session admission required")
    return {
        "owner": membership.owner, "membership_receipt": membership.evidence_receipt,
        "units": str(membership.units), "capture_key": membership.capture_key,
        "captured_at": membership.captured_at.isoformat(),
        "membership_until": membership.valid_until.isoformat(),
        "feed": policy.feed, "valid_from": policy.valid_from.isoformat(), "valid_until": policy.valid_until.isoformat(),
        "max_age_seconds": policy.maximum_age.total_seconds(), "near_fraction": str(policy.near_fraction),
        "multiplier": str(policy.calibration.multiplier), "minimum_ticks": policy.calibration.minimum_buffer_ticks,
        "maximum_buffer_fraction": str(policy.calibration.maximum_buffer_fraction),
        "session_open": session.opens.isoformat(), "session_close": session.closes.isoformat(),
        "calendar_receipt": session.receipt, "calendar_known_at": session.known_at.isoformat(),
        "eligible_iex_conditions": list(eligible_iex_conditions),
    }

async def activate(db, *, membership, policy, proposals, selected_card, input_revision,
                   shadow_receipt, tick, baseline_kind, selection_reason, now, session=None, eligible_iex_conditions=()):
    """Persist a calibrated reviewed level. No unqualified/uncalibrated default.

    Reuse an equal/lower level; do not loosen because the candidate changed.
    A denomination or lifecycle change fails closed until separately reviewed.
    """
    value, evidence = plan_from_shadow(membership=membership, policy=policy, proposals=proposals,
        card=selected_card, input_revision=input_revision, receipt=shadow_receipt, tick=tick,
        baseline_kind=baseline_kind, selection_reason=selection_reason, now=now)
    # The schedule may read only an exact, reviewed membership and session
    # admission attached to this immutable level. No automatic calendar,
    # corporate-action, lifecycle or entitlement certification.
    if session is None:
        raise ValueError("Verified session admission required for active level")
    evidence["runtime_admission"] = admission_payload(membership, policy, session, now, eligible_iex_conditions)
    # Serialize both initial and subsequent activation for this owner in Postgres.
    # The users table is part of the application's base metadata.
    from app.infrastructure.database.base import Base
    users = Base.metadata.tables["users"]
    if await db.scalar(select(users.c.id).where(users.c.id == membership.owner).with_for_update()) is None:
        raise ValueError("Owner unavailable")
    pos = await position_for(db, membership)
    current = (await db.scalars(select(ProtectivePosition).where(
        *scope(membership), ProtectivePosition.closed_at.is_(None)).with_for_update())).all()
    if any(row.lifecycle != membership.lifecycle for row in current):
        raise ValueError("Previous lifecycle requires verified reconciliation")
    if not pos:
        pos = ProtectivePosition(id=uid(), user_id=membership.owner, market=membership.market,
            listing=membership.listing, identity=membership.identity, lifecycle=membership.lifecycle,
            currency=membership.currency, denomination=membership.denomination,
            capture_key=membership.capture_key, captured_at=membership.captured_at,
            membership_until=membership.valid_until, active_revision=0, status="Evidence Pending")
        db.add(pos)
        await db.flush()
    if pos.closed_at or pos.denomination != membership.denomination or pos.currency != membership.currency:
        raise ValueError("Closed lifecycle or corporate action requires reviewed adjustment")
    prev = await active_level(db, pos)
    if prev and utc(prev.effective_at) > now:
        raise ValueError("Cannot backdate level")
    if prev and positive(prev.level) > value:
        # A weaker scorecard cannot loosen the stop or implicitly renew
        # session/holding evidence. Renewal is a separate reviewed operation.
        return prev
    if prev and positive(prev.level) == value:
        # Identical reviewed evidence is idempotent. A separate new verified
        # session admission may refresh a same-level revision, never loosen it.
        if not evidence.get("runtime_admission") or prev.evidence == evidence:
            return prev
    row = ProtectiveLevelRevision(id=uid(), position_id=pos.id, revision=pos.active_revision + 1,
        prior_id=prev.id if prev else None, level=str(value), effective_at=now,
        policy_revision=policy.calibration.revision, evidence=evidence)
    db.add(row)
    pos.active_revision = row.revision
    pos.capture_key, pos.captured_at, pos.membership_until = membership.capture_key, membership.captured_at, membership.valid_until
    pos.status, pos.check_reason = "Evidence Pending", "New active level requires a fresh qualified trade"
    pos.last_valid_until = None
    await db.flush()
    return row


async def renew_runtime_admission(db, *, membership, policy, session, now,
                                  continuity_receipt, denomination_receipt, eligible_iex_conditions=()):
    """Keep the active stop unchanged when independently reviewed evidence rolls.

    This domain operation has no public endpoint and performs no provider calls.
    The caller must prove purchase/sale lifecycle continuity and unchanged
    adjusted price basis (not merely identical ticker/quantity). A new session
    is not a new technical thesis. Never promote a missing or expired policy.
    """
    if (not policy.valid(membership, now) or not all(
            isinstance(x, str) and x.strip() for x in (continuity_receipt, denomination_receipt))):
        raise ValueError("Verified continuity, denomination and current policy required")
    payload = admission_payload(membership, policy, session, now, eligible_iex_conditions)
    from app.infrastructure.database.base import Base
    users = Base.metadata.tables["users"]
    if await db.scalar(select(users.c.id).where(users.c.id == membership.owner).with_for_update()) is None:
        raise ValueError("Owner unavailable")
    pos = await position_for(db, membership)
    if (pos is None or pos.closed_at or pos.currency != membership.currency
            or pos.denomination != membership.denomination or utc(pos.captured_at) > membership.captured_at
            or (utc(pos.captured_at) == membership.captured_at and pos.capture_key != membership.capture_key)):
        raise ValueError("Unverified or replaced holding lifecycle/capture")
    prev = await active_level(db, pos)
    if (prev is None or utc(prev.effective_at) > now
            or prev.policy_revision != policy.calibration.revision
            or prev.evidence.get("validation_receipt") != policy.validation_receipt
            or prev.evidence.get("entitlement_receipt") != policy.entitlement_receipt
            or not prev.evidence.get("runtime_admission")):
        raise ValueError("Qualified existing active stop and matching policy required")
    prior = prev.evidence["runtime_admission"]
    # Avoid broadening feed policy, duration or calibration during renewal.
    for key in ("feed", "valid_from", "valid_until", "max_age_seconds", "near_fraction",
                "multiplier", "minimum_ticks", "maximum_buffer_fraction", "eligible_iex_conditions"):
        if prior.get(key) != payload[key]:
            raise ValueError("Policy or source change requires separately reviewed activation")
    from datetime import datetime
    old_open = datetime.fromisoformat(prior["session_open"])
    old_known = datetime.fromisoformat(prior["calendar_known_at"])
    if session.opens < old_open or session.known_at < old_known:
        raise ValueError("Older session/calendar cannot replace admitted evidence")
    evidence = {**prev.evidence, "runtime_admission": payload,
                "admission_renewal": {"continuity_receipt": continuity_receipt,
                                     "denomination_receipt": denomination_receipt}}
    if prev.evidence == evidence:
        return prev
    row = ProtectiveLevelRevision(id=uid(), position_id=pos.id, revision=pos.active_revision + 1,
        prior_id=prev.id, level=prev.level, effective_at=now,
        policy_revision=prev.policy_revision, evidence=evidence)
    db.add(row)
    pos.active_revision = row.revision
    pos.capture_key, pos.captured_at, pos.membership_until = membership.capture_key, membership.captured_at, membership.valid_until
    pos.status, pos.check_reason = "Evidence Pending", "Renewed membership/session; fresh qualified trade required"
    pos.last_valid_until = None
    await db.flush()
    return row


def matches_runtime_admission(level, membership, policy, receipt):
    """A caller cannot bypass a stored owner/capture/session admission."""
    admission = level.evidence.get("runtime_admission")
    if not admission:
        # Historical domain-only levels cannot create an urgent incident.
        return False
    try:
        from datetime import datetime
        return (
            admission["owner"] == membership.owner
            and admission["capture_key"] == membership.capture_key
            and datetime.fromisoformat(admission["captured_at"]) == membership.captured_at
            and datetime.fromisoformat(admission["membership_until"]) == membership.valid_until
            and admission["membership_receipt"] == membership.evidence_receipt
            and positive(admission["units"]) == positive(membership.units)
            and admission["feed"] == policy.feed
            and datetime.fromisoformat(admission["valid_from"]) == policy.valid_from
            and datetime.fromisoformat(admission["valid_until"]) == policy.valid_until
            and admission["max_age_seconds"] == policy.maximum_age.total_seconds()
            and admission["near_fraction"] == str(policy.near_fraction)
            and admission["multiplier"] == str(policy.calibration.multiplier)
            and admission["minimum_ticks"] == policy.calibration.minimum_buffer_ticks
            and admission["maximum_buffer_fraction"] == str(policy.calibration.maximum_buffer_fraction)
            and admission["calendar_receipt"] == receipt.calendar_receipt
            and datetime.fromisoformat(admission["session_open"]) == receipt.session_open
            and datetime.fromisoformat(admission["session_close"]) == receipt.session_close
        )
    except (KeyError, ValueError, TypeError, ArithmeticError):
        return False


async def open_event(db, pos):
    rows = (await db.scalars(select(ProtectiveEvent).where(
        ProtectiveEvent.position_id == pos.id, ProtectiveEvent.track == "technical",
        ProtectiveEvent.resolved_at.is_(None)).with_for_update())).all()
    if len(rows) > 1:
        raise RuntimeError("Conflicting unresolved protective incidents")
    return rows[0] if rows else None


def append_update(db, event, key, kind, now, evidence):
    db.add(ProtectiveEventUpdate(id=uid(), event_id=event.id, source_key=key, kind=kind,
                                created_at=now, evidence=evidence))
    event.updated_at = now


async def mark_unverified(db, membership, now, reason):
    pos = await position_for(db, membership)
    if pos and not pos.closed_at and (not pos.last_checked_at or utc(pos.last_checked_at) <= now):
        pos.status, pos.check_reason, pos.last_checked_at = "Unverified", reason, now
        pos.last_valid_until = None


async def evaluate_trade(db, *, membership: Membership, policy: QualifiedPolicy,
                         receipt: TradeReceipt, now):
    """Evaluate a qualified regular-session trade independent of rebalance/FIFO.

    Repeated or corrected snapshots cannot emit another initial alert. A
    recovery retains the unresolved event. Every persisted initial trigger
    comes with one transactional outbox row; no SMTP runs in this transaction.
    """
    pos = await position_for(db, membership)
    if pos is None or pos.closed_at:
        return None
    if pos.last_checked_at and utc(pos.last_checked_at) > now:
        return None
    level = await active_level(db, pos)
    pos.last_checked_at = now
    if (not policy.valid(membership, now) or level is None
            or level.policy_revision != policy.calibration.revision
            or level.evidence.get("validation_receipt") != policy.validation_receipt
            or level.evidence.get("entitlement_receipt") != policy.entitlement_receipt
            or not matches_runtime_admission(level, membership, policy, receipt)
            or pos.denomination != membership.denomination
            or pos.currency != membership.currency
            or pos.capture_key != membership.capture_key
            or utc(pos.captured_at) != membership.captured_at
            or utc(pos.membership_until) != membership.valid_until
            or not all(map(aware, (receipt.observed_at, receipt.received_at, receipt.session_open, receipt.session_close)))
            or receipt.observed_at < utc(level.effective_at)
            or receipt.identity != membership.identity or receipt.denomination != membership.denomination
            or receipt.feed != policy.feed or receipt.source_receipt != policy.entitlement_receipt
            or not receipt.trade_id or not receipt.calendar_receipt or receipt.condition_eligible is not True):
        pos.status, pos.check_reason = "Unverified", "Membership, level, feed, denomination or calendar evidence unavailable"
        pos.last_valid_until = None
        return None
    result = evaluate_quote(quote=Quote(receipt.listing, receipt.currency, receipt.price, receipt.observed_at,
        receipt.received_at, receipt.condition_eligible), listing=membership.listing, currency=membership.currency,
        level=level.level, now=now, session_open=receipt.session_open, session_close=receipt.session_close,
        maximum_age=policy.maximum_age, near_fraction=policy.near_fraction)
    if result.status in ("Unverified", "Outside session"):
        pos.status, pos.check_reason = result.status, "No fresh eligible regular-session trade"
        pos.last_valid_until = None
        return None
    if pos.last_observed_at and receipt.observed_at <= utc(pos.last_observed_at):
        if (receipt.observed_at == utc(pos.last_observed_at) and receipt.trade_id == pos.last_trade_key
                and positive(receipt.price) == positive(pos.last_price)):
            # Exact replay does not refresh eligibility or emit another email.
            return None
        pos.status, pos.check_reason = "Unverified", "Conflicting or out-of-order trade; prior evidence retained"
        pos.last_valid_until = None
        return None
    pos.capture_key, pos.captured_at, pos.membership_until = membership.capture_key, membership.captured_at, membership.valid_until
    pos.last_observed_at, pos.last_trade_key = receipt.observed_at, receipt.trade_id
    pos.last_price, pos.last_distance = str(positive(receipt.price)), str(result.distance_percent)
    pos.last_valid_until = min(receipt.observed_at + policy.maximum_age, receipt.session_close,
                               policy.valid_until, membership.valid_until)
    pos.status, pos.check_reason = result.status, "Qualified trade against saved active level"
    if receipt.feed == "alpaca-iex-trade":
        pos.check_reason = "Observed IEX trade only; not consolidated US market coverage"
        if result.status == "Above level":
            pos.status = "Coverage limited"
    evidence = {"listing": membership.listing, "identity": membership.identity,
                "currency": membership.currency, "price": pos.last_price, "level": level.level,
                "distance_percent": pos.last_distance, "level_id": level.id, "level_revision": level.revision,
                "observed_at": receipt.observed_at.isoformat(), "received_at": receipt.received_at.isoformat(),
                "feed": receipt.feed, "source_receipt": receipt.source_receipt,
                "trade_id": receipt.trade_id, "calendar_receipt": receipt.calendar_receipt,
                "capture_key": membership.capture_key, "membership_receipt": membership.evidence_receipt,
                "session_open": receipt.session_open.isoformat(), "session_close": receipt.session_close.isoformat()}
    event = await open_event(db, pos)
    source_key = hashlib.sha256(f"{receipt.feed}:{receipt.observed_at.isoformat()}:{receipt.trade_id}".encode()).hexdigest()
    if result.status == "Breach":
        if event is None and pos.breach_latched:
            # The owner explicitly resolved this episode while price was below
            # the stop. Repeated below-level quotes must not reopen/spam it.
            # A later verified recovery rearms the initial breach.
            return None
        pos.breach_latched = True
        if event is None:
            event = ProtectiveEvent(id=uid(), position_id=pos.id, level_id=level.id,
                track="technical", created_at=now, trigger_at=receipt.observed_at,
                trigger=evidence, state="Active", updated_at=now)
            db.add(event)
            await db.flush()
            append_update(db, event, source_key, "Initial breach", now, evidence)
            db.add(ProtectiveMail(event_id=event.id, message_id=f"<protective-{event.id}@cred-x.in>",
                state="Pending", attempts=0, next_attempt_at=now))
        elif event.state == "Recovered":
            event.state = "Active"
            append_update(db, event, source_key, "Rebreach", now, evidence)
    else:
        pos.breach_latched = False
        if event is not None and event.state != "Recovered":
            event.state = "Recovered"
            append_update(db, event, source_key, "Recovery observed", now, evidence)
    return event


async def owner_event(db, owner, market, event_id):
    # Join/lock the position first, same ordering as quote evaluation.
    pos = await db.scalar(select(ProtectivePosition).join(
        ProtectiveEvent, ProtectiveEvent.position_id == ProtectivePosition.id).where(
        ProtectivePosition.user_id == owner, ProtectivePosition.market == market,
        ProtectiveEvent.id == event_id).with_for_update(of=ProtectivePosition))
    if pos is None:
        return None
    return await db.scalar(select(ProtectiveEvent).where(
        ProtectiveEvent.id == event_id, ProtectiveEvent.position_id == pos.id).with_for_update())


async def acknowledge(db, *, owner, market, event_id, now):
    event = await owner_event(db, owner, market, event_id)
    if event and event.acknowledged_at is None:
        event.acknowledged_at = now
        append_update(db, event, "owner-ack", "Acknowledged", now, {"manual_review_only": True})
    return event


async def resolve(db, *, owner, market, event_id, reason, now):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
        raise ValueError("Documented user decision required")
    event = await owner_event(db, owner, market, event_id)
    if event and event.resolved_at is None:
        event.resolved_at, event.resolution_reason, event.state = now, reason.strip(), "Resolved"
        append_update(db, event, "owner-resolution", "Resolved", now,
                      {"reason": reason.strip(), "manual_review_only": True})
    return event

