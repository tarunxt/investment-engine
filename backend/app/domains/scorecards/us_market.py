"""Point-in-time US market observations for the common equity scorecards."""
import asyncio
import math
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import json
import logging
import re
from itertools import takewhile
from urllib.parse import quote, urlsplit

import httpx
from lxml import etree, html
from redis.exceptions import RedisError

from app.domains.dashboard.distribution_prices import chart_timezone
from app.domains.dashboard.distribution_reference import NASDAQ_HEADERS, us_ticker
from app.domains.dashboard.distribution_us import sec_directory, sec_download
from app.domains.indmoney_us.alpaca_quotes import MIC
from app.domains.zerodha.upstox_quote_guard import redis_client
from . import bottom_metrics, market_archive, rule_archive_io
from .research import NEW_YORK, bar
from .threat_passages import document_hash, passages
from .us_market_sessions import session_schedule

log = logging.getLogger(__name__)
BENCHMARK = "NYSEARCA:SPY"
AGENT = "Cred-X Market Research (https://cred-x.in)"
ERRORS = (httpx.HTTPError, OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, etree.LxmlError, RedisError)
FILINGS = {"10-Q", "10-K", "8-K", "20-F", "40-F", "6-K", "DEF 14A", "S-3", "F-3"}
ANNUAL_FILINGS = {"10-K", "20-F", "40-F"}
THREAT_EXPOSURE_DAYS = 400
OHLCV = ("open", "high", "low", "close", "volume")
BOTTOM_PRICE_CACHE_TTL = 7 * 24 * 60 * 60
SHARED_SHORT_PRICE_SESSIONS = 21  # Bottom Fishing's 20 sessions and its reference close.


async def source_results(tasks, timeout):
    if not tasks:
        return {}
    try:
        await asyncio.wait(tasks.values(), timeout=timeout)
    finally:
        for task in tasks.values():
            if not task.done():
                task.cancel()
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    observations = {}
    for key, result in zip(tasks, results):
        if isinstance(result, asyncio.CancelledError):
            continue
        if isinstance(result, Exception):
            log.warning("US market evidence unavailable for %s", key, exc_info=result)
        else:
            observations[key] = result
    return observations


def sessions(cutoff, count):
    if cutoff.utcoffset() is None:
        raise ValueError("US market evidence requires a timezone-aware decision cutoff")
    local = cutoff.astimezone(NEW_YORK)
    completed = [(day.isoformat(), close.isoformat()) for day, close in session_schedule(local.date(), count * 2 + 15) if close <= local]
    return dict(completed[-count:])


def chart_records(result, listing, cutoff, schedule, url, *, first_trades=None):
    venue, symbol = listing.split(":", 1)
    ticker = us_ticker(symbol)
    if chart_timezone(result, ticker, venue) != NEW_YORK:
        return {}
    first_trade = result["meta"].get("firstTradeDate")
    first_trade = datetime.fromtimestamp(first_trade, NEW_YORK) if first_trade is not None else None
    if first_trade is not None and first_trade > cutoff:
        return {}
    timestamps = result["timestamp"]
    values = result["indicators"]["quote"][0]
    columns = [values[k] for k in ("open", "high", "low", "close", "volume")]
    if any(len(col) != len(timestamps) for col in columns):
        return {}
    rows, seen = {}, set()
    for epoch, *candle in zip(timestamps, *columns):
        day = datetime.fromtimestamp(epoch, NEW_YORK).date()
        day_key = day.isoformat()
        if day_key not in schedule:
            continue
        if day_key in seen:
            return {}
        seen.add(day_key)
        observation = bar(day, NEW_YORK, candle, url, cutoff, close_at=schedule[day_key])
        if observation:
            # Historical chart OHLC are presented on the provider's split-adjusted basis.
            # Never apply the same split events a second time.
            rows[day_key] = {**observation, "listing": listing, "basis": "provider-split-adjusted",
                             "feed": "yahoo-venue-chart"}
    # A vendor can later restate history for a split after the frozen decision.
    # Leave that vintage unassessed unless an archived pre-split series exists.
    for event in result.get("events", {}).get("splits", {}).values():
        if datetime.fromtimestamp(event["date"], NEW_YORK) > cutoff:
            return {}
    if first_trades is not None and first_trade is not None and rows:
        first_day = first_trade.date().isoformat()
        if first_day == min(rows):
            first_trades.setdefault(listing, first_day)
    return rows


