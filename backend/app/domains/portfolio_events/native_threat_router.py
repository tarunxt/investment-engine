"""Private server-to-server relay. Gmail is a wake-up, never a credential."""

from dataclasses import dataclass
from datetime import UTC, datetime
from secrets import compare_digest
from typing import Literal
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

    @model_validator(mode="after")
    def checkpoint_kind(self):
        if self.collect_rows is not None and self.research_rows is not None:
            raise ValueError("Use one evidence checkpoint type at a time")
        return self


class Claim(RelayModel):
    trigger: Literal["stage2", "periodic"] | None = None
    request_id: UUID | None = None
    scheduled_for: AwareDatetime | None = None

    @model_validator(mode="after")
    def scope_matches_trigger(self):
        if (self.request_id and self.scheduled_for) or (not self.request_id and self.trigger != "periodic"):
            raise ValueError("Use the exact Gmail wake-up request ID or an independent periodic slot.")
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
        status = relay.receipt(request, now)["status"]
        if status in relay.TERMINAL or status in {"running", "awaiting_publication"}:
            packets.append(relay.receipt(request, now))
            continue
        if not await relay.request_is_current(db, request):
            request.status, request.detail = "superseded", "The saved roster or accepted Stage 2 revision changed."
            relay.record_stage_event(db, request, "threat.superseded", status="superseded")
            packets.append(relay.receipt(request, now))
            continue
        request.attempts += 1
        request.status, request.claimed_at = "running", now
        request.lease, request.lease_until = str(uuid4()), min(now + relay.LEASE_TIME, utc_stamp(request.expires_at))
        relay.record_stage_event(db, request, "threat.claimed", status="running", started_at=now.isoformat(),
                                 listings=len(request.roster), retry=request.attempts > 1)
        evidence = await relay.archived_evidence(db, request)
        rows = [{**row, "saved_primary_evidence": list(evidence.get((row["listing"], row["identity"]), {}).values())[:10]}
                for row in request.roster]
        packets.append({**relay.receipt(request, now), "lease": request.lease, "lease_until": request.lease_until,
                        "roster_digest": request.roster_digest, "rows": rows})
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


@router.post("/requests/{request_id}/ready")
async def ready(request_id: UUID, body: Ready, response: Response,
                access: WorkerAccess = Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    request = await owned_request(db, access, request_id, lock=True)
    await require_publication_scope(db, request, body, now)
    if body.research_rows is not None:
        indexed = {row["row_id"]: row for row in request.roster}
        saved = dict((request.result or {}).get("research_packet", {}))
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
                group = host_group(source.url, request.market)
                index_group = host_group(source.index_url, request.market) if source.index_url else None
                in_window = source.published_at is not None and cutoff - LOOKBACK <= source.published_at <= cutoff
                checked = utc_stamp(request.claimed_at) <= source.checked_at <= now and (source.published_at is None or source.published_at <= source.checked_at)
                # Native observations are retained with explicit provenance.
                # Never fetch submitted URLs, treat them as an official archive
                # match, or permit one to create a critical alert.
                records.append({**source.model_dump(mode="json"), "url": source.url if group else None,
                                "index_url": source.index_url if index_group in PRIMARY[request.market] else None,
                                "primary": group in PRIMARY[request.market],
                                "eligible_context": bool(row.identity and group and in_window and checked),
                                "window_match": in_window, "retrieval_match": checked,
                                "verification": "native_research_only"})
            value = {"listing": row.listing, "identity": row.identity, "sources": records}
            value["digest"] = digest(value)
            if row.row_id in saved and saved[row.row_id]["digest"] != value["digest"]:
                raise HTTPException(409, "Research checkpoint already exists for this row.")
            saved[row.row_id] = value
        request.result = {**(request.result or {}), "research_packet": saved}
        relay.record_stage_event(db, request, "threat.research_checkpoint", status="running",
                                 rows=len(seen), total_rows=len(saved), evidence_hash=digest([saved[key]["digest"] for key in sorted(seen)]))
        await db.commit()
        return {"request_id": str(request_id), "research_digests": {key: saved[key]["digest"] for key in seen}}
    if body.collect_rows is not None:
        indexed = {row["row_id"]: row for row in request.roster}
        if len(set(body.collect_rows)) != len(body.collect_rows) or any(key not in indexed for key in body.collect_rows):
            raise HTTPException(422, "Evidence collection must match unique frozen rows.")
        # Save before native scoring; retry an identical batch without another
        # network read. The same claim and containment gate apply.
        saved = dict((request.result or {}).get("evidence_packet", {}))
        pending = [indexed[key] for key in body.collect_rows if key not in saved]
        if pending:
            from .native_threat_collection import collect
            collected = await collect(request.market, pending, utc_stamp(request.requested_at))
            await require_publication_scope(db, request, body, datetime.now(UTC))
            saved.update(collected)
            request.result = {**(request.result or {}), "evidence_packet": saved}
            relay.record_stage_event(db, request, "threat.evidence_checkpoint", status="running",
                                     rows=len(pending), total_rows=len(saved))
        await db.commit()
        return {"request_id": str(request_id), "evidence": {key: saved[key] for key in body.collect_rows if key in saved}}
    if request.status != "publishing":
        request.status = "publishing"
        relay.record_stage_event(db, request, "threat.publication_ready", status="publishing")
    await db.commit()
    return relay.receipt(request, now)


@router.post("/requests/{request_id}/publish")
async def publish(request_id: UUID, body: Publication, response: Response,
                  access: WorkerAccess = Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    request = await owned_request(db, access, request_id, lock=True)
    result_digest = digest(body.model_dump(mode="json"))
    if request.published_at:
        if request.result_digest == result_digest:
            return relay.receipt(request, now)
        raise HTTPException(409, "Publication already exists for this request.")
    await require_publication_scope(db, request, body, now)
    try:
        status, result = evaluate(request.roster, body, cutoff=utc_stamp(request.requested_at), now=now,
                                  archived=await relay.archived_evidence(db, request),
                                  evidence=(request.result or {}).get("evidence_packet"),
                                  research=(request.result or {}).get("research_packet"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if settings.native_threat_scheduler_identity:
        result["scheduler_identity"] = settings.native_threat_scheduler_identity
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


