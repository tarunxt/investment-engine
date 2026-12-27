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
    proofs = {}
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
        choices = tuple(identity[field] for field in SOURCE_FIELDS)
        candidates.setdefault(key, set()).add(choices)
        proof = row.get("identity_proof") or {}
        if (re.fullmatch(r"[0-9a-f]{64}", str(proof.get("snapshot_sha256", "")))
                and isinstance(proof.get("observed_at"), str)):
            cover = proof.get("filing_cover") or {}
            cover_note = ""
            if (re.fullmatch(r"[0-9a-f]{64}", str(cover.get("document_sha256", "")))
                    and isinstance(cover.get("document_url"), str)
                    and cover["document_url"].startswith("https://www.sec.gov/Archives/edgar/data/")):
                cover_note = f"; SEC filing {cover['document_url']}, SHA-256 {cover['document_sha256']}"
            proofs.setdefault((key, choices), set()).add(
                (proof["snapshot_sha256"], proof["observed_at"], cover_note))
    sources = {}
    for key, choices in candidates.items():
        if len(choices) != 1:
            continue
        choice = next(iter(choices))
        registry.append(dict(zip(SOURCE_FIELDS, choice)))
        receipts = proofs.get((key, choice), set())
        if len(receipts) == 1:
            sha, at, cover_note = next(iter(receipts))
            sources[key] = f"{source} (official identity-only snapshot {sha}, observed {at}{cover_note})"
        else:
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


def corrected_manifest(previous, source):
    """Replay the original zero-match rule scan plus a verified correction.

    Preserve saved run evidence and its original market cutoff. Never admit an
    identity, row, or parameter that is not already verified in its source.
    """
    if (source.get("market") != "us" or source.get("run_parameters", {}).get("csv")
            or not source.get("verified_listings") or not previous.get("us_og_rule_capture")
            or not previous.get("run_parameters", {}).get("csv")
            or any(previous.get(k) != source.get(k) for k in
                   ("snapshot_id", "snapshot_at", "swing_job_ids", "sequence", "strategy"))
            or any(row.get("origin") == "holding" for row in source.get("unresolved", ()))):
        return None
    # Only support the saved native rule batch with no qualifying listings.
    # Other cases need a dedicated replay of the original matching observations.
    refs = previous.get("screener_runs", {})
    native = [ref for ref in refs.values() if ref.get("native_capture")]
    if not native or any(ref.get("total") != 0 for ref in native):
        return None
    if any(ref.get("total", 0) for ref in refs.values()):
        return None
    old = {row["listing"]: row for row in previous["stocks"]}
    new = {row["listing"]: row for row in source["stocks"]}
    if any(key not in new or old[key].get("identity") != new[key].get("identity") for key in old):
        return None
    expected = sum(row.get("origin") in ("holding", "both") for row in old.values())
    expected += sum(row.get("origin") == "holding" for row in previous.get("unresolved", ()))
    if sum(row.get("origin") in ("holding", "both") for row in new.values()) != expected:
        return None
    params = previous["run_parameters"]
    result = {**source, "as_of": previous["as_of"], "identity_corrected_at": source["as_of"],
              "identity_coverage": reconciliation(expected, new.values(), source.get("unresolved", ())),
              "run_parameters": {"sources": params["sources"], "eligible": len(new),
                                 "rows": {key: row for key, row in params["rows"].items() if key in new}}}
    for key in ("workflow_screen_batch", "workflow_swing_id", "workflow_screener_runs", "screener_runs",
                "us_og_rule_capture", "us_rule_market_as_of", "us_rule_decision_at", "portfolio_csv_holdings",
                "scorecard_candidate_scope"):
        if key in previous:
            result[key] = previous[key]
    return result

