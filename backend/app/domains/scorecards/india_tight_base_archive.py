"""Repair Tight Base evidence with shared public exchange files."""

import asyncio
import base64
import json
import logging
from collections import Counter
from datetime import date, datetime, timezone

import httpx
from redis.exceptions import RedisError

from app.domains.zerodha.upstox_quote_guard import redis_client
from . import market_archive, technical_sources
from .research import download

log = logging.getLogger(__name__)
MAX_DATES_PER_CHECK = 8
PUBLIC_TIMEOUT = 16
NSE_ACTION_PAGE = "https://www.nseindia.in/companies-listing/corporate-filings-actions"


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
    if not await cache.set(key + ":fetch", "1", nx=True, ex=300):
        return None
    url = market_archive.nse_action_url(start, end)
    # Use the same public page and same-origin request as the exchange's action viewer.
    await download(client, NSE_ACTION_PAGE, limit=6_000_000, timeout=6)
    rows, source = await technical_sources.fetch_nse_action_window(
        client, url, start, end, headers={"Referer": NSE_ACTION_PAGE, "Accept": "application/json"}, timeout=6)
    actions = technical_sources.nse_actions(rows, isins)
    observed = datetime.now(timezone.utc)
    await cache.set(key, json.dumps({"rows": rows, "url": source, "observed_at": observed.isoformat()}), ex=3600)
    return actions, source, observed


async def bar_file(client, cache, venue, day, close, identities):
    file_key = f"venue-file:v1:{venue}:{day}"
    url = market_archive.india_bar_url(venue, day)
    saved = await cache.get("tech3:" + file_key)
    if saved:
        receipt = json.loads(saved)
        raw = base64.b64decode(receipt["zip"], validate=True)
    else:
        if not await cache.set(f"bottom:archive-prep:v1:{venue}:{day}", "1", nx=True, ex=300):
            return {}
        if not await cache.set("tech3:fetch:" + file_key, "1", nx=True, ex=25):
            return {}
        raw = await download(client, url, limit=6_000_000)
        receipt = {"zip": base64.b64encode(raw).decode("ascii"),
                   "received_at": datetime.now(timezone.utc).isoformat(), "published_at": None}
    found = await asyncio.to_thread(technical_sources.extract_archive, raw, venue, day, close, identities, url)
    if not saved and found:
        await cache.set("tech3:" + file_key, json.dumps(receipt), ex=86400 * 7)
    return {key: {**rows[0], "received_at": receipt["received_at"], "published_at": receipt.get("published_at")}
            for key, rows in found.items() if len(rows) == 1}


async def repair_india_tight_base_archive(db, identities, schedules, master, known_at):
    """Fill shared venue-date gaps and fetch at most one corporate-action window."""
    windows, needed_bars, venue_identities = {}, Counter(), {}
    for venue, schedule in schedules.items():
        exact = {key: isin for key, isin in identities.items() if key.startswith(venue + ":")}
        if not exact or not schedule:
            continue
        venue_identities[venue] = exact
        windows.update({key: (next(iter(schedule)), next(reversed(schedule))) for key in exact})
        bars = await market_archive.read_bars(db, "india", exact, schedule, known_at)
        needed_bars.update((venue, day) for key in exact for day in schedule if day not in bars.get(key, {}))
    if not windows:
        return {}
    archived_actions = await market_archive.read_action_windows(db, identities, windows, known_at)
    nse_isins = {row.get("isin") for key, row in master.items() if key.startswith("NSE:")}
    missing_actions = {key: isin for key, isin in identities.items() if key in windows and key not in archived_actions
                       and (key.startswith("NSE:") or isin in nse_isins)}
    if not needed_bars and not missing_actions:
        return {}

    planned = sorted(needed_bars, key=lambda item: (needed_bars[item], item[1], item[0]), reverse=True)
    tasks = {}
    report = {"session_files_needed": len(planned)}
    try:
        async with redis_client() as cache, httpx.AsyncClient(
            timeout=3.5, follow_redirects=False, headers={"User-Agent": "Cred-X market research (https://cred-x.in)"},
        ) as client:
            for venue, day in planned[:MAX_DATES_PER_CHECK]:
                tasks[venue, day] = asyncio.create_task(
                    bar_file(client, cache, venue, day, schedules[venue][day], venue_identities[venue]))
            if missing_actions:
                first = min(windows[key][0] for key in missing_actions)
                last = max(windows[key][1] for key in missing_actions)
                tasks["actions"] = asyncio.create_task(action_file(client, cache, first, last, set(missing_actions.values())))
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

    histories = {}
    received = 0
    for source, outcome in zip(tasks, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            log.info("Tight Base public history source %s unavailable (%s)", source, type(outcome).__name__)
            if source == "actions":
                report["actions"] = "NSE " + technical_sources.action_failure_reason(outcome)
        elif source == "actions":
            if outcome:
                actions, url, observed = outcome
                await market_archive.store_action_windows(db, missing_actions, first, last, actions, url, observed)
                report["actions"] = "NSE ledger received"
            else:
                report["actions"] = "NSE ledger retry already requested"
        elif outcome:
            received += 1
            _, day = source
            for listing, row in outcome.items():
                histories.setdefault(listing, {})[day] = row
    await market_archive.store_bars(db, "india", identities, histories)
    return {**report, "session_files_used": received}
