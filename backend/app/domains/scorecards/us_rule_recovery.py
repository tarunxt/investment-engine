"""Prepare US closing bars and retry rule scans on a frozen listing roster."""

import asyncio
import json
import logging
import os

import httpx
from math import isfinite
from datetime import datetime, timedelta, timezone

from sqlalchemy import JSON, cast, select, type_coerce

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import closing_edition, store
from app.domains.runs.workflow_events import record, record_listing_batches
from app.domains.runs.log_safety import exception_frames
from . import us_rule_screeners as rules
from .og_chart_advice import TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY
from .og_setup_gate import FIELDS as SETUP_FIELDS, POLICY as SETUP_POLICY
from .us_bottom_edition import next_window
from .us_market import sessions as completed_sessions
from .us_rule_directory import DirectoryUnavailable, MAX_AGE_DAYS, digest, observation_window, prefetch

ARCHIVE_RESOURCE = "us-og-closing-bars"
PUBLICATION_DELAY = timedelta(minutes=17)
RETRY_DELAYS = (45, 120, 240)
PROGRESS_RETRY_DELAYS = (15, 30, 45)
ARCHIVE_RETRY_SECONDS = 30 * 60
log = logging.getLogger(__name__)


def listing_key(row):
    return row["identity"]["instrument"]


def market_close(cutoff):
    return next(reversed(completed_sessions(cutoff, 1).values()), None)


def payload_column(db):
    return (type_coerce(ActivityLog.details, JSON) if db.bind.dialect.name == "sqlite"
            else cast(ActivityLog.details, JSON))


async def closing_archive(db, owner, close):
    payload = payload_column(db)
    return await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_type == ARCHIVE_RESOURCE,
        payload["market_as_of"].as_string() == close,
    ).order_by(ActivityLog.id.desc()).limit(1))


async def queue_closing_archive(sessions, now):
    from .screener_runs import PENDING

    close = market_close(now)
    if not close:
        return False
    stamp = datetime.fromisoformat(close)
    next_open, _ = next_window(stamp)
    if not stamp + PUBLICATION_DELAY <= now < next_open:
        return False
    async with sessions.begin() as db:
        owner = await closing_edition.publisher(db)
        if owner is None:
            return False
        await store.lock(db, owner)
        if await closing_archive(db, owner, close):
            return False
        db.add(ActivityLog(user_id=owner, resource_type=ARCHIVE_RESOURCE, action=PENDING,
                           details=json.dumps(dict(status="queued", market="us", market_as_of=close,
                                                   decision_at=now.isoformat(), closing_archive=True))))
    return True


async def serve(sessions, wake):
    while True:
        try:
            if await queue_closing_archive(sessions, datetime.now(timezone.utc)):
                wake.set()
        except Exception:
            log.exception("US rule closing-history preparation could not be queued")
        await asyncio.sleep(60)


async def serve_directory(sessions):
    """Refresh public listing evidence independently of any rebalance."""
    from .us_market_sessions import completed_sessions as completed_days

    while True:
        try:
            async with sessions() as db:
                owner = await closing_edition.publisher(db)
            if owner is not None:
                now = datetime.now(timezone.utc)
                days, _ = completed_days(now, 1)
                if days:
                    async with rules.redis_client() as cache, httpx.AsyncClient(
                            timeout=7, headers=rules.REQUEST_HEADERS) as client:
                        await prefetch(client, cache, now, days[-1])
        except Exception:
            log.exception("US rule directory prefetch failed")
        await asyncio.sleep(60)


