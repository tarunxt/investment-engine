from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.domains.portfolio_trades.anti_churning import (
    Policy, completed_after, confirmed_decline, evaluate, open_lots, replacement_review, score_signature,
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


def test_replacement_review_requires_comparable_scores_and_exact_threshold():
    incumbent = row(60.29)
    incompatible = {"NSE:OTHER": row(95) | {"scores": {"another-card": 95}}}
    below = {"NSE:NEAR": row(68.28), **incompatible}
    meets = {"NSE:EXACT": row(68.29), **below}
    assert replacement_review(incumbent, incompatible) == "No top-ranked challenger has a comparable score"
    assert replacement_review(incumbent, below) == "NSE:NEAR (+7.99 pts) is below the 8-point replacement threshold"
    assert replacement_review(incumbent, meets) == (
        "NSE:EXACT (+8 pts) meets the 8-point review threshold. Verified net benefit is unavailable"
    )
    lots = [(fill(days[0], 5), Decimal(5))]
    assert review(lots=lots)["decision"] == "Manual Review"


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


def test_context_reconciles_current_snapshot_and_deduplicates_session_finals():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import app.models  # register referenced tables
    from app.domains.portfolio_trades.anti_churning_service import context, schedule_for
    from app.domains.portfolio_trades.models import PortfolioTrade
    from app.domains.portfolio_trades.reconciliation import save_reconciliation
    from app.domains.portfolio_trades.schemas import ReconciliationStatus
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    from app.domains.zerodha.audit import ZerodhaAuditLog
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    now = datetime(2026,12,20,12,tzinfo=timezone.utc)
    capture = datetime(2026,12,18,11,tzinfo=timezone.utc)
    engine = create_engine("sqlite://")
    for model in (PortfolioTrade, Workflow, Stage, ZerodhaAuditLog, ZerodhaPortfolioSnapshot):
        model.__table__.create(engine)
    with Session(engine) as db:
        snap = ZerodhaPortfolioSnapshot(user_id=1,snapshot_date=capture.date(),market_session_date=capture.date(),
            captured_at=capture, holdings_count=1, holdings_market_value=500, available_margin=100,
            holdings=[dict(tradingsymbol="FIXTURE",exchange="NSE",quantity=5,average_price=100)])
        wf=Workflow(user_id=1,portfolio="india",sequence=1,label="Fixture")
        db.add_all([snap,wf]);db.flush()
        save_reconciliation(db,1,"india",ReconciliationStatus(checked_at=now,snapshot_id=snap.id,snapshot_at=capture,
            holding_count=1,reconciled_count=1))
        attempt=Stage(workflow_id=wf.id,stage="sc1.a.1.test",status="completed",summary_json={"result":{"method":"fixture","weights":{"a":1}}})
        db.add(attempt);db.flush()
        result={"rows":[row(60)|{"listing":"NSE:FIXTURE"}],"attempts":{"csv":attempt.id}}
        for i, stamp in enumerate((datetime(2026,12,17,11,tzinfo=timezone.utc),
                                  datetime(2026,12,18,9,tzinfo=timezone.utc),capture,capture+timedelta(minutes=10))):
            db.add(Stage(workflow_id=wf.id,stage=f"sc1.f.fixture{i}",status="completed",created_at=stamp,
                         summary_json={"result":result|{"rows":[row(60-i)|{"listing":"NSE:FIXTURE"}]}}))
        db.flush()
        data=context(db,1,"india",result,now,schedule_for("india",now))
        assert not data["stale"] and not data["pending"]
        assert data["stale_reason"] is None and data["pending_reason"] is None
        assert len(data["daily"])==2 and data["daily"][date(2026,12,18)]["NSE:FIXTURE"]["final"]==57
        assert data["rows"]["NSE:FIXTURE"]["formula_version"] and data["assets"]==Decimal(600)
        assert data["weekly_sold"]==0
        partial_stamp = capture + timedelta(minutes=20)
        db.add(Stage(workflow_id=wf.id, stage="sc1.f.partial", status="completed", created_at=partial_stamp,
                     summary_json={"result": result | {"rows": [row(25) | {"listing": "NSE:OTHER"}]}}))
        intraday = Stage(workflow_id=wf.id, stage="sc1.r.intraday", status="completed", created_at=capture,
                         summary_json={"manifest": {"as_of": datetime(2026,12,18,9,tzinfo=timezone.utc).isoformat()}})
        db.add(intraday)
        db.flush()
        db.add(Stage(workflow_id=wf.id, stage="sc1.f.intraday", status="completed", created_at=partial_stamp,
                     summary_json={"result": result | {"revision_id": intraday.id,
                                                      "rows": [row(58) | {"listing": "NSE:FIXTURE"}]}}))
        db.flush()
        data = context(db, 1, "india", result, now, schedule_for("india", now))
        assert data["daily"][date(2026,12,18)]["NSE:FIXTURE"]["final"] == 57
        assert data["daily"][date(2026,12,17)]["NSE:FIXTURE"]["final"] == 58
    engine.dispose()


def test_us_context_preserves_unmapped_holdings_and_owner_boundary():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import app.models
    from app.domains.portfolio_trades.anti_churning_service import context, schedule_for
    from app.domains.portfolio_trades.models import PortfolioTrade
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    from app.domains.zerodha.audit import ZerodhaAuditLog
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    now=datetime(2026,12,20,12,tzinfo=timezone.utc)
    stamp=datetime(2026,12,18,22,tzinfo=timezone.utc)
    engine=create_engine("sqlite://")
    for model in (PortfolioTrade,Workflow,Stage,ZerodhaAuditLog,IndMoneyUsPortfolioSnapshot):
        model.__table__.create(engine)
    with Session(engine) as db:
        for owner in (1,2):
            db.add(IndMoneyUsPortfolioSnapshot(user_id=owner, snapshot_date=stamp.date(), market_session_date=stamp.date(),
                captured_at=stamp,raw_text="synthetic",holdings_count=1,current_value=100*owner,wallet_balance=50,
                holdings=[dict(symbol="OTHER" if owner==2 else "FIXTURE",quantity=1.5,average_price=60)]))
        db.flush()
        data=context(db,1,"indmoney_us",{"rows":[]},now,schedule_for("us",now))
        assert data["assets"]==Decimal(150) and data["rows"].keys()=={"US:FIXTURE"}
        assert data["pending"] and not data["stale"]
        assert data["pending_reason"] == "Broker trade reconciliation unavailable"
        assert data["by_key"]["US:FIXTURE"][0].quantity==Decimal("1.5")
        # A weekend/manual capture with no verified trading session remains
        # blocked; reconciled quantities must not imply a current valuation.
        snap = db.get(IndMoneyUsPortfolioSnapshot, data["snap"].id)
        snap.market_session_date = None
        db.flush()
        unknown = context(db,1,"indmoney_us",{"rows":[]},now,schedule_for("us",now))
        assert unknown["stale"] and "no verified market session" in unknown["stale_reason"]
    engine.dispose()


def test_historical_replay_uses_fifo_fragments_and_real_sale_notional():
    from app.domains.portfolio_trades.anti_churning_replay import protection_replay
    def trade(day, qty, price, side, key):
        return SimpleNamespace(trade_date=day, quantity=Decimal(qty), price=Decimal(price),
            side=side, trade_key=key, isin="INE123A01012", exchange="NSE", symbol="TEST",
            executed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc))
    trades = [trade(days[0], 2, 10, "BUY", "a"), trade(days[-3], 3, 12, "BUY", "b"),
              trade(days[-1], 4, 15, "SELL", "c")]
    r = protection_replay(trades, days)
    assert r["sell_fills"] == r["protected_window_sell_fills"] == 1
    assert Decimal(r["early_sell_notional"]) == 30
    assert Decimal(r["early_sale_gross_pnl"]) == 6
    assert Decimal(r["illustrative_early_sale_fees"]["10"]) == Decimal(".03")


