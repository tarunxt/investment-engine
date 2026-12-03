"""Publish private, timestamped copies of the existing BFS Screener 1 results."""

import asyncio
import json
from datetime import datetime, time, timedelta, timezone
from time import monotonic
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from app.domains.scorecards.research import INDIA
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.infrastructure.database.outbox.models import OutboxMessage
from app.infrastructure.database.session import AsyncSessionLocal, get_async_db

from . import market, store
from .closing_edition import publisher
from .discovery import FLAGS, passed, undecided

router = APIRouter(prefix=f"{store.router.prefix}/gpt-output", tags=["scorecards"])
REQUESTS = "https://raw.githubusercontent.com/tarunxt/investment-engine/bfs-screener-requests/requests"
TOPIC = "bottom_fishing.gpt_output.v1"
Mode = Literal["scheduled", "manual"]
Ticket = Annotated[str, StringConstraints(pattern=r"^(scheduled|manual)-([01][0-9]|2[0-3])[0-5][0-9]$")]
MANIFEST = TypeAdapter(Annotated[list[Ticket], Field(max_length=40)])
WAIT = timedelta(minutes=12)
_manifest_lock = asyncio.Lock()
_manifests = {}


def parse_timestamp(stamp):
    try:
        when = datetime.strptime(stamp, "%Y%m%d%H%M").replace(tzinfo=INDIA)
        if when.strftime("%Y%m%d%H%M") != stamp:
            raise ValueError("Noncanonical timestamp")
        return when
    except ValueError as exc:
        raise HTTPException(404, "Run receipt unavailable") from exc


def publication_id(mode, when):
    return uuid5(NAMESPACE_URL, f"https://cred-x.in/bfs-screener-1/{mode}/{when:%Y%m%d%H%M}")


def scheduled_slot(when):
    return when.weekday() < 5 and 9 <= when.hour <= 15 and when.minute == 20


def utc_naive(stamp):
    return stamp.astimezone(timezone.utc).replace(tzinfo=None)


def project(record_id, output, requested, snapshot):
    state = output["state"]
    report = state["original_results"]
    minimum = report.get("minimum", output.get("settings", {}).get("discovery", {}).get("minimum", 5))
    rows = []
    for match in report["rows"]:
        flags = {key: match.get(key) for key in FLAGS}
        qualifies = match.get("qualified", passed(flags, minimum))
        status = "qualified" if qualifies else "unconfirmed" if undecided(flags, minimum) else "excluded"
        rows.append(dict(company=match["name"], symbol=match["symbol"], exchange=match.get("exchange", "NSE"),
                         price=(match.get("columns") or {}).get("Current price"), flags=list(flags.values()), status=status))
    snapshot.update(
        status="complete" if state.get("screen_status") == "completed" else "partial",
        market_as_of=state["market_as_of"], scanned_at=report.get("at") or output["finished_at"],
        source_record_id=record_id, minimum=minimum, matches=len(rows),
        qualified=sum(row["status"] == "qualified" for row in rows),
        listings=report.get("universe_size"), awaiting_evidence=report.get("unknown"),
        discovery_pending=report.get("discovery_undecided"), source_note=report.get("error"),
        earlier_candle=datetime.fromisoformat(state["market_as_of"]) < requested.replace(
            minute=requested.minute - requested.minute % 5),
    )
    return rows


async def find_source(db, owner, mode, requested, now, version):
    scheduled = mode == "scheduled"
    since = requested if scheduled else requested - timedelta(days=7)
    until = requested + WAIT if scheduled else now
    records = await db.execute(select(ActivityLog.id, ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action == store.LIVE,
        ActivityLog.created_at >= utc_naive(since), ActivityLog.created_at <= utc_naive(until),
    ).order_by(ActivityLog.id.desc()).limit(24))
    for record_id, details in records:
        output = json.loads(details)
        state = output.get("state") or {}
        report = state.get("original_results") or {}
        if (output.get("version") != version or report.get("source") != "Cred-X cloud"
                or state.get("screen_status") not in {"completed", "partial"} or not state.get("market_as_of")):
            continue
        stamp = datetime.fromisoformat(state["market_as_of"])
        if since <= stamp <= min(now, until):
            return record_id, output
    return None