def usable_prepared_roster(prepared, cutoff, close):
    if not prepared or not prepared.get("universe") or prepared.get("unavailable_venues"):
        return False
    receipt = prepared.get("directory_provenance", {})
    try:
        observed, available = observation_window(receipt)
        observed_day = observed.astimezone(rules.NEW_YORK).date()
        decision_day = cutoff.astimezone(rules.NEW_YORK).date()
        return (receipt.get("policy") == "nasdaq-sec-complete-v1"
                and receipt["status"] in {"live", "cached-current", "last-known-good"}
                and "available_at" in receipt
                and datetime.fromisoformat(close) <= observed <= available <= cutoff
                and 0 <= (decision_day - observed_day).days <= MAX_AGE_DAYS
                and receipt["roster_size"] == len(prepared["universe"])
                and receipt["roster_sha256"] == digest(prepared["universe"]))
    except (ValueError, KeyError, TypeError):
        return False


async def freeze(sessions, record_id, owner, data, close):
    from .screener_runs import RUNNING

    if "universe" in data:
        if data.get("unavailable_venues"):
            raise DirectoryUnavailable("US listing universe has unverified exchange coverage.")
        return True
    prepared = None
    if not data.get("closing_archive"):
        async with sessions() as db:
            saved = await closing_archive(db, owner, close)
            if saved:
                prepared = json.loads(saved.details)
    # Use the prepared roster for this close. A first run can freeze its own
    # directory before the scheduled job has finished downloading bars.
    # Expansion is deliberately inactive pending independent after-cost holdout,
    # provider-limit and approved budget evidence. Freeze the chosen policy once.
    expansion = (not data.get("closing_archive")
                 and os.environ.get("CREDX_US_RULE_EXPANSION_VALIDATED") == "1")
    cutoff = datetime.fromisoformat(data["decision_at"])
    receipt = data.setdefault("directory_provenance", {})
    if expansion:
        listings, venues = await rules.read_universe(cutoff, limit=rules.UNIVERSE_STEPS[-1], receipt=receipt)
        data["expansion_reserve"] = listings[rules.UNIVERSE_LIMIT:]
        listings = listings[:rules.UNIVERSE_LIMIT]
    elif usable_prepared_roster(prepared, cutoff, close):
        listings, venues = prepared["universe"], []
        receipt.update(prepared["directory_provenance"], reused_closing_archive=True)
    else:
        listings, venues = await rules.read_universe(cutoff, receipt=receipt)
    if not data.get("closing_archive"):
        cutoff = datetime.fromisoformat(data["decision_at"])
        # Reuse only same-session, earlier completed capture evidence for the
        # exact frozen identity. This is particularly useful when the current
        # per-venue directory returns an older cached response after an outage.
        async with sessions() as db:
            await reuse_saved_cap_metadata(db, owner, [*listings, *data.get("expansion_reserve", ())], close, cutoff)
    if venues:
        raise DirectoryUnavailable("US listing universe has unverified exchange coverage.")
    data.update(universe=listings, unavailable_venues=sorted(venues), market_as_of=close)
    async with sessions.begin() as db:
        row = await db.get(ActivityLog, record_id, with_for_update=True)
        if not row or row.action != RUNNING or json.loads(row.details).get("token") != data["token"]:
            return False
        row.details = json.dumps(data, allow_nan=False)
    return True


def requested_listings(data):
    pending = data.get("pending_listings")
    if pending is None:
        return data["universe"]
    wanted = set(pending)
    return [row for row in data["universe"] if listing_key(row) in wanted]


async def warm(_owner, data, cutoff, now):
    candidates = requested_listings(data)
    evidence = {}
    schedule, _ = await rules.daily_history(None, candidates, cutoff, observed_at=now, evidence=evidence)
    # A provider response is not a successful warmup until the public archive
    # has retained it. Recheck unconfirmed database partitions on the next sweep.
    pending = set(evidence["provider_stats"].get("archive_unconfirmed_listings", ()))
    for row in candidates:
        key = listing_key(row)
        first = evidence["first_trades"].get(key)
        expected = sum(day >= first for day in schedule) if first else len(schedule)
        if evidence["window_quality"][key][0] < expected:
            pending.add(key)
    return {}, sorted(pending), evidence["provider_stats"]


