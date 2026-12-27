"""Cutoff-bounded private inputs for editorial review. All queries read stored records."""

from datetime import timedelta
import json
from sqlalchemy import or_, select
from app.domains.portfolio_events.exit_read import saved_roster, saved_us_registry
from app.domains.portfolio_events.risk_evidence import snapshot_holdings_with_gaps
from app.domains.portfolio_events.native_threat import (
    CAPTURE_FRESHNESS,
    capture_fingerprint,
    receipt,
)
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest
from app.domains.portfolio_events.protective_models import (
    ProtectiveEvent,
    ProtectivePosition,
)
from app.domains.portfolio_events.risk_service import CAPTURE_MODELS, valid_capture
from app.domains.scorecards.market_archive import identity_matches, utc_stamp
from app.domains.scorecards.universe import digest


def periodic_registry_entries(requests, fingerprint, capture_id, cutoff):
    """Only replay trusted, exact-capture periodic roster identities as editorial inputs.

    The caller re-resolves the raw capture with the augmented registry; conflicts,
    malformed and duplicate holdings still fail closed. No registry write.
    """
    entries = []
    for request in requests:
        if (request.trigger != "periodic" or request.capture_id != capture_id
                or not fingerprint or request.capture_digest != fingerprint
                or not request.published_at or utc_stamp(request.published_at) > cutoff
                or utc_stamp(request.requested_at) > cutoff
                or not request.roster_digest or digest(request.roster) != request.roster_digest):
            continue
        for row in request.roster:
            listing, identity = row.get("listing"), row.get("identity")
            if not row.get("held") or not identity_matches("us", listing, identity) or not identity.startswith("us:"):
                continue
            security, mic, share_class = json.loads(identity[3:])
            entry = {"instrument": listing, "symbol": listing.split(":", 1)[1],
                     "security_id": security, "listing_mic": mic, "share_class": share_class}
            if entry not in entries:
                entries.append(entry)
    return entries