def test_risk_only_endpoint_and_worker_are_analysis_scoped():
    from app.core.recovery import ANTI_CHURN_RISK_TASK, RECOVERY_TASKS
    from app.domains.portfolio_trades.anti_churning_risk import BUDGET
    assert ANTI_CHURN_RISK_TASK in RECOVERY_TASKS and BUDGET == 5


def test_risk_admission_read_preserves_declined_ceiling(monkeypatch):
    import asyncio
    import pytest
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.domains.portfolio_trades import anti_churning_risk as risk
    from app.domains.runs import spend_guard

    monkeypatch.setattr(risk, "read_stage_models", AsyncMock(return_value={"threats": ["deepseek::deepseek-v4-flash"]}))
    monkeypatch.setattr(spend_guard, "request_quote", lambda *args: (_ for _ in ()).throw(spend_guard.SpendLimitError("No verified all-in INR ceiling")))
    with pytest.raises(HTTPException, match="No verified all-in INR ceiling"):
        asyncio.run(risk.quoted_model(None, 1, 500))
    monkeypatch.setattr(spend_guard, "request_quote", lambda *args: (501, "fixture"))
    with pytest.raises(HTTPException, match="allowance"):
        asyncio.run(risk.quoted_model(None, 1, 500))
    monkeypatch.setattr(spend_guard, "request_quote", lambda *args: (500, "fixture"))
    assert asyncio.run(risk.quoted_model(None, 1, 500)) == ("deepseek", "deepseek-v4-flash")

    final = SimpleNamespace(id=88, data={"revision_id": 77}, result_json={}, row=SimpleNamespace(workflow_id=9))
    monkeypatch.setattr(risk, "enabled_for", AsyncMock(return_value=True))
    monkeypatch.setattr(risk.storage, "lookup", AsyncMock(return_value=final))
    monkeypatch.setattr(risk.storage, "latest_final", AsyncMock(return_value=final))
    preflight = AsyncMock(side_effect=HTTPException(422, "No verified all-in INR ceiling"))
    monkeypatch.setattr(risk, "risk_preflight", preflight)
    db = SimpleNamespace(scalar=AsyncMock(return_value=None))
    for portfolio in ("india", "indmoney_us"):
        result = asyncio.run(risk.settings(db, 1, portfolio, 88))
        assert result["status"] == "admission_blocked" and result["attempt_id"] is None
        assert result["notice"] == "No verified all-in INR ceiling"
    assert preflight.await_count == 2


