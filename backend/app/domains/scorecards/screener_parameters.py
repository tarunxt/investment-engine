"""Build the 33-input evidence table for a frozen Stage 1 and Stage 2 roster."""
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from . import csv_scorecard_schema as schema
from .csv_import_format import columns_for, normalize, timestamp
from .screener_library import BUILTINS, CSV_SCREENER, read_library
from .workflow_screeners import BATCH
from .universe_scope import full_universe

REFERENCE = "run-parameters"
HOLDINGS = "holdings"


def metric_columns(market):
    return columns_for(schema.headers_for(market), market, {})[len(schema.METADATA):]


def measures(market):
    return schema.US_INPUTS if market == "us" else schema.INPUTS


def units_for(measure, market):
    currency = "USD" if market == "us" else "INR"
    return {
        "price": {currency, "number"}, "amount": {currency, "number"},
        "shares": {"shares", "number"}, "ratio": {"ratio", "number"},
        "%": {"%"}, "number": {"number"},
    }[measure]


def actual_number(value, unit, measure, market):
    return type(value) in (float, int) and math.isfinite(value) and unit in units_for(measure, market)


def display_value(value, measure, market):
    if value is None:
        return ""
    if measure == "amount":
        return str(value / (1_000_000 if market == "us" else 10_000_000))
    return str(value)


def selected_sources(manifest):
    parameters = manifest.get("run_parameters")
    if parameters is not None:
        return parameters["sources"]
    # Older publications have run references but no persisted tab labels.
    names = {item["id"]: item["name"] for item in BUILTINS}
    if manifest["market"] == "us":
        names["bottom"] = "Bottom Fishing Screener"
    selected = dict.fromkeys([*manifest.get("workflow_screener_runs", {}),
                              *(ref.split(":", 1)[0] for ref in manifest.get("screener_runs", {}))])
    if manifest.get("workflow_swing_id") or manifest.get("swing_job_ids"):
        selected["swing"] = None
    return {key: names.get(key, "Custom screener") for key in selected}


def roster(manifest, sources):
    """Use the publication's canonical listing and retain every matching tab."""
    rows = []
    shared = full_universe(manifest)
    for stock in manifest["stocks"]:
        held = stock["origin"] in ("holding", "both") and (shared or (stock.get("units") or 0) > 0)
        matched = {ref.split(":", 1)[0] for ref in stock.get("screener_runs", [])}
        if stock.get("sources"):
            matched.add("swing")
        groups = [key for key in sources if key in matched]
        if held:
            groups.insert(0, HOLDINGS)
        if groups or shared:
            rows.append((stock, groups))
    return sorted(rows, key=lambda row: (HOLDINGS not in row[1], row[0]["listing"]))


def listing_breakdown(manifest):
    """Count each parameter listing in its exact combination of frozen sources."""
    sources = selected_sources(manifest)
    labels = {HOLDINGS: "Active Stocks"}
    for item in BUILTINS:
        key = item["id"]
        if key in sources:
            labels[key] = sources[key] or item["name"]
    for key, name in sources.items():
        labels.setdefault(key, name or key)

    source_ids = list(labels)
    positions = {key: index for index, key in enumerate(source_ids)}
    rows = roster(manifest, sources)
    counts = Counter({(index,): 0 for index in range(len(source_ids))})
    for _, groups in rows:
        counts[tuple(sorted(positions[key] for key in groups))] += 1

    # Place each overlap under its last source in the display order.
    ordered = sorted(counts, key=lambda group: (group[-1] if group else len(source_ids), len(group), group))
    breakdown = []
    for group in ordered:
        ids = [source_ids[index] for index in group]
        label = " + ".join(labels[key] for key in ids) or "Source unavailable"
        if len(group) > 1:
            label += " (Common)"
        breakdown.append({"sources": ids, "label": label, "count": counts[group]})
    return {"total": len(rows), "groups": breakdown}


