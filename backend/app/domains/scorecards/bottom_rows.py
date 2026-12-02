"""Reconcile a Bottom Fishing result to the exact scorecard input revision."""
from collections import Counter
from .scoring import number

QUALIFIED = {"Qualified", "Confirmed breakout"}
TERMINAL = {"scored", "no_setup", "unsupported", "unresolved", "cancelled"}


def inputs(manifest):
    stocks = {}
    for stock in manifest["stocks"]:
        stocks.setdefault(stock["listing"], stock)
    # Unresolved intake records have distinct receipt keys and never enter sizing.
    for index, item in enumerate(manifest.get("unresolved", ()), 1):
        if item.get("origin") != "holding" and "screener_inputs" in manifest:
            selected_jobs = set(manifest.get("swing_job_ids", []))
            selected_refs = set(manifest.get("screener_runs", {}))
            if item.get("job_id") not in selected_jobs and item.get("screener_run") not in selected_refs:
                continue
        label = ":".join(str(item.get(key) or "") for key in ("exchange", "symbol")).strip(":")
        key = f"unresolved:{index}:{label}"
        stocks[key] = {"listing": key, "name": label or "Unknown listing", "origin": item.get("origin"),
                       "unresolved": item.get("reason") or "Listing identity requires verification"}
    return list(stocks.values())


def present(stock, row=None, *, state="missing", reason="Missing scorecard evidence", code="evidence_missing"):
    row = row or {}
    key = stock["listing"]
    output = row.get("output") or {}
    score = number(row.get("score"), 0, 100)
    if stock.get("unresolved"):
        state, reason, code = "unresolved", stock["unresolved"], "identity_unresolved"
    elif row:
        state = row.get("setup_state", state)
        reason = output.get("Reason") or row.get("reason") or reason
        code = row.get("reason_code", code)
    if state in {"unresolved", "unsupported", "cancelled", "no_setup"}:
        score = None
    if score is not None:
        state = "scored"
        if code == "evidence_missing":
            code = "score_calculated"
    elif state == "scored":
        state, reason, code = "missing", "Invalid numeric score", "invalid_score"
    coverage = "Complete" if state in {"scored", "no_setup"} else "Unassessed"
    qualified = score is not None and (
        code == "qualified" or (code in {"score_calculated", "scored"} and reason in QUALIFIED)
    )
    return {**row, "listing": key, "name": stock.get("name") or key, "source": stock.get("origin"),
            "score": score, "coverage": coverage, "setup_state": state, "reason_code": code,
            "entry_state": "qualified" if qualified else "ineligible",
            "points": row.get("points") or {},
            "output": {**output, "Listing": key, "Score /100": score, "Coverage": coverage, "Reason": reason}}


def reconcile(stocks, observations=(), *, previous=(), state="missing", reason="Missing scorecard evidence",
              code="evidence_missing"):
    current = {row["listing"]: row for row in observations}
    saved = {row["listing"]: row for row in previous}
    rows = []
    for stock in stocks:
        key = stock["listing"]
        before, after = saved.get(key), current.get(key)
        if before and (before.get("setup_state") in TERMINAL or not after):
            after = before
        rows.append(present(stock, after, state=state, reason=reason, code=code))
    return rows


def counts(rows, expected):
    scored = sum(row.get("score") is not None for row in rows)
    no_setup = sum(row.get("setup_state") == "no_setup" and row.get("score") is None for row in rows)
    states = Counter(row.get("setup_state") for row in rows)
    return {"expected": expected, "returned": len(rows), "scored": scored, "no_setup": no_setup,
            "assessed": scored + no_setup, "missing": expected - scored - no_setup,
            "pending": states["pending"], "unresolved": states["unresolved"],
            "unsupported": states["unsupported"], "failed": states["failed"], "cancelled": states["cancelled"]}
