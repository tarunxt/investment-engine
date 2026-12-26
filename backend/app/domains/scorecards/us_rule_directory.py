"""Validated, shared Nasdaq + SEC roster acquisition for US OG rule runs.

A roster is a single two-source snapshot, not a union of partial responses.
Only public reference data are cached. The cache cannot authorize a new
listing, change a share class, or replace the subsequent identity checks.
"""
import asyncio
import hashlib
import json
import logging
import re
from time import monotonic
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import httpx
from redis.exceptions import RedisError

from app.domains.dashboard.distribution_reference import NASDAQ_HEADERS, number, us_ticker
from app.domains.dashboard.distribution_us import SEC_VENUES, sec_download
from .research import NEW_YORK, SEC_NAMES, download

log = logging.getLogger(__name__)
CACHE_KEY = "screeners:us-og:directory:v1"
MAX_AGE_DAYS = 4
# Gross truncation checks, not eligibility criteria. The SEC/Nasdaq intersection
# still excludes ambiguous normalized tickers, unmatched venues and securities
# with no verified capitalization or common-equity classification.
VENUES = {"NASDAQ": "nasdaq", "NYSE": "nyse", "NYSEAMERICAN": "amex"}
MIN_ROWS = {"NASDAQ": 1000, "NYSE": 500, "NYSEAMERICAN": 50}
MIN_MATCHED = {"NASDAQ": 500, "NYSE": 250, "NYSEAMERICAN": 25}
SOURCE_TIMEOUT = 18
RETRY_DELAY = 1
CACHE_TTL = 7 * 86400
PREFETCH_INTERVAL = 15 * 60
PREFETCH_KEY = CACHE_KEY + ":prefetch-attempt"
SYMBOL = re.compile(r"[A-Z0-9./^$ -]{1,32}")


class DirectoryUnavailable(ValueError):
    """Shared acquisition failure; the job must not score a partial roster."""


class IncompleteSecDirectory(ValueError):
    """Retain the observed per-venue and raw-label coverage for diagnosis."""

    def __init__(self, counts, raw_counts):
        super().__init__("Incomplete SEC listing directory")
        self.coverage = {v: counts[v] for v in VENUES}
        self.raw_labels = dict(raw_counts.most_common(16))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def parse_nasdaq(payload, venue, observed_day):
    data = payload["data"]
    rows = data["rows"]
    total = int(data["totalrecords"])
    if not isinstance(rows, list) or len(rows) != total or total < MIN_ROWS[venue]:
        raise ValueError("Incomplete Nasdaq exchange directory")
    records = []
    for row in rows:
        symbol = row["symbol"].strip().upper()
        if not SYMBOL.fullmatch(symbol):
            # Do not silently turn a malformed/truncated response into a full roster.
            raise ValueError("Invalid Nasdaq listing symbol")
        records.append({
            "symbol": symbol, "venue": venue, "industry": row.get("industry"),
            "sector": row.get("sector"), "cap": number(row.get("marketCap")),
            "name": row.get("name"), "as_of": observed_day.isoformat(),
        })
    return records


def parse_sec(payload):
    fields = payload["fields"]
    if not isinstance(fields, list) or len(set(fields)) != len(fields) or not {"cik", "ticker", "exchange"} <= set(fields):
        raise ValueError("Invalid SEC directory schema")
    index = {}
    counts, raw_counts = Counter(), Counter()
    for raw in payload["data"]:
        if len(raw) != len(fields):
            raise ValueError("Invalid SEC listing record")
        row = dict(zip(fields, raw))
        label = row.get("exchange")
        if isinstance(label, str):
            raw_counts[label[:80]] += 1
        venue = SEC_VENUES.get(label) if isinstance(label, str) else None
        if not venue:
            continue
        ticker, cik = row["ticker"], row["cik"]
        if not isinstance(ticker, str) or not SYMBOL.fullmatch(ticker.upper()) or type(cik) is not int or cik <= 0:
            raise ValueError("Invalid SEC listing identity")
        counts[venue] += 1
        index.setdefault(f"{venue}:{us_ticker(ticker)}", set()).add(cik)
    if any(counts[v] < MIN_ROWS[v] for v in VENUES):
        raise IncompleteSecDirectory(counts, raw_counts)
    # Never choose between conflicting issuer identities.
    return {name: next(iter(ciks)) for name, ciks in index.items() if len(ciks) == 1}


