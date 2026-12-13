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
from . import archive_calendar, market
from .evidence_models import BottomFishingIssuerInput, BottomFishingSessionInput
from .query_evidence import archive_quotes

ISSUER_FIELDS = frozenset({"sales_3y", "profit_3y", "roce", "operating_cash", "leverage", "quarter"})
SESSION_FIELDS = frozenset({"cap", "high_52w", "low_52w"})
ISSUER_MAX_AGE = timedelta(days=7)
ARCHIVE_RECHECK_SECONDS = 3600
CLOSE_KINDS = ("close:NSE", "close:BSE")


async def insert(db, model, records):
    if records:
        build = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        await db.execute(build(model).values(records).on_conflict_do_nothing())


async def get_session(db, session, kind, *, first=False, revision=None):
    row = BottomFishingSessionInput
    ordering = row.observed_at.asc() if first else row.observed_at.desc()
    query = select(row).where(row.session == session, row.kind == kind)
    if revision is not None:
        query = query.where(row.revision == revision)
    return await db.scalar(query.order_by(ordering, row.revision).limit(1))


async def archive_revisions(db, session, *, before=None):
    row = BottomFishingSessionInput
    query = select(row.kind, row.revision, func.row_number().over(
        partition_by=row.kind, order_by=(row.observed_at.desc(), row.revision),
    ).label("position")).where(row.session == session, row.kind.in_(CLOSE_KINDS))
    if before is not None:
        query = query.where(row.observed_at <= market_archive.utc_stamp(before))
    ranked = query.subquery()
    records = await db.execute(select(ranked.c.kind, ranked.c.revision).where(ranked.c.position == 1))
    return {kind.removeprefix("close:"): revision for kind, revision in records}


async def save_session(db, session, kind, payload, observed_at, revision=None):
    revision = revision or market_archive.version(payload)
    await insert(db, BottomFishingSessionInput, [dict(
        session=session, kind=kind, payload=payload, revision=revision, observed_at=market_archive.utc_stamp(observed_at),
    )])
    return revision


async def recent_calendar(db, day):
    row = BottomFishingSessionInput
    payloads = await db.scalars(select(row.payload).where(
        row.kind == "calendar", row.session.between(day.replace(month=1, day=1), day),
    ).order_by(row.session.desc(), row.observed_at.desc()))
    for payload in payloads:
        events = payload.get("events") if isinstance(payload, dict) else None
        if archive_calendar.has_year(events, day.year):
            return events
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


async def latest_issuers(db, isins, evidence_at, market_stamp):
    """Fill each field with recent evidence without mixing reporting periods."""
    evidence_at = market_archive.utc_stamp(evidence_at)
    final_at = market_archive.utc_stamp(archive_calendar.official_close(market_stamp))
    market_session = market_stamp.date().isoformat()
    row = BottomFishingIssuerInput
    result = {}
    ordered = sorted(set(isins))
    current_session = (row.payload["market_session"].as_string() == market_session) & (row.observed_at >= final_at)
    quarter = row.payload["values"]["quarter"].as_string()
    availability = [row.payload["values"][field].as_string().is_not(None)
                    for field in sorted((ISSUER_FIELDS | SESSION_FIELDS) - {"quarter"})]
    for start in range(0, len(ordered), 500):
        # Keep the most recent row for each field set and reporting period.
        # An older row with the same fields cannot contribute missing evidence.
        ranked = select(
            row.isin, row.observed_at, row.payload, row.revision,
            func.min(row.observed_at).over(partition_by=(row.isin, quarter)).label("period_seen"),
            func.row_number().over(
                partition_by=(row.isin, func.coalesce(current_session, False), quarter, *availability),
                order_by=(row.observed_at.desc(), row.revision),
            ).label("position"),
        ).where(
            row.isin.in_(ordered[start:start + 500]),
            row.observed_at.between(evidence_at - ISSUER_MAX_AGE, evidence_at),
        ).subquery()
        observations = (await db.execute(select(ranked).where(ranked.c.position == 1).order_by(
            ranked.c.observed_at.desc(), ranked.c.revision))).all()
        periods = {}
        verified = [(item, issuer_values(item.payload["values"])) for item in observations]
        for item, fields in verified:
            if "quarter" in fields:
                period = datetime.strptime(fields["quarter"], "%b %Y")
                if item.isin not in periods or period > periods[item.isin][0]:
                    periods[item.isin] = (period, fields["quarter"], market_archive.utc_stamp(item.period_seen))
        for item, fields in verified:
            observed = market_archive.utc_stamp(item.observed_at)
            same_session = item.payload.get("market_session") == market_session and observed >= final_at
            eligible = set(SESSION_FIELDS) if same_session else set()
            _, latest, seen = periods.get(item.isin, (None, None, observed))
            if latest is None or fields.get("quarter") == latest or ("quarter" not in fields and observed >= seen):
                eligible.update(ISSUER_FIELDS)
            kept = fields.keys() & eligible
            if not kept:
                continue
            saved = result.setdefault(item.isin, dict(
                values={}, field_observed_at={}, observed_at=observed,
                revision=item.revision, source=item.payload["source"],
            ))
            if kept & ISSUER_FIELDS:
                saved.setdefault("statement_observed_at", observed)
                if latest:
                    saved["statement_period_seen_at"] = seen
            for field in kept:
                saved["values"].setdefault(field, fields[field])
                saved["field_observed_at"].setdefault(field, observed)
    return result


