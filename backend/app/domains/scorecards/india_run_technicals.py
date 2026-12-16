"""Fill gaps in new India OG run captures from verified same-venue history."""

import asyncio
from datetime import datetime, timezone
import logging

import httpx
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from . import market_archive
from .csv_scorecard_schema import INPUTS, REQUIRED_TECHNICAL_INPUTS
from .research import INDIA
from .run_parameter_coverage import missing_keys
from .universe_scope import full_universe
from .us_rule_metrics import PRICE_LOOKBACKS, price_metrics

log = logging.getLogger(__name__)
SESSIONS = max(PRICE_LOOKBACKS[key] for key in REQUIRED_TECHNICAL_INPUTS)
POSITIONS = {key: index for index, (key, _, _) in enumerate(INPUTS)}
UNITS = {"price": "INR", "%": "%", "number": "number", "shares": "shares"}


def _verified_listings(stocks, master):
    from .technical_sources import resolve_history_instruments

    aliases = resolve_history_instruments(stocks, master, {})
    result = {}
    for stock in stocks:
        listing = stock["listing"]
        archive_listing = aliases.get(listing, listing)
        if listing.startswith("BSE:") and archive_listing not in master:
            code = listing.split(":", 1)[1]
            if code.isdigit():
                matches = [key for key, data in master.items()
                           if key.startswith("BSE:") and data.get("exchange_token") == code
                           and (not stock.get("isin") or data.get("isin") == stock["isin"])]
                if len(matches) == 1:
                    archive_listing = matches[0]
        instrument = master.get(archive_listing) or {}
        if archive_listing.split(":", 1)[0] != listing.split(":", 1)[0]:
            continue
        frozen_isin = stock.get("isin")
        isin = instrument.get("isin") or frozen_isin
        if not market_archive.identity_matches("india", archive_listing, isin) or frozen_isin not in (None, "", isin):
            continue
        if listing.startswith("NSE:") and instrument and instrument.get("series") not in market_archive.INDIA_EQUITY_SERIES:
            continue
        result[listing] = (archive_listing, isin)
    return result


async def _history(db, stocks, cutoff):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .india_tight_base_archive import index_action_history
    from .og_advice_sources import archived_windows

    schedules, directory, _, _ = await archive_scope(
        db, cutoff.astimezone(INDIA).date(), cutoff, None, None, SESSIONS,
    )
    master = (directory.payload.get("instruments") or {}) if directory else {}
    listings = _verified_listings(stocks, master)
    identities = dict(listings.values())
    windows = await archived_windows(db, "india", identities, cutoff, cutoff, schedules=schedules)
    missing = {key: isin for key, isin in identities.items() if key not in windows}
    if missing and await index_action_history(db, missing, schedules, master, cutoff):
        windows.update(await archived_windows(db, "india", missing, cutoff, cutoff, schedules=schedules))
    return {listing: (archive_listing, isin, windows[archive_listing])
            for listing, (archive_listing, isin) in listings.items() if archive_listing in windows}


def _fill(row, listing, isin, observation):
    bars = observation["bars"]
    if len(bars) < SESSIONS:
        return row
    candles = {day: dict(zip(market_archive.OHLCV, values, strict=True)) for day, values in bars}
    metrics = price_metrics(candles, list(candles))
    values, units, headers = list(row["values"]), list(row["units"]), []
    missing = set(missing_keys(row))
    for index, (key, header, measure) in enumerate(INPUTS):
        if (values[index] is None or key in missing) and (value := metrics.get(key)) is not None:
            values[index], units[index] = value, UNITS[measure]
            headers.append(header)
    if not headers:
        return row
    venue = listing.split(":", 1)[0]
    return {**row, "values": values, "units": units, "technical_backfill": {
        "listing": listing, "isin": isin, "source": f"{venue} daily history", "url": observation["source"],
        "as_of": datetime.fromisoformat(observation["decision_at"]).astimezone(timezone.utc).isoformat(),
        "received_at": observation["received_at"],
        "first_session": bars[0][0], "last_session": observation["session"], "headers": headers,
        **{key: observation[key] for key in ("history_sources", "action_sources") if key in observation},
    }}


