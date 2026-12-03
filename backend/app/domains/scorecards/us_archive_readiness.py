"""Audit US public OHLCV evidence for the Bottom Fishing universe."""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import logging
import re

from sqlalchemy import select, text

from app.domains.bottom_fishing.closing_inputs import save_session
from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.runs.final_us_positions import resolve_listing
from . import market_archive, us_market
from .us_bottom_edition import UNIVERSE_KIND
from .us_bottom_screener import UNIVERSE_LIMIT, VENUE_SET


BAR_HISTORY_SESSIONS = 400
INDICATOR_SESSIONS = 100
ATTEMPT_KIND = "us-archive-attempt-v1"
MAX_COLLECTION_ATTEMPTS = 8
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CollectionPlan:
    session: date | None
    schedule: dict
    identities: dict
    histories: dict
    previous_attempts: dict


def frozen_identities(candidates):
    exact, seen, invalid = {}, set(), set()
    for index, row in enumerate(candidates, 1):
        row = row if isinstance(row, dict) else {}
        venue, symbol = row.get("venue"), row.get("symbol")
        label = f"{venue}:{symbol}" if all(isinstance(value, str) for value in (venue, symbol)) else f"row {index}"
        source = row.get("identity")
        fields = ("security_id", "listing_mic", "share_class")
        if (not isinstance(venue, str) or venue not in VENUE_SET or not isinstance(symbol, str)
                or not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or not isinstance(source, dict) or source.get("instrument") != label or source.get("symbol") != symbol
                or not all(isinstance(source.get(field), str) and source[field].strip() for field in fields)):
            invalid.add(label)
        else:
            _, identity, _ = resolve_listing((venue, symbol), [source])
            if market_archive.identity_matches("us", label, identity):
                exact[label] = identity
            else:
                invalid.add(label)
        if label in seen:
            invalid.add(label)
        seen.add(label)
    return {key: identity for key, identity in exact.items() if key not in invalid}, sorted(invalid)


def indicator_ready(history, indicator_days):
    prices = {day: history[day] for day in indicator_days if day in history}
    return len(indicator_days) == INDICATOR_SESSIONS and len(prices) == INDICATOR_SESSIONS and us_market.coherent(prices)


async def readiness(sessions, through, as_of):
    as_of = market_archive.timestamp(as_of)
    if as_of is None:
        raise ValueError("US archive verification requires a timezone-aware observation time")
    local = as_of.astimezone(us_market.NEW_YORK)
    cutoff = min(datetime.combine(through, time.max, us_market.NEW_YORK), local)
    schedule = us_market.sessions(cutoff, BAR_HISTORY_SESSIONS)
    target = date.fromisoformat(next(reversed(schedule)))
    ledger = BottomFishingSessionInput
    async with sessions.begin() as db:
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        manifest = await db.scalar(select(ledger).where(
            ledger.kind == UNIVERSE_KIND, ledger.session <= target, ledger.observed_at <= as_of,
        ).order_by(ledger.session.desc(), ledger.observed_at.asc(), ledger.revision.asc()).limit(1))
        payload = manifest.payload if manifest and isinstance(manifest.payload, dict) else {}
        candidates = payload.get("candidates")
        identities, invalid = frozen_identities(candidates if isinstance(candidates, list) else [])
        histories = await market_archive.read_bars(db, "us", identities, schedule, as_of)
        attempts = await db.execute(select(ledger.payload, ledger.observed_at).where(
            ledger.kind == ATTEMPT_KIND, ledger.session == target, ledger.observed_at <= as_of,
        ).order_by(ledger.observed_at.desc()))
        previous_attempts = {}
        for attempt, stamp in attempts:
            listing = attempt.get("listing") if isinstance(attempt, dict) else None
            if listing in identities and attempt.get("identity") == identities[listing]:
                previous_attempts.setdefault(listing, market_archive.utc_stamp(stamp))

    indicator_days = tuple(schedule)[-(INDICATOR_SESSIONS + 1):-1]
    missing_venues = payload.get("missing_venues")
    exact_manifest = bool(manifest and manifest.session == target)
    universe_ready = (exact_manifest and len(identities) == UNIVERSE_LIMIT and not invalid
                      and isinstance(missing_venues, list) and not missing_venues)
    venues = {}
    for venue in sorted(VENUE_SET):
        listings = [listing for listing in sorted(identities) if listing.startswith(f"{venue}:")]
        listing_rows = []
        for listing in listings:
            history = histories.get(listing, {})
            listing_rows.append({"listing": listing, "verified_sessions": len(history),
                                 "indicator_ready": indicator_ready(history, indicator_days),
                                 "last_repair_attempt": previous_attempts[listing].isoformat()
                                 if listing in previous_attempts else None})
        dates = [{"session": day, "close_at": close,
                  "verified_listings": sum(day in histories.get(listing, {}) for listing in listings)}
                 for day, close in schedule.items()]
        verified = sum(bool(listings) and item["verified_listings"] == len(listings) for item in dates)
        venues[venue] = {"listings": len(listings), "verified_sessions": verified, "calendar_sessions": len(schedule),
                         "coverage": "measured" if listings else "no_frozen_listings", "sessions": dates,
                         "listing_coverage": listing_rows,
                         "raw_indicator_history": {"expected_sessions": INDICATOR_SESSIONS,
                                                   "calendar_sessions": len(indicator_days),
                                                   "eligible": sum(item["indicator_ready"] for item in listing_rows)}}

    archive_ready = universe_ready and all(
        venue["verified_sessions"] == BAR_HISTORY_SESSIONS
        and venue["raw_indicator_history"]["eligible"] == venue["listings"]
        for venue in venues.values() if venue["listings"]
    )
    report = {"schema": 1, "market": "us", "through": through.isoformat(), "observed_at": as_of.isoformat(),
              "target_sessions_per_venue": BAR_HISTORY_SESSIONS,
              "manifest_session": manifest.session.isoformat() if manifest else None,
              "manifest_revision": manifest.revision if manifest else None,
              "expected_listings": UNIVERSE_LIMIT, "verified_listings": len(identities), "invalid_listings": invalid,
              "missing_venues": missing_venues if isinstance(missing_venues, list) else None,
              "universe_ready": universe_ready, "venues": venues, "archive_ready": archive_ready}
    return report, CollectionPlan(target if exact_manifest else None, schedule, identities, histories, previous_attempts)


