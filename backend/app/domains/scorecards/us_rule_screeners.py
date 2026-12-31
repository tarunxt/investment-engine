"""Collect one close-dated US capture for all selected OG rule queries."""
import json
from collections import Counter
from datetime import datetime, timezone

import httpx
from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import store
from app.domains.bottom_fishing.query import evaluate, unresolved_fields
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.infrastructure.database.session import get_async_db
from . import csv_scorecard, csv_scorecard_schema as schema, screener_queries
from .og_setup_gate import FIELDS as SETUP_FIELDS, POLICY as SETUP_POLICY
from .og_chart_advice import TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY, eligible_tight_base_channel
from .research import NEW_YORK
from .screener_library import read_us_library, us_router
from .universe import utc
from .us_bottom_screener import REQUEST_HEADERS, current_universe
from .us_market import histories, issuer_packets, recent_window_quality
from .us_rule_metrics import PRICE_LOOKBACKS, channel_metrics, financial_metrics, price_metrics, price_session_gaps, setup_metrics

RESOURCE = "us-og-rule-capture"
SOURCE = "US daily market data and SEC EDGAR"
SESSION_COUNT = 252
UNIVERSE_LIMIT = 500
UNIVERSE_STEPS = (UNIVERSE_LIMIT, 1000, 2000)
CANDIDATE_TARGET = screener_queries.PREFERRED_CANDIDATES


def query_values(raw):
    fields = {screener_queries.US_FIELDS[field]: value / 1_000_000 if measure == "amount" else value
              for field, _, measure in schema.US_INPUTS if (value := raw.get(field)) is not None}
    fields.update({screener_queries.US_FIELDS[field]: raw[field]
                   for field in (*screener_queries.US_CHANNEL_FIELDS, *SETUP_FIELDS.values()) if field in raw})
    return fields


def rule_match(compiled, raw):
    # A verified latest close is required for both passes, including financial-only queries.
    return evaluate(compiled, query_values(raw)) if "current price" in raw else None


def relaxed_matches(scan, query, values, strict, *, channel=False, setup=None):
    needed = CANDIDATE_TARGET - len(strict)
    if needed <= 0:
        return []
    compiled = screener_queries.compile_us_run_query(query, channel, setup)
    card = f"{scan}-scorecard"
    theme = csv_scorecard.THEMES[card]
    weights = csv_scorecard.factors_for(card)[:len(theme.technical_labels)]
    strict_keys = set(strict)

    def rank(key):
        raw = values[key]
        inputs = {}
        for field, _, measure in schema.US_INPUTS:
            value = raw.get(field)
            inputs[field] = value / 100 if measure == "%" and value is not None else value
        if channel:
            inputs.update(csv_scorecard.channel_score_inputs(raw["tight_base_chart"]))
        parts = csv_scorecard.parts_for(card, inputs, csv_scorecard.US_TURNOVER_TARGET)
        scores = csv_scorecard.scores_from_parts(parts)
        return -sum(weight * scores[factor] for factor, _, weight in weights), key

    eligible = (key for key, raw in values.items() if key not in strict_keys and rule_match(compiled, raw) is True)
    return sorted(eligible, key=rank)[:needed]


async def daily_history(owner, listings, cutoff, *, observed_at=None, evidence=None):
    references = {row["identity"]["instrument"]: row["identity"] for row in listings}
    identities = {key: resolve_listing(tuple(key.split(":", 1)), [row])[1] for key, row in references.items()}
    archived = {} if evidence is not None else None
    first_trades = {} if evidence is not None else None
    stats = {}
    schedule, bars = await histories(references, cutoff, SESSION_COUNT, owner=owner, identities=identities,
                                     archive_stats=stats, rule_inputs=True, prior_public=archived, first_trades=first_trades,
                                     verified_roster=references,
                                     **({"observed_at": observed_at} if observed_at is not None else {}))
    if not schedule:
        raise ValueError("The latest completed US market session could not be established.")
    if evidence is not None:
        evidence.update(days=list(schedule), bars=bars, archive=archived, first_trades=first_trades, provider_stats=stats,
                        window_quality={key: recent_window_quality(bars.get(key, {}), schedule) for key in references})
    return schedule, bars


