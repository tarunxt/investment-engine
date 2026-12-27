"""Pure fail-closed partial-source admission and order fence."""
BLOCKER = "PARTIAL / ANALYSIS-ONLY — incomplete Stage 1 or Stage 2 evidence; no executable orders"
SUCCESS = {"completed", "partial"}
TERMINAL = SUCCESS | {"failed", "cancelled"}


def classify(selected, states, swing=None, *, terminal_replay=False, verified_holdings=0, holdings_unavailable=False):
    """Missing receipts are unavailable, never successful zero-row results.

    The holdings-only exception is restricted to an authenticated terminal
    replay with an exact nonempty Stage 1 snapshot, verified again before save.
    """
    if len(set(selected)) != len(selected):
        raise ValueError("Duplicate frozen Stage 2 screener selection")
    rows = {}
    for source in selected:
        state = states.get(source) or {}
        if terminal_replay and not state:
            rows[source] = {"id": None, "status": "missing", "count": None,
                            "error": "No saved same-run screener receipt"}
            continue
        status = state.get("status", "missing")
        if status not in TERMINAL:
            raise ValueError(f"Stage 2 source {source} has no terminal same-run receipt")
        if type(state.get("id")) is not int or state["id"] <= 0:
            raise ValueError(f"Stage 2 source {source} has no exact receipt ID")
        if status in SUCCESS and (type(state.get("count")) is not int or state["count"] < 0):
            raise ValueError(f"Stage 2 source {source} has no verified output count")
        rows[source] = {"id": state.get("id"), "status": status,
                        "count": state.get("count") if status in SUCCESS else None,
                        "error": (state.get("error") or "")[:400] or None}
    if swing is not None:
        rows["swing"] = swing
    incomplete = (holdings_unavailable or any(row["status"] != "completed" for row in rows.values()) if terminal_replay
                  else any(row["status"] == "failed" for key, row in rows.items() if key != "swing"))
    if not incomplete:
        raise ValueError("No enabled rule screener has failed or is incomplete; use the standard verified merge")
    if not any(row["status"] in SUCCESS for row in rows.values()) and not (
            terminal_replay and type(verified_holdings) is int and verified_holdings > 0):
        raise ValueError("All Stage 2 screeners failed or were unavailable; no verified holdings")
    return rows


def fence_rows(rows):
    for row in rows:
        row.update(analysis_only=True, analysis_action=row.get("action"), action=None, suggested_units=None,
                   trade_eligible=False, sizing_reason=BLOCKER,
                   status="Provisional" if row.get("final") is not None else "Unassessed")
        row.pop("sizing_plan", None)
    return rows
