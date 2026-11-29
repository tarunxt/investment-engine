"""Verify a repository-authorized content digest before persisting the private report."""
import asyncio
from datetime import date, datetime, timezone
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
from app.domains.dashboard.market_review_schema import COLUMNS, IST, Edition
from app.infrastructure.database.outbox.models import OutboxMessage as Publication
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/market-reviews")
TOPIC = "dashboard.market_review.published.v1"
EARLY_TOPIC = "dashboard.market_review.early.v1"
Slot = Literal["daily", "early"]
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
    return day.isoformat() + (".early" if slot == "early" else "")


def edition_id(day: date, slot: Slot):
    return uuid5(NAMESPACE_URL, f"https://cred-x.in/dashboard/market-reviews/{edition_key(day, slot)}")


async def stored_receipt(db, day, slot: Slot):
    query = select(Publication.payload["sha256"].as_string(), Publication.published_at).where(
        Publication.id == edition_id(day, slot), Publication.topic == (EARLY_TOPIC if slot == "early" else TOPIC))
    row = (await db.execute(query)).one_or_none()
    if row is not None:
        return {"date": day, "sha256": row[0], "published_at": row[1].replace(tzinfo=timezone.utc)}
    return None


@router.get("/receipts/{day}")
async def get_receipt(day: date, response: Response, slot: Slot = "daily", db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "no-store"
    row = await stored_receipt(db, day, slot)
    if not row:
        raise HTTPException(404, "No published edition on this date")
    return row


@router.post("/publish")
async def publish(request: Request, db=Depends(get_async_db)):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Edition is too large")
        body.extend(chunk)
    try:
        edition = Edition.model_validate_json(bytes(body))
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_input=False, include_context=False)) from error
    if edition.cutoff > datetime.now(timezone.utc):
        raise HTTPException(422, "The edition cutoff is in the future")
    digest = sha256(body).hexdigest()
    slot: Slot = "early" if edition.cutoff.astimezone(IST).hour < 6 else "daily"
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
        id=edition_id(edition.date, slot), topic=EARLY_TOPIC if slot == "early" else TOPIC, payload={**edition.model_dump(mode="json"), "sha256": digest},
        created_at=now, published_at=now, attempts=0)
    await db.execute(statement.on_conflict_do_nothing(index_elements=[Publication.id]))
    await db.commit()
    saved = await stored_receipt(db, edition.date, slot)
    if saved is None:
        raise HTTPException(503, "Could not confirm stored edition")
    if saved["sha256"] != digest:
        raise HTTPException(409, "A different edition is already archived")
    return saved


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


@router.get("/{day}")
async def get_edition(day: date, response: Response, slot: Slot | None = None, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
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
