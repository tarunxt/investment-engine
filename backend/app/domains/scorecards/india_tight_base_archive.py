"""Repair Tight Base evidence with shared public exchange files."""

import asyncio
import base64
import csv
import gzip
import io
import json
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from zipfile import BadZipFile

import httpx
from redis.exceptions import RedisError
from sqlalchemy import or_, select

from app.domains.bottom_fishing import market as closing_market
from app.domains.zerodha.upstox_quote_guard import redis_client
from . import chart_receipts, india_tight_base_identity, market_archive, technical_sources
from .og_chart_advice import TIGHT_BASE_SESSIONS, TIGHT_BASE_WIDTH_SESSIONS
from .research import download

log = logging.getLogger(__name__)
MAX_DATES_PER_CHECK = 8
PUBLIC_TIMEOUT = 16
RETRY_DELAY = 300
ATTEMPT_RECENCY_TTL = 7 * 86400
ACTION_ARCHIVE = "tight-actions:"
CLOSING_ACTION_ARCHIVE = "close-actions:"
ACTION_BATCH_DAYS = 14
NSE_LISTS = (
    ("https://archives.nseindia.com/content/equities/EQUITY_L.csv", "tech3:nse-equity-list:v1"),
    ("https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv", "tech3:nse-sme-list:v1"),
)


def action_days(start, end):
    return (start + timedelta(days=step) for step in range((end - start).days + 1))


def action_batches(start, end):
    for offset in range(0, (end - start).days + 1, ACTION_BATCH_DAYS):
        last = end - timedelta(days=offset)
        yield max(start, last - timedelta(days=ACTION_BATCH_DAYS - 1)), last


async def action_receipts(db, start, end, known_at):
    """Read coverage intervals without loading the exchange's action records."""
    from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput

    model = BottomFishingSessionInput
    records = await db.execute(select(model.session, model.kind, model.revision, model.observed_at).where(
        or_(model.kind.startswith(CLOSING_ACTION_ARCHIVE), model.kind.startswith(ACTION_ARCHIVE)),
        model.session >= start, model.observed_at <= known_at,
    ).order_by(model.observed_at.desc(), model.session.desc(), model.revision))
    for session, kind, revision, observed_at in records:
        try:
            opening = date.fromisoformat(kind.partition(":")[2])
        except ValueError:
            continue
        if opening <= min(end, session):
            yield opening, session, kind, revision, market_archive.utc_stamp(observed_at)


async def retain_closing_action_windows(db, identities, first, last, known_at):
    """Index retained exchange-wide receipts for the exact candidate ISINs."""
    from app.domains.bottom_fishing.closing_inputs import get_session

    start, end = date.fromisoformat(first), date.fromisoformat(last)
    isins = set(identities.values())
    missing = set(action_days(start, end))
    written = 0
    async for opening, closing, kind, revision, observed in action_receipts(db, start, end, known_at):
        overlap = missing.intersection(action_days(max(opening, start), min(closing, end)))
        if not overlap:
            continue
        saved = await get_session(db, closing, kind, revision=revision)
        try:
            actions = technical_sources.nse_actions(saved.payload["evidence"], isins)
            source = saved.payload.get("source") or market_archive.nse_action_url(opening, closing).replace(
                "www.nseindia.in", "www.nseindia.com")
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not market_archive.verified_action_source(source, opening, closing):
            continue
        written += await market_archive.store_action_windows(db, identities, opening.isoformat(), closing.isoformat(),
                                                             actions, source, observed)
        missing.difference_update(overlap)
        if not missing:
            break
    return written