async def catch_up(sessions, client, cache, plan, max_attempts):
    if not 1 <= max_attempts <= MAX_COLLECTION_ATTEMPTS:
        raise ValueError(f"Collection batch must be between 1 and {MAX_COLLECTION_ATTEMPTS}")
    if plan.session is None or not plan.identities:
        return {"blocked": "missing_exact_session_universe", "attempts": [], "leased": 0}

    indicator_days = tuple(plan.schedule)[-(INDICATOR_SESSIONS + 1):-1]
    pending = [key for key in plan.identities if len(plan.histories.get(key, {})) < len(plan.schedule)
               or not indicator_ready(plan.histories.get(key, {}), indicator_days)]
    earliest = datetime.min.replace(tzinfo=timezone.utc)
    pending.sort(key=lambda key: (plan.previous_attempts.get(key, earliest), len(plan.histories.get(key, {})), key))
    attempted, leased = [], 0
    for listing in pending:
        if len(attempted) == max_attempts:
            break
        identity = plan.identities[listing]
        fingerprint = market_archive.version([plan.session.isoformat(), listing, identity])
        if not await cache.set(f"bottom:us-archive:v1:{fingerprint}", "1", nx=True, ex=1800):
            leased += 1
            continue
        received = {}
        status = "source_unavailable"
        try:
            async with asyncio.timeout(20):
                received = await us_market.history(client, listing, datetime.now(timezone.utc), plan.schedule)
        except TimeoutError:
            status = "timeout"
        except us_market.ERRORS:
            log.warning("US archive repair failed for %s", listing, exc_info=True)

        observed_at = datetime.now(timezone.utc)
        rows = {day: {**row, "received_at": observed_at.isoformat(), "security_identity": identity}
                for day, row in received.items() if day in plan.schedule and row.get("as_of") == plan.schedule[day]}
        valid = {day: row for day, row in rows.items() if market_archive.normalized_bar("us", listing, identity, day, row)}
        saved = plan.histories.get(listing, {})
        if valid and us_market.coherent(valid):
            same = us_market.reconciled(saved, valid)
            if not saved or same or saved.keys() <= valid.keys():
                # Preserve identical observations and only append newly observed or revised bars.
                rows = {day: row for day, row in valid.items() if not same or day not in saved}
                status = "archive_received"
            else:
                rows, status = {}, "incompatible_source_window"
        else:
            rows = {}
        async with sessions.begin() as db:
            written = await market_archive.store_bars(db, "us", {listing: identity}, {listing: rows})
            result = {"listing": listing, "identity": identity, "status": status, "observed_at": observed_at.isoformat(),
                      "bars_received": len(valid), "bars_written": written}
            await save_session(db, plan.session, ATTEMPT_KIND, result, observed_at)
        attempted.append({key: value for key, value in result.items() if key != "identity"})
    return {"blocked": None, "attempts": attempted, "leased": leased}
