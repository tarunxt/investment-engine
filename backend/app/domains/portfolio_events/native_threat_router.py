"""Private server-to-server relay. Gmail is a wake-up, never a credential."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi import Request as HTTPRequest
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import select

from app.core.config import settings
from app.domains.scorecards.market_archive import utc_stamp
from app.domains.scorecards.universe import digest
from app.infrastructure.database.session import get_async_db

from . import native_threat as relay
from .native_threat_evidence import (Publication, PublicationScope, RelayModel, NativeResearchRow, LOOKBACK, PRIMARY,
                                     host_group, evaluate)
from .native_threat_model import NativeThreatRequest as Request
from . import native_threat_engine as engine
from . import native_threat_news as news
from .native_threat_proof import ATTEMPT_HEADER, BRANCH, DIGEST_PATTERN, HEADER, TOKEN_PATTERN, receipt_path, worker_digest

router = APIRouter(prefix="/portfolio-threat-relay", tags=["native-threat-relay"])
bearer = HTTPBearer(auto_error=False)
RECEIPT_BASE = f"https://raw.githubusercontent.com/tarunxt/investment-engine/{BRANCH}/"


@dataclass(frozen=True)
class WorkerAccess:
    owner: int
    request_id: UUID | None = None
    attempt: int | None = None


class Ready(PublicationScope):
    # Optional bounded server-owned evidence checkpoint over the existing
    # admitted route. No arbitrary URLs or additional recovery routes.
    collect_rows: list[str] | None = Field(default=None, min_length=1, max_length=8)
    research_rows: list[NativeResearchRow] | None = Field(default=None, min_length=1, max_length=12)
    recover_rows: list[str] | None = Field(default=None, min_length=1, max_length=8)
    resume_rows: list[str] | None = Field(default=None, min_length=1, max_length=8)
    heartbeat: bool = False

    @model_validator(mode="after")
    def checkpoint_kind(self):
        if sum(value is not None for value in (self.collect_rows, self.research_rows, self.recover_rows, self.resume_rows)) + self.heartbeat > 1:
            raise ValueError("Use one evidence checkpoint type at a time")
        return self


class Claim(RelayModel):
    trigger: Literal["stage2", "periodic"] | None = None
    request_id: UUID | None = None
    scheduled_for: AwareDatetime | None = None
    acknowledge_only: bool = False

    @model_validator(mode="after")
    def scope_matches_trigger(self):
        if (self.request_id and self.scheduled_for) or (not self.request_id and self.trigger != "periodic"):
            raise ValueError("Use the exact Gmail wake-up request ID or an independent periodic slot.")
        if self.acknowledge_only and not self.request_id:
            raise ValueError("Acknowledgment requires the exact wake-up request.")
        return self


def credential_required():
    return HTTPException(401, "The native relay worker proof is required.", headers={"WWW-Authenticate": "Bearer"})


async def repository_digest(request_id: UUID, attempt: int):
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            async with client.stream("GET", RECEIPT_BASE + receipt_path(request_id, attempt)) as result:
                if result.status_code == 404:
                    return None
                result.raise_for_status()
                body = bytearray()
                async for chunk in result.aiter_bytes():
                    if len(body) + len(chunk) > 80:
                        return None
                    body.extend(chunk)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "The repository receipt could not be checked.") from exc
    digest = body.decode("ascii", errors="replace").strip()
    return digest if DIGEST_PATTERN.fullmatch(digest) else None


async def repository_access(http: HTTPRequest, db, owner: int, token: str) -> WorkerAccess:
    headers = http.headers.getlist(HEADER)
    attempts = http.headers.getlist(ATTEMPT_HEADER)
    if len(headers) != 1 or len(attempts) != 1 or not TOKEN_PATTERN.fullmatch(token):
        raise credential_required()
    try:
        request_id = UUID(headers[0])
        attempt = int(attempts[0])
    except ValueError:
        raise credential_required() from None
    if (
        str(request_id) != headers[0] or str(attempt) != attempts[0] or not 1 <= attempt <= relay.MAX_ATTEMPTS
        or http.path_params.get("request_id", str(request_id)) != str(request_id)
    ):
        raise credential_required()
    # Only check the fixed repository for an existing, unexpired request for
    # this owner. A repository digest alone never exposes a private request.
    eligible = await db.scalar(select(Request.id).where(
        Request.id == str(request_id), Request.user_id == owner, Request.wake_attempts == attempt,
        Request.expires_at > datetime.now(UTC),
    ))
    if eligible is None:
        raise credential_required()
    approved = await repository_digest(request_id, attempt)
    if approved is None or not compare_digest(approved, worker_digest(request_id, attempt, token)):
        raise credential_required()
    return WorkerAccess(owner, request_id, attempt)


async def admitted_owner(http: HTTPRequest, credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
                         db=Depends(get_async_db)) -> WorkerAccess:
    owner = settings.native_threat_owner_id
    if problem := relay.admission(owner):
        raise HTTPException(503, problem)
    if not credentials:
        raise credential_required()
    if settings.native_threat_github_receipts_enabled:
        access = await repository_access(http, db, owner, credentials.credentials)
    else:
        secret = settings.native_threat_relay_secret.get_secret_value()
        if not compare_digest(credentials.credentials.encode(), secret.encode()):
            raise credential_required()
        access = WorkerAccess(owner)
    if not await relay.relay_owner(db, owner):
        raise HTTPException(403, "The native relay account or its private wake-up inbox is not verified.")
    return access


async def owned_request(db, access, request_id, *, lock=False):
    query = select(Request).where(Request.id == str(request_id), Request.user_id == access.owner)
    request = await db.scalar(query.with_for_update() if lock else query)
    if not request:
        raise HTTPException(404, "Native Threat Analysis request not found.")
    if access.attempt is not None and request.wake_attempts != access.attempt:
        raise credential_required()
    return request


@router.post("/claim")
async def claim(body: Claim, response: Response, access: WorkerAccess = Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    owner = access.owner
    if access.request_id is not None and body.request_id != access.request_id:
        raise credential_required()
    if body.acknowledge_only and access.attempt is None:
        raise credential_required()
    now = datetime.now(UTC)
    if body.request_id:
        request = await owned_request(db, access, body.request_id, lock=True)
        if body.trigger and request.trigger != body.trigger:
            raise HTTPException(409, "The wake-up request belongs to a different trigger.")
        requests = [request]
    else:
        slot = relay.periodic_slot(now)
        if body.scheduled_for and body.scheduled_for != slot:
            raise HTTPException(409, "The scheduled instant does not match the current IST slot.")
        if now >= slot + relay.REQUEST_TIME:
            raise HTTPException(410, "This periodic assessment window expired.")
        await relay.enqueue_periodic(db, owner, now)
        requests = (await db.scalars(select(Request).where(Request.user_id == owner, Request.trigger == "periodic",
            Request.request_key == "periodic:" + slot.isoformat()).order_by(Request.market).with_for_update())).all()
    packets = []
    for request in requests:
        now = datetime.now(UTC)
        status = relay.receipt(request, now)["status"]
        if status in relay.TERMINAL:
            packets.append(relay.receipt(request, now))
            continue
        active = status in {"running", "awaiting_publication"}
        # In proof mode an expired claim may only be replaced by the outbox's
        # new fenced wake attempt; the old proof cannot reclaim a stale lease.
        if access.attempt is not None and not active and request.status in {"running", "publishing"}:
            packets.append(relay.receipt(request, now))
            continue
        if active and access.attempt is None:
            packets.append(relay.receipt(request, now))
            continue
        if not await relay.request_is_current(db, request):
            request.status, request.detail = "superseded", "The saved roster or accepted Stage 2 revision changed."
            relay.record_stage_event(db, request, "threat.superseded", status="superseded")
            packets.append(relay.receipt(request, now))
            continue
        if body.acknowledge_only:
            if not relay.attempt_record(request, request.wake_attempts).get("worker_ack_at"):
                relay.attempt_history(request, request.wake_attempts, worker_ack_at=now.isoformat())
            packets.append(relay.receipt(request, now))
            continue
        if not active:
            request.attempts += 1
            request.status, request.claimed_at = "running", now
            request.lease, request.lease_until = str(uuid4()), min(now + relay.LEASE_TIME, utc_stamp(request.expires_at))
            relay.attempt_history(request, request.wake_attempts, authenticated_claim_at=now.isoformat(),
                                  claim_number=request.attempts, heartbeat_at=now.isoformat())
            relay.record_stage_event(db, request, "threat.claimed", status="running", started_at=now.isoformat(),
                                     listings=len(request.roster), retry=request.attempts > 1)
        # A repeated claim with the exact authenticated attempt can recover a
        # lost HTTP response, but cannot rotate or extend the live lease.
        news_only = relay.request_version(request) == news.VERSION
        evidence = {} if news_only else await relay.archived_evidence(db, request)
        rows = [{**row, "saved_primary_evidence": list(evidence.get((row["listing"], row["identity"]), {}).values())[:10]}
                for row in request.roster]
        packets.append({**relay.receipt(request, now), "lease": request.lease, "lease_until": utc_stamp(request.lease_until),
                        "roster_digest": request.roster_digest, "rows": rows, "evidence_engine_protocol": news.VERSION if news_only else engine.VERSION,
                        **({"news_source_subject_requirement": "Each source fact must identify the actual article issuer using exact frozen venue:ticker, cashtag, ISIN, or saved issuer name; do not append a target identity to unrelated news. Checkpoint review URLs as attributable source observations."} if news_only else {}),
                        "checkpointed_rows": sorted(set((request.result or {}).get("evidence_packet", {})) |
                                                     set((request.result or {}).get("research_packet", {})))})
    await db.commit()
    return {"requests": packets}


async def require_publication_scope(db, request, body, now):
    if (request.status not in {"running", "publishing"} or request.lease != str(body.lease) or not request.lease_until
            or utc_stamp(request.lease_until) <= now or utc_stamp(request.expires_at) <= now):
        raise HTTPException(409, "The publication claim expired or was replaced.")
    if (request.market, request.revision_id, request.roster_digest) != (body.market, body.revision_id, body.roster_digest):
        raise HTTPException(409, "Publication scope disagrees with the frozen request.")
    if not await relay.request_is_current(db, request):
        request.status, request.detail = "superseded", "The saved roster or accepted Stage 2 revision changed."
        await db.commit()
        raise HTTPException(409, request.detail)


def heartbeat(request, now):
    request.lease_until = min(now + relay.LEASE_TIME, utc_stamp(request.expires_at))
    relay.attempt_history(request, request.wake_attempts, heartbeat_at=now.isoformat())


async def prior_documents(db, request, pending):
    """Bounded owner/market history; no other account or old window qualification."""
    cutoff = utc_stamp(request.requested_at)
    previous = (await db.scalars(select(Request).where(Request.user_id == request.user_id, Request.market == request.market,
        Request.id != request.id, Request.published_at.is_not(None), Request.published_at.between(cutoff - timedelta(days=1), cutoff))
        .order_by(Request.published_at.desc()).limit(4))).all()
    return engine.archive_documents([(r.id, utc_stamp(r.published_at), r.result) for r in previous],
        market=request.market, cutoff=cutoff, identities={(r["listing"], r["identity"]) for r in pending if r["identity"]})


@router.post("/requests/{request_id}/ready")
async def ready(request_id: UUID, body: Ready, response: Response,
                access: WorkerAccess = Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    request = await owned_request(db, access, request_id, lock=True)
    now = datetime.now(UTC)
    await require_publication_scope(db, request, body, now)
    if body.heartbeat:
        heartbeat(request, now)
        await db.commit()
        return relay.receipt(request, now)
    if body.resume_rows is not None:
        keys = body.resume_rows
        if len(set(keys)) != len(keys) or not set(keys) <= {r["row_id"] for r in request.roster}:
            raise HTTPException(422, "Resume rows must match unique frozen rows.")
        # Read-only recovery on the exact existing private claim. No network,
        # new credential, other-request history, route or source qualification.
        saved = request.result or {}
        heartbeat(request, now)
        await db.commit()
        return {"request_id": str(request_id), **{kind: {k: saved.get(kind, {})[k] for k in keys if k in saved.get(kind, {})}
                for kind in ("evidence_packet", "research_packet")}}
    news_only = relay.request_version(request) == news.VERSION
    if body.research_rows is not None:
        indexed = {row["row_id"]: row for row in request.roster}
        saved = dict((request.result or {}).get("research_packet", {}))
        history = dict((request.result or {}).get("research_history", {}))
        seen = set()
        cutoff = utc_stamp(request.requested_at)
        for row in body.research_rows:
            original = indexed.get(row.row_id)
            if (not original or row.row_id in seen or
                    (row.listing, row.identity) != (original["listing"], original["identity"])):
                raise HTTPException(422, "Research checkpoint disagrees with frozen listing identity.")
            seen.add(row.row_id)
            records = []
            for source in row.sources:
                if news_only:
                    records.append(news.checkpoint_source(source, expected=original, cutoff=cutoff,
                                   claimed_at=utc_stamp(request.claimed_at), now=now))
                    continue
                group = host_group(source.url, request.market)
                native_context = bool(source.review_channel and engine.review_url_allowed(source.url, source.review_channel, request.market))
                index_group = host_group(source.index_url, request.market) if source.index_url else None
                in_window = source.published_at is not None and cutoff - LOOKBACK <= source.published_at <= cutoff
                checked = utc_stamp(request.claimed_at) <= source.checked_at <= now and (source.published_at is None or source.published_at <= source.checked_at)
                # Native observations are retained with explicit provenance.
                # Never fetch submitted URLs, treat them as an official archive
                # match, or permit one to create a critical alert.
                records.append({**source.model_dump(mode="json"), "url": source.url if group or native_context else None,
                                "index_url": source.index_url if index_group in PRIMARY[request.market] else None,
                                "primary": group in PRIMARY[request.market],
                                "eligible_context": bool(row.identity and (group or native_context) and in_window and checked),
                                "window_match": in_window, "retrieval_match": checked,
                                "verification": "native_research_only"})
            reviews = ([news.checkpoint_review(review, sources=records, cutoff=cutoff, claimed_at=utc_stamp(request.claimed_at), now=now)
                        for review in row.reviews] if news_only else
                       [engine.review_record(review.model_dump(mode="json"), market=request.market,
                        cutoff=cutoff, claimed_at=utc_stamp(request.claimed_at), now=now) for review in row.reviews])
            if len({review["channel"] for review in reviews}) != len(reviews):
                raise HTTPException(422, "Research review channels must be unique.")
            value = {"listing": row.listing, "identity": row.identity, "sources": records}
            if reviews:
                value["reviews"] = reviews
            value["digest"] = digest(value)
            if row.row_id in saved and saved[row.row_id]["digest"] != value["digest"]:
                previous = saved[row.row_id]
                # One explicit append-only repair, scoped by the exact old digest.
                # Preserve all original evidence and prevent replacing completed channels.
                if row.row_id in history:
                    if (row.base_digest == history[row.row_id]["digest"] and
                            saved[row.row_id].get("repair_submission_digest") == value["digest"]):
                        continue
                    raise HTTPException(409, "Research repair already exists for this row.")
                if row.base_digest != previous["digest"] or not engine.valid_packet(previous):
                    raise HTTPException(409, "Research checkpoint already exists for this row.")
                by_url = {(s.get("url"), s.get("published_at")): s for s in previous.get("sources", [])}
                for source in records:
                    key = (source.get("url"), source.get("published_at"))
                    if key in by_url and by_url[key] != source:
                        raise HTTPException(409, "Research repair would change an original observation.")
                    by_url[key] = source
                by_channel = {r["channel"]: r for r in previous.get("reviews", [])}
                for review in reviews:
                    old = by_channel.get(review["channel"])
                    if old and old.get("coverage_recorded") and old != review:
                        raise HTTPException(409, "Research repair would change an already recorded review.")
                    by_channel[review["channel"]] = review
                if len(by_url) > 12:
                    raise HTTPException(422, "Research repair exceeds the row source limit.")
                history[row.row_id] = previous
                repair = {"listing": row.listing, "identity": row.identity, "sources": list(by_url.values()),
                          "reviews": list(by_channel.values()), "base_digest": previous["digest"],
                          "repair_submission_digest": value["digest"]}
                value = {**repair, "digest": digest(repair)}
            elif row.base_digest and row.row_id not in saved:
                raise HTTPException(409, "Research repair requires an original checkpoint.")
            saved[row.row_id] = value
        request.result = {**(request.result or {}), "research_packet": saved, "research_history": history}
        relay.record_stage_event(db, request, "threat.research_checkpoint", status="running",
                                 rows=len(seen), total_rows=len(saved), evidence_hash=digest([saved[key]["digest"] for key in sorted(seen)]))
        heartbeat(request, now)
        await db.commit()
        return {"request_id": str(request_id), "research_digests": {key: saved[key]["digest"] for key in seen},
                "review_channels": {key: sorted(r["channel"] for r in saved[key].get("reviews", []) if r.get("coverage_recorded")) for key in seen}}
    if body.collect_rows is not None or body.recover_rows is not None:
        if news_only:
            raise HTTPException(409, "News-only request: official evidence collectors are disabled.")
        keys = body.collect_rows if body.collect_rows is not None else body.recover_rows
        recovery = body.recover_rows is not None
        indexed = {row["row_id"]: row for row in request.roster}
        if len(set(keys)) != len(keys) or any(key not in indexed for key in keys):
            raise HTTPException(422, "Evidence collection must match unique frozen rows.")
        # Save before native scoring; retry an identical batch without another
        # network read. The same claim and containment gate apply.
        saved = dict((request.result or {}).get("evidence_packet", {}))
        history = dict((request.result or {}).get("evidence_history", {}))
        if recovery and any(key not in saved for key in keys):
            raise HTTPException(409, "Recovery requires an original checkpoint.")
        pending = ([indexed[key] for key in keys if key not in history and engine.recoverable(saved[key])]
                   if recovery else [indexed[key] for key in keys if key not in saved])
        if pending:
            from .native_threat_collection import collect
            cache = await prior_documents(db, request, pending)
            options = {"reusable": cache} if cache else {}
            if recovery:
                options["recovery"] = {row["row_id"]: saved[row["row_id"]] for row in pending}
            collected = await collect(request.market, pending, utc_stamp(request.requested_at), **options)
            await require_publication_scope(db, request, body, datetime.now(UTC))
            if recovery:
                for key, packet in collected.items():
                    if key not in options["recovery"] or not engine.valid_packet(packet):
                        raise HTTPException(409, "Recovery returned an invalid evidence packet.")
                    before = saved[key]
                    history[key] = before
                    changed = {k: v for k, v in packet.items() if k != "digest"}
                    changed["recovered_from_digest"] = before["digest"]
                    collected[key] = {**changed, "digest": digest(changed)}
            saved.update(collected)
            request.result = {**(request.result or {}), "evidence_packet": saved, "evidence_history": history}
            relay.record_stage_event(db, request, "threat.evidence_checkpoint", status="running",
                                     rows=len(pending), total_rows=len(saved))
        heartbeat(request, datetime.now(UTC))
        await db.commit()
        return {"request_id": str(request_id), "evidence": {key: saved[key] for key in keys if key in saved}}
    if request.status != "publishing":
        request.status = "publishing"
        relay.record_stage_event(db, request, "threat.publication_ready", status="publishing")
    heartbeat(request, now)
    await db.commit()
    return relay.receipt(request, now)


@router.post("/requests/{request_id}/publish")
async def publish(request_id: UUID, body: Annotated[Publication | news.NewsPublication, Field(discriminator="score_version")], response: Response,
                  access: WorkerAccess = Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    request = await owned_request(db, access, request_id, lock=True)
    now = datetime.now(UTC)
    result_digest = digest(body.model_dump(mode="json"))
    if request.published_at:
        if request.result_digest == result_digest:
            return relay.receipt(request, now)
        raise HTTPException(409, "Publication already exists for this request.")
    await require_publication_scope(db, request, body, now)
    if body.score_version != relay.request_version(request):
        raise HTTPException(409, "Publication evidence standard disagrees with the frozen request.")
    try:
        if isinstance(body, news.NewsPublication):
            status, result = news.evaluate(request.roster, body, (request.result or {}).get("research_packet", {}))
        else:
            status, result = evaluate(request.roster, body, cutoff=utc_stamp(request.requested_at), now=now,
                                      archived=await relay.archived_evidence(db, request),
                                      evidence=(request.result or {}).get("evidence_packet"),
                                      research=(request.result or {}).get("research_packet"), genuine=True)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    # The frozen membership, proof fence and lease must still qualify after
    # reading/evaluating evidence, not just when publication started.
    now = datetime.now(UTC)
    await require_publication_scope(db, request, body, now)
    if settings.native_threat_scheduler_identity:
        result["scheduler_identity"] = settings.native_threat_scheduler_identity
    relay.attempt_history(request, request.wake_attempts, published_at=now.isoformat())
    for key in ("evidence_history", "research_history", relay.RELAY_HISTORY):
        if (request.result or {}).get(key):
            result[key] = request.result[key]
    result["evidence_engine_version"] = news.VERSION if isinstance(body, news.NewsPublication) else engine.VERSION
    request.status, request.result, request.result_digest = status, result, result_digest
    request.detail = relay.FAILURES.get(body.failure)
    request.published_at = now
    relay.record_stage_event(db, request, "threat.published", status=status, finished_at=now.isoformat(),
                             assessed=result.get("assessed", 0), listings=len(request.roster),
                             result_digest=result_digest, reason=body.failure)
    await db.commit()
    return relay.receipt(request, now)


@router.get("/requests/{request_id}/receipt")
async def read_receipt(request_id: UUID, response: Response, access: WorkerAccess = Depends(admitted_owner),
                       db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return relay.receipt(await owned_request(db, access, request_id), datetime.now(UTC))



