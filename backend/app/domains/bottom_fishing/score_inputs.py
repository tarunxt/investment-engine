"""Resolve the inputs for the Bottom Fishing scorecard without changing its Stage 2 output."""
from app.domains.scorecards.universe import digest
from .discovery import passed, undecided


MISSING_REASONS = {
    "identity_mismatch": "Missing verified evidence for the frozen instrument identity",
    "unverified_identity": "Missing verified instrument identity",
    "missing_corporate_actions": "Missing verified corporate-action history",
    "missing_daily_history": "Missing verified daily price history",
}


def listing_keys(report):
    return {f"{row.get('exchange', 'NSE')}:{row['symbol']}" for row in report.get("rows", []) if row.get("symbol")}


async def plan(db, owner, settings):
    from app.domains.scorecards.screener_inputs import selections
    choices, outputs, prefs = await selections(db, owner, "bfs", ["bottom"], live_bottom=True,
                                               frozen_csv_id=(settings.get("csv_import") or {}).get("id"))
    choices, prefs = choices["bottom"], prefs["bottom"]
    from . import store
    from app.domains.scorecards.screener_inputs import preference_key
    version, _ = await store.latest(db, owner, preference_key("bfs", "bottom"), {})
    current = "bottom" not in prefs and (bool(version) or "bottom" in settings.get("inputs", ["bottom"]))
    if current and not prefs and len(choices) == 1 and "bottom" in settings.get("inputs", ["bottom"]):
        return None
    sources, identities, csv_stocks, csv_refs = {}, {}, {}, {}
    for source, ids in choices.items():
        for run_id in ids:
            output = outputs[source].get(run_id, {})
            reference = f"{source}:{run_id}"
            if "csv" in output:
                csv_refs[reference] = {"csv": output["csv"]}
            for row in output.get("rows", []):
                key = row["exchange"] + ":" + row["symbol"]
                refs = sources.setdefault(key, [])
                if source not in refs:
                    refs.append(source)
                if row.get("isin"):
                    identities.setdefault(key, set()).add(row["isin"])
                if "csv" in row:
                    csv_stocks.setdefault(key, {"listing": key, "csv_inputs": {}})["csv_inputs"][reference] = row["csv"]
    return dict(current=current, runs=choices, sources=sources,
                identities={key: sorted(values) for key, values in identities.items()},
                **({"csv_stocks": csv_stocks, "csv_refs": csv_refs} if csv_refs else {}),
                fingerprint=digest([current, choices]))


def apply_candidates(settings, native, levels):
    plan = settings.get("score_inputs")
    if plan is None:
        return levels
    # Only listings eligible under the scorecard's own support criteria progress.
    allowed = set(plan["sources"])
    if plan["current"]:
        allowed.update(native)
    return {key: value for key,value in levels.items() if key in allowed}


def record_inputs(state, settings, native, *, observations=None, minimum=5, failure=None):
    plan = settings.get("score_inputs")
    current = plan["current"] if plan is not None else "bottom" in settings.get("inputs", [])
    selected = plan["sources"] if plan is not None else {}
    candidates = set(selected) | (set(native) if current else set())
    existing = {row["symbol"]: row for row in state["rows"]}
    rows = []
    ordered = [key for key in existing if key in candidates] + sorted(candidates - existing.keys())
    for key in ordered:
        row = existing.get(key)
        if row is None:
            evidence = (observations or {}).get(key, {})
            if not key.startswith("NSE:"):
                outcome, code, reason = "unsupported", "unsupported_venue", "Bottom Fishing support analysis requires a verified NSE listing"
            elif failure:
                outcome, code, reason = "missing", "evidence_acquisition_failed", failure
            elif evidence.get("evidence_reason") in MISSING_REASONS:
                code = evidence["evidence_reason"]
                outcome, reason = "missing", MISSING_REASONS[code]
            elif (evidence.get("identity_matches") is not False and "low" in evidence
                  and not passed(evidence, minimum) and not undecided(evidence, minimum)):
                outcome, code, reason = "no_setup", "no_qualifying_setup", "No qualifying support setup"
            else:
                outcome, code, reason = "missing", "missing_support_evidence", "Missing verified support evidence"
            row = dict(symbol=key, score=None, reason=reason, reason_code=code, setup_state=outcome)
        elif row.get("setup_state") is None:
            row["setup_state"] = ("scored" if row.get("score") is not None else
                                  "no_setup" if row.get("reason") == "Support broken" else "missing")
        row["sources"] = list(dict.fromkeys((["bottom"] if current and key in native else []) + selected.get(key, [])))
        rows.append(row)
    state["rows"] = rows
    counts = {name: sum(row["setup_state"] == name for row in rows)
              for name in ("scored", "no_setup", "missing", "unsupported")}
    state["scorecard_inputs"] = dict(current_bottom=current, runs=plan["runs"] if plan is not None else {},
        candidate_count=len(candidates), evaluated_count=counts["scored"] + counts["no_setup"],
        fingerprint=plan["fingerprint"] if plan is not None else None, **counts)
    if plan and plan.get("csv_refs"):
        state["scorecard_inputs"]["csv_imports"] = [ref["csv"] for ref in plan["csv_refs"].values()]


def scoring_settings(settings):
    # Stage 3's selected sources have already been resolved and intersected with eligible setups.
    return {**settings, "inputs": ["bottom"]} if settings.get("score_inputs") else settings


async def filter_paper(client, cache, guard, settings, stamp, calendar, levels, series, state, coverage):
    from .query_evidence import apply_screen
    plan = settings.get("score_inputs")
    if plan is None:
        native_levels = await apply_screen(client,cache,guard,settings,stamp,calendar,levels,series,state,coverage)
        return native_levels, set(native_levels) | set(state["setups"])
    # Apply the native query independently. Other screeners supply their own verified candidates.
    from .discovery import Discovery
    same_rules = ((state.get("discovery") or Discovery().model_dump())
                  == (settings.get("discovery") or Discovery().model_dump()))
    carried = state["setups"].copy() if same_rules else {}
    native_levels = await apply_screen(client,cache,guard,settings,stamp,calendar,levels,series,state,coverage)
    native = set(native_levels) | set(state["setups"])
    state["setups"] = apply_candidates(settings, native, carried)
    return apply_candidates(settings, native, levels), native