def validated(payload, today, earliest, *, limit, prior_counts=None):
    """Validate cached/live payload alike; return eligible rows plus receipt counts."""
    from .us_bottom_screener import eligible_listings

    stamp = datetime.fromisoformat(payload["observed_at"])
    if stamp.tzinfo is None:
        raise ValueError("Directory timestamp must include a timezone")
    day = stamp.astimezone(NEW_YORK).date()
    if not 0 <= (today - day).days <= MAX_AGE_DAYS or day < earliest:
        raise ValueError("Directory snapshot is stale or future-dated")
    expected_sources = {f"Nasdaq/{v}" for v in VENUES} | {"SEC"}
    source_receipts = payload["sources"]
    if (set(source_receipts) != expected_sources
            or any(not attempts or attempts[-1]["status"] != "ok" for attempts in source_receipts.values())):
        raise ValueError("Missing successful source receipts")
    by_venue, issuers = payload["nasdaq"], payload["sec"]
    if set(by_venue) != set(VENUES) or not isinstance(issuers, dict):
        raise ValueError("Directory venue coverage incomplete")
    directory = {}
    for venue, records in by_venue.items():
        if not isinstance(records, list) or len(records) < MIN_ROWS[venue]:
            raise ValueError("Truncated Nasdaq directory")
        for row in records:
            if (row["venue"] != venue or row["as_of"] != day.isoformat()
                    or not SYMBOL.fullmatch(row["symbol"])
                    or row.get("cap") is not None and (type(row["cap"]) not in (int, float) or number(row["cap"]) is None)
                    or row.get("name") is not None and not isinstance(row["name"], str)):
                raise ValueError("Invalid cached Nasdaq listing")
            directory.setdefault(us_ticker(row["symbol"]), []).append(row)
    if any(source_receipts[f"Nasdaq/{v}"][-1]["rows"] != len(by_venue[v]) for v in VENUES):
        raise ValueError("Snapshot source row count mismatch")
    if source_receipts["SEC"][-1]["rows"] != len(issuers):
        raise ValueError("Snapshot SEC identity count mismatch")
    sec_counts = Counter()
    for key, cik in issuers.items():
        venue, sep, symbol = key.partition(":")
        if not sep or venue not in VENUES or not SYMBOL.fullmatch(symbol) or type(cik) is not int or cik <= 0:
            raise ValueError("Invalid cached SEC identity")
        sec_counts[venue] += 1
    # Preserve the exact existing eligibility and ranking logic.
    rows = eligible_listings(directory, issuers, today, earliest=earliest, limit=None)
    matched = Counter(row["venue"] for row in rows)
    counts = {v: {"nasdaq_rows": len(by_venue[v]), "sec_identities": sec_counts[v],
                  "eligible_exact_matches": matched[v]} for v in VENUES}
    for v in VENUES:
        if sec_counts[v] < MIN_MATCHED[v] or matched[v] < MIN_MATCHED[v]:
            raise ValueError(f"Insufficient cross-verified directory coverage for {v}")
        if prior_counts and any(counts[v][key] * 5 < prior_counts[v][key] * 4 for key in counts[v]):
            raise ValueError(f"Directory coverage regressed by more than 20% for {v}")
    if not rows or limit is not None and len(rows) < limit:
        raise ValueError("Insufficient verified listings for requested roster")
    return rows[:limit], counts


def snapshot_payload(raw):
    if not raw:
        raise ValueError("No validated directory snapshot")
    envelope = json.loads(raw)
    payload = envelope["payload"]
    if envelope["sha256"] != digest(payload):
        raise ValueError("Directory snapshot checksum mismatch")
    return payload


def error_label(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, ValueError) and str(exc) in {
            "SEC rate limit cooldown", "Incomplete Nasdaq exchange directory",
            "Invalid Nasdaq listing symbol", "Invalid SEC directory schema",
            "Invalid SEC listing record", "Invalid SEC listing identity",
            "Incomplete SEC listing directory", "Public source exceeded the response limit"}:
        return str(exc)
    return type(exc).__name__


