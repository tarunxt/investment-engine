"""One owner-scoped request ledger for Stage 2 and periodic native research."""

from datetime import UTC, datetime, timedelta
import logging
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.recovery import native_threat_recovery_allowed, recovery_mode
from app.domains.auth.models import User
from app.domains.runs.workflow_events import record
from app.domains.mails.scorecard_wakeup import recipient
from app.domains.scorecards import market_archive as archive, storage
from app.domains.scorecards.universe import digest

from .native_threat_evidence import LOOKBACK, PRIMARY, SCORE_VERSION, coverage_counts, host_group
from . import native_threat_news as news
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
# A send receipt is not a worker acknowledgement. These bounds leave room for
# native cloud startup and proof registration without changing the scan slots.
WAKE_GRACE = timedelta(minutes=12)
PROOF_GRACE = timedelta(minutes=20)
RELAY_HISTORY = "relay_attempt_history"
MAX_ROSTER = 1500
NEW_REQUEST_VERSION = news.VERSION


def request_version(request):
    return (request.result or {}).get("score_version", SCORE_VERSION)
TERMINAL = {"completed", "partial", "unverified", "failed", "superseded"}
FAILURES = {
    "plan_limit": "ChatGPT reported that plan or usage limits prevented this assessment.",
    "research_unavailable": "ChatGPT could not read the requested evidence sources.",
    "executor_unavailable": "The native task could not complete its research step.",
}


def admission(owner):
    recovery = recovery_mode()
    if recovery and not native_threat_recovery_allowed():
        return "Cred-X recovery containment blocks native dispatch and publication."
    if not settings.native_threat_enabled or not owner or owner != settings.native_threat_owner_id:
        return "The native ChatGPT relay has no production admission for this account."
    secret = settings.native_threat_relay_secret
    if not settings.native_threat_github_receipts_enabled and (secret is None or len(secret.get_secret_value()) < 32):
        return "The native ChatGPT worker credential is missing or unqualified."
    if (recovery or settings.native_threat_github_receipts_enabled) and not (settings.native_threat_scheduler_identity or "").strip():
        return "The native ChatGPT scheduler identity is unverified."
    return None


def attempt_history(request, attempt, **events):
    """Record bounded, non-secret transport/claim facts under the request lock.

    Existing JSON checkpoints are preserved; no history is inferred for legacy
    attempts. The actual proof and token never enter this ledger.
    """
    result = dict(request.result or {})
    history = dict(result.get(RELAY_HISTORY, {}))
    key = str(attempt)
    history[key] = {**history.get(key, {}), **events}
    request.result = {**result, RELAY_HISTORY: history}
    return history[key]


def attempt_record(request, attempt):
    return (request.result or {}).get(RELAY_HISTORY, {}).get(str(attempt), {})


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
    holdings_expected = capture.holdings_count if capture else None
    frozen_holdings = sum(row["held"] for row in rows)
    if holdings_expected is not None and frozen_holdings < holdings_expected <= MAX_ROSTER:
        rows = [*rows, *({"listing": f"Unreconciled saved holding {number}", "identity": None, "held": True,
                        "gap": "A broker holding did not reconcile to the frozen listing roster."}
                       for number in range(frozen_holdings + 1, holdings_expected + 1))]
    rows = [{"row_id": str(index), **row} for index, row in enumerate(rows, 1)]
    captured_at = archive.utc_stamp(capture.captured_at) if capture else None
    problem = None
    if not capture or not valid_capture(capture, market):
        problem = "A reconciled saved holdings capture is unavailable."
    elif frozen_holdings > holdings_expected:
        problem = "The frozen holding count exceeds the broker capture."
    elif not now - CAPTURE_FRESHNESS <= captured_at <= now:
        problem = "Saved holdings timestamp requires renewal."
    elif len(rows) > MAX_ROSTER or holdings_expected > MAX_ROSTER:
        problem = "The frozen roster exceeds the relay capacity."
    elif not rows or not any(row["identity"] for row in rows):
        problem = "The saved roster has no qualified listing identities for research."
    if problem:
        from .native_threat_evidence import unverified

        result = {"rows": [(news.blank if NEW_REQUEST_VERSION == news.VERSION else unverified)(row, problem) for row in rows], "assessed": 0,
                  "expected": len(rows), "score_version": NEW_REQUEST_VERSION}
    else:
        result = {"score_version": news.VERSION} if NEW_REQUEST_VERSION == news.VERSION else None
    insert = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
    statement = insert(Request).values(
        id=str(uuid4()), user_id=owner, market=market, trigger=trigger, request_key=key,
        workflow_id=workflow.id if workflow else None, sequence=workflow.sequence if workflow else None,
        revision_id=revision.id if revision else None, requested_at=now, expires_at=(slot or now) + REQUEST_TIME,
        capture_id=capture.id if capture else None, captured_at=captured_at,
        capture_digest=capture_fingerprint(capture, market) if capture and not problem else None,
        holdings_expected=holdings_expected,
        roster=rows, roster_digest=digest(rows), status="unverified" if problem else "queued", detail=problem,
        wake_after=now if not problem else None, result=result,
    ).on_conflict_do_nothing(index_elements=["user_id", "market", "request_key"]).returning(Request.id)
    request_id = await db.scalar(statement)
    # Only the exact linked stage request belongs to this run. Periodic and
    # evidence replay keep their separate native request ledger and identities.
    if request_id and workflow is not None and trigger == "stage2":
        record(db, workflow.id, "threat.requested", "threat", threat_request_id=str(request_id),
               revision_id=revision.id if revision else None, capture_id=capture.id if capture else None,
               status="unverified" if problem else "queued", listings=len(rows),
               holdings=holdings_expected, requested_at=now.isoformat(), trigger=trigger)
    return request_id


