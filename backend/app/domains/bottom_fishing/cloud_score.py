"""Run the scorecard with the same discoveries and closed candles as its screen."""
import asyncio
from copy import deepcopy
from datetime import datetime

import httpx

from . import market, score_inputs
from .issuer import issuer_url
from .strategy import FINANCIAL_FACTORS, fundamental_factors, clamp
from .engine import paper_cycle, roll, size_entries
from .discovery import Discovery, at_close, passed, proximity, undecided


def first_setup(pattern, bars, cutoff):
    for bar in bars:
        if (bar["end"][:10] == cutoff[:10] and bar["end"] <= cutoff
                and bar["close"] >= pattern["low"] and at_close(pattern, bar["close"])):
            return dict(pattern, discovery=bar["close"], discovered=bar["end"], setup_method_version=2)
    return None


def score_setup_shadow(levels, series, facts, settings, stamp, benchmark, coverage, calendar,
                       native, *, observations=None, minimum=5, setups=None):
    shadow = roll({}, stamp)
    cutoff = stamp.isoformat()
    shadow["setups"] = (setups if setups is not None else
                         {key: setup for key, level in levels.items()
                          if (setup := first_setup(level, series.get(key, []), cutoff))})
    paper_cycle(shadow, score_inputs.scoring_settings(settings), stamp, levels, series, facts,
                benchmark, coverage, calendar, preview=True)
    score_inputs.record_inputs(shadow, settings, native, observations=observations, minimum=minimum)
    return {"version": 2, "rows": shadow["rows"], "coverage": shadow["scorecard_inputs"]}


def record_shadow_paper_preview(state, settings, stamp):
    shadow = state.get("setup_shadow")
    if not shadow:
        return
    from .actionables import summarize
    rows = deepcopy(shadow["rows"])
    # Sizing reads these frozen reservations and mutates only the copied rows in preview mode.
    trial = {**state, "rows": rows}
    size_entries(trial, settings, stamp, preview=True)
    shadow["paper_preview"] = {**summarize(rows), "rows": [
        {key: row[key] for key in ("symbol", "score", "reason", "qty") if key in row} for row in rows
    ]}


