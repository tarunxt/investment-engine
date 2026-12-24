"""Stored-only, owner-scoped protective exit coverage projection.

Legacy closing-bar reviews and pre-open filings are evidence, not live stop
breaches or a completed material-threat assessment. Never turn absence of
a stored observation into a clear signal.
"""
TECHNICAL_BLOCKER = "Active protective level and authenticated continuous trade monitoring are not activated."
THREAT_BLOCKER = "Independent material-threat assessment is not activated; verified INR admission and coverage are required."


def project_exit_coverage(*, market, capture_key, captured_at, holdings, gaps, expected, records, capture_valid):
    records = list(records)
    latest = records[0] if records else None
    preopen = next((record for record in records if record.kind == "preopen"), None)

    def observations(record, category, listing, identity):
        if record is None:
            return []
        # The legacy payload also saves its roster. Require the exact listing
        # AND stable identity, even for filings lacking an identity field.
        roster = record.payload.get("holdings", [])
        if sum(row.get("listing") == listing and row.get("identity") == identity
               for row in roster if isinstance(row, dict)) != 1:
            return []
        return [{**row, "evidence_revision": record.version, "check_cutoff": record.cutoff.isoformat()}
                for row in record.payload.get(category, [])
                if isinstance(row, dict) and row.get("listing") == listing
                and row.get("identity", identity) == identity]

    rows = []
    for item in holdings:
        technical = observations(latest, "held", item.listing, item.identity)
        threat = observations(preopen, "overnight", item.listing, item.identity)
        rows.append({
            "listing": item.listing, "identity": item.identity, "units": item.units,
            "holding_status": "Held (saved capture)", "technical_status": "Evidence Pending",
            "threat_status": "Evidence Pending", "risk_exit_status": "Evidence Pending",
            "active_level": None, "verified_ltp": None, "distance_percent": None,
            "threat_score": None,
            "technical_evidence": technical[0] if len(technical) == 1 else None,
            "filings": threat,
            "identity_reason": None,
        })
    for gap in gaps:
        rows.append({
            "listing": gap["listing"], "identity": None, "units": None,
            "holding_status": "Unverified holding", "technical_status": "Unverified",
            "threat_status": "Unverified", "risk_exit_status": "Evidence Pending",
            "active_level": None, "verified_ltp": None, "distance_percent": None,
            "threat_score": None, "technical_evidence": None, "filings": [],
            "identity_reason": gap["reason"],
        })
    expected = max(expected, len(rows))
    return {
        "schema": "exit-coverage-v1", "market": market, "mode": "review_only",
        "capture_key": capture_key, "captured_at": captured_at.isoformat() if captured_at else None,
        "capture_valid": capture_valid, "expected_holdings": expected,
        "reconciled_holdings": len(holdings), "unaccounted_holdings": max(0, expected - len(rows)),
        "technical": {"status": "Blocked", "blocker": TECHNICAL_BLOCKER,
                      "assessed": 0, "legacy_checked_at": latest.cutoff.isoformat() if latest else None},
        "threat": {"status": "Blocked", "blocker": THREAT_BLOCKER,
                   "assessed": 0, "legacy_checked_at": preopen.cutoff.isoformat() if preopen else None,
                   "next_scheduled_run": None},
        # No incident producer or outbox is active. A null count is not zero.
        "urgent_count": None, "notifications_status": "Unavailable",
        "rows": rows,
    }