async def authorized_tickets(day):
    async with _manifest_lock:
        now = monotonic()
        cached = _manifests.get(day)
        if cached and cached[0] > now:
            return cached[1]
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                response = await client.get(f"{REQUESTS}/{day}.json")
            if response.status_code == 404:
                tickets = []
            else:
                response.raise_for_status()
                tickets = MANIFEST.validate_json(response.content)
        except (httpx.HTTPError, ValidationError) as exc:
            raise HTTPException(503, "GitHub publication authority unavailable") from exc
        _manifests.clear()
        _manifests[day] = (now + 10, tickets)
        return tickets


async def require_regular_session(when):
    if not scheduled_slot(when):
        raise HTTPException(422, "This time is outside the hourly NSE cash schedule")
    async with redis_client() as cache, httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
        holidays = await market.calendar(client, cache, when, sessions=AsyncSessionLocal)
    close = session_calendar(when.replace(hour=23, minute=59), "NSE", holidays, 1).get(when.date().isoformat())
    if not close or datetime.fromisoformat(close).time() != time(15, 30):
        raise HTTPException(422, "No regular NSE cash session on this date")


def public_receipt(header):
    # Public verification contains no query, holdings, account identifiers or stocks.
    return {field: header[field] for field in ("mode", "requested_at", "published_at", "market_as_of", "status")}


async def saved_header(db, key):
    return await db.scalar(select(OutboxMessage.payload["header"]).where(OutboxMessage.id == key, OutboxMessage.topic == TOPIC))


@router.post("/publish/{mode}/{stamp}")
async def publish(mode: Mode, stamp: str, response: Response, db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "no-store"
    requested = parse_timestamp(stamp)
    key = publication_id(mode, requested)
    if existing := await saved_header(db, key):
        return public_receipt(existing)
    now = datetime.now(INDIA)
    if requested.date() != now.date() or requested > now:
        raise HTTPException(422, "The request must be for a time reached today in IST")
    if f"{mode}-{requested:%H%M}" not in await authorized_tickets(requested.date()):
        raise HTTPException(403, "This request is missing from the dated GitHub manifest")
    if mode == "scheduled":
        await require_regular_session(requested)
    owner = await publisher(db)
    if owner is None:
        raise HTTPException(503, "Screener owner unavailable")
    version, _ = await store.read_settings(db, owner, before=utc_naive(requested) if mode == "scheduled" else None)
    source = await find_source(db, owner, mode, requested, now, version)
    if source is None and now < requested + WAIT:
        raise HTTPException(503, "Waiting for Screener 1 to save the latest completed candle", headers={"Retry-After": "30"})
    header = dict(id=str(key), mode=mode, requested_at=requested.isoformat(), published_at=now.isoformat(),
                  status="unavailable", market_as_of=None)
    rows = project(*source, requested, header) if source else []
    statement = insert(OutboxMessage).values(
        id=key, topic=TOPIC, payload=dict(owner_id=owner, header=header, rows=rows),
        created_at=utc_naive(now), published_at=utc_naive(now), attempts=0,
    )
    await db.execute(statement.on_conflict_do_nothing(index_elements=[OutboxMessage.id]))
    await db.commit()
    return public_receipt(await saved_header(db, key))


def private_response(response, user):
    response.headers["Cache-Control"] = "private, no-store"
    if user.email != OWNER_EMAIL:
        raise HTTPException(404, "GPT Screener output is unavailable for this account")


def owner_archive(owner):
    return OutboxMessage.topic == TOPIC, OutboxMessage.payload["owner_id"].as_integer() == owner


@router.get("")
async def list_runs(response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    private_response(response, user)
    query = select(OutboxMessage.payload["header"]).where(*owner_archive(user.id)).order_by(
        OutboxMessage.payload["header"]["requested_at"].as_string().desc(), OutboxMessage.id.desc(),
    ).limit(35)
    return list(await db.scalars(query))


@router.get("/receipts/{mode}/{stamp}")
async def receipt(mode: Mode, stamp: str, response: Response, db=Depends(get_async_db)):
    response.headers["Cache-Control"] = "no-store"
    header = await saved_header(db, publication_id(mode, parse_timestamp(stamp)))
    if header is None:
        raise HTTPException(404, "Run receipt unavailable")
    return public_receipt(header)


@router.get("/{run_id}")
async def get_run(run_id: UUID, response: Response, db=Depends(get_async_db), user=Depends(get_current_user)):
    private_response(response, user)
    snapshot = await db.scalar(select(OutboxMessage.payload).where(OutboxMessage.id == run_id, *owner_archive(user.id)))
    if snapshot is None:
        raise HTTPException(404, "Screener run unavailable")
    return {"header": snapshot["header"], "rows": snapshot["rows"]}