async def action_receipt(client, cache, first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    key = f"tech3:nse-actions:v2:{first}:{last}"
    saved = await cache.get(key)
    if saved:
        try:
            data = json.loads(saved)
            observed = market_archive.timestamp(data["observed_at"])
            if observed and observed <= datetime.now(timezone.utc) and market_archive.verified_action_source(
                    data["url"], start, end):
                technical_sources.nse_actions(data["rows"], ())
                return data["rows"], data["url"], observed
        except (KeyError, TypeError, ValueError):
            pass
    if not await cache.set(key + ":fetch", "1", nx=True, ex=RETRY_DELAY):
        return None
    rows, source = await technical_sources.verified_nse_action_ledger(client, start, end)
    observed = datetime.now(timezone.utc)
    await cache.set(key, json.dumps({"rows": rows, "url": source, "observed_at": observed.isoformat()}), ex=3600)
    return rows, source, observed


async def save_action_receipt(db, first, last, receipt):
    from app.domains.bottom_fishing.closing_inputs import save_session

    rows, source, observed = receipt
    if not market_archive.verified_action_source(source, first, last):
        raise ValueError("The NSE action receipt does not cover the requested dates")
    evidence = [{field: row[field] for field in ("isin", "exDate", "subject")} for row in rows]
    await save_session(db, last, ACTION_ARCHIVE + first.isoformat(), {"evidence": evidence, "source": source}, observed)


async def warm_action_history(sessions, client, cache, start, end, now):
    """Backfill public action evidence in small shared requests, newest dates first."""
    if not await cache.set("tight-base:action-prep:v1", "1", nx=True, ex=55):
        return
    missing = set(action_days(start, end))
    async with sessions() as db:
        async for first, last, _, _, _ in action_receipts(db, start, end, now):
            missing.difference_update(action_days(max(start, first), min(end, last)))
            if not missing:
                return
    for first, last in action_batches(start, end):
        if not missing.intersection(action_days(first, last)):
            continue
        try:
            receipt = await action_receipt(client, cache, first.isoformat(), last.isoformat())
            if receipt:
                async with sessions.begin() as db:
                    await save_action_receipt(db, first, last, receipt)
                break
        except (httpx.HTTPError, TimeoutError, ValueError):
            log.warning("Tight Base action archive preparation failed for %s to %s", first, last, exc_info=True)
            break


def nse_backed(identities, master):
    nse_isins = {row.get("isin") for key, row in master.items() if key.startswith("NSE:")}
    return {key: isin for key, isin in identities.items() if key.startswith("NSE:") or isin in nse_isins}


async def index_action_history(db, identities, schedules, master, known_at):
    wanted = nse_backed(identities, master)
    calendars = [schedules[venue] for venue in {key.partition(":")[0] for key in wanted} if schedules.get(venue)]
    if not calendars:
        return 0
    first = min(next(iter(days)) for days in calendars)
    last = max(next(reversed(days)) for days in calendars)
    return await retain_closing_action_windows(db, wanted, first, last, known_at)


def cache_file_key(venue, day):
    # Use a different key for the BSE CSV so existing consumers can still read the ZIP cache.
    version = 2 if venue == "BSE" else 1
    return f"tech3:venue-file:v{version}:{venue}:{day}"


async def cached_archive_dates(cache, planned):
    if not planned:
        return set()
    async with cache.pipeline(transaction=False) as pipeline:
        for venue, day in planned:
            pipeline.exists(cache_file_key(venue, day))
        exists = await pipeline.execute()
    return {item for item, found in zip(planned, exists, strict=True) if found}


async def bar_file(client, cache, venue, day, close, identities, *, trace=None, cache_only=False):
    file_key = cache_file_key(venue, day)
    url = market_archive.india_bar_url(venue, day)
    saved = await cache.get(file_key)
    if trace is not None:
        trace["cache"] = "hit" if saved else "miss"
    if saved:
        receipt = json.loads(saved)
        url = receipt.get("url", url)
        raw = base64.b64decode(receipt["gzip" if venue == "BSE" else "zip"], validate=True)
        if venue == "BSE":
            raw = await asyncio.to_thread(gzip.decompress, raw)
    else:
        if cache_only:
            if trace is not None:
                trace["reason"] = "cached_receipt_expired"
            return None
        if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=RETRY_DELAY):
            if trace is not None:
                trace["reason"] = "shared_archive_lease"
            return None
        if not await cache.set("tech3:fetch:" + file_key.removeprefix("tech3:"), "1", nx=True, ex=25):
            if trace is not None:
                trace["reason"] = "archive_fetch_lease"
            return None
        raw, url = await closing_market.venue_archive_download(client, venue, day,
            attempts=trace["attempts"] if trace is not None else None)
        receipt = {"url": url, "received_at": datetime.now(timezone.utc).isoformat(), "published_at": None}
    parsed = {}
    found = await asyncio.to_thread(technical_sources.extract_archive, raw, venue, day, close, identities, url,
                                    nse_series=market_archive.INDIA_EQUITY_SERIES, diagnostics=parsed)
    if trace is not None:
        trace.update(url=chart_receipts.archive_url(url), session_rows=parsed["session_rows"],
                     listings=chart_receipts.listing_receipt(identities, parsed["reasons"], found),
                     received_at=receipt["received_at"])
    if not saved:
        payload = await asyncio.to_thread(gzip.compress, raw, 1) if venue == "BSE" else raw
        # A validated complete file with no exact match can still help a
        # different capture. Short-lived, capped reuse; never cache bad bytes.
        if found or len(payload) <= chart_receipts.MAX_EMPTY_CACHE_BYTES:
            receipt["gzip" if venue == "BSE" else "zip"] = base64.b64encode(payload).decode("ascii")
            await cache.set(file_key, json.dumps(receipt), ex=86400 * 7 if found else RETRY_DELAY)
    return {key: {**rows[0], "received_at": receipt["received_at"], "published_at": receipt.get("published_at")}
            for key, rows in found.items() if len(rows) == 1}


