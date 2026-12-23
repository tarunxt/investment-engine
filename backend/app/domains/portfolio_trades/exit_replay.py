"""Compare the existing and refined sell previews on frozen, paid-cost evidence."""
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.domains.scorecards.evaluation import INDIA_BENCHMARK, US_BENCHMARK
from app.domains.scorecards.og_advice_sources import manifest_identity
from app.domains.scorecards.strategy_archive_outcomes import load_outcomes
from app.domains.scorecards.technical_sources import read_verified_calendar_events, session_calendar
from app.domains.scorecards.us_market import sessions as us_sessions
from app.domains.zerodha.audit import ZerodhaAuditLog

from .anti_churning_settings import read_settings
from .basket_receipts import _events, _lock_owner, _market
from .broker_charges import charge_orders
from .imports import MARKET_TIME
from .refined_exits import SELL_ACTIONS, VERSION

PAIR = "portfolio_refined_exit_pair"
RESULT = "portfolio_refined_exit_replay"
ZERO = Decimal(0)


def scoped(db, owner, portfolio, action, revision):
    details = ZerodhaAuditLog.details
    return _events(db, owner, portfolio, action).where(
        details["version"].as_string() == VERSION, details["policy_revision"].as_integer() == revision)


def saved_result(db, owner, portfolio, revision):
    return db.scalar(scoped(db, owner, portfolio, RESULT, revision).order_by(ZerodhaAuditLog.id).limit(1))


def passed_replay(db, owner, portfolio, revision):
    result = saved_result(db, owner, portfolio, revision)
    return result.id if result and result.details["result"]["status"] == "holdout_passed" else None


def existing(db, owner, portfolio, revision, final_id):
    return db.scalar(scoped(db, owner, portfolio, PAIR, revision).where(
        ZerodhaAuditLog.details["final_id"].as_integer() == final_id).limit(1))


def freeze_exit_pair(checked, lines, manifest, portfolio, now):
    market = _market(portfolio)
    stocks = {stock["listing"]: stock for stock in manifest.get("stocks", [])}
    captured = {line["listing"]: line for line in lines}
    rows = []
    for key, candidate in checked["refined_rows"].items():
        line = captured.get(key, {})
        baseline = Decimal(line["guarded_units"]) if line.get("side") == "SELL" else ZERO
        refined = Decimal(candidate["max_sell_quantity"]) if candidate["decision"] in SELL_ACTIONS else ZERO
        if not (baseline or refined):
            continue
        stock = stocks.get(key, {})
        rows.append({"listing": key, "stock": {field: stock.get(field) for field in ("listing", "isin", "identity")},
                     "current": str(baseline), "refined": str(refined), "price": candidate["reference_price"],
                     "price_verified": bool(line.get("price_verified") and candidate["reference_price"])})
    return {"version": VERSION, "portfolio": portfolio, "policy_revision": checked["policy_revision"] or 0,
            "policy_settings": checked["policy_settings"], "final_id": checked["final_id"],
            "snapshot_id": checked["snapshot_id"], "checked_at": checked["checked_at"], "assets": checked["assets"],
            "snapshot_issue": checked["snapshot_issue"], "decision_day": now.astimezone(MARKET_TIME[market]).date().isoformat(),
            "rows": rows}


async def status(db, owner, portfolio):
    revision = (await read_settings(db, owner, portfolio))["revision"]
    pairs = await db.run_sync(lambda session: session.scalar(select(func.count()).select_from(
        scoped(session, owner, portfolio, PAIR, revision).subquery())))
    recorded = await db.run_sync(saved_result, owner, portfolio, revision)
    report = recorded.details["result"] if recorded else None
    return {"version": VERSION, "policy_revision": revision, "enabled": bool(report and report["status"] == "holdout_passed"),
            "captured_pairs": pairs, "result": report}


