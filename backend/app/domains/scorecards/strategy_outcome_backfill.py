"""Bounded public archive repair for historical OG recommendation outcomes.

Never reruns a score, calls a paid provider, or changes frozen run evidence.
The reader independently admits only complete, coherent benchmark windows.
"""
import asyncio
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
from sqlalchemy import select

from . import market_archive as archive, storage, technical_outcome_evidence as evidence
from .evaluation import INDIA_BENCHMARK
from .market_archive_models import MarketDailyBar, MarketInstrumentIdentity
from .og_advice_sources import manifest_identity
from .technical_sources import read_verified_calendar_events, session_calendar
from .us_market import sessions as us_sessions

DAYS = 90
MAX_REVISIONS = 500
MAX_IDENTITIES = 1200
INDIA_PAGE = 3
US_PAGE = 8
ACTION_WINDOW_DAYS = 30


def collect_identities(manifests, market):
    candidates = defaultdict(set)
    nse_supported = set()
    for manifest in manifests:
        if not isinstance(manifest, dict) or manifest.get("strategy") != "og":
            continue
        for stock in manifest.get("stocks") or ():
            if not isinstance(stock, dict):
                continue
            key, identity = stock.get("listing"), manifest_identity(stock, market)
            if not archive.identity_matches(market, key, identity):
                continue
            candidates[key].add(identity)
            venues = stock.get("venue_listings") or ()
            if market == "india" and (key.startswith("NSE:") or (
                    isinstance(venues, list) and key in venues and any(
                        isinstance(venue, str) and venue.startswith("NSE:") for venue in venues))):
                nse_supported.add(identity)
    exact = {key: next(iter(ids)) for key, ids in candidates.items() if len(ids) == 1}
    return exact, nse_supported & set(exact.values()), len(candidates) - len(exact)


