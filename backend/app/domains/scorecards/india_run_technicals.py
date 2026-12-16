"""Fill gaps in new India OG run captures from verified same-venue history."""

import asyncio
from datetime import datetime, timezone
import logging

from sqlalchemy.exc import SQLAlchemyError

from . import market_archive
from .csv_scorecard_schema import INPUTS, REQUIRED_TECHNICAL_INPUTS
from .research import INDIA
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
    for index, (key, header, measure) in enumerate(INPUTS):
        if values[index] is None and (value := metrics.get(key)) is not None:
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
