"""Collect one close-dated US capture for all selected OG rule queries."""
import json
from collections import Counter
from datetime import datetime, timezone

import httpx
from fastapi import Depends, HTTPException, Query
from sqlalchemy import select

from app.domains.auth.dependencies import get_current_user
from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing.query import evaluate, unresolved_fields
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.infrastructure.database.session import get_async_db
from . import csv_scorecard_schema as schema, screener_queries
from .research import NEW_YORK
from .screener_library import us_router
from .us_bottom_screener import REQUEST_HEADERS, current_universe
from .us_market import histories, issuer_packets
from .us_rule_metrics import financial_metrics, price_metrics

RESOURCE = "us-og-rule-capture"
SOURCE = "US daily market data and SEC EDGAR"
SESSION_COUNT = 252


def query_values(raw):
    return {screener_queries.US_FIELDS[field]: value / 1_000_000 if measure == "amount" else value
            for field, _, measure in schema.US_INPUTS if (value := raw.get(field)) is not None}


async def collect(owner, listings, cutoff, queries=None):
    by_key = {row["identity"]["instrument"]: row for row in listings}
    references = {key: row["identity"] for key, row in by_key.items()}
    identities = {key: resolve_listing(tuple(key.split(":", 1)), [row])[1] for key, row in references.items()}
    ciks = {key: int(row["security_id"].split(":")[1]) for key, row in references.items()
            if row["security_id"].startswith("SEC:") and row["security_id"].split(":")[1].isdigit()}
    schedule, bars = await histories(by_key, cutoff, SESSION_COUNT, owner=owner, identities=identities, archive_stats={})
    if not schedule:
        raise ValueError("The latest completed US market session could not be established.")
    close = next(reversed(schedule.values()))
    session = next(reversed(schedule))
    values = {}
    for key, listing in by_key.items():
        prices = price_metrics(bars.get(key, {}), schedule)
        # Nasdaq market cap is independently dated and must belong to the captured period.
        cap = listing.get("cap") if session <= listing.get("as_of", "") <= cutoff.astimezone(NEW_YORK).date().isoformat() else None
        values[key] = {**prices, "market capitalization": cap}
    compiled = [screener_queries.compile_us_query(query) for query in queries.values()] if queries else []
    candidates = [key for key, raw in values.items() if "current price" in raw
                  and (not compiled or any(evaluate(rule, query_values(raw)) is not False for rule in compiled))]
    if candidates:
        issuers = await issuer_packets(candidates, cutoff, facts=True, expected_ciks=ciks)
        for key, issuer in issuers.items():
            values[key].update(financial_metrics(issuer, cutoff, values[key]["market capitalization"]))
    return close, values


def capture(query, listings, values, close, now, missing_venues):
    from .screener_parameters import display_value, metric_columns, receipt
    from .csv_import_format import normalize

    compiled = screener_queries.compile_us_query(query)
    rows, counts = [], Counter()
    metrics = schema.US_INPUTS
    columns = metric_columns("us")
    for security in listings:
        identity = security["identity"]
        key = identity["instrument"]
        raw = values[key]
        searchable = query_values(raw)
        # A listing with no verified latest close cannot enter any fresh scan, even an edited financial-only query.
        if "current price" not in raw:
            counts["current price"] += 1
            continue
        matched = evaluate(compiled, searchable)
        if matched is None:
            counts.update(field.replace("_", " ") for field in unresolved_fields(compiled, searchable))
        if matched is not True:
            continue
        cells = [normalize(display_value(raw.get(field), measure, "us"), column, "us")
                 for (field, _, measure), column in zip(metrics, columns, strict=True)]
        listing = {"exchange": security["venue"], "symbol": security["symbol"], "name": security["name"],
                   "identity": identity, "csv": receipt(len(rows) + 2, close, key, cells)}
        rows.append(listing)
    fully_missing = all("current price" not in values[listing["identity"]["instrument"]] for listing in listings)
    status = "failed" if fully_missing else "partial" if counts or missing_venues else "completed"
    error = "US daily price evidence is unavailable for all listings." if fully_missing else None
    if not error and (counts or missing_venues):
        inputs = ", ".join(f"{key} ({value})" for key, value in counts.most_common())
        venues = ", ".join(sorted(missing_venues))
        error = " · ".join(part for part in (f"Missing inputs: {inputs}" if inputs else "",
                                             f"Unavailable venues: {venues}" if venues else "") if part)
    return {"status": status, "query": query, "error": error, "rows": rows, "total": len(rows),
            "universe_size": len(listings), "missing_counts": dict(counts), "market_as_of": close,
            "csv": {"source": SOURCE, "columns": columns, "data_as_of": close, "uploaded_at": now.isoformat()}}


async def execute(owner, queries):
    now = datetime.now(timezone.utc)
    async with redis_client() as cache, httpx.AsyncClient(timeout=7, headers=REQUEST_HEADERS) as client:
        listings, missing_venues = await current_universe(client, cache, now.astimezone(NEW_YORK).date())
    close, values = await collect(owner, listings, now, queries)
    results = {scan: capture(query, listings, values, close, now, missing_venues)
               for scan, query in queries.items()}
    return {"status": "failed" if all(result["status"] == "failed" for result in results.values()) else "completed",
            "market_as_of": close, "report": {"scans": results}}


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
                     "listing": item["identity"]["instrument"]})
    return {"id": entry.id, "filename": f"us-{scan}-{result['market_as_of'][:10]}.csv",
            "source": SOURCE, "data_as_of": result["market_as_of"], "uploaded_at": data["finished_at"],
            "records": result["total"], "valid": result["total"], "parameters": len(schema.US_INPUTS),
            "columns": list(schema.US_CSV_HEADERS), "rows": rows, "name_column": 0, "warnings": [],
            "universe_size": result["universe_size"], "query": result["query"], "error": result["error"],
            "started_at": data.get("started_at"), "finished_at": data["finished_at"], "history": history}