def test_risk_uses_only_quoted_owner_selected_fallback_within_cap(monkeypatch):
    import asyncio
    import pytest
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.domains.portfolio_trades import anti_churning_risk as risk
    from app.domains.runs import spend_guard

    chosen = AsyncMock(return_value={"threats": ["one::unquoted", "two::expensive", "three::verified"]})
    monkeypatch.setattr(risk, "read_stage_models", chosen)
    calls = []

    def quote(provider, model):
        calls.append((provider, model))
        if model == "unquoted":
            raise spend_guard.SpendLimitError("No verified all-in INR ceiling")
        return (501 if model == "expensive" else 500, "fixture")

    monkeypatch.setattr(spend_guard, "request_quote", quote)
    assert asyncio.run(risk.quoted_model(None, 1, 500)) == ("three", "verified")
    assert calls == [("one", "unquoted"), ("two", "expensive"), ("three", "verified")]
    chosen.return_value = {"threats": ["one::unquoted", "two::expensive"]}
    with pytest.raises(HTTPException, match="No verified all-in INR ceiling"):
        asyncio.run(risk.quoted_model(None, 1, 500))


def test_replay_thresholds_share_verified_cohort_and_exclude_incomplete_fills():
    from app.domains.portfolio_trades.anti_churning_replay import protection_replay
    calendar = [date(2026, 10, 1) + timedelta(days=i) for i in range(72)]
    calendar = [day for day in calendar if day.weekday() < 5]
    def trade(i, qty, price, side, symbol, key):
        day = calendar[i]
        return SimpleNamespace(trade_date=day, quantity=Decimal(qty), price=Decimal(price),
            side=side, trade_key=key, isin=None, exchange="NSE", symbol=symbol,
            executed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc))
    trades = [
        trade(-8, 3, 10, "BUY", "VERIFIED", "a"),
        trade(-1, 3, 12, "SELL", "VERIFIED", "b"),
        trade(-2, 1, 10, "BUY", "INCOMPLETE", "c"),
        trade(-1, 2, 12, "SELL", "INCOMPLETE", "d"),
    ]
    r = protection_replay(trades, calendar)
    assert (r["sell_fills"], r["verified_sell_fills"], r["unknown_sell_fills"]) == (2, 1, 1)
    assert Decimal(r["matched_sell_notional"]) == 36
    assert Decimal(r["matched_gross_pnl"]) == 6
    assert r["protected_window_sell_fills"] == 1
    assert Decimal(r["early_sell_notional"]) == 36
    assert [r["threshold_sensitivity"][str(n)]["protected_window_sell_fills"] for n in (5, 10, 15, 20)] == [0, 1, 1, 1]
    assert r["calibration_status"] == "insufficient_counterfactual_evidence"


