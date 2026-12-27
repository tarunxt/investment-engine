"""Shared stored projection for both consoles, basket versions and inbox.

Unresolved incidents survive a new rebalance, missing membership and feed loss.
A missing/stale/limited price cannot turn an unresolved incident into green.
"""
from datetime import UTC, datetime
from math import isfinite

from sqlalchemy import and_, or_, select

from .protective_models import (ProtectiveEvent, ProtectiveEventUpdate, ProtectiveLevelRevision,
                                ProtectiveMail, ProtectivePosition)
from .protective_runtime import utc
from .protective_readiness import observation_blocker, summarize
from app.core.config import settings
from app.core.recovery import recovery_mode


def stamp(value):
    return utc(value).isoformat() if value else None


def event_row(evt, pos, mail):
    return {"id": evt.id, "market": pos.market, "listing": pos.listing, "identity": pos.identity,
            "track": evt.track, "severity": "Urgent review", "state": evt.state,
            "created_at": stamp(evt.created_at), "trigger_at": stamp(evt.trigger_at),
            "acknowledged_at": stamp(evt.acknowledged_at), "resolved_at": stamp(evt.resolved_at),
            "resolution_reason": evt.resolution_reason, "updated_at": stamp(evt.updated_at), "trigger": evt.trigger,
            "email_status": mail.state if mail else "Unavailable",
            "email_code": mail.last_code if mail else None, "email_attempts": mail.attempts if mail else 0,
            "email_accepted_at": stamp(mail.accepted_at) if mail else None}


async def add_technical_runtime(db, *, owner, market, projection, now=None):
    now = now or datetime.now(UTC)
    enabled, contained = settings.protective_monitor_enabled, recovery_mode()
    current_levels = observations = 0
    q = select(ProtectiveEvent, ProtectivePosition, ProtectiveMail).select_from(ProtectiveEvent).join(
        ProtectivePosition, ProtectivePosition.id == ProtectiveEvent.position_id).outerjoin(
        ProtectiveMail, ProtectiveMail.event_id == ProtectiveEvent.id).where(
        ProtectivePosition.user_id == owner, ProtectivePosition.market == market)
    active = (await db.execute(q.where(ProtectiveEvent.resolved_at.is_(None)).order_by(
        ProtectiveEvent.created_at.desc(), ProtectiveEvent.id))).all()
    history = (await db.execute(q.where(ProtectiveEvent.resolved_at.is_not(None)).order_by(
        ProtectiveEvent.created_at.desc(), ProtectiveEvent.id).limit(50))).all()
    events = [event_row(*row) for row in active + history]
    # Unresolved is independent from acknowledgement and recovered quote status.
    if events:
        ids = [evt["id"] for evt in events]
        updates = (await db.scalars(select(ProtectiveEventUpdate).where(
            ProtectiveEventUpdate.event_id.in_(ids)).order_by(ProtectiveEventUpdate.created_at.desc()).limit(201))).all()
        by_event = {}
        for item in updates[:200]:
            by_event.setdefault(item.event_id, []).append({"kind": item.kind, "at": stamp(item.created_at), "evidence": item.evidence})
        for event in events:
            event["history"] = by_event.get(event["id"], [])
        projection["event_history_truncated"] = len(updates) > 200
    projection["events"] = events
    projection["active_events"] = len(active)
    projection["unread_events"] = sum(evt.acknowledged_at is None for evt, _, _ in active)
    projection["notifications_status"] = "Stored ledger; producer not qualified"
    projection["urgent_count"] = projection["unread_events"] if active else None
    projection["notification_history_limit"] = 50
    projection["technical"]["ledger"] = "Persistent review ledger available; no inferred policy or feed activation."
    projection["technical"]["observed_at"] = now.isoformat()
    if not projection["capture_valid"]:
        summarize(projection, monitor_enabled=enabled, contained=contained, current_levels=0, observations=0)
        return projection
    positions = (await db.execute(select(ProtectivePosition, ProtectiveLevelRevision).join(
        ProtectiveLevelRevision, and_(ProtectiveLevelRevision.position_id == ProtectivePosition.id,
                                    ProtectiveLevelRevision.revision == ProtectivePosition.active_revision)).where(
        ProtectivePosition.user_id == owner, ProtectivePosition.market == market,
        ProtectivePosition.closed_at.is_(None)))).all()
    lineage = (await db.scalars(select(ProtectiveLevelRevision).join(
        ProtectivePosition, ProtectivePosition.id == ProtectiveLevelRevision.position_id).where(
        ProtectivePosition.user_id == owner, ProtectivePosition.market == market,
        ProtectivePosition.closed_at.is_(None),
        or_(ProtectiveLevelRevision.revision == 1,
            ProtectiveLevelRevision.revision == ProtectivePosition.active_revision - 1)))).all() if positions else []
    revisions = {(rev.position_id, rev.revision): rev for rev in lineage}
    by_key = {}
    for pos, level in positions:
        by_key.setdefault((pos.listing, pos.identity), []).append((pos, level))
    for row in projection["rows"]:
        key = (row["listing"], row["identity"])
        incidents = [evt for evt in events if evt["resolved_at"] is None and
                     (evt["listing"], evt["identity"]) == key]
        if incidents:
            row["risk_exit_status"] = "Urgent Exit Review"
            row["events"] = incidents
        matches = by_key.get(key, [])
        # Exact current capture only; an old stop is not assigned to a new lot
        # lifecycle until a trusted membership adapter has reconciled it.
        if len(matches) != 1:
            row["technical_reason"] = ("Conflicting stored lifecycles require review" if matches else
                                       "No exact current reviewed active level" if row.get("identity") else
                                       row.get("identity_reason") or "Listing identity unverified")
            continue
        pos, level = matches[0]
        if pos.capture_key != projection["capture_key"] or stamp(pos.captured_at) != projection["captured_at"]:
            row["technical_reason"] = "Stored level belongs to a prior holding capture; review continuity before renewal"
            continue
        current_levels += 1
        row["active_level"] = float(level.level)
        row["active_level_revision"] = level.revision
        initial = revisions.get((pos.id, 1))
        previous = revisions.get((pos.id, level.revision - 1))
        row["initial_level"] = float(initial.level) if initial else None
        row["previous_level"] = float(previous.level) if previous else None
        row["previous_level_revision"] = previous.revision if previous else None
        row["previous_level_effective_at"] = stamp(previous.effective_at) if previous else None
        row["level_evidence"] = level.evidence
        row["level_effective_at"] = stamp(level.effective_at)
        row["last_checked_at"] = stamp(pos.last_checked_at)
        row["quote_at"] = stamp(pos.last_observed_at)
        # The stored trade price is updated only after runtime qualification.
        # Retain it for this exact matched capture/lifecycle even after expiry;
        # do not copy it into the fresh LTP or distance fields.
        try:
            historical_price = float(pos.last_price)
            if pos.last_trade_key and pos.last_observed_at and isfinite(historical_price) and historical_price > 0:
                row["last_verified_ltp"] = historical_price
        except (TypeError, ValueError, OverflowError):
            pass
        reason = observation_blocker(pos, level, row, now, monitor_enabled=enabled, contained=contained)
        row["technical_reason"] = reason or pos.check_reason
        if reason is None:
            row["verified_ltp"] = float(pos.last_price)
            row["distance_percent"] = float(pos.last_distance)
            row["technical_status"] = pos.status
            observations += 1
        else:
            row["technical_status"] = "Evidence Pending"
            row["verified_ltp"] = row["distance_percent"] = None
    summarize(projection, monitor_enabled=enabled, contained=contained,
              current_levels=current_levels, observations=observations)
    return projection
