"""Read-only technical references. No provider, worker, level or order writes."""
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from app.domains.scorecards import market_archive
from app.domains.scorecards.og_advice_sources import archive_schedule
from app.domains.scorecards.protective_history import read_history
from app.domains.scorecards.technical_sources import read_verified_calendar_events, session_calendar, INDIA
from app.domains.scorecards.us_market_sessions import session_schedule
from app.domains.dashboard.market_sessions import session_open, NEW_YORK
from .protective_setups import candidates, VERSION

log = logging.getLogger(__name__)


def calendar_reference(market, now, venues, events):
    """Known regular session calendar, not worker or entitlement admission."""
    local = now.astimezone(INDIA if market == "india" else NEW_YORK)
    horizon = local + timedelta(days=10)
    ends = []
    uncertain = False
    if market == "india":
        known_years = {2026} | {int(event["date"][:4]) for event in events
                               if isinstance(event.get("date"), str) and event["date"][:4].isdigit()}
        if local.year not in known_years:
            return {"state": "Unavailable", "source": "Verified exchange calendar year unavailable"}
        # Only established calendar years; special hours cannot establish an opening.
        end_day = min(horizon.date(), local.date().replace(month=12, day=31)) if horizon.year not in known_years else horizon.date()
        deadline = datetime.combine(end_day, datetime.max.time(), local.tzinfo)
        for venue in venues:
            for value in session_calendar(deadline, venue, events, sessions=15).values():
                close = datetime.fromisoformat(value)
                if close.date() < local.date():
                    continue
                opening = session_open(market, close.date(), close)
                if opening == close and local < close:
                    uncertain = True
                    continue
                ends.append((opening, close))
        source = "Stored reviewed NSE/BSE exchange calendar"
    else:
        ends = [(session_open(market, day, close), close)
                for day, close in session_schedule(horizon.date(), 10)]
        source = "Existing US regular-session calendar (NYSE rules)"
    is_open = any(opening <= local < close for opening, close in ends)
    next_open = min((opening for opening, _ in ends if opening > local), default=None)
    return {"state": "Open" if is_open else "Unavailable" if uncertain else "Market Closed",
            "source": source, "next_open_at": next_open.isoformat() if next_open and not uncertain else None}


async def add_technical_references(db, market, projection):
    """One bounded archive-only lookup for the current reconciled holding roster.

    A failed, incomplete or newer short archive cannot overwrite saved shadow
    evidence. This independent reference is never a protective level admission.
    """
    technical = projection["technical"]
    now = market_archive.timestamp(technical.get("observed_at")) or datetime.now(UTC)
    technical["reference_archive"] = {"status": "Unavailable", "observed_at": now.isoformat()}
    if not projection["capture_valid"]:
        technical["reference_archive"]["detail"] = "Current saved holding membership is not reconciled."
        return projection
    rows = projection["rows"]
    identities = {}
    for row in rows:
        listing, identity = row["listing"], row["identity"]
        if identity and market_archive.identity_matches(market, listing, identity):
            if listing in identities:
                identities[listing] = None
            else:
                identities[listing] = identity
    identities = {listing: identity for listing, identity in identities.items() if identity}
    venues = {listing.split(":", 1)[0] for listing in identities} or ({"NSE", "BSE"} if market == "india" else {"US"})
    try:
        async with db.begin_nested():
            async with asyncio.timeout(2):
                events = await read_verified_calendar_events(now, db=db, known_at=now, sessions=80,
                                                              future_days=10, use_cache=False) if market == "india" else []
                technical["session_reference"] = calendar_reference(market, now, venues, events)
                schedules = {venue: archive_schedule(market, venue, now, events) for venue in venues}
                observations, diagnostics = await read_history(
                    db, market, identities, now, now, schedules=schedules, previous_session_reference=True,
                )
    except (SQLAlchemyError, TimeoutError, ValueError, TypeError, KeyError, OSError):
        log.warning("Saved technical reference read unavailable for %s", market, exc_info=True)
        technical["reference_archive"]["detail"] = "Bounded archive read unavailable; retain matching saved references."
        return projection
    technical["reference_archive"]["status"] = "Read"
    previous_count = 0
    for row in rows:
        listing, identity = row["listing"], row["identity"]
        if not identity or identities.get(listing) != identity:
            continue
        observation = observations.get(listing)
        diagnostic = diagnostics.get(listing, {})
        row["reference_gap"] = diagnostic.get("reason")
        if not observation:
            continue
        try:
            proposals = candidates(market, listing, identity, observation, cutoff=now)
        except (ValueError, TypeError, KeyError, ArithmeticError):
            row["reference_gap"] = "Stored structural reference failed validation."
            continue
        for proposal in proposals.values():
            proposal.update(bar_revision=observation.get("archive_revision"), holding_status="Held",
                            input_cutoff=now.isoformat(), observation_cutoff=now.isoformat(),
                            history_diagnostic=diagnostic)
        row["archive_references"] = {"policy": VERSION, "review_only": True, "proposals": proposals}
        if diagnostic.get("previous_completed_session") and any(
                proposal.get("last_completed_close") is not None for proposal in proposals.values()):
            row["reference_gap"] = (f"Latest completed session {diagnostic['expected_end']} unavailable. "
                                    f"Showing verified historical references from {diagnostic['session_end']}.")
            previous_count += 1
    if previous_count:
        technical["reference_archive"]["detail"] = (
            f"{previous_count} holdings show prior-session archive references. The latest completed bar "
            "is unavailable for those holdings. These references are for review only."
        )
        technical["reference_archive"]["previous_completed_session_holdings"] = previous_count
    return projection
