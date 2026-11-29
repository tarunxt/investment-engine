"""Verify a repository-authorized content digest before persisting the private report."""
import asyncio
from datetime import date, datetime, timezone
from hashlib import sha256
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import String, cast, select
from sqlalchemy.dialects.postgresql import insert

from app.domains.auth.dependencies import get_current_user
from app.domains.dashboard.market_review_schema import COLUMNS, Edition
from app.infrastructure.database.outbox.models import OutboxMessage as Publication
from app.infrastructure.database.session import get_async_db

router = APIRouter(prefix="/market-reviews")
TOPIC = "dashboard.market_review.published.v1"
MAX_BYTES = 192 * 1024
RECEIPTS = "https://raw.githubusercontent.com/tarunxt/investment-engine/market-review-receipts/receipts"
_lookup_lock = asyncio.Lock()
_cached_digests: dict[date, tuple[float, str | None]] = {}


async def authorized_digest(day: date):
    async with _lookup_lock:
        now = monotonic()
        cached = _cached_digests.get(day)
        if cached and cached[0] > now:
            return cached[1]
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                result = await client.get(f"{RECEIPTS}/{day.isoformat()}.sha256")
            if result.status_code != 404:
                result.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(503, "Publication authority unavailable. Retry with the same file.") from exc
        digest = result.text.strip() if result.status_code == 200 else None
        if len(_cached_digests) >= 64:
            _cached_digests.pop(next(iter(_cached_digests)))
        _cached_digests[day] = (now + (120 if digest else 10), digest)
        return digest


def edition_id(day: date):
    return uuid5(NAMESPACE_URL, f"https://cred-x.in/dashboard/market-reviews/{day.isoformat()}")


async def stored_receipt(db, day):
    query = select(Publication.payload["sha256"].as_string(), Publication.published_at).where(
        Publication.id == edition_id(day), Publication.topic == TOPIC)
    row = (await db.execute(query)).one_or_none()
    if row is not None:
        return {"date": day, "sha256": row[0], "published_at": row[1].replace(tzinfo=timezone.utc)}
    return None


@router.get("/receipts/{day}")
async def get_receipt(day: date, response: Response, db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "no-store"
    row = await stored_receipt(db, day)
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
    existing = await stored_receipt(db, edition.date)
    if existing:
        if existing["sha256"] != digest:
            raise HTTPException(409, "A different edition is already archived")
        return existing
    if await authorized_digest(edition.date) != digest:
        raise HTTPException(403, "Edition does not match its repository publication receipt")
    # Pre-published events have no job, dispatch state or worker side effects.
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    statement = insert(Publication).values(
        id=edition_id(edition.date), topic=TOPIC, payload={**edition.model_dump(mode="json"), "sha256": digest},
        created_at=now, published_at=now, attempts=0)
    await db.execute(statement.on_conflict_do_nothing(index_elements=[Publication.id]))
    await db.commit()
    saved = await stored_receipt(db, edition.date)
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
    query = select(day, Publication.payload["bias"].as_string(), Publication.payload["character"].as_string()).where(Publication.topic == TOPIC)
    if q.strip():
        # Literal search, including tickers, dates and themes retained in the edition.
        query = query.where(cast(Publication.payload, String).icontains(q.strip(), autoescape=True))
    rows = (await db.execute(query.order_by(day.desc()))).all()
    return [{"date": day, "bias": bias, "character": character} for day, bias, character in rows]


@router.get("/{day}")
async def get_edition(day: date, response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    row = (await db.execute(select(Publication.payload, Publication.published_at).where(
        Publication.id == edition_id(day), Publication.topic == TOPIC))).one_or_none()
    if not row:
        raise HTTPException(404, "No published edition on this date")
    edition = dict(row.payload)
    edition.pop("sha256")
    return {"edition": edition, "published_at": row.published_at.replace(tzinfo=timezone.utc), "columns": COLUMNS}
