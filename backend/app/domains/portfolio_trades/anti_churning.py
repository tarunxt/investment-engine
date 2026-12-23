"""Versioned, deterministic anti-churning policy. It never submits broker orders.

Evidence is gathered by the server; a missing fact is not a failed thesis or a
clearance. Risk exceptions produce review recommendations, never auto-orders.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from math import isfinite

POLICY_VERSION = "anti-churning-v2"
ZERO = Decimal(0)


@dataclass(frozen=True)
class Policy:
    protection_sessions: int = 10
    decline_points: float = 8.0
    confirmation_sessions: int = 2
    retention_buffer: int = 10
    replacement_points: float = 8.0
    weight_tolerance: Decimal = Decimal("0.01")
    weekly_sell_fraction: Decimal = Decimal("0.10")
    cash_reserve_fraction: Decimal = Decimal("0.05")
    reentry_sessions: int = 10


def score(value):
    return float(value) if type(value) in (int, float) and isfinite(value) and 0 <= value <= 100 else None


def score_signature(row):
    """Only like-for-like scores are evidence of deterioration."""
    scores = row.get("scores")
    if row.get("status") != "Complete" or not isinstance(scores, dict):
        return None
    names = tuple(sorted(k for k, v in scores.items() if score(v) is not None))
    if not names:
        return None
    if row.get("aggregation") == "scorecard-mean-v1":
        if not row.get("formula_version"):
            return None
        return ("mean", row["formula_version"], names)
    details = row.get("score_details")
    if not isinstance(details, dict) or not row.get("formula_version"):
        return None
    try:
        weights = tuple((k, float(details[k]["effective"])) for k in names)
    except (KeyError, TypeError, ValueError):
        return None
    if not all(isfinite(w) for _, w in weights):
        return None
    return (row["formula_version"], row.get("investor_profile"), weights)


def replacement_review(incumbent, challengers, policy=Policy()):
    incumbent_score = score(incumbent.get("final"))
    signature = score_signature(incumbent)
    if incumbent_score is None or signature is None:
        return "The holding has no comparable score for replacement review"
    comparable = []
    for listing, challenger in challengers.items():
        challenger_score = score(challenger.get("final"))
        if challenger_score is not None and score_signature(challenger) == signature:
            comparable.append((challenger_score, listing))
    if not comparable:
        return "No top-ranked challenger has a comparable score"
    candidate_score, listing = max(comparable)
    advantage = Decimal(str(candidate_score)) - Decimal(str(incumbent_score))
    minimum = Decimal(str(policy.replacement_points)).normalize()
    comparison = f"{listing} ({advantage.normalize():+f} pts)"
    if advantage < minimum:
        return f"{comparison} is below the {minimum:f}-point replacement threshold"
    return f"{comparison} meets the {minimum:f}-point review threshold. Verified net benefit is unavailable"


def open_lots(fills):
    """Return remaining FIFO lots, or uncertainty rather than guessed ordering."""
    lots = []
    days = {}
    for fill in sorted(fills, key=lambda f: (f.trade_date, f.executed_at.isoformat() if f.executed_at else "", f.id)):
        delivery = getattr(fill, "delivery_quantity", None)
        units = Decimal(str(fill.quantity if delivery is None else delivery))
        if delivery is not None and units == ZERO:
            continue
        if units <= ZERO or units > Decimal(str(fill.quantity)):
            return [], "Invalid fill quantity"
        day = days.setdefault(fill.trade_date, {"BUY": set(), "SELL": set()})
        day[fill.side].add(fill.executed_at)
        if fill.side == "BUY":
            lots.append((fill, units))
        else:
            while units and lots:
                buy, remaining = lots[0]
                part = min(units, remaining)
                units -= part
                remaining -= part
                if remaining:
                    lots[0] = (buy, remaining)
                else:
                    lots.pop(0)
            if units:
                return [], "Earlier sale has no matching purchases"
    if any(d["BUY"] and d["SELL"] and
           (None in d["BUY"] or None in d["SELL"] or d["BUY"] & d["SELL"]) for d in days.values()):
        return [], "Same-session execution order is ambiguous"
    return lots, None


def completed_after(purchase: date, sessions: list[date]) -> int | None:
    """Calendar coverage must span the purchase; don't infer dates from weekdays."""
    if not sessions or purchase > sessions[-1]:
        return 0 if sessions and purchase >= sessions[-1] else None
    if purchase < sessions[0]:
        # A full recent calendar suffices to certify expiration, not exact age.
        return len(sessions)
    return sum(day > purchase for day in sessions)