def nasdaq_records(payload, listing, cutoff, schedule, url):
    """Use the dated, continuous suffix of published Nasdaq OHLCV."""
    _, symbol = listing.split(":", 1)
    if us_ticker(payload["symbol"]) != us_ticker(symbol):
        return {}
    records = {}
    for item in payload["tradesTable"]["rows"]:
        day = datetime.strptime(item["date"], "%m/%d/%Y").date()
        key = day.isoformat()
        if key not in schedule:
            continue
        if key in records:
            return {}
        values = [item.get(field) for field in ("open", "high", "low", "close", "volume")]
        records[key] = bar(day, NEW_YORK, values, url, cutoff, close_at=schedule[key])
    tail = {}
    next_close = None
    for day in reversed(schedule):
        candle = records.get(day)
        if not candle:
            break
        current = candle["close"]
        # This feed has no explicit split ledger. A large discontinuity cuts the usable window.
        if next_close is not None and abs(next_close / current - 1) >= .12:
            break
        tail[day] = {**candle, "listing": listing, "basis": "nasdaq-continuous", "feed": "nasdaq-history"}
        next_close = current
    return {key: tail[key] for key in reversed(tail)}


RULE_VOLUME_FEEDS = {"yahoo-venue-chart", "nasdaq-history", "alpaca-sip"}


def comparable_volume(row):
    if not row or row.get("feed") not in RULE_VOLUME_FEEDS:
        return False
    value = row.get("volume")
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def recent_window_quality(rows, schedule):
    # Price coverage remains primary; for equally complete windows prefer
    # the coherent series with verified market-wide volume. In particular an
    # IEX window containing every close must not beat an equally complete SIP window.
    consecutive = sum(1 for _ in takewhile(rows.__contains__, reversed(schedule)))
    volume_tail = sum(1 for _ in takewhile(
        lambda day: comparable_volume(rows.get(day)), reversed(schedule)))
    return consecutive, len(rows), volume_tail


def rule_volume_incomplete(rows, schedule, first_trade=""):
    # All chart gates need 127 completed sessions, not an IEX volume proxy.
    # Do not expect pre-IPO bars and do not request extra data for price-only paths.
    days = list(schedule)[-127:]
    return any(not comparable_volume(rows.get(day)) for day in days if day >= first_trade)


def source_outcome(telemetry, source, outcome):
    if telemetry is not None:
        counts = telemetry.setdefault("provider_outcomes", {}).setdefault(source, {})
        counts[outcome] = counts.get(outcome, 0) + 1


def source_failure(telemetry, source, error):
    if isinstance(error, httpx.HTTPStatusError):
        outcome = f"http_{error.response.status_code}"
    elif isinstance(error, (TimeoutError, httpx.TimeoutException)):
        outcome = "timeout"
    elif isinstance(error, httpx.RequestError):
        outcome = "request_failed"
    else:
        outcome = "unverified_response"
    source_outcome(telemetry, source, outcome)


