"""Execute the selected manual tiles, pinning saved prerequisites to their market candle."""
from copy import deepcopy
from datetime import datetime
import os

import httpx

from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.scorecards import bottom_metrics
from . import closing_edition, market, score_inputs, store
from .actionables import review_only_summary, screen_review_only, summarize
from .cloud_score import finish_screen, record_shadow_paper_preview, score_setup_shadow
from .cloud_screen import scan
from .engine import paper_cycle, roll, size_entries
from .review import ManualReviewQuoteGuard, candle_cutoff, sync_kite_portfolio
from .worker import collect_evidence, prepared_market


async def saved_input(sessions, owner, version, stage):
    field = "original_results" if stage == "screen" else "rows"
    candidates = []
    async with sessions() as db:
        for action in (store.STAGE_OUTPUT + stage, store.LIVE, store.REVIEW):
            _, output = await store.latest(db, owner, action, {})
            state = output.get("state", {})
            if output.get("version") == version and field in state and state.get("market_as_of") and state.get("status") in ("partial", "completed"):
                candidates.append((state["market_as_of"], output.get("finished_at") or "", state))
    if not candidates:
        raise ValueError(f"No saved {stage} output for these settings. Select that tile and run again.")
    return max(candidates, key=lambda item:item[:2])[2]


async def run_selected(sessions, owner, job, settings, portfolio, now, begin, save, *, sync=None):
    stages = job["stages"]
    if "sync" in stages:
        await begin("sync")
        kite = job.get("kite_sync") or await (sync() if sync else sync_kite_portfolio(owner))
        await save("sync", {"kite_sync":kite, "status":"completed"})

    if "screen" in stages and "score" not in stages and settings.get("screen_query"):
        async with sessions() as db:
            closed, _ = await closing_edition.shared_state(db, owner, settings)
        if closed is not None:
            await begin("screen")
            await save("screen", closed)
            stages = [stage for stage in stages if stage != "screen"]

    scored = None
    if "screen" in stages or "score" in stages:
        await begin("screen" if "screen" in stages else "score")
        async with redis_client() as cache, httpx.AsyncClient(
                timeout=12, follow_redirects=False, event_hooks=bottom_metrics.http_hooks()) as client:
            stamp, calendar = candle_cutoff(now, await market.calendar(client, cache, now, sessions=sessions))
            market_at = stamp.isoformat()
            previous = roll(deepcopy(portfolio), stamp)
            if "screen" in stages:
                if settings.get("screen_query"):
                    async with sessions() as db:
                        _, export = await store.closing_input(db, owner, settings, stamp, calendar)
                        screen_settings = {**settings, "closing_export": export}
                        closing = closing_edition.at_close(stamp, calendar)
                        edition = await closing_edition.read_with_review(db, settings, stamp) if closing and not export else None
                        prior = await store.screen_progress(db, owner, screen_settings, stamp) if not closing else None
                    screen = await scan(client, cache, owner, screen_settings, stamp, calendar, previous,
                                        screen_only=True, background_display=True, progress=prior, edition=edition)
                else:
                    levels, benchmark, coverage = await prepared_market(client,cache,stamp,settings.get("discovery"))
                    rows = [dict(exchange="NSE",symbol=k.split(":")[-1]) for k in levels]
                    complete = coverage["covered"] >= coverage["universe"]
                    status = "completed" if complete else "partial"
                    screen = dict(market_as_of=market_at, status=status, screen_status=status,
                                  original_results=dict(rows=rows,total=len(rows),at=now.isoformat(),complete=complete),
                                  levels=levels, benchmark=benchmark, coverage=coverage)
                await save("screen",screen)
            else:
                screen = await saved_input(sessions,owner,job["version"],"screen")
            if "score" in stages:
                await begin("score")
                report = screen["original_results"]
                try:
                    if screen["market_as_of"] != market_at:
                        raise ValueError("The saved screen is from an earlier market candle. Include the screen tile to refresh it.")
                    guard = ManualReviewQuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-review", [])
                    if "levels" in screen and not (settings.get("score_inputs") or {}).get("csv_stocks"):
                        levels, coverage = screen["levels"], screen["coverage"]
                        series, facts = await collect_evidence(client,cache,guard,stamp,levels,previous,coverage)
                        levels = score_inputs.apply_candidates(settings,set(levels),levels)
                        scored = paper_cycle(previous,score_inputs.scoring_settings(settings),stamp,levels,series,facts,
                                             screen["benchmark"],coverage,calendar,preview=True)
                        native = score_inputs.listing_keys(report)
                        score_inputs.record_inputs(scored, settings, native)
                        if settings.get("setup_shadow"):
                            scored["setup_shadow"] = score_setup_shadow(
                                levels, series, facts, settings, stamp, screen["benchmark"], coverage, calendar, native,
                            )
                        scored.update(market_as_of=market_at, original_results=report)
                        scored["score_status"] = "partial" if scored["scorecard_inputs"]["missing"] else "completed"
                        scored["status"] = scored["score_status"]
                    else:
                        master = await market.technical_instruments(client)
                        instruments = {key:key[:3]+"_EQ|"+item["isin"] for key,item in master.items() if item.get("isin")}
                        scored = await finish_screen(client, cache, guard, instruments, settings, stamp, calendar,
                                                     deepcopy(report), previous,
                                                     **({"cached_financials": True} if closing_edition.at_close(stamp, calendar) else {}))
                except Exception:
                    receipt = dict(rows=[], status="failed", score_status="failed", market_as_of=market_at,
                                   original_results=report, error="Missing current evidence for the selected scorecard inputs")
                    score_inputs.record_inputs(receipt, settings, score_inputs.listing_keys(report), failure=receipt["error"])
                    await save("score", receipt)
                    raise
                scored["scored_at"] = datetime.now(now.tzinfo).isoformat()
                await save("score",scored)

    if "actionables" in stages:
        await begin("actionables")
        source = scored if scored is not None else await saved_input(sessions,owner,job["version"],"score")
        stamp = datetime.fromisoformat(source["market_as_of"])
        state = {**roll(deepcopy(portfolio),stamp), **{k:deepcopy(source[k]) for k in
                 ("rows","setups","scans","at","market_as_of","scored_at","scorecard_inputs","setup_shadow","original_results") if k in source}}
        # Legacy reviews store rows after sizing. Re-evaluate eligible entries against the current reservations.
        for row in state["rows"]:
            if row["reason"] in ("Proposed buy","Already held or attempted today","Cash or planned-risk limit"):
                row["reason"] = "Qualified"
                row.pop("qty",None)
                row.pop("sizing",None)
        record_shadow_paper_preview(state, settings, stamp)
        if screen_review_only(source.get("original_results", {})):
            state["actionables"] = review_only_summary(state["rows"])
        else:
            size_entries(state,settings,stamp,preview=True)
            state["actionables"] = summarize(state["rows"])
        state["status"] = state["actionables"]["status"]
        await save("actionables",state)
