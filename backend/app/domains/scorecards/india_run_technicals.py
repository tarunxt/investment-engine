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
PARTIAL_INDICATORS = frozenset(("dma 50", "rsi"))
PARTIAL_WINDOW = max(PRICE_LOOKBACKS[key] for key in PARTIAL_INDICATORS)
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


def _fill(row, listing, isin, observation, *, only_keys=None):
    bars = observation["bars"]
    candles = {day: dict(zip(market_archive.OHLCV, values, strict=True)) for day, values in bars}
    metrics = price_metrics(candles, list(candles))
    values, units, headers = list(row["values"]), list(row["units"]), []
    missing = set(missing_keys(row))
    for index, (key, header, measure) in enumerate(INPUTS):
        if only_keys is not None and key not in only_keys:
            continue
        if (values[index] is None or key in missing) and (value := metrics.get(key)) is not None:
            values[index], units[index] = value, UNITS[measure]
            headers.append(header)
    if not headers:
        return row
    venue = listing.split(":", 1)[0]
    prior = row.get("technical_backfill") or {}
    if (prior.get("listing"), prior.get("isin"), prior.get("last_session"), prior.get("url")) == (
        listing, isin, observation["session"], observation["source"],
    ):
        headers = list(dict.fromkeys([*prior.get("headers", ()), *headers]))
    return {**row, "values": values, "units": units, "technical_backfill": {
        "listing": listing, "isin": isin, "source": f"{venue} daily history", "url": observation["source"],
        "as_of": datetime.fromisoformat(observation["decision_at"]).astimezone(timezone.utc).isoformat(),
        "received_at": observation["received_at"],
        "first_session": bars[0][0], "last_session": observation["session"], "headers": headers,
        **{key: observation[key] for key in ("history_sources", "action_sources") if key in observation},
    }}


async def _recover_closes(db, rows, listings, schedules, known_at):
    """An exact exchange close remains usable when its longer history has gaps."""
    repaired = dict(rows)
    for venue, schedule in schedules.items():
        pending = {listing: (canonical, isin) for listing, (canonical, isin) in listings.items()
                   if canonical.startswith(venue + ":") and "current price" in missing_keys(rows[listing])}
        if not pending or not schedule:
            continue
        day = next(reversed(schedule))
        bars = await market_archive.read_bars(db, "india", dict(pending.values()), {day: schedule[day]}, known_at)
        for listing, (canonical, isin) in pending.items():
            bar = bars.get(canonical, {}).get(day)
            if bar and bar["volume"] != 0:
                repaired[listing] = _fill(rows[listing], canonical, isin, {
                    "bars": [(day, tuple(bar[field] for field in market_archive.OHLCV))],
                    "source": bar["url"], "decision_at": bar["as_of"], "received_at": bar["received_at"], "session": day,
                })
    return repaired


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



def partial_indicator_stocks(manifest, rows):
    if manifest["market"] != "india":
        return []
    return [stock for stock in manifest["stocks"]
            if (row := rows.get(stock["listing"])) and not row.get("evidence_only")
            and PARTIAL_INDICATORS.intersection(missing_keys(row))]


async def recover_partial_indicators(db, manifest, rows, as_of):
    """Read same-venue exchange archives only, without dispatch or provider access."""
    stocks = partial_indicator_stocks(manifest, rows)
    if not stocks:
        return rows, {}
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from .og_advice_sources import archived_windows

    cutoff = datetime.fromisoformat(as_of)
    gaps = {}
    pending = {stock["listing"] for stock in stocks}
    try:
        async with asyncio.timeout(5), db.begin_nested():
            schedules, directory, _, _ = await archive_scope(
                db, cutoff.astimezone(INDIA).date(), cutoff, None, None, SESSIONS,
            )
            master = (directory.payload.get("instruments") or {}) if directory else {}
            verified = _verified_listings([stock for stock in stocks if stock.get("isin")], master)
            identities = dict(verified.values())
            known_at = datetime.now(timezone.utc)
            options = {"gaps": gaps, "allowed_feeds": {"nse-bhavcopy", "bse-bhavcopy"}}
            windows = await archived_windows(db, "india", identities, cutoff, known_at, schedules=schedules,
                                             required_sessions=PRICE_LOOKBACKS["rsi"], **options)
            # A longer gap in the corporate-action ledger can coexist with a
            # complete, contiguous exchange window for both requested indicators.
            pending_actions = {key: isin for key, isin in identities.items() if gaps.get(key) == "actions"}
            if pending_actions:
                recent = {venue: dict(list(schedule.items())[-PARTIAL_WINDOW:])
                          for venue, schedule in schedules.items()}
                windows.update(await archived_windows(db, "india", pending_actions, cutoff, known_at,
                                                      schedules=recent, required_sessions=PARTIAL_WINDOW, **options))
    except (SQLAlchemyError, TimeoutError, OSError, TypeError, ValueError, KeyError):
        log.warning("India partial indicator archive unavailable for run %s", manifest["sequence"], exc_info=True)
        return rows, dict.fromkeys(pending, "The verified exchange archive could not be read.")

    repaired = dict(rows)
    reasons = dict.fromkeys(pending - verified.keys(), "The exchange listing and ISIN could not be verified.")
    for listing, (canonical, isin) in verified.items():
        observation = windows.get(canonical)
        if observation:
            repaired[listing] = _fill(rows[listing], canonical, isin, observation, only_keys=PARTIAL_INDICATORS)
        missing = PARTIAL_INDICATORS.intersection(missing_keys(repaired[listing]))
        if not missing:
            continue
        if observation and len(observation["bars"]) < max(PRICE_LOOKBACKS[key] for key in missing):
            gaps[canonical] = "bars"
        reasons[listing] = {
            "calendar": "The verified exchange session calendar is incomplete.",
            "bars": "The verified completed-session history is too short for the missing indicators.",
            "actions": "Corporate-action coverage for the exchange history could not be verified.",
            "basis_or_volume": "The exchange history's price basis or last session volume could not be verified.",
        }.get(gaps.get(canonical), "A compatible same-venue price series could not be verified.")
    return repaired, reasons


