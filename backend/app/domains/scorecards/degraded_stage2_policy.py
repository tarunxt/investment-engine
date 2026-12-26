"""Pure fail-closed partial-source admission and order fence."""
BLOCKER = "PARTIAL / ANALYSIS-ONLY — failed Stage 2 sources; no executable orders"
SUCCESS = {"completed", "partial"}
TERMINAL = SUCCESS | {"failed", "cancelled"}


def classify(selected, states, swing=None):
    """Only terminal, same-run receipts may qualify. Failed counts stay null."""
    rows = {}
    for source in selected:
        state = states.get(source) or {}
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
    if not any(row["status"] == "failed" for key, row in rows.items() if key != "swing"):
        raise ValueError("No enabled rule screener has failed; use the standard verified merge")
    if not any(row["status"] in SUCCESS for row in rows.values()):
        raise ValueError("All Stage 2 screeners failed or were unavailable")
    return rows


def fence_rows(rows):
    for row in rows:
        row.update(analysis_only=True, analysis_action=row.get("action"), action=None, suggested_units=None,
                   trade_eligible=False, sizing_reason=BLOCKER,
                   status="Provisional" if row.get("final") is not None else "Unassessed")
        row.pop("sizing_plan", None)
    return rows
