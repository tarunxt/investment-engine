"""Read existing public closes first, with a bounded one-time history retrieval."""

import asyncio
from collections import defaultdict
from datetime import date

import httpx
from sqlalchemy import select

from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar
from app.infrastructure.database.session import AsyncSessionLocal

from .distribution_prices import public_chart

US_VENUES = ("NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN")
MAX_LOOKUPS = 85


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
    if len(incomplete) > MAX_LOOKUPS:
        raise ValueError("The report needs more than 85 historical price histories. Choose a shorter window.")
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

        await asyncio.gather(*(read(key) for key in incomplete))
    return archive
