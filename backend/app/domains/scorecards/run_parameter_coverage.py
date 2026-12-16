"""Assess the minimum evidence needed to use a run's parameter rows."""
from .csv_scorecard_schema import INPUTS, REQUIRED_TECHNICAL_INPUTS, US_INPUTS

REQUIRED_POSITIONS = {key: index for index, (key, _, _) in enumerate(INPUTS)
                      if key in REQUIRED_TECHNICAL_INPUTS}


def missing_keys(row):
    values = row.get("values", ())
    missing = []
    for key in REQUIRED_TECHNICAL_INPUTS:
        index = REQUIRED_POSITIONS[key]
        value = values[index] if index < len(values) else None
        if value is None or (key == "rsi" and not 0 <= value <= 100) or (key != "rsi" and value <= 0):
            missing.append(key)
    return missing


def assess(manifest, rows, reasons=None):
    from .screener_parameters import HOLDINGS, roster, selected_sources

    fields = US_INPUTS if manifest["market"] == "us" else INPUTS
    headers = {key: label for key, label, _ in fields}
    listings = roster(manifest, selected_sources(manifest))
    unavailable = []
    for stock, groups in listings:
        listing = stock["listing"]
        row = rows.get(listing, {})
        keys = missing_keys(row)
        if not keys:
            continue
        reason = (reasons or {}).get(listing)
        if not reason:
            reason = ("No verified parameters were available for this listing."
                      if all(value is None for value in row.get("values", ()))
                      else "Required price or indicator evidence is incomplete for this listing.")
        unavailable.append({"listing": listing, "holding": HOLDINGS in groups,
                            "missing": [headers[key] for key in keys], "reason": reason})
    return {"expected": len(listings), "ready": len(listings) - len(unavailable), "unavailable": unavailable}


def unavailable_by_listing(manifest):
    coverage = (manifest.get("run_parameters") or {}).get("input_coverage") or {}
    return {row["listing"]: row for row in coverage.get("unavailable", ())}
