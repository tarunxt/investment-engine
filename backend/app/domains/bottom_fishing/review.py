"""One manual, read-only review per request. Results are separate from the paper ledger."""
import asyncio
import json
import logging
import os
from datetime import datetime, time, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.domains.auth.models import ActivityLog, User
from app.domains.scorecards.technical_sources import session_calendar
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, redis_client
from app.domains.zerodha.upstox_quotes import equity_analysis_configured_for
from . import columns, market, store, score_inputs

from .actionables import review_only_summary, screen_review_only, summarize
from .discovery import Discovery, proximity
from .engine import paper_cycle, roll, size_entries
from .worker import INDIA, collect_evidence, prepared_market

log = logging.getLogger(__name__)


class ManualReviewQuoteGuard(QuoteGuard):
    # Distribute one review across the shared 200/minute budget and leave room
    # for the dashboard and other workers. Redis still decides every admission.
    interval = 0.35

    def __init__(self, *args):
        super().__init__(*args)
        self._pacing_lock = asyncio.Lock()
        self._next_request = 0.0

    async def admit(self):
        clock = asyncio.get_running_loop().time
        async with self._pacing_lock:
            delay = self._next_request - clock()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_request = clock() + self.interval
            return await super().admit()


def candle_cutoff(now, holidays):
    calendar = session_calendar(now.replace(hour=23, minute=59), "NSE", holidays, 60)
    if not calendar:
        raise ValueError("No verified NSE session in the exchange calendar")
    day = now.date().isoformat()
    close = calendar.get(day)
    # Special trading sessions have their own hours. Use their verified closing
    # candle once published instead of assuming a regular-session opening time.
    if close and now.time() >= time(9, 20) and datetime.fromisoformat(close).time() == time(15, 30):
        closed = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        return min(closed, datetime.fromisoformat(close)), calendar
    previous = [datetime.fromisoformat(v) for v in calendar.values() if datetime.fromisoformat(v) <= now]
    if not previous:
        raise ValueError("No completed NSE candle available")
    return previous[-1], calendar


async def sync_kite_portfolio(owner):
    from app.domains.zerodha.tasks import sync_portfolio_snapshot_task

    task = await asyncio.to_thread(sync_portfolio_snapshot_task.delay, owner, "bottom_fishing")
    result = await asyncio.to_thread(task.get, timeout=300)
    return kite_sync_result(result)


def kite_sync_result(result):
    if result.get("status") != "completed":
        reason = result.get("reason", "sync failed")
        if reason in {"session_expired", "not_connected", "missing_token"}:
            raise ValueError("Connect Kite on the India Portfolio page and run Bottom Fishing again.")
        raise ValueError("Kite portfolio sync failed. Check the Zerodha sync history.")
    return {key: result[key] for key in ("captured_at", "holdings_count", "holdings",
                                         "holdings_market_value", "holdings_pnl", "available_margin") if key in result}


async def review_cloud_score(sessions, owner, version, settings, client, cache, stamp, calendar, portfolio):
    from .cloud_screen import scan
    from . import closing_edition

    async with sessions() as db:
        _, latest = await store.latest(db, owner, store.LIVE, {})
        _, review = await store.latest(db, owner, store.REVIEW, {})
        _, names = await store.latest(db, owner, columns.PREF, columns.DEFAULT)
        export_id, export = await store.closing_input(db, owner, settings, stamp, calendar)
        screen_settings = {**settings, "column_names": names, "closing_export": export}
        closing = closing_edition.at_close(stamp, calendar)
        edition = await closing_edition.read_with_review(db, settings, stamp) if closing and not export else None
        progress = await store.screen_progress(db, owner, screen_settings, stamp) if not closing else None
    fingerprint = (settings.get("score_inputs") or {}).get("fingerprint")
    prior = latest.get("state", {}) if latest.get("version") == version else {}
    matching = [item["state"] for item in (latest, review) if item and item.get("version") == version
                and item["state"].get("market_as_of") == stamp.isoformat()
                and item["state"].get("score_status") and item["state"].get("original_results", {}).get("source") == "Cred-X cloud"]
    if matching:
        prior = max(matching, key=lambda state: (state.get("original_results") or {}).get("at", ""))
        same_inputs = (prior.get("scorecard_inputs") or {}).get("fingerprint") == fingerprint
        if ((not closing or export) and same_inputs and prior is latest.get("state") and prior.get("status") == "completed"
                and latest.get("closing_export_id", 0) == export_id):
            return prior
    spec = dict(text=settings["screen_query"], latest_results=settings.get("latest_results", False))
    if not prior and portfolio.get("screen_query") == spec:
        prior = portfolio
    return await scan(client, cache, owner, screen_settings, stamp, calendar, prior, background_display=True,
                      progress=progress, edition=edition)