def pending_rule_inputs(scans):
    """Retry each unresolved listing once per bounded attempt, not the whole roster.

    History-ineligible rows have already been classified by capture() with no
    missing fields; only actual unresolved inputs can trigger a retry.
    """
    return {item["listing"] for result in scans.values() for item in result["listing_coverage"]
            if item.get("missing_fields")}


def refresh_cap_metadata(universe, fresh, close, cutoff):
    """Repair only absent/out-of-date capitalization on the frozen exact identity."""
    session = datetime.fromisoformat(close).date().isoformat()
    decision_day = cutoff.astimezone(rules.NEW_YORK).date().isoformat()
    candidates = {listing_key(row): row for row in fresh}
    for row in universe:
        replacement = candidates.get(listing_key(row))
        if not replacement or replacement["identity"] != row["identity"]:
            continue
        cap, date = replacement.get("cap"), replacement.get("as_of", "")
        original, original_date = row.get("cap"), row.get("as_of", "")
        if (type(original) in (float, int) and isfinite(original) and original > 0
                and session <= original_date <= decision_day):
            continue
        if type(cap) in (float, int) and isfinite(cap) and cap > 0 and session <= date <= decision_day:
            row.update(cap=cap, as_of=date)


async def reuse_saved_cap_metadata(db, owner, universe, close, cutoff):
    """No-cost recovery from already completed, same-owner, same-session runs."""
    from .screener_runs import FINISHED

    payload = payload_column(db)
    rows = (await db.scalars(select(ActivityLog).where(
        ActivityLog.user_id == owner,
        ActivityLog.resource_type.in_((ARCHIVE_RESOURCE, rules.RESOURCE)),
        ActivityLog.action == FINISHED,
        # ActivityLog stores UTC without a time zone (PostgreSQL TIMESTAMP).
        # Keep the aware cutoff for receipt/source comparisons below.
        ActivityLog.created_at <= cutoff.astimezone(timezone.utc).replace(tzinfo=None),
        payload["market_as_of"].as_string() == close,
    ).order_by(ActivityLog.id.desc()).limit(8))).all()
    for row in rows:
        saved = json.loads(row.details)
        try:
            finished = datetime.fromisoformat(saved["finished_at"])
            if finished.tzinfo is None or finished > cutoff:
                continue
        except (TypeError, ValueError, KeyError):
            continue
        refresh_cap_metadata(universe, saved.get("universe", ()), close, cutoff)


async def recover_cap_metadata(data, cutoff, observed_at):
    scans = (data.get("report") or {}).get("scans", {})
    wanted = {item["listing"] for result in scans.values() for item in result["listing_coverage"]
              if "market capitalization" in item.get("missing_fields", ())}
    if not wanted:
        return
    # Keep the universe and original decision cutoff frozen. A directory read
    # may repair metadata, but never add, substitute or re-rank listings.
    if observed_at.astimezone(rules.NEW_YORK).date() != cutoff.astimezone(rules.NEW_YORK).date():
        # The live directory cannot be re-labelled as a past decision day.
        return
    # Look up the entire directory, not the top 500 after current ranking.
    # A frozen member may have fallen outside that ranking. Bypass same-day
    # cache at most once per run, solely for venues with unresolved cap.
    venues = sorted({row["venue"] for row in data["universe"] if listing_key(row) in wanted})
    force = venues if not data.get("cap_directory_refreshed") else ()
    data["cap_directory_refreshed"] = True
    try:
        fresh, _ = await rules.read_universe(cutoff, limit=None, refresh_venues=force)
    except Exception:
        log.warning("US rule capitalization metadata retry unavailable", exc_info=True)
        return
    affected = [row for row in data["universe"] if listing_key(row) in wanted]
    refresh_cap_metadata(affected, fresh, data["market_as_of"], cutoff)
    session = datetime.fromisoformat(data["market_as_of"]).date().isoformat()
    decision_day = cutoff.astimezone(rules.NEW_YORK).date().isoformat()
    remaining = [row for row in affected if not (
        type(row.get("cap")) in (float, int) and isfinite(row["cap"]) and row["cap"] > 0
        and session <= row.get("as_of", "") <= decision_day)]
    if remaining:
        log.warning("US rule capitalization still unavailable: %s/%s exact listings; "
                    "venue/source dates=%s", len(remaining), len(affected),
                    sorted({(row["venue"], row.get("as_of", "")) for row in remaining}))


