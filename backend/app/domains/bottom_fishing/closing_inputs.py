"""Read and retain verified public evidence outside request-local caches."""

import asyncio
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import math
import zipfile

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.domains.scorecards import market_archive
from app.domains.scorecards.technical_sources import extract_archive
from . import market
from .evidence_models import BottomFishingIssuerInput, BottomFishingSessionInput
from .query_evidence import archive_quotes

ISSUER_FIELDS = frozenset({"sales_3y", "profit_3y", "roce", "operating_cash", "leverage", "quarter"})
SESSION_FIELDS = frozenset({"cap", "high_52w", "low_52w"})
ISSUER_MAX_AGE = timedelta(days=7)


async def insert(db, model, records):
    if records:
        build = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        await db.execute(build(model).values(records).on_conflict_do_nothing())


async def get_session(db, session, kind, *, first=False):
    row = BottomFishingSessionInput
    ordering = row.observed_at.asc() if first else row.observed_at.desc()
    return await db.scalar(select(row).where(
        row.session == session, row.kind == kind,
    ).order_by(ordering, row.revision).limit(1))


async def save_session(db, session, kind, payload, observed_at, revision=None):
    revision = revision or market_archive.version(payload)
    await insert(db, BottomFishingSessionInput, [dict(
        session=session, kind=kind, payload=payload, revision=revision, observed_at=market_archive.utc_stamp(observed_at),
    )])
    return revision


async def recent_calendar(db, day):
    row = BottomFishingSessionInput
    saved = await db.scalar(select(row).where(
        row.kind == "calendar", row.session.between(day - timedelta(days=2), day),
    ).order_by(row.session.desc(), row.observed_at.desc()).limit(1))
    if saved and saved.session.year == day.year:
        return saved.payload["events"]
    return None


def issuer_values(values):
    verified = {}
    for field in ISSUER_FIELDS | SESSION_FIELDS:
        value = values.get(field)
        if field == "quarter":
            try:
                if datetime.strptime(value, "%b %Y").strftime("%b %Y") == value:
                    verified[field] = value
            except (TypeError, ValueError):
                continue
        elif type(value) in (int, float) and math.isfinite(value):
            verified[field] = value
    return verified


def observation(isin, values, observed_at, market_session, source):
    fields = issuer_values(values)
    if not fields or not market_archive.identity_matches("india", "NSE:SHARE", isin):
        return None
    payload = dict(values=fields, market_session=market_session.isoformat() if market_session else None,
                   source=source, basis="consolidated", schema=1)
    return dict(isin=isin, observed_at=market_archive.utc_stamp(observed_at), payload=payload,
                revision=market_archive.version([isin, observed_at.isoformat(), payload]))


async def latest_issuers(db, isins, evidence_at, market_session):
    """Use original observed timestamps and apply freshness by field family."""
    evidence_at = market_archive.utc_stamp(evidence_at)
    row = BottomFishingIssuerInput
    result = {}
    ordered = sorted(set(isins))
    current_session = row.payload["market_session"].as_string() == market_session.isoformat()
    for start in range(0, len(ordered), 500):
        ranked = select(row.isin, row.observed_at, row.payload, row.revision, func.row_number().over(
            partition_by=(row.isin, func.coalesce(current_session, False)),
            order_by=(row.observed_at.desc(), row.revision),
        ).label("position")).where(
            row.isin.in_(ordered[start:start + 500]),
            row.observed_at.between(evidence_at - ISSUER_MAX_AGE, evidence_at),
        ).subquery()
        market_values = {}
        for item in await db.execute(select(ranked).where(ranked.c.position == 1).order_by(ranked.c.observed_at.desc())):
            fields = item.payload["values"]
            result.setdefault(item.isin, dict(
                values={k: v for k, v in fields.items() if k in ISSUER_FIELDS},
                observed_at=market_archive.utc_stamp(item.observed_at),
                revision=item.revision, source=item.payload["source"],
            ))
            if item.payload.get("market_session") == market_session.isoformat():
                market_values[item.isin] = {k: v for k, v in fields.items() if k in SESSION_FIELDS}
        for isin, values in market_values.items():
            result[isin]["values"].update(values)
    return result