def test_replay_excludes_ambiguous_same_day_execution_and_unknown_calendar_age():
    from app.domains.portfolio_trades.anti_churning_replay import protection_replay

    def trade(day, side, symbol, key, stamp):
        return SimpleNamespace(trade_date=day, quantity=Decimal(1), price=Decimal(10),
            side=side, trade_key=key, isin=None, exchange="NSE", symbol=symbol,
            executed_at=stamp)
    trades = [
        trade(days[-1], "BUY", "AMBIGUOUS", "a", None),
        trade(days[-1], "SELL", "AMBIGUOUS", "b", None),
        trade(days[0] - timedelta(days=1), "BUY", "OLD", "c", None),
        trade(days[-1], "SELL", "OLD", "d", None),
    ]
    r = protection_replay(trades, days)
    assert r["unknown_sell_fills"] == r["sell_fills"] == 2
    assert r["verified_sell_fills"] == r["protected_window_sell_fills"] == 0
    assert Decimal(r["matched_sell_notional"]) == 0


def test_india_score_projects_only_frozen_isin_and_explicit_execution_alias():
    from app.domains.portfolio_trades.anti_churning_service import india_execution_lineage, project_scores
    from app.domains.portfolio_trades.reconciliation import Holding
    isin = "INE123A01016"
    holding = Holding("EXAMPLE", "BSE:EXAMPLE", isin, Decimal(5), Decimal(100))
    rows = {"NSE:EXAMPLE": row(75) | {"listing": "NSE:EXAMPLE", "trade_eligible": True}}
    stock = {"listing": "NSE:EXAMPLE", "isin": isin, "venue_listings": ["NSE:EXAMPLE", "BSE:EXAMPLE"]}
    manifest = {"stocks": [stock], "listing_aliases": {"BSE:EXAMPLE": "NSE:EXAMPLE"}}
    projected, exact = india_execution_lineage(rows, [holding], manifest)
    assert projected == {"BSE:EXAMPLE": "NSE:EXAMPLE"}
    assert exact == {"NSE:EXAMPLE": isin, "BSE:EXAMPLE": isin}
    resolved = project_scores(rows, projected)
    assert set(resolved) == {"BSE:EXAMPLE"}
    assert resolved["BSE:EXAMPLE"]["final"] == 75
    assert not resolved["BSE:EXAMPLE"]["trade_eligible"]
    assert rows["NSE:EXAMPLE"]["trade_eligible"]  # frozen source untouched
    assert not india_execution_lineage(rows, [holding], {**manifest, "listing_aliases": {}})[0]
    wrong = Holding("EXAMPLE", "BSE:EXAMPLE", "INE456A01010", Decimal(5), Decimal(100))
    assert not india_execution_lineage(rows, [wrong], manifest)[0]
    both = Holding("EXAMPLE", "NSE:EXAMPLE", isin, Decimal(2), Decimal(100))
    assert not india_execution_lineage(rows, [holding, both], manifest)[0]
    assert not india_execution_lineage({**rows, "BSE:EXAMPLE": row(60)}, [holding], manifest)[0]
    assert not india_execution_lineage(rows, [holding], {**manifest, "stocks": [stock, {"listing": "BSE:OTHER", "isin": isin}]})[0]