async def history(client, listing, cutoff, schedule, *, telemetry=None, allow_nasdaq=True, rule_inputs=False,
                  first_trades=None, limited_sources=None):
    if not schedule:
        return {}
    ticker = us_ticker(listing.split(":", 1)[1])
    start = datetime.fromisoformat(next(iter(schedule))).replace(tzinfo=NEW_YORK)
    end = datetime.now(NEW_YORK).replace(hour=0, minute=0, second=0) + timedelta(days=1)
    params = {"period1": int(start.timestamp()), "period2": int(end.timestamp()), "interval": "1d", "events": "splits"}
    latest = next(reversed(schedule))

    def quality(rows):
        return recent_window_quality(rows, schedule) if rule_inputs else (latest in rows, len(rows))

    def complete(rows):
        first_day = (first_trades or {}).get(listing, "")
        return all(day in rows for day in schedule if day >= first_day) and (
            not rule_inputs or not rule_volume_incomplete(rows, schedule, first_day))

    best = {}

    def failure(source, error):
        source_failure(telemetry, source, error)
        if (limited_sources is not None and isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code == 429):
            limited_sources.add(source)

    for host in ("query2", "query1"):
        if limited_sources is not None and "yahoo_chart" in limited_sources:
            break
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}"
        try:
            if telemetry is not None:
                telemetry["public_archive_http_requests"] += 1
            response = await client.get(url, params=params)
            response.raise_for_status()
            rows = chart_records(response.json()["chart"]["result"][0], listing, cutoff, schedule,
                                 str(response.request.url), first_trades=first_trades)
        except ERRORS as exc:
            failure("yahoo_chart", exc)
            continue
        source_outcome(telemetry, "yahoo_chart", "received" if latest in rows else "window_close_missing")
        if rule_inputs and reconciled(best, rows):
            best = {**rows, **best}
        elif quality(rows) > quality(best):
            best = rows
        if complete(best):
            break
    if complete(best) or not allow_nasdaq or (limited_sources is not None and "nasdaq_history" in limited_sources):
        return best
    venue, symbol = listing.split(":", 1)
    security = "etf" if listing == BENCHMARK or venue == "NYSEARCA" else "stocks"
    api = f"https://api.nasdaq.com/api/quote/{quote(symbol, safe='')}/historical"
    try:
        if telemetry is not None:
            telemetry["public_archive_http_requests"] += 1
        response = await client.get(api, headers=NASDAQ_HEADERS, params={
            "assetclass": security, "fromdate": next(iter(schedule)), "todate": next(reversed(schedule)),
            "limit": len(schedule) + 1,
        })
        response.raise_for_status()
        rows = nasdaq_records(response.json()["data"], listing, cutoff, schedule, str(response.request.url))
    except ERRORS as exc:
        failure("nasdaq_history", exc)
        return best
    if first_trades is not None and listing in first_trades:
        rows = {day: row for day, row in rows.items() if day >= first_trades[listing]}
    source_outcome(telemetry, "nasdaq_history", "received" if latest in rows else "window_close_missing")
    return max((best, rows), key=quality)


def bottom_price_cache_keys(identities, schedule):
    if not schedule:
        return {}
    keys = {}
    for listing, identity in identities.items():
        if not isinstance(identity, str) or not identity.startswith("us:") or ":" not in listing:
            continue
        venue, symbol = listing.split(":", 1)
        try:
            decoded = json.loads(identity[3:])
        except (TypeError, ValueError):
            continue
        if not isinstance(decoded, list) or len(decoded) != 3:
            continue
        security, mic, share_class = decoded
        if (not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or venue not in MIC or MIC[venue] != mic
                or not all(isinstance(part, str) and 0 < len(part.strip()) <= 160
                           for part in (security, share_class))):
            continue
        fingerprint = json.dumps([listing, security, mic, share_class, list(schedule.items())], separators=(",", ":"))
        keys[listing] = "bottom:us-daily:v1:" + sha256(fingerprint.encode()).hexdigest()
    return keys


def complete_public_window(listing, schedule, rows, cutoff):
    if not isinstance(rows, dict) or rows.keys() != schedule.keys():
        return False
    for day, item in rows.items():
        if (not isinstance(item, dict) or item.get("listing") != listing or item.get("as_of") != schedule[day]
                or item.get("feed") not in {"yahoo", "yahoo-venue-chart"}
                or item.get("basis") != "provider-split-adjusted"):
            return False
        url = item.get("url")
        try:
            source = urlsplit(url) if isinstance(url, str) else None
        except ValueError:
            return False
        if (source is None or source.scheme != "https"
                or source.netloc not in ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
                or source.path != f"/v8/finance/chart/{quote(us_ticker(listing.split(':', 1)[1]), safe='')}"):
            return False
        fields = [item.get(field) for field in OHLCV]
        if (any(type(value) not in (int, float) for value in fields[:4])
                or type(fields[4]) is not int or fields[4] > 2**63 - 1
                or not bar(datetime.fromisoformat(schedule[day]).date(), NEW_YORK, fields, url, cutoff, close_at=schedule[day])):
            return False
    return True


async def read_bottom_prices(cache_keys, schedule, cutoff):
    if not cache_keys:
        return {}
    try:
        async with redis_client() as cache:
            values = await cache.mget(list(cache_keys.values()))
    except (RedisError, OSError, RuntimeError):
        return {}
    latest_close = datetime.fromisoformat(next(reversed(schedule.values())))
    found = {}
    for listing, raw in zip(cache_keys, values):
        if not raw:
            continue
        try:
            payload = json.loads(raw)
            observed = datetime.fromisoformat(payload["observed_at"])
            rows = payload["bars"]
            if (observed.utcoffset() is not None and latest_close <= observed <= cutoff
                    and complete_public_window(listing, schedule, rows, cutoff)):
                found[listing] = rows
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return found