def keep_verified_values(data, fresh, evidence):
    values = data.get("values", {})
    quality = data.get("window_quality", {})
    prices = set(rules.PRICE_LOOKBACKS) | {"tight_base_chart", *(f"{scan}_chart" for scan in SETUP_FIELDS)}
    for key, current in fresh.items():
        previous = values.get(key, {})
        window = evidence["window_quality"][key]
        # Preserve a better verified price series if a later provider read is
        # missing bars. Filing data, when present, refer to the same cutoff.
        previous_window = tuple(quality.get(key, (0, 0)))
        previous_prices = prices & previous.keys()
        current_prices = {field for field in prices & current.keys() if current[field] is not None}
        if tuple(window) < previous_window or (tuple(window) == previous_window and previous_prices - current_prices):
            evidence["bars"].pop(key, None)
            # A weaker price read must not discard newly verified filing or
            # capitalization fields. Fill missing values only; keep the
            # original cap/P/E pair when the cap basis differs.
            additions = {field: value for field, value in current.items()
                         if field not in prices and value is not None and previous.get(field) is None}
            if previous.get("market capitalization") is not None and (
                    current.get("market capitalization") != previous["market capitalization"]):
                additions.pop("price to earning", None)
            values[key] = {**previous, **additions}
            continue
        filings = {field: value for field, value in previous.items() if field not in prices}
        values[key] = {**filings, **{field: value for field, value in current.items() if value is not None}}
        quality[key] = window
    data.update(values=values, window_quality=quality)
    return values


async def capture(owner, data, cutoff, now):
    queries = data["us_rule_queries"]
    relaxed = data.get("us_relaxed_queries", {})
    channel = data.get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY
    setups = tuple(scan for scan in queries if scan in SETUP_FIELDS) if data.get("setup_policy") == SETUP_POLICY else ()
    await recover_cap_metadata(data, cutoff, now)
    evidence = {}
    close, fresh = await rules.collect(owner, requested_listings(data), cutoff, queries, evidence=evidence,
                                       relaxed_queries=relaxed, channel=channel, setups=setups, observed_at=now)
    if close != data["market_as_of"]:
        raise ValueError("US rule retries must use the original completed session.")
    values = keep_verified_values(data, fresh, evidence)
    previous = (data.get("report") or {}).get("scans", {})
    scans = {}
    for scan, query in queries.items():
        coverage = {row["listing"]: row for row in previous.get(scan, {}).get("listing_coverage", ())}
        scans[scan] = rules.capture(query, data["universe"], values, close, now, data["unavailable_venues"], evidence,
                                    scan=scan, relaxed_query=relaxed.get(scan), channel=channel and scan == TIGHT_BASE,
                                    setup=scan if scan in setups else None, previous_coverage=coverage)
    pending = pending_rule_inputs(scans)
    return {"scans": scans}, sorted(pending), evidence["provider_stats"]


def expand_if_needed(data, scans, pending, stats, error, attempt):
    """Extend only a frozen, validated roster; never replace earlier listings."""
    reserve = data.get("expansion_reserve", [])
    if (not reserve or pending or error or attempt > len(RETRY_DELAYS)
            or data.get("unavailable_venues") or stats.get("history_deadline_exceeded")
            or any(outcome in ("http_429", "http_403", "timeout", "request_failed") and count
                   for provider in stats.get("provider_outcomes", {}).values()
                   for outcome, count in provider.items())):
        return pending
    if not any(scan in SETUP_FIELDS and result.get("total", 0) < rules.screener_queries.MINIMUM_CANDIDATES
               for scan, result in scans.items()):
        return pending
    current = len(data["universe"])
    target = next((size for size in rules.UNIVERSE_STEPS if size > current), current)
    next_rows = reserve[:target - current]
    data["universe"].extend(next_rows)
    data["expansion_reserve"] = reserve[len(next_rows):]
    return sorted(listing_key(row) for row in next_rows)