async def review_screen(client, cache, owner, settings, stamp, calendar, state, report):
    rules = Discovery.model_validate(settings.get("discovery", {}))
    if report is not None:
        report["minimum"] = rules.minimum
        state["original_results"] = report
    if report and report["rows"]:
        rows = report["rows"]
        plan = settings.get("score_inputs") or {}
        if plan.get("csv_stocks"):
            native = score_inputs.listing_keys(report)
            rows = [*rows, *({"exchange": "NSE", "symbol": key[4:], "isin": plan["identities"][key][0]}
                             for key in sorted(plan["csv_stocks"].keys() - native) if key.startswith("NSE:")
                             and len(plan["identities"].get(key, [])) == 1)]
        levels, benchmark, coverage = await market.daily(client,cache,stamp,rows,discovery=rules.model_dump())
    else:
        levels, benchmark, coverage = await prepared_market(client,cache,stamp,settings.get("discovery"))
    state["sync"] = dict(at=stamp.isoformat(), **coverage)
    guard = ManualReviewQuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-review", [])
    options = {"settings": settings} if (settings.get("score_inputs") or {}).get("csv_stocks") else {}
    series, fundamentals = await collect_evidence(client,cache,guard,stamp,levels,state,coverage,**options)
    if report:
        for row in report["rows"]:
            if "low" not in row:
                continue
            key = "NSE:" + row["symbol"]
            bars = series.get(key)
            if bars is None:
                try:
                    master = await market.technical_instruments(client)
                    bars = await market.candles(client, "NSE_EQ|"+master[key]["isin"], stamp, guard)
                except (httpx.HTTPError, KeyError, ValueError):
                    continue
            if bars and bars[-1]["end"] == stamp.isoformat():
                close = bars[-1]["close"]
                row.update(close=close, proximity=proximity(dict(row, close_formula=rules.formulas["proximity"]), close))
    levels, native = await score_inputs.filter_paper(client,cache,guard,settings,stamp,calendar,levels,series,state,coverage)
    return levels, series, fundamentals, benchmark, coverage, native


async def execute_review(sessions, owner, request_id):
    token = uuid4().hex
    now = datetime.now(INDIA)
    async with sessions() as db:
        await store.lock(db, owner)
        record = await db.get(ActivityLog, request_id)
        if not record or record.user_id != owner or record.action != store.MANUAL:
            return
        job = json.loads(record.details)
        if job["status"] != "queued" and not (job["status"] == "running" and job["lease_until"] <= now.isoformat()):
            return
        username = await db.scalar(select(User.username).where(User.id == owner))
        if "settings" in job:
            version, settings = job["version"], job["settings"]
        else:
            version, settings = await store.latest(db, owner, store.CONFIG, store.Settings().model_dump())
            job.update(version=version, settings=settings)
        stages = job.get("stages", list(store.STAGES))
        if "score" in stages:
            settings = {**settings, "setup_shadow": settings.get("setup_method_version", 1) == 1}
            if "score_inputs" not in settings:
                settings["score_inputs"] = await score_inputs.plan(db, owner, settings)
            job["settings"] = settings
        _, portfolio = await store.latest(db, owner, store.CYCLE, {})
        job.update(status="running", stage=stages[0], token=token, attempts=job.get("attempts",0)+1,
                   started_at=now.isoformat(), lease_until=(now+timedelta(minutes=12)).isoformat())
        record.details = json.dumps(job)
        await db.commit()

    from app.domains.scorecards import bottom_metrics

    with bottom_metrics.capture() as telemetry:
        await review_claimed(sessions, owner, username, request_id, job, portfolio, now, telemetry)


