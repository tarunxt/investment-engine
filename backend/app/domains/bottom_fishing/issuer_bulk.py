"""Optionally prepare entitled bulk snapshots and compare them in shadow."""

import asyncio
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
import os

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_validator
from sqlalchemy import select

from .closing_inputs import ISSUER_FIELDS, SESSION_FIELDS, get_session, issuer_values, save_session
from .evidence_models import BottomFishingSessionInput

SOURCE_KIND = "issuer-bulk"
MAX_FEED_BYTES = 8_000_000
MIN_PARITY_SESSIONS = 10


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
    if not close or datetime.fromisoformat(close) > now:
        raise ValueError("Bulk issuer snapshot needs a completed exchange session")
    cutoff = datetime.fromisoformat(close)
    rows = {}
    for row in snapshot.rows:
        if row.observed_at > now or row.observed_at.astimezone(now.tzinfo).date() > snapshot.session:
            raise ValueError("Bulk issuer evidence is later than its declared session")
        allowed = ISSUER_FIELDS | SESSION_FIELDS if row.observed_at >= cutoff else ISSUER_FIELDS
        rows[row.isin] = {k: v for k, v in row.values.items() if k in allowed}
    payload = dict(source=snapshot.source, rows=rows)
    async with sessions.begin() as db:
        await save_session(db, snapshot.session, SOURCE_KIND, payload, now)


async def read(sessions, day):
    async with sessions() as db:
        saved = await get_session(db, day, SOURCE_KIND)
        return (saved.revision, saved.payload) if saved else (None, {})


def parity_key(query_hash):
    return "issuer-parity:" + query_hash[:10]


async def ready(sessions, day, query_hash, source):
    if os.getenv("BOTTOM_FISHING_ISSUER_BULK_ACTIVE") != "1":
        return False
    row = BottomFishingSessionInput
    async with sessions() as db:
        history = await db.scalars(select(row).where(
            row.kind == parity_key(query_hash), row.session < day,
        ).order_by(row.session.desc(), row.observed_at.desc()).limit(4 * MIN_PARITY_SESSIONS))
        recent = {}
        for record in history:
            recent.setdefault(record.session, record.payload)
    comparisons = list(recent.values())[:MIN_PARITY_SESSIONS]
    return len(comparisons) == MIN_PARITY_SESSIONS and all(
        item["source"] == source and item["query"] == query_hash and item["compared"] > 0
        and item["different"] == item["unresolved"] == 0 for item in comparisons
    )


def comparable(query_decision, candidate_decision, issuer_fields, current, candidate):
    if query_decision is None or candidate_decision is None or not issuer_fields <= current.keys() & candidate.keys():
        return "unknown"
    return "same" if query_decision == candidate_decision else "different"


def shadow_summary(decisions, manifest_size, revision):
    same = sum(item == "same" for item in decisions.values())
    different = sum(item == "different" for item in decisions.values())
    return dict(source_revision=revision, compared=same + different, matching=same,
                different=different, unresolved=manifest_size - same - different)