def page(mapping, index, count):
    keys = sorted(mapping)
    if not keys:
        return {}
    first = (index % ((len(keys) + count - 1) // count)) * count
    return {key: mapping[key] for key in keys[first:first + count]}


def prioritized_us_page(exact, priority, index):
    candidates = {key: identity for key, identity in exact.items() if key != archive.US_BENCHMARK}
    priority = {key: candidates[key] for key in priority if key in candidates}
    # Two targeted pages, one full-universe page. Targeted pages use only
    # saved, pinned OG buy signals, never a retroactively recomputed ranking.
    if priority and index % 3:
        return page(priority, index - index // 3 - 1, US_PAGE)
    return page(candidates, index // 3 if priority else index, US_PAGE)


def buy_priority(finals, manifests, exact, market):
    priority = set()
    for final in finals:
        if not isinstance(final, dict) or type(final.get("revision_id")) is not int:
            continue
        pinned = manifests.get(final["revision_id"])
        if not isinstance(pinned, dict) or pinned.get("strategy") != "og":
            continue
        identities = defaultdict(set)
        for stock in pinned.get("stocks") or ():
            if isinstance(stock, dict) and archive.identity_matches(market, stock.get("listing"), manifest_identity(stock, market)):
                identities[stock["listing"]].add(manifest_identity(stock, market))
        for row in final.get("rows") or ():
            if not isinstance(row, dict) or row.get("status") != "Complete" or row.get("action") not in ("Buy New", "Add more"):
                continue
            key = row.get("listing")
            if isinstance(key, str) and key in exact and identities.get(key) == {exact[key]}:
                priority.add(key)
    return priority


async def india_benchmark_identity(db, now):
    # Never invent a historical benchmark ISIN. An observed exchange bar or
    # verified instrument-master receipt is required before archive requests.
    col = MarketDailyBar.__table__.c
    rows = set((await db.execute(select(col.security_identity).distinct().where(
        col.market == "india", col.listing == INDIA_BENCHMARK, col.known_at <= now).limit(2))).scalars())
    if not rows:
        col = MarketInstrumentIdentity.__table__.c
        rows = set((await db.execute(select(col.security_identity).distinct().where(
            col.listing == INDIA_BENCHMARK, col.source == archive.INDIA_MASTER,
            col.observed_at <= now).limit(2))).scalars())
    if len(rows) == 1:
        identity, = rows
        if archive.identity_matches("india", INDIA_BENCHMARK, identity):
            return identity
    return None


async def wanted(session_factory, market, now):
    portfolio = "india" if market == "india" else "indmoney_us"
    begin = (now - timedelta(days=DAYS + 2)).replace(tzinfo=None)
    data = storage.Stage.summary_json
    async with session_factory() as db:
        manifest_rows = (await db.execute(select(storage.Stage.id, data["manifest"]).select_from(storage.Stage)
            .join(storage.Workflow).where(storage.Workflow.portfolio == portfolio,
              storage.of_kind("revision"), storage.Stage.status == "completed",
              storage.Stage.created_at >= begin, data["manifest"]["strategy"].as_string() == "og")
            .order_by(storage.Stage.id.desc()).limit(MAX_REVISIONS + 1))).all()
        manifests = dict(manifest_rows)
        if len(manifests) > MAX_REVISIONS:
            return None, None, "revision_bound", set()
        exact, action_ids, conflicts = collect_identities(manifests.values(), market)
        if len(exact) > MAX_IDENTITIES:
            return None, None, "identity_bound", set()
        priority = set()
        if market == "india":
            if benchmark := await india_benchmark_identity(db, now):
                exact[INDIA_BENCHMARK] = benchmark
                action_ids.add(benchmark)
        elif exact:
            exact[archive.US_BENCHMARK] = archive.US_BENCHMARK
            finals = (await db.execute(select(data["result"]).select_from(storage.Stage).join(storage.Workflow).where(
                storage.Workflow.portfolio == portfolio, storage.of_kind("final"), storage.Stage.status == "completed",
                storage.Stage.created_at >= begin, data["result"]["revision_id"].as_integer().in_(list(manifests)))
                .order_by(storage.Stage.id.desc()).limit(MAX_REVISIONS + 1))).scalars().all()
            if len(finals) <= MAX_REVISIONS:
                priority = buy_priority(finals, manifests, exact, market)
    return exact, action_ids, f"{conflicts}_conflicting_listings_excluded", priority


def india_session_page(schedule, index):
    # A fixed recent page on one of every three market-specific ticks makes
    # new completed sessions available promptly while the other ticks sweep
    # the entire historical range. Do not restart the sweep at each new day.
    if index % 3 == 0:
        return dict(sorted(schedule.items())[-INDIA_PAGE:])
    sweep_index = index - index // 3 - 1
    return page(schedule, sweep_index, INDIA_PAGE)


def india_action_page(schedule, index):
    """Rotate contiguous, bounded calendar-day action receipts independently.

    The previous worker retried a single 90-day request indefinitely, even
    when a smaller receipt could be obtained. A partition must cover every
    calendar day (including holidays) before it may be combined by the reader.
    """
    if not schedule:
        return None
    first, last = map(date.fromisoformat, (min(schedule), max(schedule)))
    # Use fixed UTC-independent date blocks so
    # successive sliding 90-day queries reuse already verified receipts.
    offset = first.toordinal() % ACTION_WINDOW_DAYS
    block = first - timedelta(days=offset)
    windows = []
    while block <= last:
        start, end = max(first, block), min(last, block + timedelta(days=ACTION_WINDOW_DAYS - 1))
        closes = [close for day, close in schedule.items() if day <= end.isoformat()]
        if closes:
            windows.append((start.isoformat(), end.isoformat(), max(closes)))
        block += timedelta(days=ACTION_WINDOW_DAYS)
    return windows[index % len(windows)] if windows else None


async def india_batch(sessions, client, exact, action_ids, venue, schedule, index, now):
    subset = {key: identity for key, identity in exact.items() if key.startswith(venue + ":")}
    days = india_session_page(schedule, index)
    if not days or not subset:
        return {"requested_bars": 0, "received_bars": 0, "stored_bars": 0, "action_receipts": 0}
    async with sessions() as db:
        known = await archive.read_bars(db, "india", subset, days, now)
        start, end, _ = india_action_page(schedule, index)
        eligible = {key: identity for key, identity in subset.items() if identity in action_ids}
        receipts = await archive.read_action_windows(db, eligible, {key: (start, end) for key in eligible}, now)
    missing = {day: close for day, close in days.items() if any(day not in known.get(key, {}) for key in subset)}
    # A partition collected after its own last close is insufficient for an
    # outcome window that crosses into a later partition. The outcome reader
    # requires every receipt contributing to a window to be observed after
    # that window's exit. Refresh the older partition through the newest
    # completed session while keeping the same one-request-per-batch bound.
    end_close = max(archive.timestamp(close) for close in schedule.values())
    missing_actions = {identity for key, identity in eligible.items() if key not in receipts
                       or not archive.timestamp(receipts[key].get("observed_at"))
                       or archive.timestamp(receipts[key]["observed_at"]) < end_close}
    bars, actions = await asyncio.gather(
        evidence.india_prices(client, venue, missing, subset),
        evidence.india_actions(client, start, end, missing_actions),
    )
    async with sessions.begin() as db:
        written = await archive.store_bars(db, "india", subset, bars)
        action_count = 0
        if actions:
            sample = next(iter(actions.values()))
            action_count = await archive.store_action_windows(
                db, eligible, start, end, {identity: item["actions"] for identity, item in actions.items()},
                sample["url"], sample["observed_at"])
    return {"requested_bars": len(missing) * len(subset), "received_bars": sum(map(len, bars.values())),
            "stored_bars": written, "action_receipts": action_count, "requested_action_receipts": len(missing_actions)}


def complete_us_vintage(history, schedule):
    if not schedule or not set(schedule) <= set(history):
        return False
    bars = [history[day] for day in schedule]
    # Conflicting immutable observations in a single capture are explicit
    # unknowns (None), not complete bar data.
    if any(not isinstance(bar, dict) for bar in bars):
        return False
    stamps = {archive.timestamp(bar.get("received_at")) for bar in bars}
    return (len(stamps) == 1 and None not in stamps and all(
        (bar.get("basis"), bar.get("feed")) == ("provider-split-adjusted", "yahoo-venue-chart")
        and (bar.get("volume") or 0) > 0 for bar in bars))


async def us_batch(sessions, client, exact, schedule, index, now, *, priority=()):
    subset = prioritized_us_page(exact, priority, index)
    if archive.US_BENCHMARK in exact:
        subset[archive.US_BENCHMARK] = archive.US_BENCHMARK
    if not subset or not schedule:
        return {"requested_bars": 0, "received_bars": 0, "stored_bars": 0}
    async with sessions() as db:
        known = await archive.read_bars(db, "us", subset, schedule, now)
        missing = {key: identity for key, identity in subset.items()
                   if not complete_us_vintage(known.get(key, {}), schedule)}
        if missing:
            captures = await archive.read_us_coherent_captures(db, missing, schedule, now, capture_limit=2)
            missing = {key: identity for key, identity in missing.items()
                       if not any(complete_us_vintage(capture, schedule) for capture in captures.get(key, ()))}
    if not missing:
        return {"requested_bars": 0, "received_bars": 0, "stored_bars": 0}
    candidates = [SimpleNamespace(source_listing=key, identity=identity) for key, identity in missing.items()]
    bars = await evidence.us_prices(client, schedule, candidates)
    async with sessions.begin() as db:
        count = await archive.store_bars(db, "us", missing, bars)
    return {"requested_bars": len(missing) * len(schedule), "received_bars": sum(map(len, bars.values())),
            "stored_bars": count}


async def run_batch(sessions, tick):
    now = datetime.now(timezone.utc)
    venue = ("NSE", "BSE", "us")[tick % 3]
    market = "us" if venue == "us" else "india"
    exact, action_ids, reason, priority = await wanted(sessions, market, now)
    if not exact:
        return {"claimed": False, "market": market, "venue": venue, "status": reason}
    benchmark = archive.US_BENCHMARK if market == "us" else INDIA_BENCHMARK
    if benchmark not in exact:
        reason += "; benchmark_identity_unavailable"
    earliest = (now - timedelta(days=DAYS + 1)).date()
    if market == "us":
        schedule = us_sessions(now, 80)
    else:
        async with sessions() as db:
            events = await read_verified_calendar_events(
                now, db=db, first_day=earliest, future_days=0, use_cache=False
            )
        schedule = session_calendar(now, venue, events, sessions=80)
    first_day = earliest.isoformat()
    schedule = {day: close for day, close in schedule.items() if day >= first_day}
    async with asyncio.timeout(75), httpx.AsyncClient(
        timeout=5, headers={"User-Agent": evidence.us_market.AGENT}, follow_redirects=False,
    ) as client:
        if market == "us":
            result = await us_batch(sessions, client, exact, schedule, tick // 3, now, priority=priority)
        else:
            result = await india_batch(sessions, client, exact, action_ids, venue, schedule, tick // 3, now)
    return {"claimed": True, "market": market, "venue": venue, "status": reason,
            "identities": len(exact), "sessions": len(schedule), "prioritized_buy_identities": len(priority), **result}

