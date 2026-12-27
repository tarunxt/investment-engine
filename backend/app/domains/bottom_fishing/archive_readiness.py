"""Audit and catch up verified India closing archives independently of the publisher."""

import asyncio
from collections import Counter
from datetime import date, datetime, time, timedelta
import re

from sqlalchemy import extract, func, select, text, tuple_

from app.domains.scorecards.india_tight_base_identity import archive_identities_on
from app.domains.scorecards.market_archive import identity_matches, india_bar_sources, utc_stamp, version
from app.domains.scorecards.market_archive_models import MarketDailyBar
from app.domains.scorecards.technical_sources import session_calendar, verified_calendar_events

from . import archive_calendar, market
from .closing_inputs import ClosingInputs, save_session
from .evidence_models import BottomFishingSessionInput
from .preparation import BAR_HISTORY_SESSIONS

VENUES = ("NSE", "BSE")
INDICATOR_SESSIONS = 100
ATTEMPT_KIND = "archive-attempt:"
SHA256 = re.compile(r"[0-9a-f]{64}")


async def archive_scope(db, through, as_of, cached_events, extra_events, target_sessions):
    row = BottomFishingSessionInput
    rank = select(row.payload, func.row_number().over(
        partition_by=extract("year", row.session), order_by=(row.observed_at.desc(), row.revision),
    ).label("rank")).where(
        row.kind == "calendar", row.session >= through - timedelta(days=target_sessions * 2),
        row.session <= through, row.observed_at <= as_of,
    ).subquery()
    events = {**archive_calendar.reviewed_events(), **verified_calendar_events(cached_events)}
    calendars = await db.scalars(select(rank.c.payload).where(rank.c.rank == 1))
    for payload in calendars:
        events.update(verified_calendar_events(payload.get("events")))
    events.update(verified_calendar_events(extra_events))
    cutoff = min(datetime.combine(through, time.max, market.INDIA), as_of.astimezone(market.INDIA))
    schedules = {}
    for venue in VENUES:
        candidates = session_calendar(cutoff, venue, list(events.values()), target_sessions + 1)
        mature = [(day, stamp) for day, stamp in candidates.items()
                  if archive_calendar.available_at(datetime.fromisoformat(stamp)) <= as_of]
        schedules[venue] = dict(mature[-target_sessions:])
    manifest = await db.scalar(select(row).where(
        row.kind == "universe", row.session <= cutoff.date(), row.observed_at <= as_of,
    ).order_by(row.session.desc(), row.observed_at, row.revision).limit(1))
    return schedules, manifest, version(events), sorted({day[:4] for day in events})


def verified_bars(venue, schedule, as_of):
    bar = MarketDailyBar
    sessions = [(date.fromisoformat(day), utc_stamp(datetime.fromisoformat(stamp)), source)
                for day, stamp in schedule.items() for source in india_bar_sources(venue, day)]
    return select(bar.session, bar.listing, bar.security_identity).where(
        bar.market == "india", bar.feed == f"{venue.lower()}-bhavcopy", bar.basis == "venue-raw",
        bar.listing.startswith(f"{venue}:"), bar.known_at <= as_of, bar.received_at >= bar.close_at,
        tuple_(bar.session, bar.close_at, bar.source).in_(sessions),
    ).distinct()


async def venue_coverage(db, venue, schedule, as_of):
    if not schedule:
        return []
    row = BottomFishingSessionInput
    days = [date.fromisoformat(day) for day in schedule]
    kind = f"close:{venue}"
    ranked = select(row.session, row.revision, row.observed_at,
                    row.payload["source"].as_string().label("source"),
                    row.payload["archive_sha256"].as_string().label("archive_sha256"),
                    row.payload["rows"].label("rows"), row.payload["bar_rows"].label("bar_rows"),
                    func.row_number().over(partition_by=row.session,
                                           order_by=(row.observed_at.desc(), row.revision)).label("rank")).where(
        row.kind == kind, row.session.in_(days), row.observed_at <= as_of,
    ).subquery()
    receipts = {entry.session: entry for entry in await db.execute(select(ranked).where(ranked.c.rank == 1))}
    history = select(row.session, row.observed_at, row.payload["status"].as_string().label("status"),
                     func.row_number().over(partition_by=row.session,
                                            order_by=(row.observed_at.desc(), row.revision)).label("rank")).where(
        row.kind == f"{ATTEMPT_KIND}{venue}", row.session.in_(days), row.observed_at <= as_of,
    ).subquery()
    attempts = {entry.session: entry for entry in await db.execute(select(history).where(history.c.rank == 1))}
    bars = verified_bars(venue, schedule, as_of).subquery()
    counts = dict((await db.execute(select(bars.c.session, func.count()).group_by(bars.c.session))).all())
    result = []
    for day, session in zip(schedule, days, strict=True):
        receipt, count, attempt = receipts.get(session), counts.get(session, 0), attempts.get(session)
        checksum = (receipt.archive_sha256 or receipt.revision) if receipt else None
        valid = bool(receipt and SHA256.fullmatch(receipt.revision)
                     and SHA256.fullmatch(checksum)
                     and type(receipt.rows) is int and receipt.rows > 0
                     and receipt.source in india_bar_sources(venue, day)
                     and utc_stamp(receipt.observed_at) >= datetime.fromisoformat(schedule[day]))
        expected = receipt.bar_rows if valid and type(receipt.bar_rows) is int else None
        if valid:
            status = "verified" if count >= max(1, expected or 0) else "bars_missing"
        else:
            status = "invalid_receipt" if receipt else "receipt_missing"
        result.append(dict(session=day, close_at=schedule[day], status=status, bar_count=count,
                           expected_bar_rows=expected, quote_rows=receipt.rows if valid else None,
                           revision=receipt.revision if valid else None, archive_sha256=checksum if valid else None,
                           last_attempt=utc_stamp(attempt.observed_at).isoformat() if attempt else None,
                           last_attempt_outcome=attempt.status if attempt else None))
    return result