def cohorts(entries, schedule, horizon):
    cases, seen, exclusions = [], set(), Counter()
    sessions = sorted(date.fromisoformat(day) for day in schedule)
    for event in entries:
        item = event.details
        if item["snapshot_issue"] or not item["assets"] or Decimal(item["assets"]) <= ZERO:
            exclusions["snapshot_or_reconciliation"] += 1
            continue
        day = date.fromisoformat(item["decision_day"])
        future = [session for session in sessions if session > day][:horizon]
        if len(future) < horizon or (future[0] - day).days > 5:
            exclusions["forward_window_pending"] += 1
            continue
        if future[0] in seen:
            exclusions["same_entry_session"] += 1
            continue
        seen.add(future[0])
        cases.append({**item, "receipt_id": event.id, "entry_day": future[0].isoformat(), "end_day": future[-1]})
    return cases, dict(exclusions)


def measure(case, outcomes, fees, actual, market):
    from .after_cost_calibration import fee_range

    totals = {key: {"gross": ZERO, "net": ZERO, "high_net": ZERO, "turnover": ZERO,
                    "matched_charges": 0, "estimated_charges": 0} for key in ("current", "refined")}
    for row in case["rows"]:
        key, day = row["listing"], case["decision_day"]
        identity = manifest_identity(row["stock"], market)
        window = outcomes.get((key, day, identity))
        if not window or not row["price_verified"]:
            return None, "verified_quote_or_outcome_unavailable"
        paid_orders = actual.get((case["final_id"], key, "SELL", case["entry_day"]), ())
        executed = sum((Decimal(order["quantity"]) for order in paid_orders), ZERO)
        paid = sum((Decimal(order["charges"]) for order in paid_orders), ZERO)
        for label, values in totals.items():
            quantity = Decimal(row[label])
            if not quantity:
                continue
            amount = quantity * Decimal(row["price"])
            cost = (paid, paid, paid) if executed == quantity else fee_range(fees, "SELL", amount)
            if cost is None:
                return None, "comparable_broker_charges_unavailable"
            gross = -amount * Decimal(str(window["return"])) / 100
            values["gross"] += gross
            values["net"] += gross - cost[1]
            values["high_net"] += gross - cost[2]
            values["turnover"] += amount
            values["matched_charges" if executed == quantity else "estimated_charges"] += 1
    scale = Decimal(10000) / Decimal(case["assets"])
    return {label: {key: value if key.endswith("charges") else value * scale for key, value in values.items()}
            for label, values in totals.items()}, None


def summary(rows):
    if not rows:
        return None

    def average(values):
        return round(float(sum(values) / len(rows)), 6)

    current, refined = ([row[key] for row in rows] for key in ("current", "refined"))
    deltas = [right["net"] - left["net"] for left, right in zip(current, refined, strict=True)]
    return {
        "cases": len(rows), "changed_cases": sum(left != right for left, right in zip(current, refined, strict=True)),
        "improved_cases": sum(delta > 0 for delta in deltas),
        "lift_bps": average(deltas),
        "high_charge_lift_bps": average(right["high_net"] - left["high_net"]
                                        for left, right in zip(current, refined, strict=True)),
        "current_net_bps": average(row["net"] for row in current),
        "refined_net_bps": average(row["net"] for row in refined),
        "current_turnover_bps": average(row["turnover"] for row in current),
        "refined_turnover_bps": average(row["turnover"] for row in refined),
        "matched_charge_legs": sum(row["matched_charges"] for row in current + refined),
        "estimated_charge_legs": sum(row["estimated_charges"] for row in current + refined),
    }


