"""Authenticated projections shared by Stage 3, Exit Scans and both baskets."""

from datetime import UTC, datetime
import logging

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.domains.scorecards import storage
from app.domains.scorecards.market_archive import utc_stamp

from . import native_threat as relay
from . import native_threat_news as news
from .native_threat_model import NativeThreatRequest as Request

log = logging.getLogger(__name__)
LABELS = {"queued": "Queued", "running": "Running", "awaiting_publication": "Awaiting Publication", "completed": "Completed",
          "partial": "Partial", "unverified": "Unverified", "failed": "Failed",
          "superseded": "Superseded", "blocked": "Blocked"}


async def stage3_status(db, owner, market, sequence, *, include_rows=False, request_id=None):
    if problem := relay.admission(owner):
        return {"status": "blocked", "detail": problem, "sequence": sequence}
    portfolio = "india" if market == "india" else "indmoney_us"
    parent = await db.scalar(select(storage.Workflow).where(storage.Workflow.user_id == owner,
        storage.Workflow.portfolio == portfolio, storage.Workflow.sequence == sequence))
    if parent is None:
        return {"status": "waiting", "detail": "Awaiting verified Stage 2.", "sequence": sequence}
    try:
        async with db.begin_nested():
            query = select(Request).where(Request.user_id == owner, Request.market == market, Request.workflow_id == parent.id)
            if request_id:
                query = query.where(Request.id == str(request_id))
            request = await db.scalar(query.order_by(Request.revision_id.desc(), Request.expires_at.desc()).limit(1))
            if request:
                now = datetime.now(UTC)
                receipt = relay.receipt(request, now)
                if parent.status == "cancelled" and not request.published_at:
                    return {**receipt, "status": "superseded", "detail": "The workflow was cancelled."}
                if include_rows and request.published_at:
                    receipt["rows"] = (request.result or {}).get("rows", [])
                return receipt
            has_revision = await db.scalar(select(storage.Stage.id).where(storage.Stage.workflow_id == parent.id,
                storage.of_kind("revision")).limit(1))
    except SQLAlchemyError:
        log.exception("Native Threat Analysis status unavailable for workflow %s", parent.id)
        return {"status": "failed", "detail": "The native request ledger is unavailable.", "sequence": sequence}
    if has_revision or request_id:
        return {"status": "unverified", "detail": "No native request receipt exists for this saved workflow.", "sequence": sequence}
    return {"status": "waiting", "detail": "Awaiting verified Stage 2.", "sequence": sequence}


def periodic_summary(current, recent, fingerprint, now, next_check):
    """Display-only projection from the existing bounded, owner/market-scoped ledger reads.

    Never use Stage 3 as a periodic scan, or copy the last report's coverage into
    a running request. A publication from an older capture is historical only.
    """
    newest = next((request for request in current if request.trigger == "periodic"), None)
    published = max((request for request in recent
                     if request.trigger == "periodic" and (request.status in {"completed", "partial"}
                         or (request.status == "unverified" and (request.result or {}).get("assessment_type") == news.LABEL))
                     and request.published_at and request.result_digest
                     and utc_stamp(request.published_at) <= now),
                    key=lambda request: utc_stamp(request.published_at), default=None)
    last = relay.receipt(published, now) if published else None
    urgent = None
    if last and last["holdings_quality"] is not None:
        urgent = sum(bool(row.get("alert")) for row in (published.result or {}).get("rows", [])
                     if row.get("held"))
    return {
        "observed_at": now.isoformat(), "next_scheduled_run": next_check.isoformat(),
        "receipt": relay.receipt(newest, now) if newest else None,
        "last_publication": last,
        "publication_matches_capture": bool(published and published.capture_digest == fingerprint),
        "publication_urgent_holdings": urgent,
        "detail": None if newest else "No periodic receipt for this exact saved capture in the bounded ledger.",
    }


