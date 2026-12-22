"""Chronological paired OG decision study with broker-backed cost estimates."""
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from statistics import median

from sqlalchemy import select

from app.domains.scorecards import storage
from app.domains.scorecards.evaluation import INDIA_BENCHMARK, US_BENCHMARK
from app.domains.scorecards.og_advice_sources import manifest_identity
from app.domains.scorecards.strategy_archive_outcomes import load_outcomes
from app.domains.scorecards.technical_sources import read_verified_calendar_events, session_calendar
from app.domains.scorecards.us_market import sessions as us_sessions
from app.domains.zerodha.audit import ZerodhaAuditLog

from .anti_churning import Policy
from .anti_churning_settings import PolicyValues
from .anti_churning_service import CALIBRATION_THRESHOLDS
from .basket_receipts import APPROVAL, _events, _linked_fills, _lock_owner, _market
from .broker_charges import charge_orders
from .paired_baskets import pair_query, pair_summary, side

CALIBRATION = "portfolio_after_cost_calibration"
VERSION = 1
HORIZON = 10
CASES_PER_PERIOD = 12
MIN_COMPARABLE_ORDERS = 3
MIN_CHANGED_CASES = 3
ZERO = Decimal(0)
BPS = Decimal(10000)
CURRENT = str(Policy().protection_sessions)
POLICIES = ("raw", *(str(n) for n in CALIBRATION_THRESHOLDS))


def attributed_orders(db, owner, portfolio, orders):
    links = _linked_fills(db, owner, portfolio) if orders else {}
    linked = []
    for order in orders:
        targets = [links.get(key) for key in order.details["fill_ids"]]
        if targets and targets[0] and all(target and target["approval_id"] == targets[0]["approval_id"]
                                         and target["listing"] == targets[0]["listing"] for target in targets):
            linked.append((order, targets[0]))
    approvals = {receipt.id: receipt.details for receipt in db.scalars(_events(db, owner, portfolio, APPROVAL)
                 .where(ZerodhaAuditLog.id.in_({target["approval_id"] for _, target in linked})))}
    result = defaultdict(list)
    for order, link in linked:
        approval = approvals.get(link["approval_id"])
        if not approval:
            continue
        data = order.details
        result[(approval["final_id"], link["listing"], data["side"], data["trade_date"])].append(data)
    return dict(result)


def _evidence(db, owner, portfolio):
    latest = db.scalars(pair_query(db, owner, portfolio).order_by(ZerodhaAuditLog.id.desc()).limit(1)).first()
    orders = db.scalars(charge_orders(db, owner, portfolio).limit(20001)).all()
    linked = attributed_orders(db, owner, portfolio, orders)
    return {"latest_pair": pair_summary(latest) if latest else None, "charge_receipts": len(orders),
            "basket_linked_charge_receipts": sum(map(len, linked.values())),
            "charge_receipts_by_side": dict(Counter(r.details["side"] for r in orders)),
            "currency": "INR" if portfolio == "india" else "USD"}


def status(db, owner, portfolio):
    result = db.scalar(_events(db, owner, portfolio, CALIBRATION).where(
        ZerodhaAuditLog.details["version"].as_integer() == VERSION).order_by(ZerodhaAuditLog.id).limit(1))
    return {**_evidence(db, owner, portfolio), "result": result.details["result"] if result else None}


def fee_range(receipts, direction, amount):
    # Learn effective charges from similar-sized orders of the same side.
    # Avoid extrapolating especially small fixed-fee orders or free tiers.
    rates = sorted(charge / value for value, charge in receipts[direction] if amount / 2 <= value <= amount * 2)
    if len(rates) < MIN_COMPARABLE_ORDERS:
        return None
    return rates[0] * amount, median(rates) * amount, rates[-1] * amount