async def fetch_source(name, fetch, diagnostics):
    attempts = diagnostics.setdefault(name, [])
    for attempt in (1, 2):
        started = datetime.now(timezone.utc)
        tick = monotonic()
        try:
            async with asyncio.timeout(SOURCE_TIMEOUT):
                data = await fetch()
            attempts.append({"attempt": attempt, "at": started.isoformat(), "status": "ok", "rows": len(data), "duration_ms": round((monotonic() - tick) * 1000)})
            return data
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            status = error_label(exc)
            diagnostic = ({"coverage": exc.coverage, "raw_exchange_labels": exc.raw_labels}
                          if isinstance(exc, IncompleteSecDirectory) else {})
            attempts.append({"attempt": attempt, "at": started.isoformat(), "status": status,
                             "duration_ms": round((monotonic() - tick) * 1000), **diagnostic})
            if diagnostic:
                log.warning("US OG SEC directory coverage=%s raw exchange labels=%s",
                            exc.coverage, exc.raw_labels)
            log.warning("US OG directory source=%s attempt=%d outcome=%s", name, attempt, status)
            retryable = isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.TransportError)) or (
                isinstance(exc, httpx.HTTPStatusError) and 500 <= exc.response.status_code < 600)
            if attempt == 2 or not retryable:
                return None
            await asyncio.sleep(RETRY_DELAY)


