"""Describe how an exact listing entered its saved Stage 2 publication."""

import json
from urllib.parse import quote, urlencode

from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from .screener_library import BULK_NAME, BULK_SCREENER, CSV_NAME, CSV_SCREENER
from .screener_queries import NAMES

MATCH_TIERS = {"strict", "relaxed"}
LABELS = {"swing": "Swing Scan", "bottom": "Bottom Fishing", BULK_SCREENER: BULK_NAME, CSV_SCREENER: CSV_NAME}


def native_capture(receipt, portfolio):
    from .us_rule_screeners import SOURCE

    return portfolio == "indmoney_us" and (
        receipt.get("native_capture") is True or receipt.get("source") == SOURCE
    )


def match_reference(reference):
    scan, _, suffix = reference.partition(":")
    return (scan, int(suffix)) if suffix.isascii() and suffix.isdigit() and 0 < len(suffix) <= 19 else (scan, None)


async def saved_native_tiers(db, owner, portfolio, rows, refs):
    """Read legacy tiers from the exact saved capture owned by this account."""
    if portfolio != "indmoney_us":
        return {}
    from .screener_runs import FINISHED
    from .us_rule_screeners import RESOURCE

    legacy_refs = {ref for row in rows for ref in row.get("screener_runs", ())
                   if native_capture(refs.get(ref, {}), portfolio)
                   and row.get("csv_inputs", {}).get(ref, {}).get("match_tier") not in MATCH_TIERS}
    wanted = {(scan, record_id) for scan, record_id in map(match_reference, legacy_refs)
              if scan in NAMES and record_id}
    if not wanted:
        return {}
    captures = await db.execute(select(ActivityLog.id, ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.resource_type == RESOURCE, ActivityLog.action == FINISHED,
        ActivityLog.id.in_({record_id for _, record_id in wanted}),
    ))
    result = {}
    for record_id, details in captures:
        scans = (json.loads(details).get("report") or {}).get("scans", {})
        for scan, capture in scans.items():
            if (scan, record_id) in wanted:
                result[f"{scan}:{record_id}"] = {
                    row["identity"]["instrument"]: row["match_tier"] for row in capture.get("rows", ())
                    if row.get("match_tier") in MATCH_TIERS and (row.get("identity") or {}).get("instrument")
                }
    return result


def source_link(portfolio, scan, record_id, csv, native):
    if scan == "swing":
        return f"/console/runs/{record_id}"
    market_path = "indmoney-us" if portfolio == "indmoney_us" else "zerodha"
    library = f"/console/{market_path}/screener-library/{quote(scan, safe='')}"
    if native:
        return library + "?" + urlencode({"capture": 1, "record": record_id})
    if scan == CSV_SCREENER:
        return library + "?" + urlencode({"strategy": "og", "record": record_id, "view": "output"})
    if scan in NAMES and csv.get("portfolio_upload_id"):
        return library + "?" + urlencode({"strategy": "og", "record": csv["portfolio_upload_id"]})
    if scan == BULK_SCREENER or scan.startswith("custom-"):
        return library + "?" + urlencode({"strategy": "og", "record": record_id, "view": "output"})
    return None


def row_provenance(row, refs, names, portfolio, native_tiers=None):
    """Keep each discovery result independent of the basket allocation's assigned setup."""
    discovered = dict.fromkeys(row.get("screener_runs", ()))
    jobs = set(row.get("sources", ()))
    if jobs:
        discovered.update(dict.fromkeys(
            ref for ref, receipt in refs.items() if ref.startswith("swing:") and jobs.intersection(receipt.get("jobs", ()))
        ))
    result = []
    for ref in discovered:
        scan, record_id = match_reference(ref)
        if not record_id or ref not in refs:
            continue
        receipt = refs[ref]
        csv = receipt.get("csv") or {}
        row_csv = row.get("csv_inputs", {}).get(ref, {})
        listing = row_csv.get("reported_listing") or row["listing"]
        native = native_capture(receipt, portfolio)
        tier = row_csv.get("match_tier") if native else "not_applicable"
        if native and tier not in MATCH_TIERS:
            tier = (native_tiers or {}).get(ref, {}).get(listing, "unavailable")
        source = csv.get("source") or receipt.get("source")
        if scan == "swing" and source is None:
            source = "Swing Scan"
        result.append({
            "scan": scan, "label": names.get(scan, LABELS.get(scan, scan)), "capture_id": csv.get("portfolio_upload_id") or record_id,
            "listing": listing, "match_tier": tier, "source": source,
            "data_as_of": row_csv.get("as_of") or csv.get("data_as_of") or receipt.get("market_as_of"),
            "href": source_link(portfolio, scan, record_id, csv, native),
        })
    return result
