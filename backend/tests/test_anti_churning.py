from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.domains.portfolio_trades.anti_churning import (
    Policy, completed_after, confirmed_decline, evaluate, open_lots, score_signature,
)


def fill(day, units, side="BUY", *, ident="lot", stamp=True, final=1, score=75):
    return SimpleNamespace(id=ident, trade_date=day, quantity=units, side=side,
        executed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) if stamp else None,
        purchase_workflow_final_id=final, purchase_final_score=score)


def row(score=75, action="Hold", eligible=False, **extra):
    return dict(status="Complete", aggregation="scorecard-mean-v1", formula_version="test-v1", scores={"csv": score}, final=score,
                action=action, trade_eligible=eligible, **extra)


days = [date(2026, 12, 1) + timedelta(days=i) for i in range(18)]
days = [day for day in days if day.weekday() < 5]


def review(**kwargs):
    defaults = dict(row=row(60), holding=Decimal(5), lots=[(fill(days[-2], 5), Decimal(5))],
                    data_issue=None, sessions=days, purchase_rows={1: row()},
                    daily_rows={days[-2]: row(60), days[-1]: row(60)}, threat="No verified material threat",
                    chart="Allocation-led", rank=40, max_stocks=25, recent_sale=False)
    return evaluate(**(defaults | kwargs))


def test_recent_buy_is_not_discretionary_sale():
    result = review()
    assert result["decision"] == "Hold"
    assert result["max_sell_quantity"] == "0"


def test_verified_threat_bypasses_hold_but_is_not_an_order():
    assert review(threat="Verified major threat")["decision"] == "Manual Review"
    assert review(chart="Chart exit supported")["decision"] == "Manual Review"


def test_missing_or_incomparable_scores_do_not_authorize_exit():
    lots = [(fill(days[0], 5), Decimal(5))]
    assert review(lots=lots, purchase_rows={})["decision"] == "Manual Review"
    assert review(lots=lots, row=row(60) | {"scores": {"other": 60}})["decision"] == "Manual Review"
    assert review(data_issue="FIFO mismatch")["decision"] == "Manual Review"


def test_persistence_requires_consecutive_completed_sessions():
    assert confirmed_decline(75, {days[-1]: 60, days[-3]: 60}, days) == 1
    assert confirmed_decline(75, {days[-1]: 60, days[-2]: 60}, days) == 2
    assert confirmed_decline(75, {days[-2]: 60}, days) == 0


def test_recent_topup_does_not_reset_older_fifo():
    lots = [(fill(days[0], 3), Decimal(3)), (fill(days[-1], 2, ident="topup"), Decimal(2))]
    result = review(lots=lots)
    assert result["max_sell_quantity"] == "3"
    assert result["decision"] == "Manual Review"


def test_fifo_and_missing_trade_order():
    old, new = fill(days[0], 6), fill(days[1], 3, ident="new")
    lots, err = open_lots([new, old, fill(days[2], 4, "SELL", ident="sale")])
    assert err is None and [qty for _, qty in lots] == [Decimal(2), Decimal(3)]
    assert open_lots([old, fill(days[0], 2, "SELL", stamp=False)])[1]
    assert open_lots([fill(days[0], 2, "SELL")])[1]


def test_buy_requires_eligible_signal_and_verified_evidence():
    args = dict(holding=Decimal(0), lots=[], row=row(75, "Buy New", True), chart="Verified buy setup", rank=5)
    assert review(**args)["decision"] == "Buy New"
    assert review(**(args | {"threat": "Inconclusive"}))["decision"] == "Watchlist"
    assert review(**(args | {"recent_sale": True}))["decision"] == "Watchlist"
    assert review(**(args | {"row": row(75, "Buy New", False)}))["decision"] == "Watchlist"


def test_rank_buffer_and_calendar():
    assert completed_after(days[-2], days) == 1
    assert completed_after(days[0], days) == len(days) - 1
    assert completed_after(days[0], []) is None
    assert review(lots=[(fill(days[0], 5), Decimal(5))], rank=30)["decision"] == "Hold"


def test_original_thesis_invalidation_respects_fifo_lots():
    lots = [(fill(days[0], 3), Decimal(3)), (fill(days[-1], 2, ident="topup"), Decimal(2))]
    decision = review(lots=lots, row=row(25, "Sell All", True), chart="Original thesis invalidated")
    assert decision["decision"] == "Trim" and decision["max_sell_quantity"] == "3"
    assert review(row=row(25, "Sell All", True), chart="Original thesis invalidated")["decision"] == "Manual Review"


def test_server_plan_rejects_disallowed_and_aggregate_limits():
    import pytest
    from app.domains.portfolio_trades.anti_churning_service import validate_plan
    candidate = dict(decision="Buy New", reference_price="10", max_buy_amount="100",
                     max_sell_quantity="0", reason="Verified setup")
    plan = dict(assets="1000", available_cash="200", weekly_sell_budget="100",
                holding_count=24, max_stocks=25, rows={"A":candidate,"B":candidate,
                "C":dict(candidate,decision="Hold"),"D":dict(candidate,decision="Trim",max_sell_quantity="4")})
    validate_plan(plan,[("A","BUY",5,None),("D","SELL",4,None)])
    for orders in ([("C","BUY",1,None)],[("A","BUY",10,None)],[("A","BUY",5,None),("B","BUY",5,None)],
                   [("D","SELL",5,None)],[("A","BUY",5,None),("A","BUY",5,None)]):
        with pytest.raises(ValueError):
            validate_plan(plan,orders)


def test_session_calendar_market_specific():
    from app.domains.portfolio_trades.anti_churning_service import schedule_for
    now = datetime(2026,12,20,12,tzinfo=timezone.utc)
    assert max(schedule_for("india", now)) == date(2026,12,18)
    assert max(schedule_for("us", now)) == date(2026,12,18)