def record_stage_event(db, request, event_type, **details):
    if request.trigger != "stage2" or request.workflow_id is None:
        return
    record(db, request.workflow_id, event_type, "threat", threat_request_id=str(request.id),
           revision_id=request.revision_id, capture_id=request.capture_id, attempt=request.attempts,
           trigger=request.trigger, **details)


async def enqueue_stage(db, workflow, revision):
    """Record the branch in the accepted merge transaction, before scorecards start."""
    owner = workflow.user_id
    if admission(owner) or workflow.portfolio not in MARKETS or workflow.status == "cancelled":
        return None
    try:
        manifest = revision.manifest
        market = MARKETS[workflow.portfolio]
        if (manifest.get("owner_id") != owner or manifest.get("market") != market
                or manifest.get("sequence") != workflow.sequence):
            return None
        # Candidate-only replays may record an explicit UNVERIFIED receipt.
        # They may never look up a more recent broker capture or queue research.
        coverage = manifest.get("stage2_coverage") or {}
        candidate_only = (manifest.get("analysis_only") is True and coverage.get("status") == "partial"
                          and coverage.get("holdings_available") is False and manifest.get("snapshot_id") is None
                          and manifest.get("snapshot_at") is None
                          and workflow.status in {"failed", "interrupted"} and workflow.completed_at is not None)
        if not manifest.get("snapshot_id") and not candidate_only:
            return None
        async with db.begin_nested():
            capture = None if candidate_only else await load_capture(db, owner, market, manifest["snapshot_id"])
            if capture and archive.utc_stamp(capture.captured_at) != archive.timestamp(manifest.get("snapshot_at")):
                capture = None
            return await enqueue(db, owner=owner, market=market, trigger="stage2", now=datetime.now(UTC),
                                 key=f"stage2:{workflow.id}:{revision.id}", rows=stage_roster(manifest),
                                 capture=capture, workflow=workflow, revision=revision)
    except (SQLAlchemyError, KeyError, TypeError, ValueError):
        log.exception("Could not record native Threat Analysis request for workflow %s", workflow.id)
        return None


async def enqueue_from_scorecard(db, workflow, revision):
    if admission(workflow.user_id):
        return None
    base_id = revision.data.get("parameters_base_revision_id")
    if not base_id:
        return await enqueue_stage(db, workflow, storage.Document(revision.row))
    try:
        async with db.begin_nested():
            base = await storage.lookup(db, workflow.user_id, workflow.portfolio, "revision", base_id,
                                        sequence=workflow.sequence)
        return await enqueue_stage(db, workflow, base) if base else None
    except SQLAlchemyError:
        log.exception("Could not read the Stage 2 baseline for native Threat Analysis in workflow %s", workflow.id)
        return None


