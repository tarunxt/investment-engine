"""Candidate OG exit rules. Live application requires a passing scoped replay."""
from decimal import Decimal

from .anti_churning import ZERO

VERSION = "anti-churning-exits-v3"
TRIM_FRACTION = Decimal("0.20")
POSITION_LIMIT = Decimal("0.10")  # The existing guard's issuer exposure cap.
SELL_ACTIONS = {"Trim", "Sell All"}
URGENT = {"Verified major threat", "Inconclusive — verified adverse evidence needs review"}
COMMON = {"data", "calendar", "lots", "fifo", "cross_venue"}


def refined_exit(baseline, row, settled, assets, policy):
    position = Decimal(baseline["holding_quantity"])
    if not position or baseline["decision"] in ("Buy New", "Add more"):
        return baseline

    threat = baseline["checks"]["threat"]
    chart = baseline["checks"]["thesis"]
    price = Decimal(baseline["reference_price"] or "0")
    mature = Decimal(baseline["mature_fifo_quantity"] or "0")
    persistent = Decimal(baseline["deteriorating_fifo_quantity"])
    blockers = [item for item in baseline["exit_blockers"] if item["code"] in COMMON]
    if settled is None or settled <= ZERO:
        blockers.append({"code": "settled", "reason": "Verified settled units unavailable"})
    if price <= ZERO:
        blockers.append({"code": "exit_price", "reason": "Verified completed-session price unavailable"})

    def result(action, reason, quantity=ZERO, path=None, caution=None):
        return {**baseline, "decision": action, "reason": reason, "exit_blockers": blockers,
                "max_sell_quantity": str(quantity), "exit_path": path, "exit_caution": caution}

    if threat in URGENT or chart == "Chart exit supported":
        blockers.append({"code": "urgent_review", "reason": "Verified adverse evidence requires urgent review"})
        return result("Manual Review", blockers[-1]["reason"], path="urgent_review")
    if blockers:
        return result("Manual Review" if baseline["decision"] == "Manual Review" else "Hold", blockers[0]["reason"])

    if (row.get("action") == "Sell All" and row.get("trade_eligible") and chart == "Original thesis invalidated"
            and persistent >= position and settled >= position and threat == "No verified material threat"):
        return result("Sell All", "Eligible full exit with a verified thesis break and persistent deterioration",
                      position, "confirmed_exit")

    # The model's target and ranking are not inputs into these two trim checks.
    # A concentration trim can only sell the verified excess beyond the cap.
    excess = (position - assets * POSITION_LIMIT / price if assets and
              position * price >= assets * (POSITION_LIMIT + policy.weight_tolerance) else ZERO)
    justified = max(persistent, excess)
    if justified > ZERO:
        reasons = ("Persistent comparable score deterioration" if persistent else "Material position-limit breach")
        quantity = min(position * TRIM_FRACTION, mature, settled, justified)
        warning = None if threat == "No verified material threat" else "Threat coverage incomplete. Review the available evidence before approving."
        return result("Trim", reasons, quantity, "routine_trim", warning)

    blockers.append({"code": "trim_signal", "reason": "No persistent deterioration or material position-limit breach"})
    if chart == "Original thesis invalidated":
        blockers.append({"code": "full_exit", "reason": "The thesis break requires review; full-exit evidence is incomplete"})
        return result("Manual Review", blockers[-1]["reason"], path="urgent_review")
    return result("Hold", blockers[0]["reason"])