async def indicator_coverage(db, venue, schedule, identities, as_of):
    # The closing quote is evaluated separately. This is readiness of the raw
    # prior window, independent of which adjusted series an indicator uses.
    prior_window = dict(list(schedule.items())[-(INDICATOR_SESSIONS + 1):-1])
    availability = dict(expected_sessions=INDICATOR_SESSIONS, calendar_sessions=len(prior_window))
    if len(prior_window) != INDICATOR_SESSIONS or identities is None:
        return {**availability, "eligible": None, "listings": len(identities) if identities is not None else None}
    bars = verified_bars(venue, prior_window, as_of).subquery()
    records = await db.execute(select(bars.c.listing, bars.c.security_identity, func.count()).group_by(
        bars.c.listing, bars.c.security_identity,
    ))
    counts = {(listing, isin): count for listing, isin, count in records}
    missing = []
    for listing, isin in sorted(identities.items()):
        count = counts.get((listing, isin), 0)
        if count < INDICATOR_SESSIONS:
            missing.append(dict(listing=listing, verified_prior_sessions=count))
    return {**availability, "listings": len(identities), "eligible": len(identities) - len(missing), "gaps": missing}


async def readiness(sessions, through, as_of, *, cached_events=None, extra_events=None, target_sessions=BAR_HISTORY_SESSIONS):
    """Take one database snapshot and derive the report and next work from it."""
    from .cloud_screen import listings

    as_of = utc_stamp(as_of)
    async with sessions.begin() as db:
        if db.get_bind().dialect.name == "postgresql":
            # Do not hold a writer lock or mix archive revisions with a concurrent ingest.
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        schedules, manifest, calendar_revision, calendar_years = await archive_scope(
            db, through, as_of, cached_events, extra_events, target_sessions,
        )
        master = manifest.payload.get("instruments") if manifest else None
        identities = {key: entry["isin"] for key, entry in (master or {}).items()
                      if identity_matches("india", key, entry.get("isin"))}
        preferred = {key: identities[key] for key in listings(master or {}) if key in identities}
        venues = {}
        for venue, schedule in schedules.items():
            days = await venue_coverage(db, venue, schedule, as_of)
            verified = sum(day["status"] == "verified" for day in days)
            universe = {key: isin for key, isin in preferred.items() if key.startswith(f"{venue}:")}
            indicators = await indicator_coverage(db, venue, schedule, universe if preferred else None, as_of)
            venues[venue] = dict(calendar_sessions=len(days), verified_sessions=verified, sessions=days,
                                 status_counts=dict(Counter(day["status"] for day in days)),
                                 raw_indicator_history=indicators)
    report = dict(schema=1, through=through.isoformat(), observed_at=as_of.isoformat(),
                  target_sessions_per_venue=target_sessions, calendar_revision=calendar_revision,
                  calendar_event_years=calendar_years, manifest_session=manifest.session.isoformat() if manifest else None,
                  manifest_revision=manifest.revision if manifest else None, venues=venues,
                  archive_ready=all(item["verified_sessions"] == target_sessions for item in venues.values()))
    return report, identities


async def catch_up(sessions, client, cache, report, identities, max_attempts):
    if not identities:
        return {"blocked": "missing_frozen_listings", "attempts": []}
    pending = sorted(({**item, "venue": venue} for venue, details in report["venues"].items()
                      for item in details["sessions"] if item["status"] in {"receipt_missing", "bars_missing"}),
                     key=lambda item: (item["last_attempt"] or "", -datetime.fromisoformat(item["close_at"]).timestamp(),
                                       item["venue"]))
    venue_identities = {venue: {key: isin for key, isin in identities.items() if key.startswith(f"{venue}:")}
                        for venue in report["venues"]}
    attempted = []
    leased = 0
    for item in pending:
        if len(attempted) == max_attempts:
            break
        venue, day = item["venue"], item["session"]
        if not venue_identities[venue]:
            continue
        if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=1800):
            leased += 1
            continue
        close = datetime.fromisoformat(item["close_at"])
        inputs = ClosingInputs(sessions, close, {day: item["close_at"]})
        status = "archive_unavailable"
        try:
            async with asyncio.timeout(30):
                schedule = {entry["session"]: entry["close_at"] for entry in report["venues"][venue]["sessions"]}
                exact = archive_identities_on(venue_identities[venue], schedule, day)
                archive = await inputs.venue(client, venue, exact, day=close.date(),
                                             force=item["status"] == "bars_missing")
                if archive:
                    status = "archive_received"
        except TimeoutError:
            status = "timeout"
        observed = datetime.now(market.INDIA)
        result = dict(venue=venue, session=day, status=status, observed_at=observed.isoformat())
        async with sessions.begin() as db:
            await save_session(db, close.date(), f"{ATTEMPT_KIND}{venue}", result, observed)
        attempted.append(result)
    return {"blocked": None, "attempts": attempted, "leased": leased}
