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
from sqlalchemy import select

from app.domains.bottom_fishing import market as closing_market
from app.domains.zerodha.upstox_quote_guard import redis_client
from . import india_tight_base_identity, market_archive, technical_sources
from .research import download

log = logging.getLogger(__name__)
MAX_DATES_PER_CHECK = 8
PUBLIC_TIMEOUT = 16
RETRY_DELAY = 300
NSE_ACTION_PAGE = "https://www.nseindia.in/companies-listing/corporate-filings-actions"
NSE_LISTS = (
    ("https://archives.nseindia.com/content/equities/EQUITY_L.csv", "tech3:nse-equity-list:v1"),
    ("https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv", "tech3:nse-sme-list:v1"),
)


async def retain_closing_action_windows(db, identities, first, last, known_at):
    """Reuse the market-wide NSE receipts already captured by the closing screener."""
    from app.domains.bottom_fishing.closing_inputs import get_session
    from app.domains.bottom_fishing.evidence_models import BottomFishingSessionInput

    model = BottomFishingSessionInput
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    records = await db.execute(select(model.session, model.kind, model.revision, model.observed_at).where(
        model.kind.startswith("close-actions:"), model.session >= start, model.observed_at <= known_at,
    ).order_by(model.session.desc(), model.observed_at.desc(), model.revision))
    candidates = []
    for session, kind, revision, observed_at in records:
        try:
            opening = date.fromisoformat(kind.removeprefix("close-actions:"))
        except ValueError:
            continue
        if opening <= min(end, session):
            candidates.append((opening, session, kind, revision, market_archive.utc_stamp(observed_at)))
    cursor = start
    isins = set(identities.values())
    while cursor <= end and candidates:
        selected = next((item for item in candidates if item[0] <= cursor <= item[1]), None)
        if selected is None:
            future = [item[0] for item in candidates if cursor < item[0] <= end]
            if not future:
                break
            cursor = min(future)
            continue
        candidates.remove(selected)
        opening, closing, kind, revision, observed = selected
        saved = await get_session(db, closing, kind, revision=revision)
        try:
            actions = technical_sources.nse_actions(saved.payload["evidence"], isins)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        source = market_archive.nse_action_url(opening, closing).replace("www.nseindia.in", "www.nseindia.com")
        await market_archive.store_action_windows(db, identities, opening.isoformat(), closing.isoformat(), actions, source, observed)
        cursor = closing + timedelta(days=1)


async def action_file(client, cache, first, last, isins):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    key = f"tech3:nse-actions:v2:{first}:{last}"
    saved = await cache.get(key)
    if saved:
        try:
            data = json.loads(saved)
            observed = market_archive.timestamp(data["observed_at"])
            if observed and observed <= datetime.now(timezone.utc) and market_archive.verified_action_source(
                    data["url"], start, end):
                return technical_sources.nse_actions(data["rows"], isins), data["url"], observed
        except (KeyError, TypeError, ValueError):
            pass
    if not await cache.set(key + ":fetch", "1", nx=True, ex=RETRY_DELAY):
        return None
    url = market_archive.nse_action_url(start, end)
    primary = url.replace("www.nseindia.in", "www.nseindia.com")
    try:
        async with asyncio.timeout(6):
            rows, source = await technical_sources.fetch_nse_action_window(
                client, primary, start, end, headers={"Accept": "application/json"}, timeout=5)
            actions = technical_sources.nse_actions(rows, isins)
    except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError):
        # The other official host may require its public action viewer's session.
        try:
            async with asyncio.timeout(3):
                await download(client, NSE_ACTION_PAGE, timeout=3)
        except (httpx.HTTPError, TimeoutError, ValueError):
            pass
        rows, source = await technical_sources.fetch_nse_action_window(
            client, url, start, end, headers={"Referer": NSE_ACTION_PAGE, "Accept": "application/json"}, timeout=6)
        actions = technical_sources.nse_actions(rows, isins)
    observed = datetime.now(timezone.utc)
    await cache.set(key, json.dumps({"rows": rows, "url": source, "observed_at": observed.isoformat()}), ex=3600)
    return actions, source, observed