async def review_claimed(sessions, owner, username, request_id, job, portfolio, now, telemetry):
    from app.domains.scorecards import bottom_metrics

    settings, version, token = job["settings"], job["version"], job["token"]
    stages = job.get("stages", list(store.STAGES))
    state = {}
    phase = "Kite portfolio sync"
    async def persist_sync(updated):
        async with sessions() as db:
            await store.lock(db, owner)
            record = await db.get(ActivityLog, request_id)
            current = json.loads(record.details)
            if current.get("token") != token:
                raise RuntimeError("Review claim expired")
            current.update(sync_task_id=updated["sync_task_id"], sync_queued_at=updated["sync_queued_at"])
            record.details = json.dumps(current)
            await db.commit()

    async def sync_review():
        from .sync_request import resume
        return await resume(owner, job, persist_sync, datetime.now(INDIA))

    async def checkpoint(stage=None, *, finish=False, run_times=None, stage_output=None):
        async with sessions() as db:
            await store.lock(db, owner)
            record = await db.get(ActivityLog, request_id)
            current = json.loads(record.details)
            if current.get("token") != token:
                raise RuntimeError("Review claim expired")
            times = current.setdefault("last_run_at", {})
            for key, value in (run_times or {}).items():
                if value and (key not in times or datetime.fromisoformat(value) > datetime.fromisoformat(times[key])):
                    times[key] = value
            if stage_output is not None:
                name, output = stage_output
                store.append(db, owner, store.STAGE_OUTPUT + name, dict(request_id=request_id, version=version,
                    mode="Manual review", settings=settings, requested_at=job.get("requested_at"),
                    worker_started_at=job.get("started_at"),
                    finished_at=times[name], state=output))
            if finish:
                finished = datetime.now(INDIA).isoformat()
                if current.get("stage") == "actionables" or state["status"] == "failed":
                    times[current["stage"]] = finished
                result = dict(request_id=request_id, mode="Manual review", requested_at=job.get("requested_at"),
                              worker_started_at=job.get("started_at"),
                              finished_at=finished, settings=settings, version=version, state=state)
                if stages == list(store.STAGES):
                    store.append(db, owner, store.REVIEW, result)
                current.update(status=state["status"], finished_at=finished, error=state.get("error"))
                current.pop("token", None)
                current.pop("lease_until", None)
            else:
                current["stage"] = stage
                if state.get("kite_sync"):
                    current["kite_sync"] = state["kite_sync"]
            record.details = json.dumps(current)
            await db.commit()

    try:
        if job["attempts"] > 2:
            raise ValueError("Worker interrupted twice before this review could finish")
        if stages != list(store.STAGES):
            from .selected_review import run_selected
            state["status"] = "completed"
            async def begin(stage):
                nonlocal phase
                phase = stage
                await checkpoint(stage)
            async def save(stage, result):
                if result.get("status") == "partial":
                    state["status"] = "partial"
                if stage == "score":
                    result["telemetry"] = telemetry.finish()
                if stage == "sync":
                    state["kite_sync"] = result["kite_sync"]
                await checkpoint(stage, run_times={stage:datetime.now(INDIA).isoformat()}, stage_output=(stage,result))
            async with asyncio.timeout(525):
                await run_selected(sessions, owner, job, settings, portfolio, now, begin, save, sync=sync_review)
            await checkpoint(finish=True)
            return
        kite = job.get("kite_sync") or await sync_review()
        state["kite_sync"] = kite
        await checkpoint("screen", run_times={"sync": kite.get("captured_at")})
        phase = "market analysis"
        if not equity_analysis_configured_for(owner,username):
            raise ValueError("Market data unavailable for this account")
        async with asyncio.timeout(525), redis_client() as cache, httpx.AsyncClient(
                timeout=12, follow_redirects=False, event_hooks=bottom_metrics.http_hooks(),
                headers={"User-Agent":"Cred-X market research (https://cred-x.in)"}) as client:
            holidays = await market.calendar(client, cache, now, sessions=sessions)
            stamp, calendar = candle_cutoff(now,holidays)
            state = roll(portfolio, stamp)
            # Preserve the paper portfolio and same-session setups, but never
            # report an earlier run's rows or stage completions as this review's.
            state.update(rows=[], scans=[], at=None, sync=None, error=None, kite_sync=kite)
            state["market_as_of"] = stamp.isoformat()
            capture = job.get("original_results")
            if settings.get("screen_query", "").strip() and not capture:
                phase = "cloud screen and scorecard"
                scored = await review_cloud_score(sessions, owner, version, settings, client, cache, stamp, calendar, state)
                await checkpoint("score", run_times={"screen": scored["original_results"].get("at")})
                scored_at = scored["scored_at"]
                # Keep the actual portfolio's reservations and risk limits for manual sizing.
                for key in ("original_results", "screen_query", "screen_status", "score_status", "scored_at",
                            "rows", "setups", "scans", "sync", "at", "status"):
                    state[key] = scored[key]
                state["scorecard_inputs"] = scored.get("scorecard_inputs")
                if "setup_shadow" in scored:
                    state["setup_shadow"] = scored["setup_shadow"]
            else:
                levels, series, fundamentals, benchmark, coverage, native = await review_screen(
                    client, cache, owner, settings, stamp, calendar, state, capture)
                await checkpoint("score", run_times={"screen": datetime.now(INDIA).isoformat()})
                phase = "scorecard"
                paper_cycle(state,score_inputs.scoring_settings(settings),stamp,levels,series,fundamentals,benchmark,coverage,calendar,preview=True)
                observed = state.get("original_results", {})
                native_inputs = native | score_inputs.listing_keys(observed)
                score_inputs.record_inputs(state, settings, native_inputs)
                if settings.get("setup_shadow"):
                    from .cloud_score import score_setup_shadow
                    state["setup_shadow"] = score_setup_shadow(
                        levels, series, fundamentals, settings, stamp, benchmark, coverage, calendar, native_inputs,
                    )
                state["screen_symbols"] = sorted(k for k in native if k in state["setups"])
                if (coverage.get("query_missing",0) or coverage["covered"] < coverage["universe"]
                        or coverage["current_candles"] < coverage["patterns"]
                        or any(row["reason"].startswith("Missing ") for row in state["rows"])):
                    state["status"] = "partial"
                scored_at = datetime.now(INDIA).isoformat()
            state["telemetry"] = telemetry.finish()
            await checkpoint("actionables", run_times={"score": scored_at})
            phase = "final actionables"
            from .cloud_score import record_shadow_paper_preview
            record_shadow_paper_preview(state, settings, stamp)
            if screen_review_only(state.get("original_results", {})):
                state["actionables"] = review_only_summary(state["rows"])
            else:
                size_entries(state,settings,stamp,preview=True)
                state["actionables"] = summarize(state["rows"])
            if state["actionables"]["status"] == "partial":
                state["status"] = "partial"
    except Exception as exc:
        from .sync_request import SyncPending
        if isinstance(exc, SyncPending):
            async with sessions() as db:
                await store.lock(db, owner)
                record = await db.get(ActivityLog, request_id)
                current = json.loads(record.details)
                if current.get("token") == token:
                    current.update(status="queued", attempts=max(0, current.get("attempts", 1)-1), error=None)
                    current.pop("token", None)
                    current.pop("lease_until", None)
                    record.details = json.dumps(current)
                    await db.commit()
            return
        log.exception("Bottom Fishing review failed for request %s", request_id)
        if isinstance(exc, httpx.HTTPStatusError):
            reason = f"{exc.request.url.host} returned HTTP {exc.response.status_code}"
        elif isinstance(exc, ValueError):
            reason = str(exc)[:180]
        else:
            reason = type(exc).__name__
        if phase == "final actionables":
            state["actionables"] = {"status": "failed"}
        if "score" in stages and stages == list(store.STAGES) and not state.get("scorecard_inputs"):
            report = state.get("original_results") or job.get("original_results") or {}
            state.setdefault("rows", [])
            score_inputs.record_inputs(state, settings, score_inputs.listing_keys(report),
                                       failure="Missing market evidence after the review stopped")
        state.update(status="failed", error=f"Review stopped during {phase}: {reason}")
    if "score" in stages and stages == list(store.STAGES) and "telemetry" not in state:
        state["telemetry"] = telemetry.finish()
    await checkpoint(finish=True)


async def drain_reviews(sessions):
    async with sessions() as db:
        jobs = [item async for item in store.ready_requests(db, datetime.now(INDIA))]
    for owner, request_id in jobs:
        await execute_review(sessions, owner, request_id)


async def serve_reviews(sessions, wake: asyncio.Event):
    """One wake signal per service lifespan, with database leases across processes."""
    while True:
        try:
            await asyncio.wait_for(wake.wait(), timeout=30)
        except TimeoutError:
            pass
        wake.clear()
        try:
            await drain_reviews(sessions)
        except Exception:
            log.exception("Bottom Fishing manual review sweep failed")