def confirmed_decline(purchase_score, daily_scores, sessions, policy=Policy()):
    if purchase_score is None:
        return 0
    count = 0
    for day in reversed(sessions):
        value = daily_scores.get(day)
        if value is None or purchase_score - value < policy.decline_points:
            break
        count += 1
        if count == policy.confirmation_sessions:
            break
    return count


def evaluate(*, row, holding, lots, data_issue, sessions, purchase_rows,
             daily_rows, threat, chart, rank, max_stocks, recent_sale, policy=Policy()):
    """Evaluate a listing independently of raw weights; portfolio limits run next."""
    checks = {
        "data": data_issue or "Verified holdings and saved final",
        "threat": threat,
        "holding": "N/A" if not holding else "Unavailable",
        "decline": "N/A" if not holding else "Unavailable",
        "persistence": "N/A" if not holding else "Unavailable",
        "thesis": chart,
        "replacement": "Not evaluated; allocation rank alone cannot justify exit",
        "restrictions": "Pending portfolio checks",
    }
    entry_blockers, exit_blockers = [], []
    def block(target, code, reason):
        target.append({"code": code, "reason": reason})
    entry_signal = "Add more" if holding else "Buy New"
    if data_issue:
        for target in (entry_blockers, exit_blockers):
            block(target, "data", data_issue)
    if not sessions:
        for target in (entry_blockers, exit_blockers):
            block(target, "calendar", "Verified trading calendar unavailable")
    if not row.get("trade_eligible") or row.get("action") != entry_signal or score(row.get("final")) is None:
        block(entry_blockers, "stage4_entry", f"No eligible Stage 4 {entry_signal} signal")
    if recent_sale is None:
        block(entry_blockers, "reentry_unknown", "Trading-session or recent-sale evidence unavailable")
    elif recent_sale:
        block(entry_blockers, "reentry", "Recent sale — re-entry protection")
    if not holding and (rank is None or rank > max_stocks):
        block(entry_blockers, "rank", "Outside entry ranking")
    if threat != "No verified material threat":
        block(entry_blockers, "threat", "Fresh complete threat verification required")
        block(exit_blockers, "threat", "Fresh complete threat verification required")
    if chart != "Verified buy setup":
        block(entry_blockers, "setup", "Verified buy setup required")
    if holding and (not row.get("trade_eligible") or row.get("action") not in ("Trim", "Sell All")):
        block(exit_blockers, "stage4_exit", "No eligible Stage 4 exit signal")
    if holding and chart != "Original thesis invalidated":
        block(exit_blockers, "thesis", "Original thesis invalidation not verified")
    ages = [completed_after(fill.trade_date, sessions) for fill, _ in lots] if holding else []
    mature = ZERO
    permitted = ZERO
    for (_, units), age in zip(lots, ages):
        if age is None or age < policy.protection_sessions:
            break
        mature += units
    if holding and not lots:
        for target in (entry_blockers, exit_blockers):
            block(target, "lots", "Open purchase lots unavailable")
    if holding and not mature:
        block(exit_blockers, "fifo", "No mature FIFO prefix; purchase lots protected or age unavailable")
    def result(action, reason, quantity=ZERO):
        return {"decision": action, "reason": reason, "max_sell_quantity": str(quantity),
                "checks": checks, "stage4_signal": row.get("action"),
                "entry_blockers": entry_blockers, "exit_blockers": exit_blockers,
                "deteriorating_fifo_quantity": str(permitted),
                "mature_fifo_quantity": str(mature) if not data_issue and lots and all(a is not None for a in ages) else None,
                "protected_fifo_quantity": str(max(ZERO, holding - mature)) if not data_issue and lots and all(a is not None for a in ages) else None,
                "fifo_lots": [{"purchase_date": fill.trade_date.isoformat(), "quantity": str(units),
                               "completed_sessions": age,
                               "remaining_sessions": max(0, policy.protection_sessions - age) if age is not None else None}
                              for (fill, units), age in zip(lots, ages)]}
    if threat == "Verified major threat":
        return result("Manual Review", "Verified adverse evidence — urgent exit review")
    if data_issue:
        return result("Manual Review", data_issue)
    if chart == "Chart exit supported":
        return result("Manual Review", "Verified support break — urgent exit review")
    if not holding:
        if recent_sale is None or not sessions:
            return result("Watchlist", "Trading-session or recent-sale evidence unavailable")
        if recent_sale:
            return result("Watchlist", "Recent sale — re-entry protection")
        if not row.get("trade_eligible") or row.get("action") != "Buy New" or score(row.get("final")) is None:
            return result("Watchlist", "No eligible Stage 4 Buy New signal")
        if rank is None or rank > max_stocks:
            return result("Watchlist", "Outside entry ranking")
        if threat != "No verified material threat" or chart != "Verified buy setup":
            return result("Watchlist", "Fresh threat and setup verification required")
        return result("Buy New", "Eligible buy setup; subject to cash and capacity")
    if not lots:
        return result("Manual Review", "Open purchase lots unavailable")
    # Only a FIFO prefix may be sold. A recent top-up never resets older lots.
    checks["holding"] = ", ".join(f"{qty} shares: {age if age is not None else '?'} completed sessions"
                                 for (_, qty), age in zip(lots, ages))
    signature = score_signature(row)
    comparisons = []
    prefix_eligible = True
    for (fill, quantity), age in zip(lots, ages):
        old = purchase_rows.get(fill.purchase_workflow_final_id)
        purchase = score(fill.purchase_final_score)
        comparable = bool(old and signature and score_signature(old) == signature and score(old.get("final")) == purchase)
        current = score(row.get("final"))
        delta = current - purchase if comparable and purchase is not None and current is not None else None
        days = {day: score(observation.get("final")) for day, observation in daily_rows.items()
                if signature and score_signature(observation) == signature and day > fill.trade_date}
        persistent = confirmed_decline(purchase, days, sessions, policy) if comparable else 0
        comparisons.append((delta, persistent))
        if age is None or age < policy.protection_sessions or delta is None or delta > -policy.decline_points or persistent < policy.confirmation_sessions:
            prefix_eligible = False
        if prefix_eligible:
            permitted += quantity
    checks["decline"] = ", ".join(f"{delta:+.2f} pts" if delta is not None else "Not comparable" for delta, _ in comparisons)
    checks["persistence"] = ", ".join(f"{count}/{policy.confirmation_sessions} sessions" for _, count in comparisons)
    if comparisons[0][0] is None:
        block(exit_blockers, "comparable", "Purchase and current scores not comparable")
    elif comparisons[0][0] > -policy.decline_points:
        block(exit_blockers, "decline", "Material score deterioration not established")
    if comparisons[0][1] < policy.confirmation_sessions:
        block(exit_blockers, "persistence", "Deterioration not confirmed across completed sessions")
    if any(age is None for age in ages):
        return result("Manual Review", "Trading calendar coverage unavailable")
    # A buy is not a disposal of an open lot. Never apply sale-age or
    # purchase-score deterioration requirements to a verified addition.
    if row.get("action") == "Add more" and not entry_blockers:
        checks["replacement"] = "N/A — addition to a held position"
        return result("Add more", "Eligible add setup; subject to cash and weight")
    if chart == "Original thesis invalidated" and permitted == ZERO:
        return result("Manual Review", "Verified original thesis invalidation — urgent review")
    if permitted == ZERO:
        if row.get("action") == "Add more" and row.get("trade_eligible") and entry_blockers:
            return result("Hold", entry_blockers[0]["reason"])
        if ages[0] < policy.protection_sessions:
            return result("Hold", "FIFO purchase lot protected")
        if comparisons[0][0] is None:
            return result("Manual Review", "Purchase and current scores not comparable")
        if row.get("action") == "Add more" and row.get("trade_eligible"):
            return result("Hold", entry_blockers[0]["reason"] if entry_blockers else "Addition not authorised")
        return result("Hold", "No persistent material deterioration")
    if threat != "No verified material threat" or chart in ("Unverified", "Confirm downside"):
        return result("Manual Review", "Persistent deterioration; threat or chart evidence incomplete")
    if chart == "Original thesis invalidated" and row.get("trade_eligible") and row.get("action") in ("Trim", "Sell All"):
        quantity = min(permitted, lots[0][1], holding / 2 if row["action"] == "Trim" else holding)
        return result("Sell All" if quantity == holding else "Trim", "Confirmed invalidation of original setup and persistent material deterioration", quantity)
    if chart == "Original thesis invalidated":
        return result("Manual Review", "Verified original thesis invalidation — urgent review")
    if rank is not None and rank <= max_stocks + policy.retention_buffer and row.get("action") not in ("Trim", "Sell All"):
        return result("Hold", "Retained within ranking buffer")
    # A comparison alone is not a thesis break. Explicit risk or thesis review is
    # required, so no discretionary sell is automatically authorised here.
    return result("Manual Review", "Persistent deterioration — thesis / replacement review required", permitted)