def seed_rows(manifest, sources, *, allow_pinned=False):
    """Reuse only market/venue-compatible data from the original frozen CSVs."""
    market = manifest["market"]
    fields = measures(market)
    cutoff = datetime.fromisoformat(manifest["as_of"])
    holdings = manifest.get("portfolio_csv_holdings") or {}
    refs = manifest.get("screener_runs", {})
    seeds = {}
    for line, (stock, groups) in enumerate(roster(manifest, sources), 2):
        candidates = [(refs.get(ref, {}).get("csv"), row) for ref, row in stock.get("csv_inputs", {}).items()]
        if HOLDINGS in groups and (row := holdings.get("rows", {}).get(stock["listing"])):
            candidates.append((holdings["csv"], row))
        candidates = [(meta, row) for meta, row in candidates if meta and row.get("as_of")
                      and row.get("reported_listing") == stock["listing"]
                      and timedelta(0) <= cutoff - datetime.fromisoformat(row["as_of"])
                      and (allow_pinned or cutoff - datetime.fromisoformat(row["as_of"]) <= timedelta(days=4))]
        for meta, row in sorted(candidates, key=lambda pair: pair[1]["as_of"], reverse=True):
            by_header = {col["name"]: (value, unit) for col, value, unit in
                         zip(meta["columns"], row["values"], row["units"], strict=True)}
            cells = []
            for _, header, measure in fields:
                value, unit = by_header.get(header, (None, None))
                cells.append((value, unit) if actual_number(value, unit, measure, market) else (None, None))
            if any(value is not None for value, _ in cells):
                seeds[stock["listing"]] = receipt(line, row["as_of"], stock["listing"], cells,
                                                  source=f"Pinned {meta['source']}" if allow_pinned else meta["source"], uploaded_at=meta["uploaded_at"])
                break
    return seeds


def receipt(line, as_of, listing, cells, **metadata):
    return {"line": line, "as_of": as_of, "reported_listing": listing,
            "values": [value for value, _ in cells], "units": [unit for _, unit in cells], **metadata}


async def initialize(db, owner, workflow, manifest):
    marker = await db.scalar(select(ActivityLog.details).where(ActivityLog.user_id == owner,
        ActivityLog.resource_id == workflow.id, ActivityLog.action == BATCH))
    inferred = selected_sources(manifest)
    if marker is not None:
        keys = json.loads(marker).get("screen_ids", [])
        keys = [*keys, *(["swing"] if "swing" in inferred else [])]
        if full_universe(manifest):
            keys = list(dict.fromkeys([*keys, *inferred]))
        if manifest["market"] == "india" and any(key.startswith("custom-") for key in keys):
            _, library = await read_library(db, owner)
            inferred.update({item["id"]: item["name"] for item in library.get("custom", [])})
        sources = {key: inferred.get(key, next((item["name"] for item in BUILTINS if item["id"] == key), key))
                   for key in keys}
        if manifest["market"] == "us" and "bottom" in sources:
            sources["bottom"] = "Bottom Fishing Screener"
    else:
        sources = inferred
    # Import the already archived holdings evidence even when CSV Scorecard is
    # absent. Other scorecards can use the verified run observations too.
    if "portfolio_csv_holdings" not in manifest:
        from .portfolio_csv_holdings import attach

        await attach(db, owner, manifest)
    manifest["run_parameters"] = {"sources": sources, "eligible": len(roster(manifest, sources)),
                                  "rows": seed_rows(manifest, sources)}


