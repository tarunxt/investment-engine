"""Optionally prepare entitled bulk snapshots and compare them in shadow."""

import asyncio
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
import os

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_validator
from sqlalchemy import func, select

from .archive_calendar import official_close
from .closing_inputs import ISSUER_FIELDS, ISSUER_MAX_AGE, SESSION_FIELDS, get_session, issuer_values, save_session
from .evidence_models import BottomFishingSessionInput

SOURCE_KIND = "issuer-bulk"
MAX_FEED_BYTES = 8_000_000
MIN_PARITY_SESSIONS = 10
PARITY_VERSION = 3
PROVENANCE_VERSION = 1


class SourceRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    isin: str = Field(pattern=r"^IN[A-Z0-9]{9}[0-9]$")
    observed_at: AwareDatetime
    basis: Literal["consolidated"]
    values: dict[str, FiniteFloat | str]

    @model_validator(mode="after")
    def check_values(self):
        if not self.values or issuer_values(self.values) != self.values:
            raise ValueError("Expected known finite issuer fields and a recognised quarter")
        return self


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    source: str = Field(pattern=r"^[A-Za-z0-9_. -]{1,64}$")
    session: date
    rows: Annotated[list[SourceRow], Field(min_length=1, max_length=10000)]

    @model_validator(mode="after")
    def check_identity(self):
        if len({row.isin for row in self.rows}) != len(self.rows):
            raise ValueError("Duplicate issuer identity")
        return self


def load_file(filename):
    with Path(filename).open("rb") as source:
        data = source.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("Bulk issuer snapshot is too large")
    return Snapshot.model_validate_json(data)


async def ingest(sessions, calendar, now):
    filename = os.getenv("BOTTOM_FISHING_ISSUER_BULK_FILE")
    if not filename:
        return
    snapshot = await asyncio.to_thread(load_file, filename)
    close = calendar.get(snapshot.session.isoformat())
    cutoff = official_close(datetime.fromisoformat(close)) if close else None
    if not cutoff or not cutoff.tzinfo or cutoff.date() != snapshot.session or cutoff > now:
        raise ValueError("Bulk issuer snapshot needs a completed exchange session")
    earliest_statement = cutoff - ISSUER_MAX_AGE
    rows = {}
    observed_at = {}
    for row in snapshot.rows:
        observed = row.observed_at.astimezone(cutoff.tzinfo)
        if observed > now or observed.date() > snapshot.session:
            raise ValueError("Bulk issuer evidence is later than its declared session")
        allowed = ISSUER_FIELDS if observed >= earliest_statement else frozenset()
        if observed >= cutoff:
            allowed |= SESSION_FIELDS
        rows[row.isin] = {k: v for k, v in row.values.items() if k in allowed}
        observed_at[row.isin] = observed.isoformat()
    payload = dict(source=snapshot.source, rows=rows, observed_at=observed_at,
                   session_close=cutoff.isoformat(), provenance_version=PROVENANCE_VERSION)
    async with sessions.begin() as db:
        await save_session(db, snapshot.session, SOURCE_KIND, payload, now)


async def read(sessions, day, *, revision=None):
    async with sessions() as db:
        saved = await get_session(db, day, SOURCE_KIND, revision=revision)
    if saved and saved.payload.get("provenance_version") == PROVENANCE_VERSION:
        return saved.revision, saved.payload
    return None, {}


def parity_key(query_hash):
    return "issuer-parity:" + query_hash[:10]


async def ready(sessions, day, query_hash, source, *, calendar):
    if os.getenv("BOTTOM_FISHING_ISSUER_BULK_ACTIVE") != "1":
        return False
    deadline = day.isoformat()
    session_dates = sorted(
        (session for session, close in calendar.items() if close and session < deadline), reverse=True,
    )
    required_dates = [date.fromisoformat(session) for session in session_dates[:MIN_PARITY_SESSIONS]]
    if len(required_dates) != MIN_PARITY_SESSIONS:
        return False

    row = BottomFishingSessionInput
    latest = select(row.payload, func.row_number().over(
        partition_by=row.session, order_by=(row.observed_at.desc(), row.revision),
    ).label("rank")).where(row.kind == parity_key(query_hash), row.session.in_(required_dates)).subquery()
    async with sessions() as db:
        comparisons = (await db.scalars(select(latest.c.payload).where(latest.c.rank == 1))).all()
    return len(comparisons) == MIN_PARITY_SESSIONS and all(
        item["source"] == source and item["query"] == query_hash
        and item.get("parity_version") == PARITY_VERSION
        and item["compared"] > item.get("independent", 0)
        and item["different"] == item["unresolved"] == 0 for item in comparisons
    )


def comparable(query_decision, candidate_decision, issuer_fields, current, candidate, *, independent_decision=None):
    if independent_decision is False and query_decision is False and candidate_decision is False:
        return "independent"
    if query_decision is None or candidate_decision is None or not issuer_fields <= current.keys() & candidate.keys():
        return "unknown"
    return "same" if query_decision == candidate_decision else "different"


def shadow_summary(decisions, manifest_size, revision):
    independent = sum(item == "independent" for item in decisions.values())
    matching = independent + sum(item == "same" for item in decisions.values())
    different = sum(item == "different" for item in decisions.values())
    compared = matching + different
    return dict(source_revision=revision, parity_version=PARITY_VERSION, compared=compared, matching=matching,
                independent=independent, different=different, unresolved=manifest_size - compared)