def retry_delay(attempt, previous_pending, pending, stats, error):
    delay = RETRY_DELAYS[attempt - 1]
    # A confirmed shrinking sweep can resume sooner. Never accelerate error,
    # provider-throttled, deadline-exhausted or first attempts.
    throttled = any(status in ("http_429", "http_403", "timeout", "request_failed") and count
                    for outcomes in stats.get("provider_outcomes", {}).values()
                    for status, count in outcomes.items())
    if (not error and not throttled and not stats.get("history_deadline_exceeded")
            and previous_pending and pending and len(pending) * 2 <= previous_pending):
        return min(delay, PROGRESS_RETRY_DELAYS[attempt - 1])
    return delay


async def execute_job(sessions, record_id, owner, data):
    from .screener_runs import FINISHED, PENDING, RUNNING

    async with sessions() as db:
        job = await db.get(ActivityLog, record_id)
        if not job or job.user_id != owner or job.action != RUNNING or json.loads(job.details).get("token") != data["token"]:
            return
    attempt = data["attempts"]
    data.setdefault("decision_at", data["started_at"])
    cutoff = datetime.fromisoformat(data["decision_at"])
    close = market_close(cutoff)
    report, pending = data.get("report", {}), data.get("pending_listings") or []
    previous_pending = len(pending) if data.get("pending_listings") is not None else None
    stats, error, directory_failed, error_type, stack_frames = {}, None, False, None, []
    try:
        async with asyncio.timeout(190):
            if not close:
                raise ValueError("No completed US close could be verified for this run.")
            if not await freeze(sessions, record_id, owner, data, close):
                return
            process = warm if data.get("closing_archive") else capture
            report, pending, stats = await process(owner, data, cutoff, datetime.now(timezone.utc))
    except DirectoryUnavailable as exc:
        directory_failed = True
        error_type = type(exc).__name__
        error = str(exc)
        log.warning("US rule directory acquisition %s attempt %s: %s", record_id, attempt, error)
    except (ValueError, TimeoutError) as exc:
        error_type = type(exc).__name__
        error = str(exc) or "The US price-history request timed out."
        log.warning("US rule price recovery %s attempt %s: %s", record_id, attempt, error)
    except Exception as exc:
        error_type = type(exc).__name__
        stack_frames = exception_frames(exc)
        error = f"US price-history verification failed ({type(exc).__name__})."
        log.exception("US rule price recovery %s failed", record_id)

    pending = expand_if_needed(data, report.get("scans", {}), pending, stats, error, attempt)
    finished = datetime.now(timezone.utc)
    due = None
    if pending or error:
        # An unfrozen directory failure may recover within the original US
        # decision day. Never substitute a later-day roster or change a frozen
        # listing set. Retry the same ActivityLog capture, not the paid Swing.
        directory_retry = (directory_failed and "universe" not in data
                           and cutoff.astimezone(rules.NEW_YORK).date() == finished.astimezone(rules.NEW_YORK).date())
        if (not directory_failed or directory_retry) and attempt <= len(RETRY_DELAYS):
            delay = retry_delay(attempt, previous_pending, pending, stats, error)
            due = finished + timedelta(seconds=delay)
        elif close and data.get("closing_archive"):
            due = finished + timedelta(seconds=ARCHIVE_RETRY_SECONDS)
        if close and data.get("closing_archive") and due and due >= next_window(datetime.fromisoformat(close))[0]:
            due = None
    due = due.isoformat() if due else None
    retry = due is not None
    scans = report.get("scans", {})
    failed = directory_failed or (all(item["status"] == "failed" for item in scans.values()) if scans else bool(error))
    count = len(data.get("universe", ()))
    diagnostics = dict(attempt=attempt, market_as_of=close, universe=count, pending=len(pending),
                        resolved=None if error or not scans else count - len(pending),
                       latest_close_missing=len({item["listing"] for item in scans.values()
                                                 for item in item["listing_coverage"]
                                                 if "current price" in item["missing_fields"]}),
                       next_retry_at=due, provider_stats=stats, error=error,
                         directory_failed=directory_failed,
                        **({"directory_provenance": data["directory_provenance"]} if data.get("directory_provenance") else {}))
    previous_checks = data.get("price_history_checks", [])[-7:]
    terminal = "failed" if failed else "partial" if data.get("closing_archive") and pending else "completed"
    data.update(status="queued" if retry else terminal, market_as_of=close,
                report=report, error=error, retry_at=due, pending_listings=data.get("pending_listings") if error else pending,
                price_history_checks=[*previous_checks, diagnostics], recovery=diagnostics)
    if not retry:
        data.update(finished_at=finished.isoformat(), pending_listings=pending)
        data.pop("values", None)
        data.pop("window_quality", None)
        data.pop("expansion_reserve", None)
    async with sessions.begin() as db:
        row = await db.get(ActivityLog, record_id, with_for_update=True)
        if not row or row.action != RUNNING or json.loads(row.details).get("token") != data["token"]:
            return
        row.action, row.details = (PENDING if retry else FINISHED), json.dumps(data, allow_nan=False)
        if data.get("workflow_id") == row.resource_id and row.resource_id:
            # Persist each attempt, even when successfully recovered later;
            # don't copy provider bodies, raw universe rows or free-form errors.
            for scan, result in scans.items():
                coverage = result.get("listing_coverage", [])
                record(db, row.resource_id, "chart.us_recovery_checked", scan,
                       record_id=row.id, attempt=attempt, market_as_of=close,
                       status=result["status"], retry_at=due, error_type=error_type,
                       listings=result["total"], universe=result.get("universe_size"),
                       unverified=result.get("unassessed_listings"), coverage_count=len(coverage),
                       directory_failed=directory_failed, provider_stats=stats, stack_frames=stack_frames)
                record_listing_batches(db, row.resource_id, "chart.listing_coverage", scan,
                    record_id=row.id, attempt=attempt, market_as_of=close, status=result["status"],
                    listings=[{k: item[k] for k in (
                       "listing", "missing_fields", "missing_sessions", "iex_volume",
                       "source", "restored_fields", "backfilled_sessions", "history_wait")
                       if k in item} for item in coverage])
            if not scans:
                record(db, row.resource_id, "chart.us_recovery_checked", "screeners",
                       record_id=row.id, attempt=attempt, status="failed" if error else "partial",
                       market_as_of=close, retry_at=due, error_type=error_type,
                       directory_failed=directory_failed, universe=count, stack_frames=stack_frames)
            if retry:
                record(db, row.resource_id, "screeners.price_retry", "screeners", record_id=row.id,
                       directory_failed=directory_failed,
                       market_as_of=close, attempt=attempt, missing=len(pending), retry_at=due, error_type=error_type,
                       resolved=diagnostics["resolved"], archive_read_seconds=stats.get("archive_read_seconds"),
                       archive_write_seconds=stats.get("archive_write_seconds"))
            else:
                for scan, result in scans.items():
                    record(db, row.resource_id, "screener.finished", "screeners", screener_id=scan,
                           record_id=row.id, status=result["status"], listings=result["total"],
                           has_diagnostic=bool(result.get("error")), market_as_of=close)
                record(db, row.resource_id, "screener.finished", "screeners", screener_id=rules.RESOURCE,
                       record_id=row.id, attempt=attempt, status=data["status"], market_as_of=close,
                       missing=len(pending), has_diagnostic=bool(error or pending))