async def collect(owner, listings, cutoff, queries=None, *, evidence=None, relaxed_queries=None, channel=False, setups=(),
                  observed_at=None):
    by_key = {row["identity"]["instrument"]: row for row in listings}
    references = {key: row["identity"] for key, row in by_key.items()}
    ciks = {key: int(row["security_id"].split(":")[1]) for key, row in references.items()
            if row["security_id"].startswith("SEC:") and row["security_id"].split(":")[1].isdigit()}
    schedule, bars = await daily_history(owner, listings, cutoff, observed_at=observed_at, evidence=evidence)
    close = next(reversed(schedule.values()))
    session = next(reversed(schedule))
    def market_metrics(rows):
        prices = price_metrics(rows, schedule)
        return {**prices, **(channel_metrics(rows, schedule) if channel else {}), **setup_metrics(rows, schedule, setups)}

    values = {}
    for key, listing in by_key.items():
        prices = market_metrics(bars.get(key, {}))
        # Nasdaq market cap is independently dated and must belong to the captured period.
        cap = listing.get("cap") if session <= listing.get("as_of", "") <= cutoff.astimezone(NEW_YORK).date().isoformat() else None
        values[key] = {**prices, "market capitalization": cap}
    if evidence is not None:
        evidence["previous"] = {key: market_metrics(rows) for key, rows in evidence["archive"].items()}
    compiled = {scan: screener_queries.compile_us_run_query(query, channel and scan == TIGHT_BASE, scan if scan in setups else None)
                for scan, query in (queries or {}).items()}
    candidates = {key for key, raw in values.items() if "current price" in raw
                  and (not compiled or any(
                      (not (channel and scan == TIGHT_BASE) or eligible_tight_base_channel(raw.get("tight_base_chart")))
                      and (scan not in setups or raw.get(SETUP_FIELDS[scan]) == 1)
                      and rule_match(rule, raw) is not False for scan, rule in compiled.items()))}
    for scan, relaxed_query in (relaxed_queries or {}).items():
        strict = [key for key, raw in values.items() if rule_match(compiled[scan], raw) is True]
        relaxed_rule = screener_queries.compile_us_run_query(relaxed_query, channel and scan == TIGHT_BASE,
                                                            scan if scan in setups else None)
        if len(strict) < CANDIDATE_TARGET:
            candidates.update(key for key, raw in values.items() if rule_match(relaxed_rule, raw) is not False
                              and (scan not in setups or raw.get(SETUP_FIELDS[scan]) == 1))
    if candidates:
        issuers = await issuer_packets([key for key in values if key in candidates], cutoff, facts=True, expected_ciks=ciks)
        for key, issuer in issuers.items():
            values[key].update(financial_metrics(issuer, cutoff, values[key]["market capitalization"]))
    return close, values


def rule_missing_inputs(compiled, raw):
    if "current price" not in raw:
        return ["current price"]
    return sorted(field.replace("_", " ") for field in unresolved_fields(compiled, query_values(raw)))


def listing_coverage(key, raw, compiled, fields, evidence):
    days = evidence.get("days", [])
    rows = evidence.get("bars", {}).get(key, {})
    absent, iex_volume = price_session_gaps(rows, days, fields)
    start = evidence.get("first_trades", {}).get(key)
    required = max((PRICE_LOOKBACKS.get(field, 0) for field in fields), default=0)
    history_wait = {}
    if start in days:
        completed = sum(day >= start for day in days)
        if completed < required:
            absent = [day for day in absent if day >= start]
            history_wait = {"history_wait": {"first_trade": start, "completed": completed, "required": required}}
    restored, filled = [], []
    if key in evidence.get("previous", {}):
        before = {field: value for field, value in raw.items() if field not in PRICE_LOOKBACKS}
        before.update(evidence["previous"][key])
        prior_gaps = [field for field in rule_missing_inputs(compiled, before) if field in PRICE_LOOKBACKS]
        restored = [field for field in prior_gaps if raw.get(field) is not None]
        archive = evidence["archive"][key]
        repaired, _ = price_session_gaps(archive, days, restored)
        filled = [day for day in repaired if day in rows]
    if fields or restored:
        return {
            "listing": key, "missing_fields": fields, "missing_sessions": absent, "iex_volume": iex_volume,
            "source": rows.get(days[-1], {}).get("feed") if days else None,
            "restored_fields": restored, "backfilled_sessions": filled,
            **history_wait,
        }
    return None


