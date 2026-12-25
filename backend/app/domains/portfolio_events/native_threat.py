"""One owner-scoped request ledger for Stage 2 and periodic native research."""

from datetime import UTC, datetime, timedelta
import logging
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.recovery import recovery_mode
from app.domains.auth.models import User
from app.domains.mails.scorecard_wakeup import recipient
from app.domains.scorecards import market_archive as archive, storage
from app.domains.scorecards.universe import digest

from .native_threat_evidence import LOOKBACK, PRIMARY, SCORE_VERSION, host_group
from .native_threat_model import NativeThreatRequest as Request
from .risk_models import PortfolioRiskSnapshot
from .risk_service import CAPTURE_MODELS, capture_key, valid_capture

log = logging.getLogger(__name__)
INDIA = ZoneInfo("Asia/Kolkata")
MARKETS = {"india": "india", "indmoney_us": "us"}
SLOT = timedelta(hours=3)
CAPTURE_FRESHNESS = timedelta(days=4)
LEASE_TIME = timedelta(minutes=25)
REQUEST_TIME = timedelta(minutes=90)
MAX_ATTEMPTS = 3
MAX_ROSTER = 1500
TERMINAL = {"completed", "partial", "unverified", "failed", "superseded"}
FAILURES = {
    "plan_limit": "ChatGPT reported that plan or usage limits prevented this assessment.",
    "research_unavailable": "ChatGPT could not read the requested evidence sources.",
    "executor_unavailable": "The native task could not complete its research step.",
}


def admission(owner):
    if recovery_mode():
        return "Cred-X recovery containment blocks native dispatch and publication."
    if not settings.native_threat_enabled or not owner or owner != settings.native_threat_owner_id:
        return "The native ChatGPT relay has no production admission for this account."
    secret = settings.native_threat_relay_secret
    if secret is None or len(secret.get_secret_value()) < 32:
        return "The native ChatGPT worker credential is missing or unqualified."
    return None


async def relay_owner(db, owner):
    user = await db.get(User, owner)
    return user if user and user.is_active and user.is_verified and recipient(user) else None