async def periodic_rows(db, owner, market, capture, now, *, version=None):
    from .exit_read import saved_roster

    version = version or NEW_REQUEST_VERSION
    rows, identity_proofs, identity_diagnostics = [], {}, {}
    if capture and valid_capture(capture, market):
        holdings, gaps, records = await saved_roster(db, owner, market, capture)
        if market == "us" and gaps and version == news.VERSION:
            # Only reuse already admitted exact-capture identities. No external
            # exchange or regulatory identity lookup in the news-only path.
            from .exit_read import saved_us_registry
            from .risk_evidence import snapshot_holdings_with_gaps
            registry = await saved_us_registry(db, owner, capture, records)
            previous = (await db.scalars(select(Request).where(Request.user_id == owner,
                Request.market == market, Request.capture_id == capture.id,
                Request.capture_digest == capture_fingerprint(capture, market),
                Request.published_at.is_not(None)).order_by(Request.requested_at.desc()).limit(10))).all()
            for prior in previous:
                if digest(prior.roster) != prior.roster_digest:
                    continue
                for item in prior.roster:
                    listing, identity = item["listing"], item["identity"]
                    if not item["held"] or not archive.identity_matches(market, listing, identity) or not identity.startswith("us:"):
                        continue
                    security, mic, share_class = json.loads(identity[3:])
                    entry = {"instrument": listing, "symbol": listing.split(":", 1)[1],
                             "security_id": security, "listing_mic": mic, "share_class": share_class}
                    if entry not in registry:
                        registry.append(entry)
            holdings, gaps = snapshot_holdings_with_gaps(capture, market, registry)
        elif market == "us" and gaps:
            # Only the existing exact official directory admission path;
            # never infer security IDs from a symbol or change a frozen
            # request after it has been queued.
            from .exit_read import saved_us_registry
            from .risk_evidence import snapshot_holdings_with_gaps
            from app.domains.scorecards.csv_import_identity import directory_for
            from app.domains.scorecards.universe import us_holding_key
            from app.domains.scorecards.us_merge_identity import admit_verified_inputs, missing_symbols
            registry = await saved_us_registry(db, owner, capture, records)
            requested = [us_holding_key(raw) for raw in capture.holdings if isinstance(raw, dict)]
            if pending := missing_symbols(registry, requested):
                from .native_threat_collection import sec_identity_rows
                # Prefer the two independently matching SEC official records.
                # Keep the existing wider directory fallback for any remaining
                # unresolved rows. Neither modifies the broker identity registry.
                secured = await sec_identity_rows([(venue, symbol) for venue, symbol in requested if symbol in pending],
                                                  diagnostics=identity_diagnostics)
                admitted = admit_verified_inputs(registry, requested, secured, "SEC directory and issuer submissions")
                identity_proofs = {item["identity"]["instrument"]: item["identity_proof"] for item in secured
                                   if item["identity"]["instrument"] in admitted}
                if remaining := missing_symbols(registry, requested):
                    directory, _ = await directory_for("us", owner, now, requested_symbols=remaining)
                    admitted.update(admit_verified_inputs(registry, requested, directory, "Nasdaq and SEC equity directories"))
                if admitted:
                    holdings, gaps = snapshot_holdings_with_gaps(capture, market, registry)
        rows = [{"listing": row.listing, "identity": row.identity, "held": True,
                 **({"identity_proof": identity_proofs[row.listing]} if row.listing in identity_proofs else {})}
                for row in holdings]
        reasons = {f"{venue}:{symbol}": ("SEC issuer pair verified but exact roster admission remains unresolved"
                   if reason == "Exact SEC directory and issuer identity verified" else reason)
                   for (venue, symbol), reason in identity_diagnostics.items()}
        rows += [{"listing": row["listing"], "identity": None, "held": True, "gap": row["reason"],
                  **({"identity_resolution_gap": reasons[row["listing"]]} if row["listing"] in reasons else {})}
                 for row in gaps]
    elif capture and isinstance(capture.holdings, list):
        rows = [{"listing": f"Unverified holding row {index}", "identity": None, "held": True}
                for index in range(1, max(len(capture.holdings), capture.holdings_count) + 1)]
    return rows


async def enqueue_periodic(db, owner, now):
    """The server clock owns the slot. No price feed, exchange session or rebalance prerequisite."""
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
        rows = await periodic_rows(db, owner, market, capture, now)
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
    workflow = await db.get(storage.Workflow, request.workflow_id, with_for_update=True)
    if not workflow or workflow.user_id != request.user_id or workflow.status == "cancelled":
        return False
    from app.domains.scorecards.screener_parameters_routes import baselines

    current = await db.scalar(select(storage.Stage.id).where(storage.Stage.workflow_id == workflow.id, *baselines())
                              .order_by(storage.Stage.id.desc()).limit(1))
    return current == request.revision_id