def capture(query, listings, values, close, now, missing_venues, evidence=None, *, scan=None, relaxed_query=None,
            channel=False, setup=None, previous_coverage=None):
    from .screener_parameters import display_value, metric_columns, receipt
    from .csv_import_format import normalize

    compiled = screener_queries.compile_us_run_query(query, channel, setup)
    by_key = {security["identity"]["instrument"]: security for security in listings}
    strict_results = {key: rule_match(compiled, values[key]) for key in by_key}
    strict = [key for key, match in strict_results.items() if match is True]
    use_relaxed = relaxed_query is not None and len(strict) < CANDIDATE_TARGET
    relaxed = relaxed_matches(scan, relaxed_query, values, strict, channel=channel, setup=setup) if use_relaxed else []
    if use_relaxed:
        compiled = screener_queries.compile_us_run_query(f"({query}) OR ({relaxed_query})", channel, setup)
    rows, counts, coverage = [], Counter(), []
    # Review-only: verified liquid charts that fail both numerical branches.
    # They are never included in rows/CSV or the Stage 2 merge.
    watchlist = []
    watch_floor = (screener_queries.compile_us_query(
        screener_queries.guarded_relaxed_query(scan, "Current price > 0", "us"))
        if setup else None)
    undecided = history_ineligible = 0
    metrics = schema.US_INPUTS
    columns = metric_columns("us")
    for key in by_key:
        raw = values[key]
        matched = rule_match(compiled, raw) if use_relaxed else strict_results[key]
        fields = rule_missing_inputs(compiled, raw) if matched is None else []
        if (watch_floor is not None and matched is False and raw.get(SETUP_FIELDS[setup]) == 1
                and (not channel or eligible_tight_base_channel(raw.get("tight_base_chart")))
                and rule_match(watch_floor, raw) is True):
            watchlist.append(key)
        item = (previous_coverage or {}).get(key)
        if evidence is not None and (item is None or key in evidence.get("bars", {})):
            item = listing_coverage(key, raw, compiled, fields, evidence)
        elif item and fields not in (item["missing_fields"], (item.get("history_wait") or {}).get("fields")):
            # A retry can change which strict or relaxed branch is applicable.
            # Old gaps cannot explain the current result for an untouched listing.
            item = {name: value for name, value in item.items() if name != "history_wait"}
            item.update(missing_fields=fields, missing_sessions=[], iex_volume=False)
            if not fields and not item["restored_fields"]:
                item = None
        if matched is None:
            waiting = item and item.get("history_wait")
            # A verified first trade and a complete post-listing series distinguish age from a feed gap.
            if (waiting and not item["missing_sessions"] and not item["iex_volume"]
                    and all(PRICE_LOOKBACKS.get(field, 0) > waiting["completed"] for field in fields)
                    and evaluate(compiled, query_values(raw),
                                 ineligible_fields={screener_queries.US_FIELDS[field] for field in fields}) is False):
                waiting["fields"] = fields
                item["missing_fields"] = []
                history_ineligible += 1
            else:
                counts.update(fields)
                undecided += 1
        if item:
            coverage.append(item)
    for tier, keys in (("strict", strict), ("relaxed", relaxed)):
        for key in keys:
            security = by_key[key]
            cells = [normalize(display_value(values[key].get(field), measure, "us"), column, "us")
                     for (field, _, measure), column in zip(metrics, columns, strict=True)]
            listing = {"exchange": security["venue"], "symbol": security["symbol"], "name": security["name"],
                       "identity": security["identity"], "csv": receipt(len(rows) + 2, close, key, cells),
                       "match_tier": tier}
            if channel:
                listing["tight_base_chart"] = {**values[key]["tight_base_chart"], "listing": key}
            if setup:
                listing["setup_chart"] = {**values[key][f"{setup}_chart"], "listing": key}
            rows.append(listing)
    fully_missing = all("current price" not in values[listing["identity"]["instrument"]] for listing in listings)
    status = "failed" if fully_missing else "partial" if undecided or missing_venues else "completed"
    error = "US daily price evidence is unavailable for all listings." if fully_missing else None
    if not error and (undecided or missing_venues):
        inputs = ", ".join(f"{key} ({value})" for key, value in counts.most_common())
        venues = ", ".join(sorted(missing_venues))
        error = " · ".join(part for part in (f"Missing inputs: {inputs}" if inputs else "",
                                             f"Unavailable venues: {venues}" if venues else "") if part)
        if undecided and not counts:
            error = " · ".join(filter(None, (error, f"Rule could not be evaluated for {undecided} listings.")))
    selection = screener_queries.selection_summary(len(strict), len(relaxed),
                 screener_queries.applied_us_query(relaxed_query, channel, setup) if relaxed_query else None,
                 watchlist)
    return {"status": status, "query": screener_queries.applied_us_query(query, channel, setup),
            "error": error, "rows": rows, "total": len(rows),
            "universe_size": len(listings), "missing_counts": dict(counts), "market_as_of": close,
            "unassessed_listings": undecided, "history_ineligible_listings": history_ineligible, "listing_coverage": coverage,
            **({"selection": selection} if relaxed_query is not None or setup else {}),
            **({"tight_base_policy": TIGHT_BASE_CHANNEL_POLICY} if channel else {}),
            **({"setup_policy": SETUP_POLICY, "setup_coverage": dict(Counter(
                raw.get(f"{setup}_chart", {}).get("status", "Unverified") for raw in values.values()))} if setup else {}),
            "csv": {"source": SOURCE, "columns": columns, "data_as_of": close, "uploaded_at": now.isoformat()}}