async def recover_bar_file(client, cache, venue, day, close, identities, *, trace=None, cache_only=False):
    try:
        async with asyncio.timeout(12):
            rows = await bar_file(client, cache, venue, day, close, identities, trace=trace, cache_only=cache_only)
        if trace is not None and trace.get("reason") == "cached_receipt_expired":
            trace["status"] = "deferred"
            return {}, "The retained archive expired before reading"
        if rows:
            if trace is not None:
                trace.update(status="received", matched=len(rows))
            return rows, None
        failure = "Archive check already in progress" if rows is None else "No matching bars"
        if rows is not None:
            # Do not globally defer other exact identities when this specific
            # group had no matches in a successfully parsed session file.
            await cache.set(chart_receipts.batch_retry_key(venue, day, identities), "1", ex=RETRY_DELAY)
            if trace is not None:
                trace.update(status="unverified", reason="no_matching_bars", retry_seconds=RETRY_DELAY)
            return {}, failure
    except BadZipFile as exc:
        failure = "Response was not an exchange archive"
        if trace is not None:
            trace["error_type"] = type(exc).__name__
    except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError) as exc:
        failure = technical_sources.action_failure_reason(exc)
        if trace is not None:
            trace["error_type"] = type(exc).__name__
    if trace is not None:
        trace.update(status="deferred" if trace.get("reason") in {"shared_archive_lease", "archive_fetch_lease"} else "failed",
                     reason=trace.get("reason", failure), retry_seconds=RETRY_DELAY)
    if failure != "Archive check already in progress":
        await cache.set(f"tech3:bar-retry:{venue}:{day}", "1", ex=RETRY_DELAY)
    return {}, failure


def parse_nse_listing_dates(raw, identities):
    content = raw if isinstance(raw, str) else raw.decode("utf-8-sig")
    table = csv.DictReader(io.StringIO(content.removeprefix("\ufeff")))
    headers = {field.strip().replace("_", " "): field for field in table.fieldnames or ()}
    fields = ("SYMBOL", "SERIES", "ISIN NUMBER", "DATE OF LISTING")
    if any(field not in headers for field in fields):
        raise ValueError("Invalid NSE equity listing file")
    dates = defaultdict(set)
    for row in table:
        symbol, series, isin, listing_date = ((row.get(headers[field]) or "").strip() for field in fields)
        key = f"NSE:{symbol}"
        if series not in market_archive.INDIA_EQUITY_SERIES or not isin or identities.get(key) != isin:
            continue
        try:
            pattern = "%d-%b-%y" if len(listing_date.rsplit("-", 1)[-1]) == 2 else "%d-%b-%Y"
            dates[key].add(datetime.strptime(listing_date, pattern).date().isoformat())
        except ValueError:
            continue
    return {key: next(iter(days)) for key, days in dates.items() if len(days) == 1}


async def nse_listing_dates(client, cache, identities):
    pending = {key: isin for key, isin in identities.items() if key.startswith("NSE:")}
    dates = {}
    for url, cache_key in NSE_LISTS:
        if not pending:
            break
        try:
            async with asyncio.timeout(4):
                saved = await cache.get(cache_key)
                raw = saved or await download(client, url, limit=1_000_000, timeout=3)
                found = await asyncio.to_thread(parse_nse_listing_dates, raw, pending)
                if not saved:
                    await cache.set(cache_key, raw, ex=43200)
                dates.update(found)
                pending = {key: isin for key, isin in pending.items() if key not in found}
        except (httpx.HTTPError, TimeoutError, ValueError):
            log.info("NSE listing dates unavailable from %s", url, exc_info=True)
    return dates


def first_action_gap(identities, windows, missing_days):
    days = set().union(*(missing_days.get(key, set()) for key in identities))
    if not days:
        return min(windows[key][0] for key in identities), max(windows[key][1] for key in identities)
    start = date.fromisoformat(min(days))
    end = start
    while (end + timedelta(days=1)).isoformat() in days:
        end += timedelta(days=1)
    return start.isoformat(), end.isoformat()