def test_add_is_not_subject_to_disposal_fifo_or_purchase_score_gate():
    args = dict(row=row(83, "Add more", True), chart="Verified buy setup", rank=8, purchase_rows={})
    decision = review(**args)
    assert decision["decision"] == "Add more"
    assert decision["max_sell_quantity"] == "0"
    assert decision["mature_fifo_quantity"] == "0"
    assert decision["protected_fifo_quantity"] == "5"
    assert not decision["entry_blockers"]
    assert "fifo" in {b["code"] for b in decision["exit_blockers"]}
    # A recent trim is not followed by an automatic buy-back.
    blocked = review(**(args | {"recent_sale": True}))
    assert blocked["decision"] not in ("Buy New", "Add more")
    assert "reentry" in {b["code"] for b in blocked["entry_blockers"]}
    for extra in ({"threat": "Inconclusive"}, {"chart": "Unverified"},
                  {"data_issue": "FIFO mismatch"}, {"recent_sale": None}, {"sessions": []}):
        assert review(**(args | extra))["decision"] not in ("Buy New", "Add more")


def test_mature_invalidated_thesis_requires_review_even_without_score_decline():
    lots = [(fill(days[0], 5), Decimal(5))]
    decision = review(lots=lots, row=row(78), chart="Original thesis invalidated", rank=5)
    assert decision["decision"] == "Manual Review"
    assert decision["max_sell_quantity"] == "0"
    assert decision["mature_fifo_quantity"] == "5"