def merge_issuer_cache(saved, current):
    """Merge a cutoff-validated live page with durable field observations."""
    if not saved:
        return current
    values = dict(saved["values"])
    fresh = issuer_values(current)
    try:
        observed = datetime.fromisoformat(current.get("_observed_at"))
    except (TypeError, ValueError):
        return values
    if observed.tzinfo is None:
        return values
    cached_quarter = fresh.get("quarter")
    saved_quarter = values.get("quarter")
    timestamps = saved.get("field_observed_at", {})
    if cached_quarter and saved_quarter and cached_quarter != saved_quarter:
        if datetime.strptime(cached_quarter, "%b %Y") > datetime.strptime(saved_quarter, "%b %Y"):
            values = {field: value for field, value in values.items() if field not in ISSUER_FIELDS}
        else:
            fresh = {field: value for field, value in fresh.items() if field not in ISSUER_FIELDS}
    elif cached_quarter and not saved_quarter:
        values = {field: value for field, value in values.items()
                  if field not in ISSUER_FIELDS or timestamps.get(field, saved["observed_at"]) >= observed}
    elif saved_quarter and not cached_quarter:
        seen = saved.get("statement_period_seen_at", timestamps.get("quarter", saved["observed_at"]))
        if observed < seen:
            fresh = {field: value for field, value in fresh.items() if field not in ISSUER_FIELDS}
    for field, value in fresh.items():
        if field not in values or observed > timestamps.get(field, saved["observed_at"]):
            values[field] = value
    return values


