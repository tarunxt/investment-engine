"""Completion of the manual sizing pass, independent of discovery coverage."""


def summarize(rows):
    blocked = []
    sized = 0
    for row in rows:
        reason = row.get("reason") or "Missing entry decision"
        qty = row.get("qty") or 0
        if reason == "Qualified":
            reason = "Missing sizing decision"
        elif reason == "Proposed buy" and qty <= 0:
            reason = "Missing proposed quantity"
        if reason.startswith(("Missing ", "Awaiting ")):
            blocked.append({"symbol": row["symbol"], "reason": reason})
        elif qty > 0:
            sized += 1
    return dict(status="partial" if blocked else "completed", evaluated=len(rows) - len(blocked),
                sized=sized, blocked=blocked)


def saved_summary(state):
    if "actionables" in state:
        return state["actionables"]
    # Terminal manual reviews were only saved after sizing returned. Reconstruct
    # the receipt from that review's rows, including an explicitly empty list.
    if state.get("status") in ("partial", "completed") and state.get("at") and isinstance(state.get("rows"), list):
        return summarize(state["rows"])
    return None
