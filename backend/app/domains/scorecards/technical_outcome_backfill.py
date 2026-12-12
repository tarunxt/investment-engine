"""Bounded background work for matured, frozen Technical outcome labels."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from sqlalchemy import String, cast, or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.domains.runs.models import AutoRebalanceWorkflow as Workflow

from . import market_archive, storage, technical_outcome_evidence as evidence
from .storage import Stage
from .technical_outcome_models import TechnicalOutcomeBatch as Batch

log = logging.getLogger(__name__)

PAGE_SIZE = 12
RETRY = timedelta(hours=12)


@dataclass(frozen=True)
class Work:
    attempt_id: int
    portfolio: str
    token: str
    cursor: int
    observations: dict
    rows: list
    calendar_events: list


def due(now):
    data = Stage.summary_json
    return (
        select(Stage, Workflow.portfolio, Batch).select_from(Stage).join(Workflow)
        .outerjoin(Batch, Batch.attempt_id == Stage.id)
        .where(
            storage.of_kind("attempt"),
            Workflow.portfolio.in_(("india", "indmoney_us")),
            Stage.created_at <= (now - timedelta(days=20)).replace(tzinfo=None),
            Stage.status.in_(("completed", "partial", "unassessed")),
            data["card"].as_string() == "technical",
            cast(data["result"]["scoring_version"].as_string(), String) == "3",
            data["recovered_from"].as_string().is_(None),
            data["technical_evidence_id"].as_string().is_(None),
            or_(Batch.attempt_id.is_(None), Batch.next_check_at <= now),
            or_(Batch.lease_until.is_(None), Batch.lease_until <= now),
            or_(Batch.attempt_id.is_(None), Batch.status == "pending"),
        )
        .order_by(Batch.next_check_at.asc().nullsfirst(), Stage.created_at, Stage.id)
    )


async def has_due(db, now):
    return (await db.execute(due(now).limit(1))).first() is not None


async def claim(sessions, now):
    async with sessions.begin() as db:
        selected = (await db.execute(due(now).limit(1).with_for_update(of=Stage, skip_locked=True))).first()
        if selected is None:
            return None
        stage, portfolio, _ = selected
        batch = await db.get(Batch, stage.id, populate_existing=True)
        if batch is None:
            batch = Batch(attempt_id=stage.id, status="pending", observations={}, cursor=0, next_check_at=now)
            db.add(batch)
        elif (batch.status != "pending" or market_archive.utc_stamp(batch.next_check_at) > now
              or batch.lease_until and market_archive.utc_stamp(batch.lease_until) > now):
            return None
        batch.lease_token = uuid4().hex
        batch.lease_until = now + timedelta(minutes=3)
        data = stage.summary_json
        settings = data.get("settings")
        packet_id = settings.get("packet_id") if isinstance(settings, dict) else None
        events = []
        if portfolio == "india" and isinstance(packet_id, int):
            events = await db.scalar(select(Stage.summary_json["research"]["calendar_events"]).where(
                Stage.id == packet_id, Stage.workflow_id == stage.workflow_id, storage.of_kind("packet"),
            )) or []
        result = data.get("result")
        rows = result.get("rows") if isinstance(result, dict) else None
        return Work(stage.id, portfolio, batch.lease_token, batch.cursor, batch.observations,
                    rows if isinstance(rows, list) else [], events)


async def finish(sessions, work, observations, count, now):
    async with sessions.begin() as db:
        batch = await db.scalar(select(Batch).where(Batch.attempt_id == work.attempt_id).with_for_update())
        if batch is None or batch.lease_token != work.token:
            return False
        cursor = work.cursor + PAGE_SIZE
        batch.observations = {**work.observations, **observations}
        if len(batch.observations) == count:
            batch.status = "complete"
        batch.cursor = cursor if cursor < count else 0
        batch.next_check_at = now + (timedelta(minutes=5) if batch.cursor else RETRY)
        batch.lease_until = None
        batch.lease_token = None
        return True


async def collect_group(sessions, client, decisions, calendar, *, us, india_open):
    market = "us" if us else "india"
    identities = {item.source_listing: item.identity for item in decisions}
    conflicts = {item.source_listing for item in decisions if identities[item.source_listing] != item.identity}
    decisions = [item for item in decisions if item.source_listing not in conflicts]
    if not decisions:
        return {}
    identities = {listing: identity for listing, identity in identities.items() if listing not in conflicts}
    days = list(calendar)
    start, entry, end = days[0], days[1], days[-1]
    points = calendar if us else {day: calendar[day] for day in (start, entry, days[5], end)}
    now = datetime.now(timezone.utc)
    try:
        async with sessions() as db:
            archive = await market_archive.read_bars(db, market, identities, points, now)
            actions = {} if us else await market_archive.read_action_windows(
                db, identities, {listing: (start, end) for listing in identities}, now,
            )
    except (SQLAlchemyError, OSError):
        log.warning("Technical outcome archive unavailable for %s", market, exc_info=True)
        archive, actions = {}, {}

    output = {}
    remaining = []
    for item in decisions:
        label = evidence.outcome(item, calendar, archive.get(item.source_listing, {}),
                                 actions.get(item.source_listing), us=us, observed_at=now, india_open=india_open)
        if label is None:
            remaining.append(item)
        else:
            output[item.listing] = label
    if not remaining:
        return output

    missing = {item.source_listing: item.identity for item in remaining}
    fetched_actions = {}
    if us:
        fresh = await evidence.us_prices(client, calendar, remaining)
    else:
        venue = remaining[0].source_listing.partition(":")[0]
        eligible = {item.identity for item in remaining
                    if venue == "NSE" or item.uses_nse_actions}
        fresh, fetched_actions = await asyncio.gather(
            evidence.india_prices(client, venue, points, missing),
            evidence.india_actions(client, start, end, eligible),
        )
    now = datetime.now(timezone.utc)
    for item in remaining:
        just_fetched = fresh.get(item.source_listing, {})
        history = just_fetched if us else {**archive.get(item.source_listing, {}), **just_fetched}
        action_window = fetched_actions.get(item.identity) or actions.get(item.source_listing)
        label = evidence.outcome(item, calendar, history, action_window, us=us, observed_at=now, india_open=india_open)
        if label is not None:
            output[item.listing] = label

    try:
        async with sessions.begin() as db:
            await market_archive.store_bars(db, market, missing, fresh)
            if fetched_actions:
                sample = next(iter(fetched_actions.values()))
                await market_archive.store_action_windows(
                    db, missing, start, end, {identity: item["actions"] for identity, item in fetched_actions.items()},
                    sample["url"], sample["observed_at"],
                )
    except (SQLAlchemyError, OSError):
        log.warning("Technical outcome archive write deferred for %s", market, exc_info=True)
    return output


async def run_batch(sessions):
    now = datetime.now(timezone.utc)
    work = await claim(sessions, now)
    if work is None:
        return {"claimed": False, "verified": 0}
    us = work.portfolio == "indmoney_us"
    eligible = {}
    for row in work.rows:
        if item := evidence.freeze(row, us=us):
            eligible.setdefault(item.listing, item)
    page = list(eligible.values())[work.cursor:work.cursor + PAGE_SIZE]
    due_items = [item for item in page if item.listing not in work.observations]
    observations = {}
    try:
        if due_items:
            async with asyncio.timeout(75), httpx.AsyncClient(
                timeout=5, headers={"User-Agent": evidence.us_market.AGENT}, follow_redirects=False,
            ) as client:
                events = [] if us else await evidence.india_calendar(client, work.calendar_events)
                groups = defaultdict(list)
                for item in due_items:
                    groups[("" if us else item.source_listing.partition(":")[0], item.day)].append(item)
                for (venue, day), items in groups.items():
                    schedule = evidence.venue_calendar(day, venue, now, events, us=us)
                    comparable = [item for item in items if evidence.horizon(item, schedule)]
                    if comparable:
                        interval = evidence.horizon(comparable[0], schedule)
                        opening = None if us else evidence.regular_india_open(venue, interval, events)
                        observations.update(await collect_group(
                            sessions, client, comparable, interval, us=us, india_open=opening,
                        ))
    except TimeoutError:
        log.warning("Technical outcome collection deadline reached for attempt %s", work.attempt_id)
    saved = await finish(sessions, work, observations, len(eligible), datetime.now(timezone.utc))
    return {"claimed": True, "verified": len(observations) if saved else 0}
