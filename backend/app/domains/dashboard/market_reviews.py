"""Verify a repository-authorized content digest before persisting the private report."""
import asyncio
from datetime import date, datetime, time, timezone
from hashlib import sha256
from time import monotonic
from uuid import NAMESPACE_URL, uuid5
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import String, case, cast, func, select
from sqlalchemy.dialects.postgresql import insert

from app.domains.auth.dependencies import get_current_user
from app.domains.dashboard.market_review_v2 import CombinedEdition, EditionSlot, PortfolioItem, slot_for, receipt_key
from app.domains.dashboard.market_review_access import worker_owner, owner_matches
from app.domains.dashboard.market_review_schema import COLUMNS, IST, Edition
from app.infrastructure.database.outbox.models import OutboxMessage as Publication
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/market-reviews")
TOPIC = "dashboard.market_review.published.v1"
EARLY_TOPIC = "dashboard.market_review.early.v1"
TOPICS = {"daily": TOPIC, "early": EARLY_TOPIC, "morning": "dashboard.market_review.morning.v2",
          "evening": "dashboard.market_review.evening.v2"}
Slot = Literal["daily", "early", "morning", "evening"]
MAX_BYTES = 192 * 1024
RECEIPTS = "https://raw.githubusercontent.com/tarunxt/investment-engine/market-review-receipts/receipts"
_lookup_lock = asyncio.Lock()
_cached_digests: dict[str, tuple[float, str | None]] = {}


async def authorized_digest(key: str):
    async with _lookup_lock:
        now = monotonic()
        cached = _cached_digests.get(key)
        if cached and cached[0] > now:
            return cached[1]
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                result = await client.get(f"{RECEIPTS}/{key}.sha256")
            if result.status_code != 404:
                result.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(503, "Publication authority unavailable. Retry with the same file.") from exc
        digest = result.text.strip() if result.status_code == 200 else None
        if len(_cached_digests) >= 64:
            _cached_digests.pop(next(iter(_cached_digests)))
        _cached_digests[key] = (now + (120 if digest else 10), digest)
        return digest


def edition_key(day: date, slot: Slot):
    return receipt_key(day, slot)


def edition_id(day: date, slot: Slot):
    # Both generations of the 06:00 publisher compete for the same unique
    # database key. Their receipt paths/topics and response shapes stay distinct.
    storage_slot = "daily" if slot == "morning" else slot
    return uuid5(NAMESPACE_URL, f"https://cred-x.in/dashboard/market-reviews/{edition_key(day, storage_slot)}")


async def stored_receipt(db, day, slot: Slot):
    query = select(Publication.payload["sha256"].as_string(), Publication.published_at).where(
        Publication.id == edition_id(day, slot), Publication.topic == TOPICS[slot])
    row = (await db.execute(query)).one_or_none()
    if row is not None:
        result = {"date": day, "sha256": row[0], "published_at": row[1].replace(tzinfo=timezone.utc)}
        if slot in ("morning", "evening"):
            result["slot"] = slot
        return result
    return None