async def bar_file(client, cache, venue, day, close, identities):
    # Use a different key for the BSE CSV so existing consumers can still read the ZIP cache.
    version = 2 if venue == "BSE" else 1
    file_key = f"venue-file:v{version}:{venue}:{day}"
    url = market_archive.india_bar_url(venue, day)
    saved = await cache.get("tech3:" + file_key)
    if saved:
        receipt = json.loads(saved)
        url = receipt.get("url", url)
        raw = base64.b64decode(receipt["gzip" if venue == "BSE" else "zip"], validate=True)
        if venue == "BSE":
            raw = await asyncio.to_thread(gzip.decompress, raw)
    else:
        if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=RETRY_DELAY):
            return None
        if not await cache.set("tech3:fetch:" + file_key, "1", nx=True, ex=25):
            return None
        if venue == "BSE":
            csv_url = market_archive.bse_bar_csv_url(day)
            headers = {"User-Agent": "Cred-X/1.0", "Accept": "text/csv, application/octet-stream"}
            try:
                raw = await download(client, csv_url, headers=headers)
                if not raw.startswith((b"TradDt,", b"\xef\xbb\xbfTradDt,")):
                    raise ValueError("Unexpected BSE CSV response")
                url = csv_url
            except (httpx.HTTPError, ValueError):
                raw = await download(client, url, headers=headers)
        else:
            raw = await closing_market.archive_download(client, url.replace("nsearchives.", "archives."), url)
        receipt = {"url": url, "received_at": datetime.now(timezone.utc).isoformat(), "published_at": None}
    found = await asyncio.to_thread(technical_sources.extract_archive, raw, venue, day, close, identities, url,
                                    nse_series=market_archive.INDIA_EQUITY_SERIES)
    if not saved and found:
        payload = await asyncio.to_thread(gzip.compress, raw, 1) if venue == "BSE" else raw
        receipt["gzip" if venue == "BSE" else "zip"] = base64.b64encode(payload).decode("ascii")
        await cache.set("tech3:" + file_key, json.dumps(receipt), ex=86400 * 7)
    return {key: {**rows[0], "received_at": receipt["received_at"], "published_at": receipt.get("published_at")}
            for key, rows in found.items() if len(rows) == 1}


async def recover_bar_file(client, cache, venue, day, close, identities):
    try:
        async with asyncio.timeout(12):
            rows = await bar_file(client, cache, venue, day, close, identities)
        if rows:
            return rows, None
        failure = "Archive check already in progress" if rows is None else "No matching bars"
    except BadZipFile:
        failure = "Response was not an exchange archive"
    except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError) as exc:
        failure = technical_sources.action_failure_reason(exc)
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


async def repair_india_tight_base_archive(db, identities, schedules, master, known_at):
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
    nse_isins = {row.get("isin") for key, row in master.items() if key.startswith("NSE:")}
    missing_actions = {key: isin for key, isin in identities.items() if key in windows and key not in archived_actions
                       and (key.startswith("NSE:") or isin in nse_isins)}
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
            bar_identities = {key: isin for exact in needed_bars.values() for key, isin in exact.items()}
            dates = await nse_listing_dates(client, cache, bar_identities)
            too_new = {key for key, day in dates.items()
                       if windows[key][0] < day <= min(windows[key][1], first_seen.get(key, day))}
            if too_new:
                report["history_ineligible"] = sorted(too_new)
                for key in too_new:
                    missing_actions.pop(key, None)
                for item in list(needed_bars):
                    for key in too_new:
                        needed_bars[item].pop(key, None)
                    if not needed_bars[item]:
                        del needed_bars[item]

            # Complete near-full listing windows first and skip dates waiting to retry.
            gaps = Counter(key for listings in needed_bars.values() for key in listings)
            planned = sorted(needed_bars, key=lambda item: (
                min(gaps[key] for key in needed_bars[item]), -len(needed_bars[item]),
                date.fromisoformat(item[1]).toordinal()
                * (-1 if item[0] == "BSE" or splits.keys() & needed_bars[item].keys() else 1), item[0],
            ))
            report["session_files_needed"] = len(planned)
            deferred = await cache.mget([f"tech3:bar-retry:{venue}:{day}" for venue, day in planned]) if planned else []
            ready = [item for item, wait in zip(planned, deferred, strict=True) if not wait]
            report["session_files_deferred"] = len(planned) - len(ready)
            for venue, day in ready[:MAX_DATES_PER_CHECK]:
                tasks[venue, day] = asyncio.create_task(
                    recover_bar_file(client, cache, venue, day, schedules[venue][day], needed_bars[venue, day]))
            report["session_files_attempted"] = len(tasks)
            if missing_actions:
                first, last = first_action_gap(missing_actions, windows, missing_days)
                report["action_window"] = f"{first} to {last}"
                tasks["actions"] = asyncio.create_task(action_file(
                    client, cache, first, last, {isin for key, isin in missing_actions.items()
                                                  if windows[key][0] <= last and windows[key][1] >= first}))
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

    histories, previous = {}, {}
    received = 0
    failures = Counter()
    for source, outcome in zip(tasks, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            log.info("Tight Base public history source %s unavailable (%s)", source, type(outcome).__name__)
            if source == "actions":
                report["actions"] = "NSE " + technical_sources.action_failure_reason(outcome)
            else:
                failures["Archive check timed out" if isinstance(outcome, asyncio.CancelledError)
                         else technical_sources.action_failure_reason(outcome)] += 1
        elif source == "actions":
            if outcome:
                actions, url, observed = outcome
                await market_archive.store_action_windows(db, missing_actions, first, last, actions, url, observed)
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
                    target = previous if split and day < split.effective else histories
                    target.setdefault(listing, {})[day] = row
    await market_archive.store_bars(db, "india", identities, histories)
    if previous:
        await market_archive.store_bars(db, "india", {key: splits[key].previous_isin for key in previous}, previous)
    return {**report, "session_files_used": received, "session_file_failures": dict(failures)}