async def backfill(db, manifest, rows, as_of):
    if not full_universe(manifest):
        return rows
    missing = [stock for stock in manifest["stocks"] if (row := rows.get(stock["listing"])) is not None
               and any(row["values"][POSITIONS[key]] is None for key in REQUIRED_TECHNICAL_INPUTS)]
    if not missing:
        return rows
    cutoff = datetime.fromisoformat(as_of)
    try:
        async with db.begin_nested():
            async with asyncio.timeout(5):
                observations = await _history(db, missing, cutoff)
    except (SQLAlchemyError, TimeoutError, OSError, TypeError, ValueError, KeyError):
        log.warning("India OG run technical backfill unavailable for workflow %s", manifest["sequence"], exc_info=True)
        return rows
    return {listing: _fill(row, *observations[listing]) if listing in observations else row
            for listing, row in rows.items()}


async def recover(db, owner, manifest, rows, cutoff):
    """Recover verified venue observations outside the publication transaction."""
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from app.domains.zerodha.upstox_quotes import technical_instruments
    from .india_run_fundamentals import recover_fundamentals
    from .india_tight_base_archive import index_action_history, repair_india_tight_base_archive
    from .india_tight_base_upstox import private_recovery
    from .og_advice_sources import archived_windows

    missing = [stock for stock in manifest["stocks"] if missing_keys(rows.get(stock["listing"], {}))]
    if not missing:
        return rows, {}
    schedules, directory, _, _ = await archive_scope(db, cutoff.astimezone(INDIA).date(), cutoff, None, None, SESSIONS)
    master = (directory.payload.get("instruments") or {}) if directory else {}
    if any(stock["listing"] not in master for stock in missing):
        try:
            async with asyncio.timeout(12), httpx.AsyncClient(timeout=6) as client:
                current = await technical_instruments(client)
                master = {**current, **master}
        except (OSError, httpx.HTTPError, ValueError, TimeoutError):
            log.info("India run instrument directory unavailable", exc_info=True)

    listings = _verified_listings(missing, master)
    identities = dict(listings.values())
    options = {"schedules": schedules, "required_sessions": SESSIONS}
    gaps = {}
    known_at = datetime.now(timezone.utc)
    windows = await archived_windows(db, "india", identities, cutoff, known_at, gaps=gaps, **options)
    pending = {key: isin for key, isin in identities.items() if key not in windows}
    if pending:
        await index_action_history(db, pending, schedules, master, known_at)
        windows.update(await archived_windows(db, "india", pending, cutoff, known_at, gaps=gaps, **options))
        pending = {key: isin for key, isin in pending.items() if key not in windows}
    if pending:
        await repair_india_tight_base_archive(db, pending, schedules, master, known_at)
        windows.update(await archived_windows(db, "india", pending, cutoff, datetime.now(timezone.utc), gaps=gaps, **options))
        pending = {key: isin for key, isin in pending.items() if key not in windows}
    if pending:
        try:
            async with private_recovery(owner) as private:
                if private:
                    windows.update(await archived_windows(db, "india", pending, cutoff, datetime.now(timezone.utc),
                                                          gaps=gaps, private=private, **options))
        except (RedisError, OSError, RuntimeError):
            log.warning("India run private history unavailable", exc_info=True)

    recovered, reasons = dict(rows), {}
    for stock in missing:
        listing = stock["listing"]
        if listing not in listings:
            reasons[listing] = "The exchange listing and ISIN could not be verified."
            continue
        canonical, isin = listings[listing]
        if canonical in windows:
            recovered[listing] = _fill(rows[listing], canonical, isin, windows[canonical])
        if missing_keys(recovered[listing]):
            reasons[listing] = {
                "calendar": "The exchange session calendar is incomplete.",
                "bars": "The required completed-session history is unavailable for this exchange listing.",
                "actions": "Corporate-action coverage for the exchange history could not be verified.",
            }.get(gaps.get(canonical), "A compatible price and volume series could not be verified for this exchange listing.")
    return await recover_fundamentals(recovered, listings, master, cutoff), reasons