class ClosingInputs:
    def __init__(self, sessions, stamp, calendar, *, archive_versions=None, replay=None):
        self.sessions = sessions
        self.stamp = stamp
        self.day = stamp.date()
        self.calendar = calendar
        self.manifest_revision = None
        self.market_revisions = {}
        self.archive_versions = archive_versions or {}
        self.replay = replay or {}

    async def universe(self, loader):
        async with self.sessions() as db:
            saved = await get_session(db, self.day, "universe", first=True)
            if saved:
                self.manifest_revision = saved.revision
                return saved.payload["instruments"]
        if self.replay:
            raise ValueError("The original exchange universe is unavailable")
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

    async def discovery_input(self, kind, loader):
        async with self.sessions() as db:
            saved = await get_session(db, self.day, kind, first=True)
        if saved:
            if (not self.replay or market_archive.utc_stamp(saved.observed_at)
                    <= datetime.fromisoformat(self.replay["finished_at"])):
                return saved.payload["evidence"]
        if self.replay:
            raise ValueError("The original closing discovery evidence is unavailable")
        value = await loader()
        async with self.sessions.begin() as db:
            await save_session(db, self.day, kind, {"evidence": value}, datetime.now(timezone.utc))
            saved = await get_session(db, self.day, kind, first=True)
            return saved.payload["evidence"]

    async def venue(self, client, venue, identities, *, day=None, force=False):
        day = day or self.day
        kind = f"close:{venue}"
        pinned = self.archive_versions.get(venue) if day == self.day else None
        if self.replay and pinned is None:
            return {}
        async with self.sessions() as db:
            saved = await get_session(db, day, kind, revision=pinned)
            if saved and not force:
                if day == self.day:
                    self.market_revisions[venue] = saved.revision
                return saved.payload["quotes"]
        if pinned and not saved:
            raise ValueError("Pinned exchange archive evidence is unavailable")
        fetched = await self._download_close(client, venue, day, identities,
                                             preferred_url=saved.payload.get("source") if saved else None)
        if fetched is None:
            return {}
        quotes, bars, source, checksum = fetched
        if saved and checksum != saved.payload.get("archive_sha256", saved.revision):
            return {}
        revision = saved.revision if saved else checksum
        async with self.sessions.begin() as db:
            if not saved:
                await save_session(db, day, kind, self._receipt(quotes, bars, source, checksum),
                                   datetime.now(timezone.utc), revision)
            await market_archive.store_bars(db, "india", identities, bars)
        if day == self.day:
            self.market_revisions[venue] = revision
        return quotes

    async def _download_close(self, client, venue, day, identities, previous_checksum=None, *, preferred_url=None):
        try:
            raw, url = await market.venue_archive_download(client, venue, day.isoformat(), preferred_url=preferred_url)
            checksum = sha256(raw).hexdigest()
            if checksum == previous_checksum:
                return None
            close = self.calendar.get(day.isoformat())
            if not close:
                raise ValueError("Exchange close is unavailable")
            received = datetime.now(timezone.utc).isoformat()
            quotes, bars = await asyncio.to_thread(parse_close, raw, venue, day, close, identities, url, received)
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError, OverflowError, zipfile.BadZipFile):
            return None
        return (quotes, bars, url, checksum) if quotes else None

    @staticmethod
    def _receipt(quotes, bars, source, checksum):
        return dict(quotes=quotes, source=source, rows=len(quotes), bar_rows=len(bars), archive_sha256=checksum,
                    evidence_sha256=archive_content(quotes, bars))

    async def revalidate(self, client, cache, venue, identities):
        """Detect a correction without replacing a prior exchange receipt."""
        kind = f"close:{venue}"
        async with self.sessions() as db:
            prior = await get_session(db, self.day, kind)
        if prior is None:
            return False
        marker = f"bottom:archive-recheck:v1:{venue}:{self.day}"
        if not await cache.set(marker, "1", nx=True, ex=ARCHIVE_RECHECK_SECONDS):
            return False
        fetched = await self._download_close(
            client, venue, self.day, identities, prior.payload.get("archive_sha256", prior.revision),
        )
        if fetched is None:
            return False
        quotes, bars, source, checksum = fetched
        # A valid ZIP can still contain an incomplete/truncated trade file.
        old_quotes = prior.payload["quotes"]
        if len(old_quotes.keys() & quotes.keys()) * 100 < len(old_quotes) * 95:
            return False
        receipt = self._receipt(quotes, bars, source, checksum)
        old_hash = prior.payload.get("evidence_sha256")
        old_bar_count = prior.payload.get("bar_rows", 0)
        if old_hash is None:
            async with self.sessions() as db:
                old_bars = await market_archive.read_bars(
                    db, "india", identities, {self.day.isoformat(): self.calendar[self.day.isoformat()]},
                    market_archive.utc_stamp(prior.observed_at),
                )
            if old_quotes == quotes and not old_bars:
                return False
            old_hash = archive_content(old_quotes, old_bars)
            old_bar_count = len(old_bars)
        if len(bars) * 100 < old_bar_count * 95:
            return False
        if receipt["evidence_sha256"] == old_hash:
            return False
        # A return to previously seen content is a new observation too.
        revision = market_archive.version([prior.revision, receipt["evidence_sha256"]])
        async with self.sessions.begin() as db:
            latest = await get_session(db, self.day, kind)
            if latest.revision != prior.revision:
                return False
            await save_session(db, self.day, kind, {**receipt, "supersedes": prior.revision},
                               datetime.now(timezone.utc), revision)
            await market_archive.store_bars(db, "india", identities, bars)
        return True

    async def issuers(self, isins, evidence_at):
        async with self.sessions() as db:
            return await latest_issuers(db, isins, evidence_at, self.stamp)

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
                )
                if self.replay:
                    latest = latest.where(row.observed_at <= market_archive.utc_stamp(
                        datetime.fromisoformat(self.replay["finished_at"]),
                    ))
                latest = latest.subquery()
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


def archive_content(quotes, bars):
    return market_archive.version([quotes, {
        key: {day: [row[field] for field in market_archive.OHLCV] for day, row in history.items()}
        for key, history in bars.items()
    }])


def parse_close(raw, venue, day, close, identities, url, received):
    session = day.isoformat()
    quotes = archive_quotes(raw, venue, session, source=url)
    matched = extract_archive(raw, venue, session, close, identities, url,
                              nse_series=market_archive.INDIA_EQUITY_SERIES)
    bars = {}
    for key, values in matched.items():
        if len(values) == 1:
            row = {**values[0], "received_at": received}
            if market_archive.normalized_bar("india", key, identities[key], session, row):
                bars[key] = {session: row}
    return quotes, bars