async def repair_action_receipt(client, cache, identities, windows, missing_days, report):
    start, end = (date.fromisoformat(day) for day in first_action_gap(identities, windows, missing_days))
    first_session = date.fromisoformat(min(windows[key][0] for key in identities))
    last_session = date.fromisoformat(max(windows[key][1] for key in identities))
    intervals = [(start, end)]
    # A single market-wide request can fill the window. If it fails or outlives
    # the recheck, keep making progress in shared short windows on later passes.
    if (last_session - first_session).days >= ACTION_BATCH_DAYS and (
        (end - start).days < ACTION_BATCH_DAYS or not await cache.set(
            f"tight-base:action-bulk:v1:{last_session}", "1", nx=True, ex=12 * 3600,
        )
    ):
        missing = set().union(*(missing_days.get(key, set()) for key in identities))
        intervals = [(first, last) for first, last in action_batches(first_session, last_session)
                     if not missing or any(day.isoformat() in missing for day in action_days(first, last))]
    for first, last in intervals:
        report["action_window"] = f"{first} to {last}"
        receipt = await action_receipt(client, cache, first.isoformat(), last.isoformat())
        if receipt:
            return first, last, receipt
    return None


async def repair_india_tight_base_archive(db, identities, schedules, master, known_at, *, prioritize_close=False):
    """Fill shared venue-date gaps and fetch at most one corporate-action window."""
    windows, needed_bars, missing_days, first_seen, splits = {}, defaultdict(dict), {}, {}, {}
    for venue, schedule in schedules.items():
        exact = {key: isin for key, isin in identities.items() if key.startswith(venue + ":")}
        if not exact or not schedule:
            continue
        windows.update({key: (next(iter(schedule)), next(reversed(schedule))) for key in exact})
        venue_splits = india_tight_base_identity.split_transitions(exact, schedule)
        splits.update(venue_splits)
        bars = await india_tight_base_identity.read_bars(db, exact, schedule, known_at, venue_splits)
        for key, isin in exact.items():
            if bars.get(key):
                first_seen[key] = min(bars[key])
            for day in schedule.keys() - bars.get(key, {}).keys():
                needed_bars[venue, day][key] = venue_splits[key].isin_on(day) if key in venue_splits else isin
    if not windows:
        return {}
    archived_actions = await market_archive.read_action_windows(db, identities, windows, known_at, combine=True)
    missing_actions = {key: isin for key, isin in nse_backed(identities, master).items()
                       if key in windows and key not in archived_actions}
    if missing_actions:
        first = min(windows[key][0] for key in missing_actions)
        last = max(windows[key][1] for key in missing_actions)
        await retain_closing_action_windows(db, missing_actions, first, last, known_at)
        restored = await market_archive.read_action_windows(db, missing_actions, windows, known_at, combine=True,
                                                            missing_days=missing_days)
        missing_actions = {key: isin for key, isin in missing_actions.items() if key not in restored}
    if not needed_bars and not missing_actions:
        return {}

    tasks = {}
    report = {}
    try:
        async with redis_client() as cache, httpx.AsyncClient(
            timeout=3.5, follow_redirects=False, headers={"User-Agent": "Cred-X market research (https://cred-x.in)"},
        ) as client:
            bar_identities = {key: identities[key] for exact in needed_bars.values() for key in exact}
            dates = await nse_listing_dates(client, cache, bar_identities)
            verified_starts = india_tight_base_identity.verified_listing_starts(bar_identities)
            dates.update({key: row["listing_date"] for key, row in verified_starts.items()})
            too_new = {key for key, day in dates.items()
                       if windows[key][0] < day <= min(windows[key][1], first_seen.get(key, day))}
            if too_new:
                report["history_ineligible"] = sorted(too_new)
                if receipts := [verified_starts[key] for key in sorted(too_new) if key in verified_starts]:
                    report["listing_date_receipts"] = receipts
                for key in too_new:
                    missing_actions.pop(key, None)
                for item in list(needed_bars):
                    for key in too_new:
                        needed_bars[item].pop(key, None)
                    if not needed_bars[item]:
                        del needed_bars[item]

            # Finish charts that fit in this check, then fetch the recent dates
            # that can establish an independent disqualification.
            gaps = Counter(key for listings in needed_bars.values() for key in listings)
            recent = {venue: list(schedule)[-TIGHT_BASE_SESSIONS:] for venue, schedule in schedules.items()}

            def priority(item):
                venue, day = item
                remaining = min(gaps[key] for key in needed_bars[item])
                if prioritize_close and day == recent[venue][-1]:
                    group = -1
                elif remaining <= MAX_DATES_PER_CHECK:
                    group = 0
                elif day in recent[venue][-TIGHT_BASE_WIDTH_SESSIONS:]:
                    group = 1
                elif day in recent[venue]:
                    group = 2
                else:
                    group = 3
                return group, remaining, -len(needed_bars[item]), day, venue

            planned = sorted(needed_bars, key=priority)
            report["session_files_needed"] = len(planned)
            deferred = await cache.mget([f"tech3:bar-retry:{venue}:{day}" for venue, day in planned]) if planned else []
            scoped = await cache.mget([chart_receipts.batch_retry_key(venue, day, needed_bars[venue, day])
                                       for venue, day in planned]) if planned else []
            attempt_keys = [chart_receipts.archive_attempt_key(venue, day) for venue, day in planned]
            attempts = await cache.mget(attempt_keys) if planned else []
            cached = await cached_archive_dates(cache, planned)
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            preferred = {(venue, days[-1]) for venue, days in recent.items() if prioritize_close and days}
            ready = chart_receipts.fair_ready_dates(planned, deferred, scoped, attempts, now_ms,
                                                   preferred=preferred, cached=cached)
            report["session_files_deferred"] = len(planned) - len(ready)
            traces = {}
            for venue, day in ready[:MAX_DATES_PER_CHECK]:
                # Record a scheduling attempt even for a timeout/empty response,
                # so repeating expired cooldowns cannot starve older dates.
                await cache.set(chart_receipts.archive_attempt_key(venue, day), str(now_ms),
                                ex=ATTEMPT_RECENCY_TTL)
            for venue, day in ready[:MAX_DATES_PER_CHECK]:
                exact = needed_bars[venue, day]
                trace = {"venue": venue, "session": day, "provider": venue + " exchange archive",
                         "attempts": [], "listings": chart_receipts.listing_receipt(exact, dict.fromkeys(exact, "not_checked"), {})}
                traces[venue, day] = trace
                tasks[venue, day] = asyncio.create_task(
                    recover_bar_file(client, cache, venue, day, schedules[venue][day], exact, trace=trace,
                                     cache_only=(venue, day) in cached))
            report["session_file_receipts"] = list(traces.values())
            report["session_files_attempted"] = len(tasks)
            if missing_actions:
                tasks["actions"] = asyncio.create_task(repair_action_receipt(
                    client, cache, missing_actions, windows, missing_days, report))
            if tasks:
                _, pending = await asyncio.wait(tasks.values(), timeout=PUBLIC_TIMEOUT)
                for task in pending:
                    task.cancel()
                outcomes = await asyncio.gather(*tasks.values(), return_exceptions=True)
            else:
                outcomes = []
    except (RedisError, OSError, RuntimeError):
        log.info("Tight Base public history coordination is unavailable", exc_info=True)
        return {**report, "actions": "Public archive coordination unavailable"}

    histories, previous = {}, defaultdict(dict)
    received = 0
    failures = Counter()
    for source, outcome in zip(tasks, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            log.info("Tight Base public history source %s unavailable (%s)", source, type(outcome).__name__)
            if source == "actions":
                report["actions"] = "NSE " + technical_sources.action_failure_reason(outcome)
            else:
                traces[source].update(status="failed", error_type=type(outcome).__name__)
                failures["Archive check timed out" if isinstance(outcome, asyncio.CancelledError)
                         else technical_sources.action_failure_reason(outcome)] += 1
        elif source == "actions":
            if outcome:
                first, last, receipt = outcome
                rows, url, observed = receipt
                await save_action_receipt(db, first, last, receipt)
                actions = technical_sources.nse_actions(rows, set(missing_actions.values()))
                await market_archive.store_action_windows(
                    db, missing_actions, first.isoformat(), last.isoformat(), actions, url, observed)
                report["actions"] = "NSE ledger received"
            else:
                report["actions"] = "NSE ledger retry already requested"
        else:
            rows, failure = outcome
            if failure:
                failures[failure] += 1
            else:
                received += 1
                _, day = source
                for listing, row in rows.items():
                    split = splits.get(listing)
                    identity = split.isin_on(day) if split else identities[listing]
                    target = histories
                    if identity != identities[listing]:
                        vintage = [step.previous_isin for step in reversed(split.steps())].index(identity)
                        target = previous[vintage]
                    target.setdefault(listing, {})[day] = row
    report["archive_rows_inserted"] = await market_archive.store_bars(db, "india", identities, histories)
    for history in previous.values():
        report["archive_rows_inserted"] += await market_archive.store_bars(
            db, "india", {key: next(iter(rows.values()))["isin"] for key, rows in history.items()}, history)
    return {**report, "session_files_used": received, "session_file_failures": dict(failures)}