async def market_context(db, owner, market, cutoff):
    model = CAPTURE_MODELS[market]
    capture = await db.scalar(
        select(model)
        .where(model.user_id == owner, model.captured_at <= cutoff)
        .order_by(model.captured_at.desc(), model.id.desc())
        .limit(1)
    )
    captured = utc_stamp(capture.captured_at) if capture else None
    listings = {}
    gaps, records = [], []
    if capture and valid_capture(capture, market):
        holdings, gaps, records = await saved_roster(db, owner, market, capture)
        listings = {r.listing: r.identity for r in holdings}
    requests = (
        await db.scalars(
            select(NativeThreatRequest)
            .where(
                NativeThreatRequest.user_id == owner,
                NativeThreatRequest.market == market,
                NativeThreatRequest.requested_at <= cutoff,
                NativeThreatRequest.requested_at >= cutoff - timedelta(days=7),
            )
            .order_by(
                NativeThreatRequest.requested_at.desc(), NativeThreatRequest.id.desc()
            )
            .limit(100)
        )
    ).all()
    fingerprint = capture_fingerprint(capture, market) if capture else None
    if market == "us" and gaps and capture and valid_capture(capture, market):
        supplemental = periodic_registry_entries(requests, fingerprint, capture.id, cutoff)
        if supplemental:
            registry = await saved_us_registry(db, owner, capture, records)
            registry += [entry for entry in supplemental if entry not in registry]
            holdings, _ = snapshot_holdings_with_gaps(capture, market, registry)
            listings = {r.listing: r.identity for r in holdings}
    current = next(
        (r for r in requests if fingerprint and r.capture_digest == fingerprint), None
    )
    threat = {
        "status": "unassessed",
        "as_of": None,
        "detail": "No matching Threat Analysis for this snapshot.",
    }
    observations = []
    if current:
        published = utc_stamp(current.published_at) if current.published_at else None
        when = utc_stamp(current.requested_at)
        # Mutable in-flight state cannot be reconstructed if read after cutoff.
        if published and published <= cutoff:
            saved = receipt(current, cutoff)
            quality = saved.get("holdings_quality") or {}
            status = saved["status"]
            if status == "completed" and (
                published < cutoff - timedelta(hours=24)
                or quality.get("complete") != len(listings)
                or quality.get("unassessed")
                or quality.get("provisional")
            ):
                status = "completed with stale or incomplete holdings coverage"
            threat = {
                "status": status,
                "as_of": published,
                "detail": (
                    f"Recorded {saved['assessed']} assessed across the request. "
                    f"Held coverage: {quality.get('complete', 'unknown')} complete, "
                    f"{quality.get('provisional', 'unknown')} provisional, "
                    f"{quality.get('unassessed', 'unknown')} unassessed. "
                    "Published receipt only; this is not continuous monitoring or proof of email delivery."
                ),
            }
        else:
            threat = {
                "status": "publication unverified at cutoff",
                "as_of": when,
                "detail": "Request recorded. No qualifying published assessment for this request by cutoff.",
            }
    seen = set()
    for r in requests:
        if not r.published_at or utc_stamp(r.published_at) > cutoff:
            continue
        for row in (r.result or {}).get("rows", []):
            if (
                not row.get("held")
                or not row.get("identity")
                or listings.get(row.get("listing")) != row["identity"]
            ):
                continue
            alert = row.get("alert")
            relevant = alert or (
                current is r
                and row.get("recommendation") in ("Monitor", "Urgent Exit Review")
            )
            sources = row.get("sources") or []
            if not relevant or not (alert or sources):
                continue
            key = (row["listing"], alert["id"] if alert else r.id)
            if key in seen:
                continue
            seen.add(key)
            observations.append(
                {
                    "subject": row["listing"],
                    "severity": "Urgent" if alert else "Watch",
                    "fact": (alert["title"] if alert else sources[0]["fact"])[:600],
                    "interpretation": str(
                        row.get("analysis") or row.get("recommendation")
                    )[:600],
                    "uncertainty": "Stored Threat Analysis at its original publication time.",
                    "as_of": utc_stamp(r.published_at),
                    "sources": [alert["source_url"]]
                    if alert
                    else [s["url"] for s in sources[:8]],
                }
            )
    events = (
        await db.execute(
            select(ProtectiveEvent, ProtectivePosition)
            .join(
                ProtectivePosition, ProtectiveEvent.position_id == ProtectivePosition.id
            )
            .where(
                ProtectivePosition.user_id == owner,
                ProtectivePosition.market == market,
                ProtectiveEvent.created_at <= cutoff,
                or_(
                    ProtectiveEvent.resolved_at.is_(None),
                    ProtectiveEvent.resolved_at > cutoff,
                    ProtectiveEvent.resolved_at >= cutoff - timedelta(hours=24),
                ),
            )
            .order_by(ProtectiveEvent.created_at.desc())
        )
    ).all()
    for event, pos in events:
        if listings.get(pos.listing) != pos.identity:
            continue
        resolved = event.resolved_at and utc_stamp(event.resolved_at) <= cutoff
        acknowledged = (
            event.acknowledged_at and utc_stamp(event.acknowledged_at) <= cutoff
        )
        state = "resolved" if resolved else "acknowledged" if acknowledged else "open"
        observations.append(
            {
                "subject": pos.listing,
                "severity": "Information" if resolved else "High",
                "fact": f"{event.track} notification recorded {utc_stamp(event.created_at).isoformat()}. Status at cutoff: {state}.",
                "interpretation": "Stored protective review event for this holding.",
                "uncertainty": "Notification ledger only. Monitor coverage and email delivery are separate.",
                "as_of": utc_stamp(
                    event.resolved_at
                    if resolved
                    else event.acknowledged_at
                    if acknowledged
                    else event.created_at
                ),
                "sources": ["https://cred-x.in/console/dashboard?tab=notifications"],
            }
        )
    freshness = (
        "unavailable"
        if not capture
        else "stale"
        if cutoff - captured > CAPTURE_FRESHNESS
        else "current"
    )
    return {
        "captured_at": captured,
        "freshness": freshness,
        "holdings_count": capture.holdings_count if capture else None,
        "listings": sorted(listings),
        "notifications": {
            "status": "checked",
            "as_of": cutoff,
            "detail": "Stored notification ledger read through cutoff only. Live monitoring, email delivery and issuer-news coverage are not established by this read.",
        },
        "threats": threat,
        "items": observations,
    }