def periodic_slot(now):
    local = now.astimezone(INDIA)
    return local.replace(hour=local.hour // 3 * 3, minute=0, second=0, microsecond=0).astimezone(UTC)


def stage_roster(manifest):
    market = manifest["market"]
    rows = []
    for stock in manifest.get("stocks", []):
        listing = stock["listing"]
        identity = stock.get("isin") if market == "india" else stock.get("identity")
        if not archive.identity_matches(market, listing, identity):
            identity = None
        rows.append({"listing": listing, "identity": identity, "held": stock.get("origin") in {"both", "holding"},
                     "name": str(stock.get("name") or listing)[:150]})
    for gap in manifest.get("unresolved", []):
        held = gap.get("origin") == "holding"
        rows.append({"listing": f"Unverified {'holding' if held else 'contender'} {len(rows) + 1}",
                     "identity": None, "held": held,
                     "gap": str(gap.get("reason") or "Listing identity requires reconciliation.")[:240]})
    return rows


async def load_capture(db, owner, market, capture_id=None):
    model = CAPTURE_MODELS[market]
    statement = select(model).where(model.user_id == owner)
    if capture_id is not None:
        statement = statement.where(model.id == capture_id)
    return await db.scalar(statement.order_by(model.captured_at.desc(), model.id.desc()).limit(1))


def capture_fingerprint(capture, market):
    return digest({"id": capture.id, "capture": capture_key(capture, market),
                   "captured_at": archive.utc_stamp(capture.captured_at).isoformat(),
                   "holdings": capture.holdings, "count": capture.holdings_count,
                   "valid": valid_capture(capture, market)})


async def enqueue(db, *, owner, market, trigger, key, now, rows, capture, workflow=None, revision=None, slot=None):
    rows = [{"row_id": str(index), **row} for index, row in enumerate(rows, 1)]
    captured_at = archive.utc_stamp(capture.captured_at) if capture else None
    problem = None
    if not capture or not valid_capture(capture, market):
        problem = "A reconciled saved holdings capture is unavailable."
    elif not now - CAPTURE_FRESHNESS <= captured_at <= now:
        problem = "Saved holdings timestamp requires renewal."
    elif len(rows) > MAX_ROSTER:
        problem = "The frozen roster exceeds the relay capacity."
    elif not rows or not any(row["identity"] for row in rows):
        problem = "The saved roster has no qualified listing identities for research."
    if problem:
        from .native_threat_evidence import unverified

        result = {"rows": [unverified(row, problem) for row in rows], "assessed": 0,
                  "expected": len(rows), "score_version": SCORE_VERSION}
    else:
        result = None
    insert = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
    statement = insert(Request).values(
        id=str(uuid4()), user_id=owner, market=market, trigger=trigger, request_key=key,
        workflow_id=workflow.id if workflow else None, sequence=workflow.sequence if workflow else None,
        revision_id=revision.id if revision else None, requested_at=now, expires_at=(slot or now) + REQUEST_TIME,
        capture_id=capture.id if capture else None, captured_at=captured_at,
        capture_digest=capture_fingerprint(capture, market) if capture and not problem else None,
        roster=rows, roster_digest=digest(rows), status="unverified" if problem else "queued", detail=problem,
        wake_after=now if trigger == "stage2" and not problem else None, result=result,
    ).on_conflict_do_nothing(index_elements=["user_id", "market", "request_key"]).returning(Request.id)
    return await db.scalar(statement)


async def enqueue_stage(db, workflow, revision):
    """Record the branch in the accepted merge transaction, before scorecards start."""
    owner = workflow.user_id
    if admission(owner) or workflow.portfolio not in MARKETS or workflow.status == "cancelled":
        return None
    manifest = revision.manifest
    market = MARKETS[workflow.portfolio]
    if (manifest.get("owner_id") != owner or manifest.get("market") != market
            or manifest.get("sequence") != workflow.sequence or not manifest.get("snapshot_id")):
        return None
    try:
        async with db.begin_nested():
            capture = await load_capture(db, owner, market, manifest["snapshot_id"])
            if capture and archive.utc_stamp(capture.captured_at) != archive.timestamp(manifest.get("snapshot_at")):
                capture = None
            return await enqueue(db, owner=owner, market=market, trigger="stage2", now=datetime.now(UTC),
                                 key=f"stage2:{workflow.id}:{revision.id}", rows=stage_roster(manifest),
                                 capture=capture, workflow=workflow, revision=revision)
    except (SQLAlchemyError, KeyError, TypeError, ValueError):
        log.exception("Could not record native Threat Analysis request for workflow %s", workflow.id)
        return None


async def enqueue_periodic(db, owner, now):
    """The server clock owns the slot. No price feed, exchange session or rebalance prerequisite."""
    from .exit_read import saved_roster

    slot = periodic_slot(now)
    if now >= slot + REQUEST_TIME:
        return
    key = "periodic:" + slot.isoformat()
    for market in MARKETS.values():
        exists = await db.scalar(select(Request.id).where(Request.user_id == owner, Request.market == market,
                                                        Request.request_key == key))
        if exists:
            continue
        capture = await load_capture(db, owner, market)
        rows = []
        if capture and valid_capture(capture, market):
            holdings, gaps, _ = await saved_roster(db, owner, market, capture)
            rows = [{"listing": row.listing, "identity": row.identity, "held": True} for row in holdings]
            rows += [{"listing": row["listing"], "identity": None, "held": True, "gap": row["reason"]} for row in gaps]
        elif capture and isinstance(capture.holdings, list):
            rows = [{"listing": f"Unverified holding row {index}", "identity": None, "held": True}
                    for index in range(1, max(len(capture.holdings), capture.holdings_count) + 1)]
        await enqueue(db, owner=owner, market=market, trigger="periodic", key=key,
                      now=now, rows=rows, capture=capture, slot=slot)


async def request_is_current(db, request):
    if not request.capture_id or not request.capture_digest:
        return False
    capture = await load_capture(db, request.user_id, request.market,
                                 request.capture_id if request.trigger == "stage2" else None)
    if not capture or capture_fingerprint(capture, request.market) != request.capture_digest:
        return False
    if request.trigger == "periodic":
        return True
    workflow = await db.get(storage.Workflow, request.workflow_id)
    if not workflow or workflow.user_id != request.user_id or workflow.status == "cancelled":
        return False
    newer = await db.scalar(select(Request.id).where(Request.user_id == request.user_id,
        Request.workflow_id == request.workflow_id, Request.revision_id > request.revision_id).limit(1))
    return newer is None


async def archived_evidence(db, request):
    """Read exact frozen-membership primary receipts. Never fetch URLs from a submission."""
    capture = await load_capture(db, request.user_id, request.market, request.capture_id)
    if not capture:
        return {}
    cutoff = archive.utc_stamp(request.requested_at)
    records = (await db.scalars(select(PortfolioRiskSnapshot).where(
        PortfolioRiskSnapshot.user_id == request.user_id, PortfolioRiskSnapshot.market == request.market,
        PortfolioRiskSnapshot.capture_key == capture_key(capture, request.market),
        PortfolioRiskSnapshot.captured_at == capture.captured_at, PortfolioRiskSnapshot.kind == "preopen",
        PortfolioRiskSnapshot.cutoff.between(cutoff - LOOKBACK, cutoff),
    ).order_by(PortfolioRiskSnapshot.cutoff.desc()).limit(20))).all()
    evidence = {}
    for record in records:
        roster = {row.get("listing"): row.get("identity") for row in record.payload.get("holdings", [])}
        for item in record.payload.get("overnight", []):
            listing, url = item.get("listing"), item.get("source_url")
            published, received = archive.timestamp(item.get("published_at")), archive.timestamp(item.get("received_at"))
            identity = roster.get(listing)
            if (archive.identity_matches(request.market, listing, identity) and isinstance(url, str)
                    and host_group(url, request.market) in PRIMARY[request.market] and published and received
                    and cutoff - LOOKBACK <= published <= received <= cutoff):
                evidence.setdefault((listing, identity), {}).setdefault(url, item)
    return evidence


def receipt(request, now):
    result = request.result or {}
    status, detail = request.status, request.detail
    if status not in TERMINAL and archive.utc_stamp(request.expires_at) <= now:
        status, detail = "failed", "The native task did not publish before the request expired."
    elif status == "running" and request.lease_until and archive.utc_stamp(request.lease_until) <= now:
        status, detail = ("failed", "The native task exhausted its claim attempts.") if request.attempts >= MAX_ATTEMPTS else (
            "queued", "The previous ChatGPT claim expired. Waiting for a retry.")
    elif status == "queued" and request.wake_status in {"Failed", "Blocked", "Ambiguous"}:
        detail = "Stage 2 wake-up delivery could not be confirmed."
    return {"request_id": request.id, "trigger": request.trigger, "market": request.market,
            "scheduled_for": request.request_key.removeprefix("periodic:") if request.trigger == "periodic" else None,
            "sequence": request.sequence, "revision_id": request.revision_id, "capture_id": request.capture_id,
            "captured_at": archive.utc_stamp(request.captured_at) if request.captured_at else None,
            "requested_at": archive.utc_stamp(request.requested_at),
            "claimed_at": archive.utc_stamp(request.claimed_at) if request.claimed_at else None,
            "published_at": archive.utc_stamp(request.published_at) if request.published_at else None,
            "score_version": SCORE_VERSION, "status": status, "detail": detail, "attempts": request.attempts,
            "wake_status": request.wake_status, "assessed": result.get("assessed", 0), "expected": len(request.roster),
            "result_digest": request.result_digest, "external_model_spend_paise": 0}