@router.get("/receipts/{day}")
async def get_receipt(day: date, response: Response, slot: Slot = "daily", db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "no-store"
    row = await stored_receipt(db, day, slot)
    if not row:
        raise HTTPException(404, "No published edition on this date")
    return row


@router.get("/context/{day}/{slot}")
async def producer_context(day: date, slot: EditionSlot, request: Request, response: Response, db=Depends(get_async_db)):
    from .market_review_context import market_context
    owner = await worker_owner(db, day, slot, request.headers.get("authorization"), authorized_digest)
    response.headers["Cache-Control"] = "private, no-store"
    cutoff = datetime.combine(day, time(6 if slot == "morning" else 18), IST)
    return {market: await market_context(db, owner.id, market, cutoff) for market in ("india", "us")}


@router.post("/preflight/{day}/{slot}")
async def preflight(day: date, slot: EditionSlot, request: Request, db=Depends(get_async_db)):
    owner = await worker_owner(db, day, slot, request.headers.get("authorization"), authorized_digest)
    return await save(request, db, day=day, requested_slot=slot, owner_id=owner.id, preflight=True)


@router.post("/publish/{day}/{slot}")
async def publish_combined(day: date, slot: EditionSlot, request: Request, db=Depends(get_async_db)):
    owner = await worker_owner(db, day, slot, request.headers.get("authorization"), authorized_digest, publication=True)
    return await save(request, db, day=day, requested_slot=slot, owner_id=owner.id)


@router.post("/publish")
async def publish(request: Request, db=Depends(get_async_db)):
    return await save(request, db)


async def save(request, db, *, day=None, requested_slot=None, owner_id=None, preflight=False):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > (2 * MAX_BYTES if owner_id else MAX_BYTES):
            raise HTTPException(413, "Edition is too large")
        body.extend(chunk)
    try:
        edition = (CombinedEdition if owner_id else Edition).model_validate_json(bytes(body))
    except ValidationError as error:
        raise HTTPException(422, "Invalid edition. Validate the file locally with the producer.") from error
    if edition.cutoff > datetime.now(timezone.utc):
        raise HTTPException(422, "The edition cutoff is in the future")
    digest = sha256(body).hexdigest()
    slot = slot_for(edition)
    if owner_id and (edition.date != day or slot != requested_slot):
        raise HTTPException(422, "Edition differs from authorized date or slot")
    if preflight:
        await verify_archived_inputs(db, owner_id, edition)
        return {"date": day, "slot": slot, "sha256": digest, "status": "validated"}
    existing = await stored_receipt(db, edition.date, slot)
    if existing:
        if existing["sha256"] != digest:
            raise HTTPException(409, "A different edition is already archived")
        return existing
    if await authorized_digest(edition_key(edition.date, slot)) != digest:
        raise HTTPException(403, "Edition does not match its repository publication receipt")
    # Pre-published events have no job, dispatch state or worker side effects.
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    statement = insert(Publication).values(
        id=edition_id(edition.date, slot), topic=TOPICS[slot], payload={**edition.model_dump(mode="json", exclude_unset=True), "sha256": digest, **({"owner_id": owner_id} if owner_id else {})},
        created_at=now, published_at=now, attempts=0)
    await db.execute(statement.on_conflict_do_nothing(index_elements=[Publication.id]))
    await db.commit()
    saved = await stored_receipt(db, edition.date, slot)
    if saved is None:
        counterpart = {"morning": "daily", "daily": "morning"}.get(slot)
        if counterpart and await stored_receipt(db, edition.date, counterpart):
            raise HTTPException(409, "The 06:00 edition already exists under the other contract")
        raise HTTPException(503, "Could not confirm stored edition")
    if saved["sha256"] != digest:
        raise HTTPException(409, "A different edition is already archived")
    return saved


async def verify_archived_inputs(db, owner_id, edition):
    from .market_review_context import market_context
    for market in ("india", "us"):
        submitted = getattr(edition.portfolios, market)
        actual = await market_context(db, owner_id, market, edition.cutoff)
        # A partially unassessed editorial report can still be published, but its
        # claims about holdings, existing notifications and threat receipts must match.
        for key in ("captured_at", "freshness", "holdings_count", "listings", "notifications", "threats"):
            value = getattr(submitted, key)
            if key in ("notifications", "threats"):
                value = value.model_dump()
            if value != actual[key]:
                raise HTTPException(409, "Owner inputs differ from the retained edition; check its cutoff context")
        # Editorial assessments do not replace or remove the original observed fields.
        editorial = {"impact", "materiality", "materiality_reason"}
        original_items = [item.model_dump(exclude=editorial) for item in submitted.items]
        if any(PortfolioItem.model_validate(item).model_dump(exclude=editorial) not in original_items for item in actual["items"]):
            raise HTTPException(409, "Edition omits recorded portfolio observations")


@router.get("")
async def list_editions(response: Response, q: str = Query("", max_length=100),
                        db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    day = Publication.payload["date"].as_string()
    # Pick the official edition before searching so a hit always opens its matching content.
    ranked = select(day.label("day"), Publication.payload.label("edition"),
                    func.row_number().over(partition_by=day, order_by=case((Publication.topic == TOPIC, 0), else_=1)).label("rank")
                    ).where(Publication.topic.in_([TOPIC, EARLY_TOPIC])).subquery()
    content = ranked.c.edition
    query = select(ranked.c.day, content["bias"].as_string(), content["character"].as_string()).where(ranked.c.rank == 1)
    if q.strip():
        query = query.where(cast(content, String).icontains(q.strip(), autoescape=True))
    rows = (await db.execute(query.order_by(ranked.c.day.desc()))).all()
    return [{"date": day, "bias": bias, "character": character} for day, bias, character in rows]


@router.get("/archive")
async def archive(response: Response, q: str = Query("", max_length=100), db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    # Include early as a distinct choice even after a daily issue was published.
    content = Publication.payload
    allowed = Publication.topic.in_([TOPIC, EARLY_TOPIC])
    if owner_matches(user):
        allowed = allowed | (Publication.topic.in_([TOPICS["morning"], TOPICS["evening"]]) &
                             (content["owner_id"].as_integer() == user.id))
    query = select(Publication.topic, content["date"].as_string(), content["bias"].as_string(),
                   content["character"].as_string(), content["india"]["bias"].as_string(),
                   content["india"]["character"].as_string()).where(allowed)
    if q.strip():
        query = query.where(cast(content, String).icontains(q.strip(), autoescape=True))
    slots = {v:k for k,v in TOPICS.items()}
    entries = [{"date": d, "slot": slots[t], "bias": bias or ib, "character": character or ic}
               for t, d, bias, character, ib, ic in (await db.execute(query)).all()]
    order = {"evening": 3, "morning": 2, "daily": 1, "early": 0}
    return sorted(entries, key=lambda e: (e["date"], order[e["slot"]]), reverse=True)


@router.get("/{day}")
async def get_edition(day: date, response: Response, slot: Slot | None = None, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if slot in ("morning", "evening"):
        if not owner_matches(user):
            raise HTTPException(403, "Private owner edition")
        row = (await db.execute(select(Publication.payload, Publication.published_at).where(
            Publication.id == edition_id(day, slot), Publication.topic == TOPICS[slot],
            Publication.payload["owner_id"].as_integer() == user.id))).one_or_none()
        if row is None:
            raise HTTPException(404, "No published edition for this slot")
        return {"edition": {k:v for k,v in row.payload.items() if k not in ("owner_id", "sha256")},
                "published_at": row.published_at.replace(tzinfo=timezone.utc), "columns": COLUMNS}
    slots: tuple[Slot, ...] = (slot,) if slot else ("daily", "early")
    query = select(Publication.payload, Publication.published_at).where(
        Publication.id.in_([edition_id(day, item) for item in slots]),
        Publication.topic.in_([TOPIC, EARLY_TOPIC]),
    ).order_by(case((Publication.topic == TOPIC, 0), else_=1)).limit(1)
    row = (await db.execute(query)).one_or_none()
    if not row:
        raise HTTPException(404, "No published edition on this date")
    edition = dict(row.payload)
    edition.pop("sha256")
    return {"edition": edition, "published_at": row.published_at.replace(tzinfo=timezone.utc), "columns": COLUMNS}