async def save_bottom_prices(cache_keys, schedule, fetched, cutoff):
    if not fetched:
        return
    observed = datetime.now(timezone.utc)
    if next(reversed(sessions(observed, 1).values()), None) != next(reversed(schedule.values()), None):
        return
    entries = {}
    for listing, rows in fetched.items():
        try:
            if complete_public_window(listing, schedule, rows, cutoff):
                entries[cache_keys[listing]] = json.dumps({"observed_at": observed.isoformat(), "bars": rows}, allow_nan=False)
        except (TypeError, ValueError, OverflowError):
            continue
    if entries:
        try:
            async with redis_client() as cache, cache.pipeline(transaction=False) as batch:
                for key, value in entries.items():
                    batch.set(key, value, ex=BOTTOM_PRICE_CACHE_TTL, nx=True)
                await batch.execute()
        except (RedisError, OSError, RuntimeError):
            return


def archived_history(rows, key, schedule, identity):
    """Retain individually verified saved observations and drop conflicting sessions."""
    if not isinstance(rows, (list, tuple)):
        return {}
    found, conflicts = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("listing") != key or (
            identity is not None and row.get("security_identity") != identity
        ):
            continue
        try:
            stamp = datetime.fromisoformat(row["as_of"])
            day = stamp.astimezone(NEW_YORK).date().isoformat() if stamp.tzinfo is not None else None
            if day not in schedule or stamp != datetime.fromisoformat(schedule[day]):
                continue
            if not row.get("url") or not bar(stamp.date(), NEW_YORK, [row[name] for name in OHLCV],
                                             row["url"], stamp, close_at=row["as_of"]):
                continue
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
        if day in found and any(found[day].get(name) != row.get(name) for name in (*OHLCV, "basis", "feed")):
            conflicts.add(day)
            continue
        found.setdefault(day, row)
    return {day: row for day, row in found.items() if day not in conflicts}


def captured_history(rows, identity):
    received_at = datetime.now(timezone.utc).isoformat()
    return {day: {**row, "received_at": received_at,
                  **({"security_identity": identity} if identity else {})}
            for day, row in rows.items()}


def reconciled(first, second):
    overlap = first.keys() & second.keys()
    return bool(overlap) and all(
        all(first[day].get(field) == second[day].get(field) for field in (*OHLCV, "basis", "feed"))
        for day in overlap
    )


def coherent(rows):
    return len({(row.get("basis"), row.get("feed")) for row in rows.values()}) <= 1


def in_progress_open(cutoff, schedule):
    local = cutoff.astimezone(NEW_YORK)
    if not schedule or next(reversed(schedule)) == local.date().isoformat():
        return None
    open_at = datetime.combine(local.date(), time(9, 30), NEW_YORK)
    if local < open_at:
        return None
    return open_at if any(day == local.date() and local < close
                          for day, close in session_schedule(local.date(), 1)) else None


def archive_observation_cutoff(cutoff, schedule, observed_at):
    if observed_at is None or not schedule:
        return cutoff
    from .us_bottom_edition import next_window

    close = datetime.fromisoformat(next(reversed(schedule.values())))
    next_open, _ = next_window(close)
    # Admit late observations of the pinned close before the next opening can
    # introduce a new split-adjustment basis. The session window stays frozen.
    return max(cutoff, min(observed_at, next_open - timedelta(microseconds=1)))