async def finish_screen(client, cache, guard, instruments, settings, stamp, calendar, report, previous, *,
                        screen_only=False, cached_financials=False, closing_inputs=None):
    rules = Discovery.model_validate(settings.get("discovery", {}))
    cutoff = stamp.isoformat()
    replay = closing_inputs.replay if closing_inputs else {}
    replay_at = datetime.fromisoformat(replay["finished_at"]) if replay else None
    observations = {row["exchange"] + ":" + row["symbol"]: row for row in report["rows"]}
    native = set(observations)
    plan = settings.get("score_inputs")
    if plan:
        for key in plan["sources"]:
            if key.startswith("NSE:"):
                row = observations.setdefault(key, dict(exchange="NSE", symbol=key[4:]))
                identities = set(plan.get("identities", {}).get(key, []))
                if row.get("isin"):
                    identities.add(row["isin"])
                if len(identities) == 1:
                    row["isin"] = next(iter(identities))
                elif identities:
                    row.update(identity_matches=False, evidence_reason="identity_mismatch")
    rows = {key: row for key, row in observations.items() if key.startswith("NSE:")
            and row.get("evidence_reason") != "identity_mismatch"}
    allowed = score_inputs.apply_candidates(settings, native, rows)
    state = roll({}, stamp)
    setup_version = settings.get("setup_method_version", 1)
    state["setup_method_version"] = setup_version
    if (previous.get("day") == state["day"] and (previous.get("at") or "") <= cutoff
            and previous.get("setup_method_version", 1) == setup_version
            and (previous.get("discovery") or Discovery().model_dump()) == rules.model_dump()):
        state["setups"] = {k: dict(v) for k, v in previous.get("setups", {}).items() if k in allowed and v.get("isin")
                           and instruments.get(k) == "NSE_EQ|" + v["isin"]}
    levels, benchmark, series = {}, None, {}
    coverage = {"universe": 0, "covered": 0}
    errors = [report["error"]] if report.get("error") else []
    if rows:
        try:
            async with asyncio.timeout(65):
                options = {"durable": True} if report.get("manifest_revision") else {}
                if closing_inputs:
                    options["closing_inputs"] = closing_inputs
                levels, benchmark, coverage = await market.daily(
                    client, cache, stamp, list(rows.values()), discovery=rules.model_dump(), **options,
                )
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError) as exc:
            errors.append(f"Daily history unavailable ({type(exc).__name__}).")

    # The configurable universe filter may be optional, but an issuer mismatch never is.
    for key in list(state["setups"]):
        if rows[key].get("identity_matches") is False:
            del state["setups"][key]

    gate = asyncio.Semaphore(4)

    async def get_bars(key):
        if rows.get(key, {}).get("identity_matches") is False:
            return
        try:
            async with gate:
                options = {"replay_at": replay_at} if replay else {}
                bars = await market.candles(client, instruments[key], stamp, guard, **options)
        except (httpx.HTTPError, KeyError, ValueError):
            return
        if bars and bars[-1]["end"] == cutoff:
            series[key] = bars
            row = rows.get(key)
            if row and "low" in row:
                close = bars[-1]["close"]
                row.update(close=close, proximity=proximity(dict(row, close_formula=rules.formulas["proximity"]), close))

    prior = max((day for day in calendar if day < stamp.date().isoformat()), default=None)
    if rows and market.BENCH in instruments:
        # Reserve benchmark evidence before the fan-out to individual listings.
        await get_bars(market.BENCH)
        if benchmark is None and prior and not replay:
            try:
                benchmark = await market.previous_session_close(client, cache, guard, instruments[market.BENCH], prior)
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                coverage["benchmark_close_error"] = type(exc).__name__

    prioritized = sorted((k for k, row in rows.items() if k in state["setups"] or "low" in row and (passed(row, rules.minimum) or undecided(row, rules.minimum))),
                         key=lambda k: (k not in state["setups"], k not in levels))
    try:
        async with asyncio.timeout(25):
            await asyncio.gather(*(get_bars(k) for k in prioritized))
    except TimeoutError:
        errors.append("Some discovery candles were unavailable before the deadline.")

    retry = [k for k in prioritized if k not in series and (k in levels or k in state["setups"])]
    if retry:
        try:
            async with asyncio.timeout(8):
                await asyncio.gather(*(get_bars(k) for k in retry))
        except TimeoutError:
            pass

    qualified = {k for k, row in rows.items() if row.get("identity_matches") is not False and passed(row, rules.minimum)}
    for row in report["rows"]:
        row["qualified"] = row.get("identity_matches") is not False and passed(row, rules.minimum)
    report["minimum"] = rules.minimum
    report["discovery_undecided"] = sum(undecided(row, rules.minimum) for row in report["rows"] if row.get("identity_matches") is not False)
    if report.get("query_coverage"):
        gaps = {row["symbol"] for row in report["rows"]
                if undecided(row, rules.minimum) or row.get("identity_matches") is False}
        eligible_count = sum(row.get("qualified") is True and row["symbol"] not in gaps for row in report["rows"])
        report["discovery_undecided"] = len(gaps)
        report["discovery_coverage"] = dict(
            qualified=eligible_count, rejected=len(report["rows"]) - eligible_count - len(gaps), unresolved=len(gaps),
        )
    if errors:
        report["error"] = " ".join(errors)
    screen_partial = not report["complete"] or bool(report["discovery_undecided"]) or bool(report.get("error"))
    if screen_only:
        status = "partial" if screen_partial else "completed"
        return dict(original_results=report, market_as_of=cutoff, screen_status=status, status=status,
                    screen_query=dict(text=settings["screen_query"], latest_results=settings.get("latest_results", False)))
    qualified.intersection_update(allowed)
    reconstructed = {}
    if setup_version == 2 or settings.get("setup_shadow"):
        for key in prioritized:
            if key in allowed and key in levels and key in series:
                if setup := first_setup(levels[key], series[key], cutoff):
                    reconstructed[key] = setup
        if setup_version == 2:
            for key, item in reconstructed.items():
                state["setups"].setdefault(key, item)
    selected = {k: levels[k] for k in qualified if k in levels}
    from app.domains.scorecards.bottom_work import publish_progress

    rejected = []
    for key, row in rows.items():
        # Keep only rows that are a verified rejection even with every possible price observation.
        possible = {**row, "proximity": None}
        if (key in allowed and row.get("identity_matches") is True and "low" in row
                and key not in state["setups"] and key not in reconstructed
                and not passed(possible, rules.minimum) and not undecided(possible, rules.minimum)):
            rejected.append({"listing": key, "setup_state": "no_setup", "score": None,
                             "reason_code": "no_qualifying_setup",
                             "output": {"Reason": "No qualifying support setup"}})
    await publish_progress(rejected)
    # A selected listing with a viable daily pattern still needs its closed candle
    # before the final discovery filter can decide. Keep it visible without qualifying it.
    awaiting_candle = {key for key in allowed if key in levels and key not in series and (key in qualified or undecided(rows[key], rules.minimum))}
    candidates = qualified | set(state["setups"])
    effective_settings = score_inputs.scoring_settings(settings)
    weights = effective_settings["weights"]
    facts = {}
    facts_cutoff = settings.get("facts_cutoff")
    if isinstance(facts_cutoff, str):
        facts_cutoff = datetime.fromisoformat(facts_cutoff)
    if not facts_cutoff and previous.get("market_as_of") == cutoff:
        for row in previous.get("rows", []):
            key = row["symbol"]
            isin = previous.get("setups", {}).get(key, {}).get("isin")
            if (isin and instruments.get(key) == "NSE_EQ|" + isin and row.get("financials")
                    and not fundamental_factors(row["financials"], weights)[1]):
                facts[key] = row["financials"]

    from app.domains.scorecards.csv_evidence import bottom_facts as imported_bottom, merge_bottom_facts

    csv_inputs = settings.get("csv_facts") or settings.get("score_inputs") or {}
    csv_stocks, csv_refs = csv_inputs.get("csv_stocks", {}), csv_inputs.get("csv_refs", {})
    imported = {key: values for key in candidates if key in csv_stocks
                and (values := imported_bottom(csv_stocks[key], csv_refs, facts_cutoff or stamp, "india", weights))}
    for key, observations in imported.items():
        merged = merge_bottom_facts(observations, facts.get(key, {}), weights)
        if not fundamental_factors(merged, weights)[1]:
            facts[key] = merged

    async def get_facts(key, *, shadow_only=False):
        try:
            async with gate:
                options = {"cached_only": True} if cached_financials or shadow_only else {}
                if isin := (levels.get(key) or state["setups"].get(key) or rows.get(key) or {}).get("isin"):
                    options["isin"] = isin
                if facts_cutoff:
                    options["cutoff"] = facts_cutoff
                fallback = await market.facts(client, cache, key, **options)
                facts[key] = merge_bottom_facts(imported.get(key), fallback, weights)
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            coverage.setdefault("fundamental_errors", {})[key] = type(exc).__name__
            if key in imported:
                facts[key] = merge_bottom_facts(imported[key], {}, weights)

    if candidates and "bottom" in effective_settings["inputs"] and any(weights[k] for k in FINANCIAL_FACTORS):
        try:
            async with asyncio.timeout(35):
                await asyncio.gather(*(get_facts(k) for k in sorted(candidates) if k not in facts and k in series))
        except TimeoutError:
            for key in candidates:
                if key not in facts:
                    facts[key] = merge_bottom_facts(imported.get(key),
                                                    {"source": issuer_url(key), "error": "Financial lookup exceeded the scorecard deadline"}, weights)

    if setup_version == 1 and settings.get("setup_shadow") and any(weights[k] for k in FINANCIAL_FACTORS):
        shadow_only = sorted(key for key in reconstructed.keys() - candidates if key not in facts)
        try:
            async with asyncio.timeout(3):
                await asyncio.gather(*(get_facts(key, shadow_only=True) for key in shadow_only))
        except TimeoutError:
            pass

    if candidates and market.BENCH not in series and market.BENCH in instruments:
        await get_bars(market.BENCH)
    coverage.update(benchmark_previous_close=benchmark, benchmark_current_candle=market.BENCH in series)
    coverage.update(patterns=len(selected), current_candles=sum(k in series for k in selected))
    paper_cycle(state, effective_settings, stamp, selected, series, facts, benchmark, coverage, calendar, preview=True)
    if "bottom" in effective_settings["inputs"]:
        for key in sorted((qualified | awaiting_candle) - {r["symbol"] for r in state["rows"]}):
            state["rows"].append(dict(symbol=key, sources=["bottom"], reason="Missing current closed candle" if key not in series else "Missing verified support levels"))
    for row in state["rows"]:
        if row["reason"] != "Missing current closed candle":
            continue
        key = row["symbol"]
        factors, _ = fundamental_factors(facts.get(key), weights)
        pattern = state["setups"].get(key) or levels.get(key)
        if pattern and "bounce" in pattern:
            factors["bounce"] = pattern["bounce"]
            if "discovery" in pattern:
                factors["proximity"] = 1-(pattern["discovery"]-pattern["low"])/(.15*pattern["width"])
        row["points"] = {field:round(clamp(value)*effective_settings["weights"][field], 4)
                         for field,value in factors.items()}
    score_inputs.record_inputs(state, settings, native, observations=observations, minimum=rules.minimum)
    incomplete = bool(state["scorecard_inputs"]["missing"])
    if setup_version == 1 and settings.get("setup_shadow"):
        state["setup_shadow"] = score_setup_shadow(
            selected, series, facts, settings, stamp, benchmark, coverage, calendar, native,
            observations=observations, minimum=rules.minimum, setups=reconstructed,
        )
    state.update(discovery=rules.model_dump(), market_as_of=cutoff, original_results=report, sync=dict(at=cutoff, **coverage),
                 screen_query=dict(text=settings["screen_query"], latest_results=settings.get("latest_results", False)),
                 screen_status="partial" if screen_partial else "completed",
                 score_status="partial" if incomplete else "completed", scored_at=datetime.now(market.INDIA).isoformat(),
                 status="partial" if screen_partial or incomplete else "completed")
    return state