def test_india_rollover_reads_verified_annual_source_and_fails_closed(monkeypatch):
    import asyncio
    import json
    from unittest.mock import AsyncMock
    from app.domains.scorecards import technical_sources as source
    from app.domains.portfolio_trades.anti_churning_service import schedule_for, forward_sessions, projected_expiry

    # Synthetic dated annual-calendar fixture, not a claim about an actual
    # 2027 holiday. A venue closure must not leak across the exchange.
    year_events = [{"date": "2027-01-04", "closed_exchanges": ["NSE"], "open_exchanges": []},
                   {"date": "2027-01-26", "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []}]
    async def cache_get(key):
        return json.dumps(year_events) if key.endswith(":2027") else None
    redis = SimpleNamespace(get=AsyncMock(side_effect=cache_get))
    monkeypatch.setattr(source, "redis_client", lambda: redis)
    now = datetime(2027, 1, 4, 12, tzinfo=timezone.utc)
    events = asyncio.run(source.read_verified_calendar_events(now))
    assert len(events) == 2
    assert not schedule_for("india", now)
    assert max(schedule_for("india", now, events, "NSE")) == date(2027, 1, 1)
    assert max(schedule_for("india", now, events, "BSE")) == date(2027, 1, 4)
    assert date(2026, 12, 31) in schedule_for("india", now, events)
    before = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    assert forward_sessions("india", before, [], "NSE") == []
    future = forward_sessions("india", before, events, "NSE")
    assert future[0] == date(2027, 1, 1)
    assert date(2027, 1, 4) not in future
    assert projected_expiry(1, future) == "2027-01-01"
    assert projected_expiry(100, future) is None
    # Malformed or unavailable annual receipt cannot confer coverage.
    redis.get = AsyncMock(return_value='not json')
    assert asyncio.run(source.read_verified_calendar_events(now)) == []


def test_configurable_policy_defaults_and_validation():
    import pytest
    from pydantic import ValidationError
    from app.domains.portfolio_trades.anti_churning_settings import PolicyValues, PolicyUpdate

    assert PolicyValues().to_policy() == Policy()
    changed = PolicyValues(protection_sessions=5, decline_points=5, reentry_sessions=7,
                           confirmation_sessions=1, cash_reserve_fraction=0.08)
    assert changed.to_policy().cash_reserve_fraction == Decimal("0.08")
    assert PolicyValues.from_policy(changed.to_policy()) == changed
    for invalid in ({"protection_sessions": 0}, {"reentry_sessions": -1},
                    {"confirmation_sessions": 0}, {"decline_points": float("nan")},
                    {"cash_reserve_fraction": 1.01}, {"weight_tolerance": 0},
                    {"require_threat": False}):
        with pytest.raises(ValidationError):
            PolicyValues.model_validate(invalid)
    with pytest.raises(ValidationError):
        PolicyUpdate(revision=-1, values=changed)


def test_modified_fifo_and_deterioration_thresholds_do_not_override_evidence():
    from app.domains.portfolio_trades.anti_churning_settings import PolicyValues

    args = dict(lots=[(fill(days[-7], 5), Decimal(5))], row=row(69, "Sell All", True),
                daily_rows={days[-2]: row(69), days[-1]: row(69)}, chart="Original thesis invalidated")
    assert review(**args)["decision"] != "Sell All"
    policy = PolicyValues(protection_sessions=5, decline_points=5).to_policy()
    result = review(**args, policy=policy)
    assert result["decision"] == "Sell All"
    assert result["fifo_lots"][0]["remaining_sessions"] == 0
    assert review(**args, policy=policy, threat="Inconclusive")["decision"] != "Sell All"


def test_server_validation_uses_saved_cash_reserve_and_weight_settings():
    import pytest
    from app.domains.portfolio_trades.anti_churning_service import validate_plan
    from app.domains.portfolio_trades.anti_churning_settings import PolicyValues

    candidate = dict(decision="Buy New", reference_price="10", max_buy_amount="100",
                     max_sell_quantity="0", reason="Verified setup")
    plan = dict(assets="1000", available_cash="200", weekly_sell_budget="100",
                holding_count=24, max_stocks=25, rows={"A":candidate})
    validate_plan(plan, [("A", "BUY", 3, None)])
    plan["policy_settings"] = PolicyValues(cash_reserve_fraction=0.18).model_dump()
    with pytest.raises(ValueError, match="cash reserve"):
        validate_plan(plan, [("A", "BUY", 3, None)])
    plan["policy_settings"] = PolicyValues(weight_tolerance=0.02).model_dump()
    with pytest.raises(ValueError, match="meaningful"):
        validate_plan(plan, [("A", "BUY", 1, None)])


def test_recovery_allows_only_owner_policy_save_and_hypothetical_preview():
    from app.core.recovery import recovery_http_allowed

    for portfolio in ("india", "indmoney_us"):
        base = f"/runs/scorecards/{portfolio}/anti-churning"
        assert recovery_http_allowed("GET", base + "/settings")
        assert recovery_http_allowed("PUT", base + "/settings")
        assert recovery_http_allowed("POST", base + "/preview")
        assert not recovery_http_allowed("POST", base + "/settings")
        assert not recovery_http_allowed("PUT", base + "/preview")
        assert not recovery_http_allowed("PUT", base + "/settings/unexpected")
    assert not recovery_http_allowed("PUT", "/runs/scorecards/other/anti-churning/settings")
    assert not recovery_http_allowed("POST", "/runs/scorecards/other/anti-churning/preview")
    assert not recovery_http_allowed("POST", "/zerodha/orders")


def test_policy_write_persists_across_sessions_and_retries():
    import asyncio
    import pytest
    from importlib import import_module
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import_module("app.models")  # register all relationship targets
    from app.domains.auth.models import User, ActivityLog
    from app.domains.portfolio_trades.anti_churning_settings import (
        PolicyValues, PolicyUpdate, PolicyConflict, read_settings, save_settings,
    )

    engine = create_engine("sqlite://")
    User.__table__.create(engine)
    ActivityLog.__table__.create(engine)

    class AsyncAdapter:
        def __init__(self, session):
            self.session = session
        async def scalar(self, query):
            return self.session.scalar(query)
        async def run_sync(self, fn, *args):
            return fn(self.session, *args)
        def add(self, instance):
            self.session.add(instance)
        async def flush(self):
            self.session.flush()

    async def exercise():
        proposed = PolicyUpdate(revision=0, values=PolicyValues(protection_sessions=5, decline_points=5))
        with Session(engine) as session:
            saved = await save_settings(AsyncAdapter(session), 11, "india", proposed)
            session.commit()
        with Session(engine) as session:
            db = AsyncAdapter(session)
            assert await read_settings(db, 11, "india") == saved
            assert saved["revision"] > 0
            assert saved["values"]["protection_sessions"] == 5
            assert (await read_settings(db, 11, "indmoney_us"))["values"]["protection_sessions"] == 10
            assert (await read_settings(db, 12, "india"))["revision"] == 0
            assert await save_settings(db, 11, "india", proposed) == saved
            with pytest.raises(PolicyConflict):
                await save_settings(db, 11, "india", PolicyUpdate(revision=0, values=PolicyValues(protection_sessions=3)))
            us = await save_settings(db, 11, "indmoney_us", PolicyUpdate(revision=0, values=PolicyValues(protection_sessions=7)))
            session.commit()
        with Session(engine) as session:
            db = AsyncAdapter(session)
            assert await read_settings(db, 11, "india") == saved
            assert await read_settings(db, 11, "indmoney_us") == us
            assert us["values"]["protection_sessions"] == 7

    try:
        asyncio.run(exercise())
    finally:
        engine.dispose()


def test_preview_route_uses_draft_without_writing_or_overriding_evidence(monkeypatch):
    import asyncio
    import pytest
    from fastapi import HTTPException, Response
    from app.domains.portfolio_trades import router as routes, anti_churning_service as service
    from app.domains.portfolio_trades.anti_churning_settings import PolicyPreview, PolicyValues

    saved = PolicyValues()
    async def read(db, owner, portfolio):
        assert owner == 11 and portfolio in ("india", "indmoney_us")
        return {"revision": 3, "values": saved.model_dump(), "defaults": saved.model_dump()}

    def args():
        return dict(lots=[(fill(days[-7], 5), Decimal(5))], row=row(69, "Sell All", True),
                    daily_rows={days[-2]: row(69), days[-1]: row(69)}, chart="Original thesis invalidated")
    async def eval_draft(db, owner, portfolio, final_id, *, max_stocks, policy, include_replay):
        assert owner == 11 and final_id == 42 and max_stocks == 25 and not include_replay
        return {"policy_settings":PolicyValues.from_policy(policy).model_dump(), "policy_revision":None,
                "rows":{"clear":review(**args(), policy=policy), "blocked":review(**args(), policy=policy, threat="Inconclusive")}}

    monkeypatch.setattr(routes, "read_settings", read)
    monkeypatch.setattr(service, "review", eval_draft)
    # A plain object has no DB mutation, flush or commit methods.
    db = object()
    user = SimpleNamespace(id=11)
    for portfolio in ("india", "indmoney_us"):
        response = Response()
        request = PolicyPreview(revision=3, final_id=42, values=PolicyValues(protection_sessions=5, decline_points=5))
        result = asyncio.run(routes.preview_anti_churning_settings(portfolio, request, response, db, user))
        assert result["preview"] and result["base_policy_revision"] == 3 and result["policy_revision"] is None
        assert result["rows"]["clear"]["decision"] == "Sell All"
        assert result["rows"]["blocked"]["decision"] != "Sell All"
        assert saved.protection_sessions == 10
        assert "no-store" in response.headers["Cache-Control"]
        with pytest.raises(HTTPException) as stale:
            asyncio.run(routes.preview_anti_churning_settings(portfolio, request.model_copy(update={"revision":2}), Response(), db, user))
        assert stale.value.status_code == 409