async def histories(listings, cutoff, count, previous=None, *, owner=None, identities=None, bottom_identities=None,
                    archive_stats=None, rule_inputs=False, prior_public=None, first_trades=None, observed_at=None,
                    verified_roster=None):
    schedule = sessions(cutoff, count)
    keys = sorted(set(listings))
    # A 500-listing daily scan can read and write 126,000 candle observations.
    # Give wide rule captures more time inside the existing screener job deadline.
    wide_rule_capture = rule_inputs and len(keys) > 100
    prior = (previous or {}).get("listings", {})
    identities = {**(bottom_identities or {}), **(identities or {})}
    durable = archive_stats is not None
    shared = {}
    persisted = {}
    basis_check_at = in_progress_open(cutoff, schedule) if durable else None
    last = next(reversed(schedule), None)
    if rule_inputs and first_trades is None:
        first_trades = {}

    def quality(rows):
        return recent_window_quality(rows, schedule) if rule_inputs else (last in rows, len(rows))

    if durable:
        if BENCHMARK in keys:
            identities.setdefault(BENCHMARK, BENCHMARK)
        exact = {key: identities[key] for key in keys if key in identities
                 and market_archive.identity_matches("us", key, identities[key])}
        # A later capture may have restated prices around a split.
        known_at = archive_observation_cutoff(cutoff, schedule, observed_at)
        if wide_rule_capture:
            shared = await rule_archive_io.read(exact, schedule, known_at, archive_stats)
        else:
            shared = await market_archive.read_cached(market_archive.read_bars, "us", exact, schedule, known_at, timeout=2)
        shared = {key: rows for key, rows in shared.items() if coherent(rows)}
        if prior_public is not None:
            prior_public.update(shared)
        archive_stats.update(market="us", sessions=len(schedule), exact_listings=len(exact),
                             bars_requested=len(schedule) * len(exact), public_archive_http_requests=0,
                             supplemental_history_requests=0, basis_refreshes=0)
        archive_stats["bar_hits"] = sum(len(rows) for rows in shared.values())
        archive_stats["bar_misses"] = archive_stats["bars_requested"] - archive_stats["bar_hits"]
    shared_identities = {
        key: identity for key, identity in (bottom_identities or {}).items()
        if key in keys and identities.get(key) == identity
    }
    cache_keys = bottom_price_cache_keys(shared_identities, schedule)
    short_schedule = (dict(list(schedule.items())[-SHARED_SHORT_PRICE_SESSIONS:])
                      if len(schedule) > SHARED_SHORT_PRICE_SESSIONS else {})
    short_keys = bottom_price_cache_keys(shared_identities, short_schedule)
    cached, cached_short = await asyncio.gather(read_bottom_prices(cache_keys, schedule, cutoff),
                                               read_bottom_prices(short_keys, short_schedule, cutoff))
    for key in cache_keys:
        bottom_metrics.cache_event("us_bottom_daily", key in cached)
    archived = {}
    for key in keys:
        prior_rows = prior.get(key, [])
        rows = list(cached_short.get(key, {}).values())
        if isinstance(prior_rows, (list, tuple)):
            rows.extend(prior_rows)
        validated = archived_history(rows, key, schedule, None if key == BENCHMARK else identities.get(key))
        if coherent(validated):
            archived[key] = validated
    fetched = {}
    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": AGENT}, follow_redirects=False,
                                 event_hooks=bottom_metrics.http_hooks()) as client:
        gate = asyncio.Semaphore(8)
        limited_sources = set() if wide_rule_capture else None

        async def supplemental_history(pending, feed):
            from .us_technical import RULE_BATCH_TIMEOUT, alpaca_history

            closes = {datetime.fromisoformat(close).date(): datetime.fromisoformat(close) for close in schedule.values()}
            options = {"feed": feed, "identities": identities} if feed == "sip" else {}
            discovery = rule_inputs and observed_at is not None and (feed == "sip" or wide_rule_capture)
            if discovery:
                options.update(feed=feed, identities=identities, discover_verified=True, telemetry=archive_stats,
                               data_available_at=archive_observation_cutoff(cutoff, schedule, observed_at))
                if verified_roster is not None:
                    options["verified_roster"] = verified_roster
            try:
                if durable:
                    archive_stats["supplemental_history_requests"] += 1
                received = await asyncio.wait_for(
                    alpaca_history(client, owner, pending, cutoff, closes, **options),
                    timeout=RULE_BATCH_TIMEOUT + 8 if discovery else 9,
                )
            except (TimeoutError, *ERRORS) as exc:
                source_failure(archive_stats, f"alpaca_{feed}", exc)
                return {}
            except Exception:
                log.exception("US fallback price feed unavailable")
                source_outcome(archive_stats, f"alpaca_{feed}", "unavailable")
                return {}
            source_outcome(archive_stats, f"alpaca_{feed}", "received" if received else "unavailable")
            return {key: captured_history({
                day.isoformat(): {**bar, "listing": key, "basis": "provider-split-adjusted", "feed": f"alpaca-{feed}"}
                for day, bar in received[key].items() if bar
            }, identities.get(key)) for key in pending & received.keys()}

        # A cold, wide watchlist is cheaper to fetch from the verified batch feed
        # than one symbol at a time. Archive hits can still use their saved bars.
        batch_first = {key for key in keys if last not in shared.get(key, {}) and last not in archived.get(key, {})}
        if not (owner is not None and schedule and wide_rule_capture and observed_at is not None and len(batch_first) > 100):
            batch_first.clear()
        batched = await supplemental_history(batch_first, "sip") if batch_first else {}

        async def load(key):
            if key in cached and not basis_check_at and (not rule_inputs or not
                    rule_volume_incomplete(cached[key], schedule, (first_trades or {}).get(key, ""))):
                return cached[key]
            identity = identities.get(key)
            saved = archived.get(key, {})
            public = shared.get(key) or cached.get(key, {})
            if public and saved and reconciled(saved, public):
                saved = {**public, **saved}
            elif public and quality(public) > quality(saved):
                saved = public
            complete = len(saved) == len(schedule)
            last_receipt = market_archive.timestamp(saved.get(last, {}).get("received_at")) if basis_check_at else None
            recheck_basis = bool(
                basis_check_at and complete and public and (not last_receipt or last_receipt < basis_check_at)
            )
            volume_gap = rule_inputs and rule_volume_incomplete(
                saved, schedule, (first_trades or {}).get(key, ""))
            if complete and not recheck_basis and not volume_gap:
                return saved
            if len(batch := batched.get(key, {})) == len(schedule) and (
                    not rule_inputs or not rule_volume_incomplete(batch, schedule, (first_trades or {}).get(key, ""))):
                return batch
            query = schedule
            incremental = (durable and public and saved and
                           all((row.get("basis"), row.get("feed")) in market_archive.US_FEEDS for row in saved.values()))
            if volume_gap and complete:
                # A volume-source upgrade requires the full coherent series.
                # Never splice different adjustment or exchange-volume bases.
                query = schedule
            elif recheck_basis:
                # A split can take effect during the current session before a daily candle is available.
                archive_stats["basis_refreshes"] += 1
                query = {last: schedule[last]}
            elif incremental:
                days = list(schedule)
                missing = [index for index, day in enumerate(days) if day not in saved]
                query = {day: schedule[day] for day in days[max(0, missing[0] - 1):missing[-1] + 2]}
            options = {"telemetry": archive_stats} if durable else {}
            if rule_inputs:
                options.update(rule_inputs=True, first_trades=first_trades)
            if limited_sources is not None:
                options["limited_sources"] = limited_sources
            async with gate:
                fresh = captured_history(await history(client, key, cutoff, query, **options), identity)
                listing_start = (first_trades or {}).get(key, "")
                gap_left = any(day >= listing_start and day not in saved and day not in fresh for day in schedule)
                if query != schedule and (not reconciled(saved, fresh)
                                          or (not recheck_basis and gap_left and not (fresh.keys() - saved.keys()))):
                    # A source change or split can restate the entire window.
                    fresh = captured_history(await history(client, key, cutoff, schedule, **options), identity)
            if first_trades is not None and (listing_start := first_trades.get(key)):
                saved = {day: row for day, row in saved.items() if day >= listing_start}
                fresh = {day: row for day, row in fresh.items() if day >= listing_start}
            if key in cache_keys and fresh:
                fetched[key] = fresh
            same = reconciled(saved, fresh)
            if durable and key in exact and fresh and (not public or public.keys() <= fresh.keys() or reconciled(public, fresh)):
                persisted[key] = ({day: row for day, row in fresh.items() if day not in public}
                                  if rule_inputs and public and reconciled(public, fresh) else fresh)
            if recheck_basis and not same:
                # A complete revised window can tie the saved window's quality.
                # The open-session basis check supersedes that stale vintage.
                return fresh
            if same:
                return {**fresh, **saved}
            return max((saved, fresh), key=quality)

        tasks = {key: asyncio.create_task(load(key)) for key in keys}
        available = await source_results(tasks, timeout=110 if wide_rule_capture else 38)
        if durable:
            archive_stats["history_deadline_exceeded"] = sum(task.cancelled() for task in tasks.values())

        def timed_out(key):
            bars = shared.get(key) or archived.get(key, {})
            if basis_check_at:
                last_receipt = market_archive.timestamp(bars.get(last, {}).get("received_at"))
                if not last_receipt or last_receipt < basis_check_at:
                    return {}
            return bars

        observed = {
            key: available[key] if key in available else timed_out(key)
            for key in keys
        }
        for key, rows in batched.items():
            start = (first_trades or {}).get(key, "")
            rows = {day: row for day, row in rows.items() if day >= start}
            if quality(rows) > quality(observed[key]):
                observed[key] = rows
        # Persist verified public observations before the secondary provider
        # calls: a slow fallback must not roll back the closing archive.
        if durable and rule_inputs and persisted:
            archive_stats["bars_written"] = await rule_archive_io.write(
                exact, persisted, archive_stats, budget=25 if wide_rule_capture else 4)
        if owner is not None and schedule:
            # Keep each provider on its own adjustment and volume basis.
            for feed in ("sip", "iex") if rule_inputs else ("iex",):
                pending = {
                    key for key, rows in observed.items()
                    if (feed == "sip" or not rule_inputs or last not in rows)
                    and (feed != "sip" or key not in batch_first)
                    and (any(day not in rows for day in schedule if day >= (first_trades or {}).get(key, ""))
                         or (feed == "sip" and rule_inputs and rule_volume_incomplete(
                             rows, schedule, (first_trades or {}).get(key, ""))))
                }
                if not pending:
                    continue
                for key, rows in (await supplemental_history(pending, feed)).items():
                    listing_start = (first_trades or {}).get(key, "")
                    rows = {day: row for day, row in rows.items() if day >= listing_start}
                    if quality(rows) > quality(observed[key]):
                        observed[key] = rows
    short = {key: {day: rows[day] for day in short_schedule if day in rows}
             for key, rows in fetched.items() if key in short_keys}
    await asyncio.gather(save_bottom_prices(cache_keys, schedule, fetched, cutoff),
                         save_bottom_prices(short_keys, short_schedule, short, cutoff))
    if durable:
        archive_stats["bars_available"] = sum(len(observed[key]) for key in exact)
        if not rule_inputs:
            archive_stats["bars_written"] = await market_archive.write_cached(
                market_archive.store_bars, "us", exact, persisted, timeout=4,
            ) if persisted else 0
        else:
            archive_stats.setdefault("bars_written", 0)
    return schedule, observed