def case_values(case, outcomes, receipts, market, actual=None):
    actual = actual or {}
    totals = {p: {"gross": ZERO, "low": ZERO, "median": ZERO, "high": ZERO, "turnover": ZERO,
                  "actual_legs": 0, "estimated_legs": 0} for p in POLICIES}
    for row in case["rows"]:
        direction = side(row["raw_action"])
        raw = Decimal(row["raw_units"]) if row["raw_units"] is not None else None
        if not direction:
            if Decimal(row["guarded_units"]):
                return None, "unavailable_raw_sizing"
            continue
        if raw is None:
            return None, "unavailable_raw_sizing"
        sizes = {"raw": raw, **{p: Decimal(q) for p, q in row["guarded"].items()}}
        if not any(sizes.values()):
            continue
        identity = manifest_identity(case["stocks"].get(row["listing"], {}), market)
        window = outcomes.get((row["listing"], case["decision_day"], identity))
        if not window or not row["price_verified"]:
            return None, "unavailable_verified_prices"
        direction_sign = Decimal(1) if direction == "BUY" else Decimal(-1)
        execution_orders = actual.get((case.get("final_id"), row["listing"], direction, case.get("entry_day")), ())
        executed_units = sum((Decimal(order["quantity"]) for order in execution_orders), ZERO)
        paid = sum((Decimal(order["charges"]) for order in execution_orders), ZERO)
        for policy, quantity in sizes.items():
            if not quantity:
                continue
            amount = quantity * Decimal(row["price"])
            is_actual = executed_units == quantity
            fees = (paid, paid, paid) if is_actual else fee_range(receipts, direction, amount)
            if fees is None:
                return None, "insufficient_comparable_actual_charges"
            values = totals[policy]
            values["gross"] += direction_sign * amount * Decimal(str(window["return"])) / 100
            values["turnover"] += amount
            values["actual_legs" if is_actual else "estimated_legs"] += 1
            for key, fee in zip(("low", "median", "high"), fees, strict=True):
                values[key] += fee
    # Cash and positions common to both basket versions cancel. Scale each
    # decision by the frozen account value before averaging across days.
    assets = Decimal(case["assets"])
    return {k: {label: value if label.endswith("_legs") else value * BPS / assets for label, value in values.items()}
            for k, values in totals.items()}, None


def aggregate(cases):
    count = len(cases)
    if not count:
        return {}
    output = {}
    for policy in POLICIES:
        net = []
        lift = []
        for case in cases:
            values, current = case[policy], case[CURRENT]
            net.append(values["gross"] - values["median"])
            lift.append(net[-1] - (current["gross"] - current["median"]))
        def average(values):
            return round(float(sum(values) / count), 6)
        output[policy] = {
            "net_contribution_bps": average(net), "lift_over_current_bps": average(lift),
            "turnover_bps": average(case[policy]["turnover"] for case in cases),
            "high_charge_lift_bps": average((case[policy]["gross"] - case[policy]["high"]) -
                                            (case[CURRENT]["gross"] - case[CURRENT]["high"]) for case in cases),
            "changed_cases": sum(any(case[policy][metric] != case[CURRENT][metric] for metric in ("gross", "turnover", "median"))
                                 for case in cases),
            "actual_charge_legs": sum(case[policy]["actual_legs"] for case in cases),
            "estimated_charge_legs": sum(case[policy]["estimated_legs"] for case in cases),
            "improved_cases": sum(value > 0 for value in lift),
        }
    return output


def _cohorts(entries, schedules):
    cases, seen = [], set()
    exclusions = Counter()
    sessions = sorted(date.fromisoformat(day) for day in schedules)
    for item in entries:
        case = item.details
        # Custom-policy baskets remain available as audit receipts but must not
        # alter the pre-registered default-policy development/holdout study.
        if case.get("policy_settings") and PolicyValues.model_validate(case["policy_settings"]) != PolicyValues():
            exclusions["custom_policy"] += 1
            continue
        if case["snapshot_issue"]:
            exclusions["snapshot_or_reconciliation"] += 1
            continue
        if not any(row.get("side") for row in case["rows"]):
            exclusions["no_directional_proposal"] += 1
            continue
        day = date.fromisoformat(case["decision_day"])
        future = [session for session in sessions if session > day][:HORIZON]
        if len(future) != HORIZON or (future[0] - day).days > 5:
            exclusions["forward_window_pending"] += 1
            continue
        if future[0] in seen:
            exclusions["same_entry_session"] += 1
            continue
        seen.add(future[0])
        cases.append({**case, "entry_day": future[0].isoformat(), "end_day": future[-1], "receipt_id": item.id})
    return cases, exclusions