async def add_native_assessment(db, owner, market, snapshot, projection):
    track = projection["threat"]
    if problem := relay.admission(owner):
        projection["threat"] = {**track, "status": "Blocked", "blocker": problem}
        return projection
    if not snapshot or not projection["capture_valid"]:
        projection["threat"] = {**track, "status": "Unverified", "blocker": "Current saved membership needs reconciliation."}
        return projection
    now = datetime.now(UTC)
    captured = utc_stamp(snapshot.captured_at)
    try:
        fingerprint = relay.capture_fingerprint(snapshot, market)
        async with db.begin_nested():
            matching = (await db.scalars(select(Request).where(Request.user_id == owner, Request.market == market,
                Request.capture_id == snapshot.id, Request.captured_at == snapshot.captured_at,
                Request.requested_at >= now - relay.SLOT - relay.REQUEST_TIME,
            ).order_by(Request.requested_at.desc(), Request.expires_at.desc(), Request.revision_id.desc()).limit(24))).all()
            recent = (await db.scalars(select(Request).where(Request.user_id == owner, Request.market == market,
                Request.published_at.is_not(None), Request.requested_at >= now - relay.LOOKBACK,
            ).order_by(Request.requested_at.desc()).limit(80))).all()
    except (SQLAlchemyError, ValueError, TypeError):
        log.exception("Current native Threat Analysis receipt unavailable for %s", market)
        projection["threat"] = {**track, "status": "Unverified", "blocker": "The native request ledger could not be read."}
        return projection

    current = [request for request in matching if request.capture_digest == fingerprint or request.status == "unverified"]
    newest = current[0] if current else None
    previous = next((item for item in current if item.result and item.status in relay.TERMINAL), None)
    next_check = relay.periodic_slot(now) + relay.SLOT
    current_receipt = relay.receipt(newest, now) if newest else None
    periodic = periodic_summary(current, recent, fingerprint, now, next_check)
    projection["threat"] = {**track, "status": LABELS[current_receipt["status"]] if newest else "Unverified",
                            "blocker": (current_receipt["detail"] if newest else None) or (
                                "No fresh publication for this exact saved capture." if not newest else None),
                            "next_scheduled_run": next_check.isoformat(), "receipt": current_receipt, "periodic": periodic}
    rows = (previous.result or {}).get("rows", []) if previous else []
    # Show the exact immutable research roster even where the separate broker
    # registry is not reconciled. Never use this read-only report to alter
    # holdings, technical protections, order eligibility or alert matching.
    if previous and previous.published_at:
        projection["threat"]["frozen_receipt"] = relay.receipt(previous, now)
        projection["threat"]["frozen_rows"] = rows
    assessments = {(row["listing"], row["identity"]): row for row in rows if row.get("held") and row.get("identity")}
    current_holdings = {(row["listing"], row["identity"]) for row in projection["rows"] if row["identity"]}
    alerts = {}
    for request in recent:
        for row in (request.result or {}).get("rows", []):
            if (row["listing"], row["identity"]) in current_holdings and (event := row.get("alert")):
                alerts.setdefault(event["id"], {**event, "market": market, "listing": row["listing"],
                    "identity": row["identity"], "recorded_at": request.published_at, "request_id": request.id})
    projection["native_threat_alerts"] = list(alerts.values())
    by_identity = {(row["listing"], row["identity"]): row for row in alerts.values()}
    assessed = 0
    membership_current = now - relay.CAPTURE_FRESHNESS <= captured <= now
    for row in projection["rows"]:
        key = (row["listing"], row["identity"])
        if membership_current and (assessment := assessments.get(key)):
            row["threat_assessment"] = {**assessment, "recorded_at": previous.published_at or previous.requested_at,
                                        "request_id": previous.id}
            if assessment.get("assessment_type") == news.LABEL:
                # Only the read-only assessment object carries the news recommendation.
                # The existing risk/eligibility projection never consumes a news score.
                assessed += assessment.get("news_status") != news.UNAVAILABLE
            else:
                row["threat_status"] = assessment["recommendation"]
                row["threat_score"] = assessment["score"]
                assessed += assessment["recommendation"] != "Unverified"
        if event := by_identity.get(key):
            row["native_threat_alert"] = event
            row["risk_exit_status"] = "Urgent Exit Review"
    projection["threat"]["assessed"] = assessed
    return projection

