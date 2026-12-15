"""Read existing public closes first, with a bounded one-time history retrieval."""

import asyncio
import logging
from collections import defaultdict
from datetime import date
from math import isfinite

import httpx
from redis.exceptions import RedisError
from sqlalchemy import func, select

from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput
from app.domains.bottom_fishing.query_evidence import exchange_close
from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.infrastructure.database.session import AsyncSessionLocal

from .distribution_prices import public_chart
from .pnl_replay import closing_pair

US_VENUES = ("NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN")
MAX_LOOKUPS = 85
MAX_EXCHANGE_DAYS = 90
log = logging.getLogger(__name__)


def eligible_listings(equity):
    return (equity.listing,) if equity.venue != "US" else tuple(f"{venue}:{equity.symbol}" for venue in US_VENUES)


async def saved_closes(db, market, equities, first, end, now):
    symbol_keys = defaultdict(list)
    for key, equity in equities.items():
        for listing in eligible_listings(equity):
            symbol_keys[listing].append(key)
    if not symbol_keys:
        return {}
    bar = MarketDailyBar
    query = select(bar.listing, bar.security_identity, bar.session, bar.close, bar.basis, bar.feed).where(
        bar.market == market, bar.listing.in_(symbol_keys), bar.session.between(first, end),
        bar.known_at <= now,
    ).order_by(bar.known_at.desc(), bar.version)
    groups = defaultdict(dict)
    for listing, identity, day, close, basis, feed in (await db.execute(query)):
        for key in symbol_keys[listing]:
            if equities[key].isin is None or equities[key].isin == identity:
                groups[key, listing, identity, basis, feed].setdefault(day.isoformat(), close)

    if market == "india":
        actions = MarketActionWindow
        windows = (await db.execute(select(actions.security_identity, actions.actions).where(
            actions.security_identity.in_({eq.isin for eq in equities.values() if eq.isin}),
            actions.start_day <= first, actions.end_day >= end, actions.observed_at <= now,
        ).order_by(actions.observed_at.desc()))).all()
        verified = {}
        for isin, events in windows:
            verified.setdefault(isin, max((date.fromisoformat(event["date"]) for event in events), default=None))
    else:
        verified = {}
    result = {}
    for (key, _, identity, basis, feed), points in groups.items():
        if market == "india" and (identity not in verified or basis != "venue-raw"):
            continue
        # Prefer a coherent feed across the entire window. A discontinuity in an
        # otherwise unverified US archive requires the provider's split history.
        if market == "us":
            values = [points[day] for day in sorted(points)]
            if feed != "yahoo-venue-chart" or any(abs(after / before - 1) > 0.4 for before, after in zip(values, values[1:])):
                continue
        if key not in result or len(points) > len(result[key][0]):
            result[key] = points, verified.get(identity)
    return result


async def closing_histories(market, equities, required, now):
    if not required:
        return {}
    first = min(min(days) for days in required.values())
    last = max(max(days) for days in required.values())
    async with AsyncSessionLocal() as db:
        archive = await saved_closes(db, market, equities, first, last, now)
    incomplete = [key for key, days in required.items()
                  if not all(day.isoformat() in archive.get(key, ({}, None))[0] for day in days)]
    if not incomplete:
        return archive
    # A large annual portfolio must make progress rather than fail as a unit.
    # Prioritize the earliest missing session, then the most requested dates.
    # Subsequent passes only request dates still lacking reconstructed marks.
    incomplete.sort(key=lambda key: (min(days for days in required[key]
        if days.isoformat() not in archive.get(key, ({}, None))[0]), -len(required[key]), str(key)))
    incomplete = incomplete[:MAX_LOOKUPS]
    gate = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=7, headers={"User-Agent": "Mozilla/5.0 Cred-X portfolio history (https://cred-x.in)"}) as client:
        async def read(key):
            evidence = []
            # Use the last date this instrument is actually needed, including sold holdings.
            async with gate:
                await public_chart(client, equities[key].listing, now, max(required[key]), closing_history=evidence)
            if evidence:
                retained = archive.get(key, ({}, None))
                need = {day.isoformat() for day in required[key]}
                if len(need & evidence[0][0].keys()) >= len(need & retained[0].keys()):
                    archive[key] = evidence[0]

        try:
            await asyncio.wait_for(asyncio.gather(*(read(key) for key in incomplete)), timeout=110)
        except TimeoutError:
            log.info("Portfolio history price batch reached its time budget; retaining completed results")
    return archive


def quote_pair(quotes, venue, isin):
    """Use both prices from the same exchange's official ISIN record."""
    row = quotes.get(f"{venue}_EQ|{isin}", {})
    after, change = row.get("price"), row.get("day_return")
    if not all(type(value) in (int, float) and isfinite(value) for value in (after, change)):
        return None
    if after > 0 and change > -100:
        return after / (1 + change / 100), after
    return None


async def exchange_pairs(db, needed, equities, now):
    if not needed:
        return {}
    row = BottomFishingSessionInput
    ranked = select(row.session, row.kind, row.payload, func.row_number().over(
        partition_by=(row.session, row.kind), order_by=(row.observed_at.desc(), row.revision),
    ).label("position")).where(
        row.session.in_(needed), row.kind.in_(("close:NSE", "close:BSE")), row.observed_at <= now,
    ).subquery()
    archive = defaultdict(dict)
    records = await db.execute(select(ranked.c.session, ranked.c.kind, ranked.c.payload).where(ranked.c.position == 1))
    for day, kind, payload in records:
        venue = kind.removeprefix("close:")
        quotes = payload.get("quotes", {})
        for key in needed[day]:
            if (pair := quote_pair(quotes, venue, equities[key].isin)) is not None:
                # Keep the exchange used by the saved position when both have a close.
                if venue == equities[key].venue or key not in archive[day]:
                    archive[day][key] = pair
    return archive


def missing_india_pairs(equities, portfolios, previous, histories):
    missing = {
        day: {key for key in positions if equities[key].isin and not closing_pair(key, histories, previous[day], day)}
        for day, positions in portfolios.items()
    }
    return {day: keys for day, keys in missing.items() if keys}


async def india_closing_pairs(equities, portfolios, previous, histories, now):
    """Fill verified price gaps from existing receipts or their public daily files."""
    needed = missing_india_pairs(equities, portfolios, previous, histories)
    if not needed:
        return {}
    async with AsyncSessionLocal() as db:
        pairs = await exchange_pairs(db, needed, equities, now)
    missing = [day for day in needed if needed[day] - pairs[day].keys()]
    if not missing:
        return pairs
    gate = asyncio.Semaphore(4)
    try:
        async with redis_client() as cache, httpx.AsyncClient(timeout=7, headers={"User-Agent": "Mozilla/5.0"}) as client:
            async def complete(day):
                pending = needed[day] - pairs[day].keys()
                venues = sorted(("NSE", "BSE"), key=lambda venue: sum(equities[key].venue != venue for key in pending))
                async with gate:
                    for venue in venues:
                        quotes = await exchange_close(client, cache, venue, day.isoformat())
                        for key in pending:
                            if (pair := quote_pair(quotes, venue, equities[key].isin)) is not None:
                                pairs[day][key] = pair
                        pending -= pairs[day].keys()
                        if not pending:
                            break

            try:
                await asyncio.wait_for(asyncio.gather(*(complete(day) for day in sorted(missing)[:MAX_EXCHANGE_DAYS])), timeout=100)
            except TimeoutError:
                log.info("Portfolio history exchange batch reached its time budget; retaining completed results")
    except (RedisError, OSError, RuntimeError):
        pass
    return pairs