def dataset(manifest):
    market = manifest["market"]
    headers = schema.headers_for(market)
    parameters = manifest.get("run_parameters", {})
    sources = selected_sources(manifest)
    stored = parameters["rows"] if "rows" in parameters else seed_rows(manifest, sources)
    rows = []
    blanks = 0
    for line, (stock, groups) in enumerate(roster(manifest, sources), 2):
        listing = stock["listing"]
        exchange, symbol = listing.split(":", 1)
        identifiers = [symbol, exchange] if market == "us" else [symbol, ""] if exchange == "NSE" else ["", symbol]
        row = stored.get(listing, {})
        metrics = [display_value(value, measure, market)
                   for value, (_, _, measure) in zip(row.get("values", [None] * len(schema.INPUTS)), measures(market), strict=True)]
        blanks += metrics.count("")
        rows.append({"line": line, "listing": listing, "identity": listing, "holding": HOLDINGS in groups,
                     "sources": groups, "cells": [stock["name"], *identifiers, row.get("as_of") or "", *metrics]})
    tabs = [{"id": HOLDINGS, "name": "Current Portfolio"}]
    ordered = sorted(sources, key=lambda key: (key != CSV_SCREENER, key != "swing", sources[key]))
    tabs.extend({"id": key, "name": sources[key]} for key in ordered)
    warnings = []
    if manifest.get("unresolved"):
        warnings.append(f"{len(manifest['unresolved'])} source records need listing verification. They are excluded from the CSV.")
        swing_warnings = dict.fromkeys(
            f"{row['exchange']}:{row['symbol']} · {row['reason']}"
            for row in manifest["unresolved"] if row.get("origin") == "swing"
        )
        warnings.extend(list(swing_warnings)[:5])
        if len(swing_warnings) > 5:
            warnings.append(f"{len(swing_warnings) - 5} additional Swing listings require verification.")
    return {"columns": list(headers), "name_column": 0, "rows": rows, "warnings": warnings, "tabs": tabs,
            "blank_values": blanks, "holdings_as_of": manifest["snapshot_at"], "upload": parameters.get("csv"),
            "same_run_held_evidence": [
                {"listing": listing, "as_of": stored[listing]["as_of"],
                 "source_reference": stored[listing]["source_reference"],
                 "portfolio_upload_id": stored[listing]["portfolio_upload_id"]}
                for listing in sorted(stored) if stored[listing].get("evidence_only") is True
                and stored[listing].get("source_reference")]}


def upload_rows(manifest, headers, body):
    market = manifest["market"]
    if tuple(headers) != schema.headers_for(market) or any(len(cells) != len(headers) for _, cells in body):
        raise ValueError("Use this market's four metadata columns and all 33 parameter columns.")
    expected = {stock["listing"] for stock, _ in roster(manifest, selected_sources(manifest))}
    dates = {timestamp(cells[3], market) for _, cells in body}
    if len(dates) != 1 or None in dates or next(iter(dates)) > datetime.now(timezone.utc):
        raise ValueError("Use one valid capture timestamp at or before now for the entire CSV.")
    as_of = next(iter(dates)).isoformat()
    columns = metric_columns(market)
    rows = {}
    for line, cells in body:
        first, second = (value.strip().upper() for value in cells[1:3])
        if market == "us":
            listing = f"{second}:{first}"
        elif bool(first) == bool(second):
            raise ValueError(f"CSV row {line} must identify one NSE or BSE listing.")
        else:
            listing = f"NSE:{first}" if first else f"BSE:{second}"
        if not cells[0].strip() or listing not in expected or listing in rows:
            raise ValueError(f"CSV row {line} must match a distinct listing in this run.")
        values = []
        for column, (_, header, measure) in zip(columns, measures(market), strict=True):
            value, unit = normalize(cells[column["index"]], column, market)
            if value is not None and not actual_number(value, unit, measure, market):
                raise ValueError(f"CSV row {line}, {header}, needs a number in the stated unit or a blank.")
            values.append((value, unit))
        rows[listing] = receipt(line, as_of, listing, values)
    if missing := expected - rows.keys():
        sample = ", ".join(sorted(missing)[:5])
        raise ValueError(f"Include every listing in this run. Missing {len(missing)} including {sample}.")
    return as_of, rows
