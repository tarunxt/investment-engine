"""Recover held-only parameter evidence from exact saved India analysis receipts.

Never changes membership, chart qualification, holdings identity, or order admission.
No external requests: the adapter reads only the owner's frozen CSV analysis IDs.
"""
from datetime import datetime, timedelta
import math

from .csv_scorecard_schema import INPUTS
from .degraded_stage2_policy import SUCCESS


def _time(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _number(value, unit, measure):
    units = {"price": {"INR", "number"}, "amount": {"INR", "number"},
             "shares": {"shares", "number"}, "ratio": {"ratio", "number"},
             "%": {"%"}, "number": {"number"}}
    return type(value) in (int, float) and math.isfinite(value) and unit in units[measure]


def _has_values(row):
    return any(v is not None for v in row.get("values", ()))


def _references(manifest):
    if (manifest.get("market") != "india" or manifest.get("analysis_only") is not True
            or manifest.get("stage2_coverage", {}).get("analysis_only") is not True):
        return
    for scan, state in manifest.get("workflow_screener_runs", {}).items():
        record_id = state.get("id")
        if state.get("status") not in SUCCESS or type(record_id) is not int:
            continue
        ref = f"{scan}:{record_id}"
        meta = manifest.get("screener_runs", {}).get(ref, {}).get("csv") or {}
        if (meta.get("source") == "Screener.in" and type(meta.get("portfolio_upload_id")) is int
                and type(meta.get("request_id")) is int and _time(meta.get("data_as_of"))):
            yield scan, record_id, ref, meta


def select_rows(manifest, existing, analyses):
    """Return whole, earlier observed rows only; never mix fields or relabel dates."""
    cutoff = _time(manifest.get("as_of"))
    snapshot_at = _time(manifest.get("snapshot_at"))
    if cutoff is None or snapshot_at is None:
        return {}
    stocks = {stock["listing"]: stock for stock in manifest.get("stocks", [])
              if stock.get("origin") in ("holding", "both") and (stock.get("units") or 0) > 0
              and isinstance(stock.get("isin"), str) and stock["isin"]
              and not _has_values(existing.get(stock["listing"], {}))}
    options = {}
    for _, _, ref, meta in _references(manifest):
        analysis = analyses.get(ref) or {}
        summary = analysis.get("summary") or {}
        if (analysis.get("directory_unavailable") is not False
                or any(summary.get(k) != meta.get(k) for k in
                       ("source", "portfolio_upload_id", "request_id", "data_as_of", "uploaded_at"))):
            continue
        observed = _time(meta["data_as_of"])
        if not snapshot_at <= observed <= cutoff or cutoff - observed > timedelta(days=4):
            continue
        columns = [col for col in analysis.get("columns", []) if col.get("kind") == "parameter"]
        names = [col.get("name") for col in columns]
        if names != [name for _, name, _ in INPUTS]:
            continue
        for row in analysis.get("rows", []):
            if row.get("status") != "valid":
                continue
            security, imported = row.get("security") or {}, row.get("imported") or {}
            listing = f"{security.get('exchange')}:{security.get('symbol')}"
            stock = stocks.get(listing)
            if (stock is None or security.get("isin") != stock["isin"]
                    or imported.get("reported_listing") != listing
                    or _time(imported.get("as_of")) != observed):
                continue
            values, units = imported.get("values", []), imported.get("units", [])
            if len(values) != len(INPUTS) or len(units) != len(INPUTS):
                continue
            if any(v is not None and not _number(v, u, m) for v, u, (_, _, m)
                   in zip(values, units, INPUTS, strict=True)) or not any(v is not None for v in values):
                continue
            receipt = {"line": imported["line"], "as_of": imported["as_of"],
                       "reported_listing": listing, "values": values, "units": units,
                       "source": "Screener.in — same-run held evidence (not a screener match)",
                       "uploaded_at": meta["uploaded_at"], "evidence_only": True,
                       "source_reference": ref, "portfolio_upload_id": meta["portfolio_upload_id"]}
            options.setdefault(listing, []).append((observed, receipt))
    result = {}
    for listing, choices in options.items():
        newest = max(observed for observed, _ in choices)
        latest = [row for observed, row in choices if observed == newest]
        # Conflicting same-time values cannot be resolved by iteration order.
        if all((row["values"], row["units"]) == (latest[0]["values"], latest[0]["units"])
               for row in latest):
            result[listing] = min(latest, key=lambda row: row["source_reference"])
    return result


async def recover(db, owner, manifest, rows):
    """Read only same-owner accepted analysis records; an absent archive is not evidence."""
    from fastapi import HTTPException
    from .csv_imports import find
    from .screener_library import CSV_SCREENER
    from .screener_queries import NAMES

    analyses = {}
    for scan, record_id, ref, _ in _references(manifest):
        if scan not in NAMES:
            continue
        try:
            analyses[ref] = await find(db, owner, "india",
                                       "og" if scan == CSV_SCREENER else scan, "analysis", record_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
    return select_rows(manifest, rows, analyses)