async def acquire(client, cache, cutoff, earliest, *, limit, receipt, refresh=False, observed_at=None,
                  prefer_cached=False):
    """Acquire once, with bounded retries and an atomically retained full snapshot.

    A fallback must be no older than the latest completed market session and
    four calendar days; the source observation time and cap dates never change.
    Never acquire a current directory and label it as a historical decision.
    """
    supplied_observation = observed_at is not None
    observed_at = observed_at or datetime.now(timezone.utc)
    today = cutoff.astimezone(NEW_YORK).date()
    observation_day = observed_at.astimezone(NEW_YORK).date()
    receipt.clear()
    receipt.update(policy="nasdaq-sec-complete-v1", requested_at=cutoff.isoformat(),
                   attempted_at=observed_at.isoformat(), earliest=earliest.isoformat(),
                   max_age_days=MAX_AGE_DAYS, sources={}, status="failed")
    prior = None

    def use(payload, status, *, previous=None):
        rows, counts = validated(payload, today, earliest, limit=limit, prior_counts=previous)
        receipt.update(status=status, observed_at=payload["observed_at"], sha256=digest(payload),
                       coverage=counts, roster_size=len(rows), roster_sha256=digest(rows),
                       snapshot_sources=payload["sources"])
        log.info("US OG directory status=%s observed=%s roster=%d coverage=%s",
                 status, payload["observed_at"], len(rows), counts)
        return rows, set()

    # A foreground workflow need not wait behind the network refresh when a
    # complete, checksummed snapshot already covers the last completed session.
    # Read the immutable Redis value once; re-run every coverage/time gate.
    if prefer_cached and not refresh:
        try:
            payload = snapshot_payload(await cache.get(CACHE_KEY))
            seen = datetime.fromisoformat(payload["observed_at"])
            if seen.tzinfo is None or seen > (observed_at if supplied_observation else datetime.now(timezone.utc)):
                raise ValueError("Directory cache observation is future-dated")
            if observation_day != today and seen > cutoff:
                raise ValueError("Fallback was observed after the historical decision")
            status = "cached-current" if seen.astimezone(NEW_YORK).date() == today else "last-known-good"
            return use(payload, status)
        except (RedisError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
            # The regular locked path records the exact cache or source error.
            pass

    try:
        # One public roster across concurrent requests/processes. The worst-case
        # parallel fetch is 2 x 18s + 1s; lock duration includes validation/cache.
        async with cache.lock(CACHE_KEY + ":lock", timeout=65, blocking_timeout=45):
            try:
                prior = snapshot_payload(await cache.get(CACHE_KEY))
                previous_seen = datetime.fromisoformat(prior["observed_at"])
                if previous_seen.tzinfo is None or previous_seen > (observed_at if supplied_observation else datetime.now(timezone.utc)):
                    raise ValueError("Directory cache observation is future-dated")
                previous_day = previous_seen.astimezone(NEW_YORK).date()
                # Verify exact payload structure and coverage even for an older
                # comparison snapshot; never accept corrupted counts as history.
                _, prior_counts = validated(prior, previous_day, previous_day, limit=None)
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
                receipt["cache_error"] = str(exc) if type(exc) is ValueError else type(exc).__name__
                prior, prior_counts = None, None
            if prior:
                try:
                    if previous_day == today and not refresh and (
                            observation_day == today or datetime.fromisoformat(prior["observed_at"]) <= cutoff):
                        return use(prior, "cached-current")
                except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
                    receipt["cache_error"] = str(exc) if type(exc) is ValueError else type(exc).__name__
            if observation_day == today:
                async def nasdaq(venue, param):
                    url = f"https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&exchange={param}&download=true"
                    return parse_nasdaq(json.loads(await download(client, url, 12_000_000,
                                                                  headers=NASDAQ_HEADERS, timeout=16)),
                                        venue, observation_day)

                async def sec():
                    return parse_sec(await sec_download(client, cache, SEC_NAMES, 4_000_000))

                keys = [*VENUES, "SEC"]
                tasks = [fetch_source(f"Nasdaq/{v}", lambda v=v, p=p: nasdaq(v, p), receipt["sources"])
                         for v, p in VENUES.items()]
                tasks.append(fetch_source("SEC", sec, receipt["sources"]))
                results = dict(zip(keys, await asyncio.gather(*tasks), strict=True))
                if all(value is not None for value in results.values()):
                    payload = {"observed_at": observed_at.isoformat(),
                               "nasdaq": {v: results[v] for v in VENUES}, "sec": results["SEC"],
                               "sources": receipt["sources"]}
                    try:
                        output = use(payload, "live", previous=prior_counts)
                    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
                        receipt.update(status="failed", validation_error=str(exc))
                    else:
                        await cache.set(CACHE_KEY, canonical({"payload": payload, "sha256": digest(payload)}), ex=CACHE_TTL)
                        return output
            else:
                receipt["live_skip"] = "Historical decision date; live directory would be backdated"
            if prior:
                try:
                    if observation_day != today and datetime.fromisoformat(prior["observed_at"]) > cutoff:
                        raise ValueError("Fallback was observed after the historical decision")
                    return use(prior, "last-known-good")
                except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
                    receipt["cache_error"] = str(exc) if type(exc) is ValueError else type(exc).__name__
    except RedisError as exc:
        receipt["cache_error"] = type(exc).__name__
    receipt["status"] = "failed"
    outcomes = "; ".join(
        f"{source}: {attempts[-1]['status']}" +
        (" (" + ", ".join(f"{venue}={count}" for venue, count in attempts[-1]["coverage"].items()) + ")"
         if "coverage" in attempts[-1] else "")
        for source, attempts in receipt["sources"].items())
    diagnostic = "; ".join(filter(None, (outcomes, receipt.get("validation_error"), receipt.get("cache_error"), receipt.get("live_skip"))))
    log.warning("US OG directory unavailable: %s", diagnostic)
    raise DirectoryUnavailable(f"US listing universe unavailable; no trusted complete snapshot. {diagnostic}")


async def prefetch(client, cache, now, earliest):
    """One fleet-wide, free directory refresh attempt per bounded interval.

    The same acquire/validation/cache path is used by foreground requests.
    A failed prefetch never overwrites the complete last-known-good snapshot.
    No workflow, portfolio, broker or paid analysis is dispatched here.
    """
    if not await cache.set(PREFETCH_KEY, "1", nx=True, ex=PREFETCH_INTERVAL):
        return "deferred"
    receipt = {}
    try:
        await acquire(client, cache, now, earliest, limit=None, receipt=receipt, observed_at=now)
    except DirectoryUnavailable:
        # acquire emitted the source-level failure evidence; retain that log.
        return "unavailable"
    return receipt["status"]