async def read_universe(now, *, limit=UNIVERSE_LIMIT, refresh_venues=(), receipt=None, retained_only=False):
    async with redis_client() as cache, httpx.AsyncClient(timeout=7, headers=REQUEST_HEADERS) as client:
        kwargs = {"refresh_venues": refresh_venues} if refresh_venues else {}
        if retained_only:
            kwargs["retained_only"] = True
        from .us_market_sessions import completed_sessions

        days, _ = completed_sessions(now, 1)
        return await current_universe(client, cache, now.astimezone(NEW_YORK).date(), limit=limit,
                                      earliest=days[-1], cutoff=now,
                                      receipt=receipt if receipt is not None else {}, **kwargs)


async def execute(owner, queries, *, relaxed_queries=None, tight_base_policy=None, setup_policy=None):
    now = datetime.now(timezone.utc)
    directory_receipt = {}
    listings, missing_venues = await read_universe(now, receipt=directory_receipt)
    evidence = {}
    relaxed_queries = relaxed_queries or {}
    channel = tight_base_policy == TIGHT_BASE_CHANNEL_POLICY and TIGHT_BASE in queries
    setups = tuple(scan for scan in queries if scan in SETUP_FIELDS) if setup_policy == SETUP_POLICY else ()
    close, values = await collect(owner, listings, now, queries, evidence=evidence, relaxed_queries=relaxed_queries,
                                  channel=channel, setups=setups)
    results = {scan: capture(query, listings, values, close, now, missing_venues, evidence,
                             scan=scan, relaxed_query=relaxed_queries.get(scan), channel=channel and scan == TIGHT_BASE,
                             setup=scan if scan in setups else None)
               for scan, query in queries.items()}
    return {"status": "failed" if all(result["status"] == "failed" for result in results.values()) else "completed",
            "market_as_of": close, "report": {"scans": results}, "directory_provenance": directory_receipt}


def stage_output(row, data, captured):
    active = data["status"] in ("queued", "running")
    return dict(id=row.id, status=data["status"] if active else captured.get("status", data["status"]),
                count=captured.get("total"), market_as_of=data.get("market_as_of"),
                error=None if active else captured.get("error") or data.get("error"),
                started_at=data.get("started_at") or utc(row.created_at).isoformat(),
                finished_at=data.get("finished_at"), last_run_at=data.get("finished_at"),
                parameters=len(schema.US_INPUTS), native_capture=bool(captured or (data["status"] == "failed" and data.get("error"))) and not active,
                **({key: captured[key] for key in ("selection", "unassessed_listings", "universe_size")
                    if key in captured} if not active else {}),
                **({"price_recovery": data["recovery"]} if data.get("recovery") else {}),
                **({"directory_provenance": data["directory_provenance"]} if data.get("directory_provenance") else {}))


def refresh_status(row):
    if row is None:
        return None
    data = json.loads(row.details)
    scans = (data.get("report") or {}).get("scans", {})
    outputs = {scan: stage_output(row, data, scans.get(scan, {})) for scan in data.get("us_rule_queries", {})}
    return {"id": row.id, "status": data["status"], "error": data.get("error"),
            "scans": {scan: output["status"] for scan, output in outputs.items()},
            "outputs": outputs if scans or data.get("recovery") else {}}


@us_router.get("/capture-refresh")
async def read_refresh(db=Depends(get_async_db), user=Depends(get_current_user)):
    from .screener_runs import latest_run

    return refresh_status(await latest_run(db, user.id, RESOURCE))