async def recover(db, owner, manifest, rows, cutoff):
    """Recover verified venue observations outside the publication transaction."""
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from app.domains.zerodha.upstox_quotes import technical_instruments
    from .india_run_fundamentals import missing_quarter_inputs, recover_fundamentals
    from .india_tight_base_archive import index_action_history, repair_india_tight_base_archive
    from .india_tight_base_upstox import private_recovery
    from .og_advice_sources import archived_windows

    missing = [stock for stock in manifest["stocks"] if missing_keys(rows.get(stock["listing"], {}))]
    # Filing evidence must not depend on a missing technical input. A fully
    # price-ready capture may still have recoverable quarterly fundamentals.
    needed = [stock for stock in manifest["stocks"] if
              missing_keys(rows.get(stock["listing"], {}))
              or missing_quarter_inputs(rows.get(stock["listing"], {}))]
    if not needed:
        return rows, {}
    schedules, directory, _, _ = await archive_scope(db, cutoff.astimezone(INDIA).date(), cutoff, None, None, SESSIONS)
    master = (directory.payload.get("instruments") or {}) if directory else {}
    if any(stock["listing"] not in master for stock in needed):
        try:
            async with asyncio.timeout(12), httpx.AsyncClient(timeout=6) as client:
                current = await technical_instruments(client)
                master = {**current, **master}
        except (OSError, httpx.HTTPError, ValueError, TimeoutError):
            log.info("India run instrument directory unavailable", exc_info=True)

    listings = _verified_listings(needed, master)
    if not missing:
        return await recover_fundamentals(rows, listings, master, cutoff), {}
    options = {"schedules": schedules, "required_sessions": SESSIONS, "cached_owner": owner}
    gaps = {}
    known_at = datetime.now(timezone.utc)
    rows = await _recover_closes(db, rows, listings, schedules, known_at)
    identities = dict(pair for listing, pair in listings.items() if missing_keys(rows[listing]))
    windows = await archived_windows(db, "india", identities, cutoff, known_at, gaps=gaps, **options)
    pending = {key: isin for key, isin in identities.items() if key not in windows}
    if pending:
        await index_action_history(db, pending, schedules, master, known_at)
        windows.update(await archived_windows(db, "india", pending, cutoff, known_at, gaps=gaps, **options))
        pending = {key: isin for key, isin in pending.items() if key not in windows}
    if pending:
        await repair_india_tight_base_archive(db, pending, schedules, master, known_at, prioritize_close=True)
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

    recovered = {listing: _fill(row, *listings[listing], windows[listings[listing][0]])
                 if listing in listings and listings[listing][0] in windows else row for listing, row in rows.items()}
    recovered = await _recover_closes(db, recovered, listings, schedules, datetime.now(timezone.utc))
    reasons = {}
    for stock in missing:
        listing = stock["listing"]
        if listing not in listings:
            reasons[listing] = "The exchange listing and ISIN could not be verified."
            continue
        if missing_keys(recovered[listing]):
            reasons[listing] = {
                "calendar": "The exchange session calendar is incomplete.",
                "bars": "The required completed-session history is unavailable for this exchange listing.",
                "actions": "Corporate-action coverage for the exchange history could not be verified.",
            }.get(gaps.get(listings[listing][0]), "A compatible price and volume series could not be verified for this exchange listing.")
    return await recover_fundamentals(recovered, listings, master, cutoff), reasons