async def enqueue_evidence_replay(db, original_id, now):
    """Explicit owner-scoped correction, never automatically duplicate a request."""
    owner = settings.native_threat_owner_id
    if admission(owner) or not await relay_owner(db, owner):
        raise ValueError("Native relay owner is not admitted.")
    original = await db.get(Request, original_id, with_for_update=True)
    if (not original or original.user_id != owner or not original.published_at
            or original.status not in {"unverified", "partial"} or not original.capture_digest
            or not await request_is_current(db, original)):
        raise ValueError("Original publication or exact snapshot/revision unavailable.")
    latest = await load_capture(db, owner, original.market)
    if not latest or capture_fingerprint(latest, original.market) != original.capture_digest:
        raise ValueError("The original holdings capture has been superseded.")
    # Same immutable request cutoff and roster; fresh lease only. The original
    # owns its original receipt and must remain unchanged.
    key = f"{original.request_key}:evidence-v2"
    if len(key) > 96 or original.request_key.endswith(":evidence-v2"):
        raise ValueError("Evidence correction is already scoped to a replay.")
    existing = await db.scalar(select(Request.id).where(Request.user_id == owner,
                               Request.market == original.market, Request.request_key == key))
    if existing:
        return existing
    rows = original.roster
    if original.trigger == "periodic":
        capture = await load_capture(db, owner, original.market, original.capture_id)
        refreshed = await periodic_rows(db, owner, original.market, capture, now, version=request_version(original))
        if (len(refreshed) == len(rows) == original.holdings_expected and
                sum(bool(row["identity"]) for row in refreshed) > sum(bool(row["identity"]) for row in rows)):
            rows = [{"row_id": str(index), **row} for index, row in enumerate(refreshed, 1)]
    correction = Request(id=str(uuid4()), user_id=owner, market=original.market, trigger=original.trigger,
                         request_key=key, workflow_id=original.workflow_id, sequence=original.sequence,
                         revision_id=original.revision_id, capture_id=original.capture_id,
                         captured_at=original.captured_at, capture_digest=original.capture_digest,
                         holdings_expected=original.holdings_expected, roster=rows,
                         roster_digest=digest(rows), requested_at=original.requested_at,
                         expires_at=now + REQUEST_TIME, status="queued", wake_after=now,
                         result={"score_version": news.VERSION} if request_version(original) == news.VERSION else None)
    db.add(correction)
    await db.flush()
    return correction.id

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
    expires = archive.utc_stamp(request.expires_at)
    finished = archive.utc_stamp(request.published_at) if request.published_at else None
    if status not in TERMINAL and expires <= now:
        status, detail = "failed", "The native task did not publish before the request expired."
        finished = expires
    elif status in {"running", "publishing"} and request.lease_until and archive.utc_stamp(request.lease_until) <= now:
        status, detail = ("failed", "The native task exhausted its claim attempts.") if (request.attempts >= MAX_ATTEMPTS or
            (settings.native_threat_github_receipts_enabled and request.wake_attempts >= MAX_ATTEMPTS)) else (
            "queued", "The previous ChatGPT claim expired. Waiting for a retry.")
        if status == "failed":
            finished = archive.utc_stamp(request.lease_until)
    elif status == "queued" and request.wake_status in {"Failed", "Blocked", "Ambiguous"}:
        detail = "Gmail wake-up delivery could not be confirmed."
    if status == "publishing":
        status = "awaiting_publication"
    held_rows = [row for row in result.get("rows", []) if row["held"]]
    holdings_expected = request.holdings_expected
    holdings_quality = coverage_counts(held_rows) if holdings_expected and len(held_rows) == holdings_expected else None
    return {"request_id": request.id, "trigger": request.trigger, "market": request.market,
            "scheduled_for": request.request_key.removeprefix("periodic:").removesuffix(":evidence-v2") if request.trigger == "periodic" else None,
            "sequence": request.sequence, "revision_id": request.revision_id, "capture_id": request.capture_id,
            "captured_at": archive.utc_stamp(request.captured_at) if request.captured_at else None,
            "requested_at": archive.utc_stamp(request.requested_at),
            "claimed_at": archive.utc_stamp(request.claimed_at) if request.claimed_at else None,
            "published_at": archive.utc_stamp(request.published_at) if request.published_at else None,
            "finished_at": finished, "holdings_expected": holdings_expected, "holdings_quality": holdings_quality,
            "scheduler_identity": result.get("scheduler_identity"),
            "score_version": request_version(request), "status": status, "detail": detail, "attempts": request.attempts,
            "wake_status": request.wake_status, "wake_attempts": request.wake_attempts,
            "lease_until": archive.utc_stamp(request.lease_until) if request.lease_until else None,
            "relay_attempt_history": result.get(RELAY_HISTORY, {}),
            "assessed": result.get("assessed", 0), "expected": len(request.roster),
            "result_digest": request.result_digest, "external_model_spend_paise": 0,
            "universe_quality": coverage_counts(result["rows"]) if request.published_at and "rows" in result else None,
            "evidence_rows": len(result.get("evidence_packet", {})),
            "research_rows": len(result.get("research_packet", {})),
            "assessment_type": news.LABEL if request_version(request) == news.VERSION else None,
            "news_coverage": news.counts(result["rows"]) if request_version(request) == news.VERSION and "rows" in result else None,
            "holdings_news_coverage": news.counts(held_rows) if request_version(request) == news.VERSION and len(held_rows) == holdings_expected else None,
            "recommendation_counts": news.recommendation_counts(result["rows"]) if "rows" in result else None,
            "holdings_recommendation_counts": news.recommendation_counts(held_rows) if len(held_rows) == holdings_expected else None,
            "evidence_digest": digest(result["evidence_packet"]) if result.get("evidence_packet") else None,
            "is_evidence_correction": request.request_key.endswith(":evidence-v2")}