def filing_index(payload, cik, cutoff, *, include_exposure=False):
    if int(payload.get("cik") or 0) != cik:
        return []
    rows = payload["filings"]["recent"]
    entries = zip(*(rows[field] for field in ("acceptanceDateTime", "form", "accessionNumber", "primaryDocument")))
    filings = []
    for stamp, form, accession, document in entries:
        try:
            at = datetime.fromisoformat(stamp)
        except (ValueError, TypeError):
            continue
        days = THREAT_EXPOSURE_DAYS if include_exposure and form in ANNUAL_FILINGS else 120
        if (form not in FILINGS or not at.tzinfo or not cutoff - timedelta(days=days) <= at <= cutoff
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
                or not re.fullmatch(r"[\w.-]+\.html?", document)):
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{document}"
        filings.append({"form": form, "url": url, "as_of": at.isoformat(), "accession": accession})
    filings.sort(key=lambda item: datetime.fromisoformat(item["as_of"]), reverse=True)
    recent = [item for item in filings if datetime.fromisoformat(item["as_of"]) >= cutoff - timedelta(days=120)]
    periodic = next((item for item in recent if item["form"] in ANNUAL_FILINGS | {"10-Q"}), None)
    selected = recent[:3] if periodic in recent[:3] or periodic is None else [*recent[:2], periodic]
    if include_exposure:
        annual = next((item for item in filings if item["form"] in ANNUAL_FILINGS), None)
        if annual and annual not in selected:
            selected.append(annual)
    return selected