@us_router.post("/capture-refresh", status_code=202)
async def queue_refresh(request: Request, db=Depends(get_async_db), user=Depends(get_current_user)):
    from .screener_runs import FINISHED, PENDING, latest_run

    await store.lock(db, user.id)
    previous = await latest_run(db, user.id, RESOURCE)
    if previous and previous.action != FINISHED:
        return refresh_status(previous)
    _, library = await read_us_library(db, user.id)
    queries, relaxed = {}, {}
    for scan in screener_queries.NAMES:
        if scan in library["assigned"]["og"]:
            config = await screener_queries.configuration(db, user.id, scan, "us")
            queries[scan] = config["query"]
            if config.get("relaxed_query"):
                relaxed[scan] = config["relaxed_query"]
    if not queries:
        raise HTTPException(409, "Add a US rule screener to OG Strategy before refreshing.")
    row = ActivityLog(user_id=user.id, action=PENDING, resource_type=RESOURCE,
                      details=json.dumps({"market": "us", "status": "queued", "decision_at": datetime.now(timezone.utc).isoformat(),
                                          **screener_queries.us_run_queries(queries, relaxed)}))
    db.add(row)
    await db.flush()
    result = refresh_status(row)
    await db.commit()
    request.app.state.screener_wake.set()
    return result


@us_router.get("/capture/{scan}")
async def saved_capture(scan: screener_queries.ScanId, record: int | None = Query(None, gt=0),
                        db=Depends(get_async_db), user=Depends(get_current_user)):
    from .screener_runs import FINISHED
    from .screener_parameters import display_value

    filters = [ActivityLog.user_id == user.id, ActivityLog.resource_type == RESOURCE, ActivityLog.action == FINISHED]
    if record is not None:
        filters.append(ActivityLog.id == record)
    entries = await db.scalars(select(ActivityLog).where(*filters).order_by(ActivityLog.id.desc()).limit(25))
    history = []
    for entry in entries:
        data = json.loads(entry.details)
        if not (result := (data.get("report") or {}).get("scans", {}).get(scan)):
            # An explicitly selected failed capture must never display an older
            # successful result, nor present its missing count as zero.
            if record is not None and data.get("status") == "failed" and scan in data.get("us_rule_queries", {}):
                return {"id": entry.id, "failure": True, "error": data.get("error"),
                        "market_as_of": data.get("market_as_of"), "started_at": data.get("started_at"),
                        "finished_at": data.get("finished_at"), "directory_provenance": data.get("directory_provenance")}
            continue
        history.append({"id": entry.id, "status": result["status"], "market_as_of": result["market_as_of"],
                        "count": result["total"]})
        if len(history) == 1:
            selected = (entry, data, result)
    if not history:
        return None
    entry, data, result = selected
    rows = []
    for item in result["rows"]:
        row = item["csv"]
        rows.append({"line": row["line"], "cells": [item["name"], item["symbol"], item["exchange"], row["as_of"],
                                *(display_value(value, field[2], "us")
                                  for field, value in zip(schema.US_INPUTS, row["values"], strict=True))],
                     "listing": item["identity"]["instrument"],
                     **({"match_tier": item["match_tier"]} if "match_tier" in item else {}),
                     **({"setup_chart": item["setup_chart"]} if "setup_chart" in item else {})})
    return {"id": entry.id, "filename": f"us-{scan}-{result['market_as_of'][:10]}.csv",
            "source": SOURCE, "data_as_of": result["market_as_of"], "uploaded_at": data["finished_at"],
            "records": result["total"], "valid": result["total"], "parameters": len(schema.US_INPUTS),
            "columns": list(schema.US_CSV_HEADERS), "rows": rows, "name_column": 0, "warnings": [],
            "universe_size": result["universe_size"], "query": result["query"], "error": result["error"],
            **({"selection": result["selection"]} if "selection" in result else {}),
            **({key: result[key] for key in ("setup_policy", "setup_coverage") if key in result}),
            "unassessed_listings": result.get("unassessed_listings"),
            "history_ineligible_listings": result.get("history_ineligible_listings"),
            "listing_coverage": result.get("listing_coverage"),
            "price_history_checks": data.get("price_history_checks", []),
            **({"directory_provenance": data["directory_provenance"]} if data.get("directory_provenance") else {}),
            "started_at": data.get("started_at"), "finished_at": data["finished_at"], "history": history}