async def replay(db, owner, portfolio, now=None):
    from .after_cost_calibration import CASES_PER_PERIOD, HORIZON, MIN_CHANGED_CASES, attributed_orders

    now = now or datetime.now(UTC)
    initial = await status(db, owner, portfolio)
    if initial["result"]:
        return initial["result"]
    revision = initial["policy_revision"]
    entries = (await db.execute(scoped(db, owner, portfolio, PAIR, revision)
                               .order_by(ZerodhaAuditLog.created_at, ZerodhaAuditLog.id).limit(501))).scalars().all()
    report = {"version": VERSION, "status": "collecting_pairs", "policy_revision": revision,
              "captured_pairs": len(entries), "mature_pairs": 0, "minimum_per_period": CASES_PER_PERIOD,
              "forward_sessions": HORIZON, "evaluated_at": now.isoformat()}
    if len(entries) > 500:
        return {**report, "status": "evidence_query_bound"}
    if not entries:
        return report
    market = _market(portfolio)
    first = date.fromisoformat(entries[0].details["decision_day"])
    if market == "india":
        events = await read_verified_calendar_events(now, db=db, known_at=now, first_day=first, future_days=0, use_cache=False)
        schedule = session_calendar(now, "NSE", events, sessions=400)
    else:
        schedule = us_sessions(now, 400)
    cases, exclusions = cohorts(entries, schedule, HORIZON)
    report.update(mature_pairs=len(cases), exclusions=exclusions)
    if not cases:
        return report
    development = cases[:CASES_PER_PERIOD]
    holdout = [case for case in cases[CASES_PER_PERIOD:]
               if date.fromisoformat(case["decision_day"]) > development[-1]["end_day"]][:CASES_PER_PERIOD]
    report.update(development_pairs=len(development), holdout_pairs=len(holdout))
    orders = (await db.execute(charge_orders(db, owner, portfolio).limit(20001))).scalars().all()
    if len(orders) > 20000:
        return {**report, "status": "evidence_query_bound"}
    fees = defaultdict(list)
    for receipt in orders:
        order = receipt.details
        if order["trade_date"] < development[0]["decision_day"] and order["side"] == "SELL":
            fees["SELL"].append((Decimal(order["notional"]), Decimal(order["charges"])))
    report["training_sell_charge_orders"] = len(fees["SELL"])
    frozen = development + holdout
    requests = [{"manifest": {"stocks": [row["stock"] for row in case["rows"]]},
                 "screen_day": case["decision_day"]} for case in frozen if case["rows"]]
    outcomes, _, archive_status = await load_outcomes(
        db, portfolio, requests, INDIA_BENCHMARK if market == "india" else US_BENCHMARK, now, now, HORIZON,
    ) if requests else ({}, None, "no_proposed_sales")
    actual = await db.run_sync(attributed_orders, owner, portfolio, orders)
    measured, incomplete = [], Counter()
    for case in frozen:
        value, reason = measure(case, outcomes, fees, actual, market)
        if reason:
            incomplete[reason] += 1
        measured.append(value)
    train = summary([row for row in measured[:len(development)] if row is not None])
    untouched = summary([row for row in measured[len(development):] if row is not None])
    report.update(archive_status=archive_status, incomplete=dict(incomplete), development=train, holdout=untouched)
    if len(development) < CASES_PER_PERIOD or len(holdout) < CASES_PER_PERIOD:
        return {**report, "status": "collecting_holdout"}
    if incomplete:
        return {**report, "status": "waiting_for_comparable_evidence"}
    passed = (train["lift_bps"] > 0 and untouched["changed_cases"] >= MIN_CHANGED_CASES
              and untouched["improved_cases"] * 2 > untouched["changed_cases"]
              and min(untouched["lift_bps"], untouched["high_charge_lift_bps"]) > 0)
    report["status"] = "holdout_passed" if passed else "holdout_no_supported_change"
    await db.run_sync(_lock_owner, owner)
    if (await read_settings(db, owner, portfolio))["revision"] != revision:
        return {**report, "status": "policy_revision_changed"}
    previous = await db.run_sync(saved_result, owner, portfolio, revision)
    if previous:
        return previous.details["result"]
    db.add(ZerodhaAuditLog(user_id=owner, action=RESULT, details={
        "version": VERSION, "portfolio": portfolio, "policy_revision": revision, "result": report,
    }))
    await db.flush()
    return report
