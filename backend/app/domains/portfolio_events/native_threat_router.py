"""Private server-to-server relay. Gmail is a wake-up, never a credential."""

from datetime import UTC, datetime
from secrets import compare_digest
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, model_validator
from sqlalchemy import select

from app.core.config import settings
from app.domains.scorecards.market_archive import utc_stamp
from app.domains.scorecards.universe import digest
from app.infrastructure.database.session import get_async_db

from . import native_threat as relay
from .native_threat_evidence import Publication, PublicationScope, RelayModel, evaluate
from .native_threat_model import NativeThreatRequest as Request

router = APIRouter(prefix="/portfolio-threat-relay", tags=["native-threat-relay"])
bearer = HTTPBearer(auto_error=False)


class Claim(RelayModel):
    trigger: Literal["stage2", "periodic"] | None = None
    request_id: UUID | None = None
    scheduled_for: AwareDatetime | None = None

    @model_validator(mode="after")
    def scope_matches_trigger(self):
        if (self.request_id and self.scheduled_for) or (not self.request_id and self.trigger != "periodic"):
            raise ValueError("Use the exact Gmail wake-up request ID or an independent periodic slot.")
        return self


async def admitted_owner(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db=Depends(get_async_db)):
    owner = settings.native_threat_owner_id
    if problem := relay.admission(owner):
        raise HTTPException(503, problem)
    secret = settings.native_threat_relay_secret.get_secret_value()
    if not credentials or not compare_digest(credentials.credentials.encode(), secret.encode()):
        raise HTTPException(401, "The native relay worker credential is required.", headers={"WWW-Authenticate": "Bearer"})
    if not await relay.relay_owner(db, owner):
        raise HTTPException(403, "The native relay account or its private wake-up inbox is not verified.")
    return owner


async def owned_request(db, owner, request_id, *, lock=False):
    query = select(Request).where(Request.id == str(request_id), Request.user_id == owner)
    request = await db.scalar(query.with_for_update() if lock else query)
    if not request:
        raise HTTPException(404, "Native Threat Analysis request not found.")
    return request


@router.post("/claim")
async def claim(body: Claim, response: Response, owner=Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    if body.request_id:
        request = await owned_request(db, owner, body.request_id, lock=True)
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
            packets.append(relay.receipt(request, now))
            continue
        request.attempts += 1
        request.status, request.claimed_at = "running", now
        request.lease, request.lease_until = str(uuid4()), min(now + relay.LEASE_TIME, utc_stamp(request.expires_at))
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
async def ready(request_id: UUID, body: PublicationScope, response: Response, owner=Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    request = await owned_request(db, owner, request_id, lock=True)
    await require_publication_scope(db, request, body, now)
    request.status = "publishing"
    await db.commit()
    return relay.receipt(request, now)


@router.post("/requests/{request_id}/publish")
async def publish(request_id: UUID, body: Publication, response: Response, owner=Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    request = await owned_request(db, owner, request_id, lock=True)
    result_digest = digest(body.model_dump(mode="json"))
    if request.published_at:
        if request.result_digest == result_digest:
            return relay.receipt(request, now)
        raise HTTPException(409, "Publication already exists for this request.")
    await require_publication_scope(db, request, body, now)
    try:
        status, result = evaluate(request.roster, body, cutoff=utc_stamp(request.requested_at), now=now,
                                  archived=await relay.archived_evidence(db, request))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.rows and settings.native_threat_scheduler_identity:
        result["scheduler_identity"] = settings.native_threat_scheduler_identity
    request.status, request.result, request.result_digest = status, result, result_digest
    request.detail = relay.FAILURES.get(body.failure)
    request.published_at = now
    await db.commit()
    return relay.receipt(request, now)


@router.get("/requests/{request_id}/receipt")
async def read_receipt(request_id: UUID, response: Response, owner=Depends(admitted_owner), db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return relay.receipt(await owned_request(db, owner, request_id), datetime.now(UTC))