async def calibrate(db, owner, portfolio, now=None):
    now = now or datetime.now(UTC)
    recorded = await db.run_sync(status, owner, portfolio)
    if recorded["result"]:
        return recorded["result"]
    market = _market(portfolio)
    entries = (await db.execute(pair_query(db, owner, portfolio).order_by(ZerodhaAuditLog.id).limit(501))).scalars().all()
    report = {"version": VERSION, "status": "collecting_pairs", "forward_sessions": HORIZON,
              "minimum_cases_per_period": CASES_PER_PERIOD, "captured_pairs": len(entries),
              **{k: recorded[k] for k in ("currency", "charge_receipts", "basket_linked_charge_receipts")},
              "basis": "Paired, size-weighted next-session-open to 10th-close decision contributions. "
                       "Matched executions use the paid broker charge. Hypothetical trades use one-way estimates "
                       "from comparable earlier broker receipts.",
              "evaluated_at": now.isoformat()}
    if not entries:
        return report
    if len(entries) > 500 or recorded["charge_receipts"] > 20000:
        return {**report, "status": "evidence_query_bound"}
    if market == "india":
        first_day = date.fromisoformat(entries[0].details["decision_day"])
        events = await read_verified_calendar_events(now, db=db, known_at=now, first_day=first_day,
                                                    future_days=0, use_cache=False)
        schedule = session_calendar(now, "NSE", events, sessions=400)
    else:
        schedule = us_sessions(now, 400)
    cases, exclusions = _cohorts(entries, schedule)
    report.update(mature_candidates=len(cases), exclusions=dict(exclusions))
    if len(cases) < CASES_PER_PERIOD:
        return report
    # Freeze the first 12 mature prospective decisions as development.
    # Purge overlapping exits before starting the next independent period.
    # An incomplete case stays incomplete and cannot be replaced by a case
    # chosen after seeing the outcomes.
    development = cases[:CASES_PER_PERIOD]
    holdout = [c for c in cases[CASES_PER_PERIOD:]
               if date.fromisoformat(c["decision_day"]) > development[-1]["end_day"]][:CASES_PER_PERIOD]
    report.update(development_pairs=[c["receipt_id"] for c in development],
                  holdout_pairs=[c["receipt_id"] for c in holdout])
    if len(holdout) < CASES_PER_PERIOD:
        return {**report, "status": "collecting_holdout"}
    frozen = development + holdout
    revisions = (await db.execute(select(storage.Stage.id, storage.Stage.summary_json["manifest"])
        .join(storage.Workflow).where(storage.Workflow.user_id == owner, storage.Workflow.portfolio == portfolio,
        storage.of_kind("revision"), storage.Stage.id.in_({case["revision_id"] for case in frozen})))).all()
    manifests = dict(revisions)
    cohorts = []
    for case in frozen:
        stocks = manifests.get(case["revision_id"], {}).get("stocks", [])
        proposed = {row["listing"] for row in case["rows"] if row["side"] and row["raw_units"]
                    and Decimal(row["raw_units"]) > ZERO}
        case["stocks"] = {stock["listing"]: stock for stock in stocks if stock["listing"] in proposed}
        cohorts.append({"manifest": {"stocks": list(case["stocks"].values())}, "screen_day": case["decision_day"]})
    fees = defaultdict(list)
    orders = (await db.execute(charge_orders(db, owner, portfolio))).scalars().all()
    for receipt in orders:
        order = receipt.details
        # Use only trades before the first decision. No holdout order can tune the model.
        if order["trade_date"] < development[0]["decision_day"]:
            fees[order["side"]].append((Decimal(order["notional"]), Decimal(order["charges"])))
    if any(len(fees[s]) < MIN_COMPARABLE_ORDERS for s in {"BUY", "SELL"}):
        return {**report, "status": "waiting_for_broker_charges", "training_charge_orders": {s: len(v) for s, v in fees.items()}}
    benchmark = INDIA_BENCHMARK if market == "india" else US_BENCHMARK
    outcomes, _, archive_status = await load_outcomes(db, portfolio, cohorts, benchmark, now, now, HORIZON)
    actual = await db.run_sync(attributed_orders, owner, portfolio, orders)
    measured, incomplete = [], Counter()
    for case in frozen:
        value, reason = case_values(case, outcomes, fees, market, actual)
        if reason:
            incomplete[reason] += 1
        measured.append(value)
    report.update(archive_status=archive_status, incomplete=dict(incomplete),
                  measured_development=sum(v is not None for v in measured[:CASES_PER_PERIOD]),
                  measured_holdout=sum(v is not None for v in measured[CASES_PER_PERIOD:]))
    if incomplete:
        return {**report, "status": "waiting_for_comparable_evidence"}
    train = aggregate(measured[:CASES_PER_PERIOD])
    winner = max((p for p in POLICIES[1:] if train[p]["changed_cases"] >= MIN_CHANGED_CASES or p == CURRENT),
                 key=lambda p: (train[p]["lift_over_current_bps"], p == CURRENT, -int(p)))
    test = aggregate(measured[CASES_PER_PERIOD:])
    candidate = test[winner]
    passed = (winner != CURRENT and candidate["changed_cases"] >= MIN_CHANGED_CASES and
              candidate["improved_cases"] * 2 > candidate["changed_cases"] and
              min(candidate["lift_over_current_bps"], candidate["high_charge_lift_bps"]) > 0)
    result = {**report, "status": "holdout_passed" if passed else "holdout_no_supported_change",
              "candidate_sessions": int(winner), "current_sessions": int(CURRENT),
              "development": train, "holdout": test}
    await db.run_sync(_lock_owner, owner)
    race = await db.run_sync(status, owner, portfolio)
    if race["result"]:
        return race["result"]
    db.add(ZerodhaAuditLog(user_id=owner, action=CALIBRATION, details={
        "version": VERSION, "portfolio": portfolio, "result": result,
    }))
    await db.flush()
    return result