def fact_acceptances(payload):
    recent = payload["filings"]["recent"]
    accessions, stamps = recent["accessionNumber"], recent["acceptanceDateTime"]
    if len(accessions) != len(stamps):
        return {}
    acceptances = {}
    for accession, stamp in zip(accessions, stamps):
        try:
            acceptance = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if (acceptance.utcoffset() is not None and isinstance(accession, str)
                and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)):
            acceptances[accession] = acceptance.isoformat()
    return acceptances


def filing_text(data):
    document = html.fromstring(data)
    for node in document.xpath("//*[local-name()='ix:header' or local-name()='ix:hidden']|//script|//style"):
        node.drop_tree()
    return " ".join(document.itertext())


def filing_excerpt(data):
    content = " ".join(filing_text(data).split())
    match = re.search(r"\b(?:Item\s+(?:1A|1\.01|2\.02|7\.01|8\.01)|Risk Factors|Results of Operations)\b", content, re.I)
    start = max(0, match.start() - 300) if match else 0
    excerpt = content[start:start + 2200]
    return excerpt if len(excerpt) >= 100 else None


def indexed_filing(data, title):
    indexed = passages(filing_text(data), title)
    return {**indexed, "document_hash":document_hash(data)} if indexed else {}


async def issuer_packets(listings, cutoff, *, documents=False, facts=False, expected_ciks=None, ranked_passages=False):
    listings = tuple(listings)

    def status(value):
        return {"catalyst_status": value} if documents else {}

    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": AGENT}, follow_redirects=False,
                                 event_hooks=bottom_metrics.http_hooks()) as client:
        async with redis_client() as cache:
            try:
                directory = await sec_directory(client, cache, datetime.now(NEW_YORK).date())
            except ERRORS:
                return {key: status("issuer_directory_unavailable") for key in listings} if documents else {}
            keys = {key: directory.get(key.split(":")[0] + ":" + us_ticker(key.split(":")[1])) for key in listings}
            mismatches = {key for key, cik in (expected_ciks or {}).items() if keys.get(key) not in (None, cik)}
            for key in mismatches:
                keys[key] = None
            gate = asyncio.Semaphore(6)

            async def load(cik):
                async with gate:
                    url = f"https://data.sec.gov/submissions/CIK{cik:010}.json"
                    try:
                        submission = await sec_download(client, cache, url, 5_000_000)
                        if int(submission.get("cik") or 0) != cik:
                            raise ValueError("SEC filing index issuer does not match the listing")
                        index = filing_index(submission, cik, cutoff, include_exposure=ranked_passages)
                    except ERRORS:
                        return {"cik": cik, "documents": [], "issue": "SEC issuer filing index unavailable",
                                **status("issuer_index_unavailable")}
                    result = {"cik": cik, "documents": [], "index": index}
                    if documents:
                        for filing in index:
                            title = f"SEC Form {filing['form']}"
                            try:
                                page = await sec_download(client, cache, filing["url"], 15_000_000, decode=False)
                                if ranked_passages:
                                    indexed = await asyncio.to_thread(indexed_filing, page, title)
                                else:
                                    excerpt = await asyncio.to_thread(filing_excerpt, page)
                                    indexed = {"excerpt": excerpt} if excerpt else {}
                            except ERRORS:
                                continue
                            if indexed:
                                result["documents"].append({**filing, "title": title, **indexed})
                        returned = len(result["documents"])
                        result["catalyst_status"] = (
                            "no_recent_filings" if not index else
                            "verified" if returned == len(index) else
                            "filing_documents_partial" if returned else "filing_documents_unavailable"
                        )
                    if facts:
                        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json"
                        try:
                            payload = await sec_download(client, cache, url, 20_000_000)
                            if int(payload.get("cik") or 0) == cik:
                                result["facts"] = payload.get("facts", {})
                                result["facts_url"] = url
                                if "acceptanceDateTime" in submission["filings"]["recent"]:
                                    result["fact_acceptances"] = fact_acceptances(submission)
                            else:
                                result["issue"] = "SEC company facts identity mismatch"
                        except ERRORS:
                            result["issue"] = "SEC company facts unavailable"
                    return result

            tasks = {cik: asyncio.create_task(load(cik)) for cik in set(keys.values()) if cik}
            available = await source_results(tasks, timeout=35)
            def packet_result(key, cik):
                if key in mismatches:
                    return {"issue": "Frozen US listing identity differs from the SEC issuer",
                            **status("issuer_identity_mismatch")}
                if not cik:
                    return {"issue": "SEC issuer identity unavailable", **status("issuer_identity_unresolved")}
                if tasks[cik].cancelled():
                    return {"issue": "SEC issuer evidence unavailable", **status("issuer_request_timeout")}
                return available.get(cik, {"issue": "SEC issuer evidence unavailable",
                                           **status("issuer_index_unavailable")})

            return {
                key: packet_result(key, cik)
                for key, cik in keys.items()
            }
