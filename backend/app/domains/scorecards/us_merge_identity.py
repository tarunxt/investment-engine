"""Pure US identity recovery and coverage checks. Never infer IDs from model text."""

import re

MIC = {"NASDAQ": "XNAS", "NYSE": "XNYS", "NYSEAMERICAN": "XASE", "NYSEARCA": "ARCX"}
SOURCE_FIELDS = ("instrument", "symbol", "listing_mic", "security_id", "share_class")
BLOCKER = "Existing US holding identities are not fully reconciled; review-only output."


def normalized_key(venue, symbol):
    venue = str(venue or "").strip().upper()
    return ({"AMEX": "NYSEAMERICAN", "ARCA": "NYSEARCA"}.get(venue, venue),
            str(symbol or "").strip().upper())


def missing_symbols(registry, requested):
    missing = set()
    for venue, symbol in requested:
        if not re.fullmatch(r"[A-Z0-9.\-]{1,24}", symbol):
            continue
        if not any(row["symbol"] == symbol and
                   (venue == "US" or row["instrument"] == f"{venue}:{symbol}") for row in registry):
            missing.add(symbol)
    return missing


def admit_verified_inputs(registry, requested, rows, source):
    """Add directory evidence only for unresolved requests; retain all valid venue alternatives.

    The directory's SEC composite ID is its existing identifier convention.
    No model-provided ticker, venue or name constitutes proof on its own.
    """
    missing = missing_symbols(registry, requested)
    existing = {row["instrument"] for row in registry}
    candidates = {}
    for row in rows:
        identity = row.get("identity") or {}
        if any(not isinstance(identity.get(field), str) or not identity[field].strip()
               for field in SOURCE_FIELDS):
            continue
        venue, _, symbol = identity["instrument"].partition(":")
        if (symbol not in missing or identity["symbol"] != symbol or
                MIC.get(venue) != identity["listing_mic"] or
                not re.fullmatch(r"SEC:[0-9]+:" + re.escape(symbol), identity["security_id"]) or
                identity["share_class"] != symbol or identity["instrument"] in existing):
            continue
        key = identity["instrument"]
        candidates.setdefault(key, set()).add(tuple(identity[field] for field in SOURCE_FIELDS))
    sources = {}
    for key, choices in candidates.items():
        if len(choices) != 1:
            continue
        registry.append(dict(zip(SOURCE_FIELDS, next(iter(choices)))))
        sources[key] = source
    return sources


def reconciliation(expected, stocks, unresolved):
    resolved = sum(row.get("origin") in ("holding", "both") for row in stocks)
    missing = [row for row in unresolved if row.get("origin") == "holding"]
    candidates = {(row.get("exchange"), row.get("symbol")) for row in unresolved
                  if row.get("origin") != "holding"}
    return {"status": "blocked" if resolved != expected or missing else "partial" if candidates else "complete",
            "holdings_expected": expected, "holdings_resolved": resolved,
            "holdings_unresolved": len(missing), "unresolved_candidate_listings": len(candidates),
            **({"blocker": BLOCKER} if resolved != expected or missing else {})}


def holding_blocked(manifest):
    if manifest.get("market") != "us":
        return False
    return (manifest.get("identity_coverage", {}).get("status") == "blocked" or
            any(row.get("origin") == "holding" for row in manifest.get("unresolved", ())))
