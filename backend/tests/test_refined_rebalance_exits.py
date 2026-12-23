from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.domains.portfolio_trades.anti_churning import Policy
from app.domains.portfolio_trades.anti_churning_service import apply_sale_budget
from app.domains.portfolio_trades.exit_evidence import original_support
from app.domains.portfolio_trades.exit_replay import RESULT, measure, passed_replay, summary
from app.domains.portfolio_trades.refined_exits import VERSION, refined_exit
from app.domains.zerodha.audit import ZerodhaAuditLog


def baseline(*, persistent="100", threat="Inconclusive — fresh verified threat assessment unavailable",
             thesis="Unverified", blockers=(), price="100"):
    return {"decision": "Hold", "holding_quantity": "100", "deteriorating_fifo_quantity": persistent,
            "mature_fifo_quantity": "100", "checks": {"threat": threat, "thesis": thesis},
            "exit_blockers": list(blockers), "reference_price": price, "max_sell_quantity": "0",
            "rank": 30}


@pytest.mark.parametrize("market,expected", [("india", "4"), ("us", "4.95049504")])
def test_routine_trim_uses_evidence_and_respects_budget_and_market_rounding(market, expected):
    result = refined_exit(baseline(), {"action": "Hold"}, Decimal(100), Decimal(100000), Policy())
    assert result["decision"] == "Trim"
    assert Decimal(result["max_sell_quantity"]) == 20
    assert result["exit_caution"]
    apply_sale_budget({"X": result}, market, Decimal(500), Decimal(0), Decimal(100000))
    assert result["max_sell_quantity"] == expected


def test_exposure_trim_uses_verified_excess_settled_units_and_no_rank_signal():
    row = {"action": "Hold"}
    assert refined_exit(baseline(persistent="0"), row, Decimal(100), Decimal(100000), Policy())["decision"] == "Hold"
    candidate = refined_exit(baseline(persistent="0"), row, Decimal(4), Decimal(85000), Policy())
    assert Decimal(candidate["max_sell_quantity"]) == 4
    assert candidate["reason"] == "Material position-limit breach"
    blocked = refined_exit(baseline(blockers=[{"code": "cross_venue", "reason": "Unverified venue"}]),
                           row, Decimal(100), Decimal(85000), Policy())
    assert blocked["max_sell_quantity"] == "0"


def test_sell_all_needs_full_evidence_and_urgent_event_only_flags_review():
    row = {"action": "Sell All", "trade_eligible": True}
    verified = baseline(
        threat="No verified material threat", thesis="Original thesis invalidated")
    assert refined_exit(verified, row, Decimal(100), Decimal(100000), Policy())["decision"] == "Sell All"
    assert refined_exit(verified, row, Decimal(99), Decimal(100000), Policy())["decision"] == "Trim"
    unknown = baseline(thesis="Original thesis invalidated")
    assert refined_exit(unknown, row, Decimal(100), Decimal(100000), Policy())["decision"] == "Trim"
    urgent = refined_exit(baseline(threat="Verified major threat", persistent="0"), {},
                         Decimal(100), Decimal(100000), Policy())
    assert urgent["decision"] == "Manual Review"
    assert urgent["max_sell_quantity"] == "0"


def test_old_frozen_support_reuses_verified_adjusted_anchor():
    purchase = SimpleNamespace(trade_date=date(2026,7,1), purchase_setup={
        "session": "2026-06-30", "support": 96, "close": 100, "basis": "venue-raw", "feed": None,
    })
    window = {"basis": "venue-raw", "feed": None, "source": "archive",
              "bars": [("2026-06-30", (50,51,49,50,100)), ("2026-12-22", (45,46,44,45,200))]}
    assert original_support({}, window, purchase, None, "india")[0] == 48
    assert original_support({}, {**window, "basis": "different"}, purchase, None, "india")[0] is None


def test_after_cost_comparison_requires_costs_and_scopes_live_activation():
    case = {"final_id": 1, "entry_day": "2026-12-02", "decision_day": "2026-12-01", "assets": "10000", "rows": [
        {"listing": "NSE:FIXTURE", "stock": {"listing": "NSE:FIXTURE", "isin": "INE001A01010"},
         "current": "0", "refined": "5", "price": "100", "price_verified": True},
    ]}
    outcomes = {("NSE:FIXTURE", "2026-12-01", "INE001A01010"): {"return": -10}}
    assert measure(case, outcomes, {"SELL": []}, {}, "india")[0] is None
    fees = {"SELL": [(Decimal(500), Decimal(charge)) for charge in (1,2,3)]}
    measured, reason = measure(case, outcomes, fees, {}, "india")
    assert reason is None
    values = summary([measured])
    assert values["current_net_bps"] == 0
    assert values["refined_net_bps"] == 48
    assert values["high_charge_lift_bps"] == 47
    assert values["refined_turnover_bps"] == 500

    engine = create_engine("sqlite://")
    ZerodhaAuditLog.__table__.create(engine)
    with Session(engine) as db:
        db.add(ZerodhaAuditLog(user_id=1, action=RESULT, details={
            "portfolio": "india", "version": VERSION, "policy_revision": 4, "result": {"status": "holdout_passed"},
        }))
        db.flush()
        assert passed_replay(db, 1, "india", 4)
        assert not passed_replay(db, 2, "india", 4)
        assert not passed_replay(db, 1, "indmoney_us", 4)
        assert not passed_replay(db, 1, "india", 5)
    engine.dispose()
