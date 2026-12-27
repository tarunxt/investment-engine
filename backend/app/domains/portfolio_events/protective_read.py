"""Shared stored projection for both consoles, basket versions and inbox.

Unresolved incidents survive a new rebalance, missing membership and feed loss.
A missing/stale/limited price cannot turn an unresolved incident into green.
"""
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select

from .protective_models import (ProtectiveEvent, ProtectiveEventUpdate, ProtectiveLevelRevision,
                                ProtectiveMail, ProtectivePosition)
from .protective_runtime import utc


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


def monitor_gate_state():
    """Configuration is not worker health; default/off/recovery is never live."""
    from app.core.config import settings
    from app.core.recovery import recovery_mode

    blockers = []
    if recovery_mode():
        blockers.append("Analysis-only recovery blocks the independent technical worker.")
    if settings.protective_monitor_enabled is not True:
        blockers.append("Technical monitor feature is disabled.")
    return blockers


async def add_technical_runtime(db, *, owner, market, projection, now=None):
    now = now or datetime.now(UTC)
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
    gate_blockers = monitor_gate_state()
    track = projection["technical"]
    track.update(ledger="Persistent review ledger available; no inferred policy or feed activation.",
                 admission_blockers=list(gate_blockers), exact_current_levels=0,
                 fresh_observations=0)
    if not projection["capture_valid"]:
        track["admission_blockers"].append("No valid current saved holdings capture.")
        track["blocker"] = " ".join(track["admission_blockers"])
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
            continue
        pos, level = matches[0]
        if pos.capture_key != projection["capture_key"] or stamp(pos.captured_at) != projection["captured_at"]:
            continue
        track["exact_current_levels"] += 1
        row["active_level"] = float(level.level)
        row["active_level_revision"] = level.revision
        initial = revisions.get((pos.id, 1))
        previous = revisions.get((pos.id, level.revision - 1))
        row["initial_level"] = float(initial.level) if initial else None
        row["previous_level"] = float(previous.level) if previous else None
        row["level_evidence"] = level.evidence
        row["level_effective_at"] = stamp(level.effective_at)
        row["last_checked_at"] = stamp(pos.last_checked_at)
        row["quote_at"] = stamp(pos.last_observed_at)
        row["technical_reason"] = pos.check_reason
        if gate_blockers:
            # Cached observations can survive a worker stop or a mode switch.
            # Keep level/incident history, but never call a cached quote live.
            row["technical_status"] = "Evidence Pending"
            row["technical_reason"] = " ".join(gate_blockers)
            row["verified_ltp"] = None
            row["distance_percent"] = None
        elif (pos.last_valid_until and now < utc(pos.last_valid_until) and now < utc(pos.membership_until)
              and pos.last_price is not None and pos.last_distance is not None):
            row["verified_ltp"] = float(pos.last_price)
            row["distance_percent"] = float(pos.last_distance)
            row["technical_status"] = pos.status
            track["fresh_observations"] += 1
        else:
            row["technical_status"] = "Evidence Pending"
    expected = projection.get("expected_holdings", len(projection["rows"]))
    if track["exact_current_levels"] < expected:
        track["admission_blockers"].append(
            f"Exact current-capture level records: {track['exact_current_levels']}/{expected}; "
            "reviewed stop selection, membership and policy qualification still required for uncovered holdings.")
    # A configuration flag or one saved observation is not verified ongoing
    # worker health, portfolio-wide coverage, session admission or delivery.
    track["admission_blockers"].append("Continuous worker/feed health has not been independently verified.")
    track["blocker"] = " ".join(track["admission_blockers"])
    return projection