class ClosingInputs:
    def __init__(self, sessions, stamp, calendar):
        self.sessions = sessions
        self.stamp = stamp
        self.day = stamp.date()
        self.calendar = calendar
        self.manifest_revision = None
        self.market_revisions = {}

    async def universe(self, loader):
        async with self.sessions() as db:
            saved = await get_session(db, self.day, "universe", first=True)
            if saved:
                self.manifest_revision = saved.revision
                return saved.payload["instruments"]
        master = await loader()
        if not master:
            raise ValueError("No verified equity listings available")
        async with self.sessions.begin() as db:
            await save_session(db, self.day, "universe", {
                "instruments": master,
                "calendar": self.calendar,
            }, datetime.now(timezone.utc))
            saved = await get_session(db, self.day, "universe", first=True)
            self.manifest_revision = saved.revision
            return saved.payload["instruments"]

    async def venue(self, client, venue, identities, *, day=None):
        day = day or self.day
        kind = f"close:{venue}"
        async with self.sessions() as db:
            saved = await get_session(db, day, kind)
            if saved:
                if day == self.day:
                    self.market_revisions[venue] = saved.revision
                return saved.payload["quotes"]
        url = market.archive_url(venue, day.isoformat())
        try:
            raw = await (market.archive_download(client, url.replace("nsearchives.", "archives."), url)
                         if venue == "NSE" else market.download(client, url))
            close = self.calendar.get(day.isoformat())
            if not close:
                raise ValueError("Exchange close is unavailable")
            quotes, bars = await asyncio.to_thread(parse_close, raw, venue, day, close, identities, url)
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError, zipfile.BadZipFile):
            return {}
        if not quotes:
            return {}
        revision = sha256(raw).hexdigest()
        observed = datetime.now(timezone.utc)
        async with self.sessions.begin() as db:
            await save_session(db, day, kind, dict(quotes=quotes, source=url, rows=len(quotes)), observed, revision)
            await market_archive.store_bars(db, "india", identities, bars)
        if day == self.day:
            self.market_revisions[venue] = revision
        return quotes

    async def issuers(self, isins, evidence_at):
        async with self.sessions() as db:
            return await latest_issuers(db, isins, evidence_at, self.day)

    async def save_issuers(self, records):
        if records:
            async with self.sessions.begin() as db:
                await insert(db, BottomFishingIssuerInput, records)

    async def history(self, instruments, previous_session):
        """Read the same provider close sequences previously used by MACD."""
        row = BottomFishingSessionInput
        names = {f"h:{instrument}": instrument for instrument in instruments}
        results = {}
        keys = sorted(names)
        day = date.fromisoformat(previous_session)
        async with self.sessions() as db:
            for start in range(0, len(keys), 500):
                latest = select(row.kind, row.payload, func.row_number().over(
                    partition_by=row.kind, order_by=(row.observed_at.desc(), row.revision),
                ).label("position")).where(
                    row.session == day, row.kind.in_(keys[start:start + 500]),
                ).subquery()
                for record in await db.execute(select(latest).where(latest.c.position == 1)):
                    results[names[record.kind]] = record.payload["closes"]
        return results

    async def available_histories(self, previous_session):
        row = BottomFishingSessionInput
        async with self.sessions() as db:
            known = await db.scalars(select(row.kind).where(
                row.session == date.fromisoformat(previous_session), row.kind.like("h:%"),
            ).distinct())
            return {key.removeprefix("h:") for key in known}

    async def save_histories(self, histories, previous_session):
        now = datetime.now(timezone.utc)
        day = date.fromisoformat(previous_session)
        records = []
        for instrument, closes in histories.items():
            payload = dict(closes=closes, source="upstox-daily", basis="provider-close")
            records.append(dict(session=day, kind=f"h:{instrument}", payload=payload, observed_at=now,
                                revision=market_archive.version(payload)))
        if records:
            async with self.sessions.begin() as db:
                await insert(db, BottomFishingSessionInput, records)


def parse_close(raw, venue, day, close, identities, url):
    session = day.isoformat()
    quotes = archive_quotes(raw, venue, session)
    matched = extract_archive(raw, venue, session, close, identities, url)
    bars = {key: {session: values[0]} for key, values in matched.items() if len(values) == 1}
    return quotes, bars
