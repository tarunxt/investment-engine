from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domains.portfolio_trades.after_cost_calibration import _cohorts, aggregate, case_values, fee_range
from app.domains.portfolio_trades.broker_charges import ChargeReceipt, save_charges
from app.domains.portfolio_trades.paired_baskets import BasketCapture, BasketLine, freeze_lines, quote_available
from app.domains.portfolio_trades.repository import save_fills
from app.domains.portfolio_trades.schemas import Fill
from app.domains.portfolio_trades.service import read_executions
from test_portfolio_buy_history import history_db  # noqa: F401
from test_recommendation_audit_integration import db  # noqa: F401

DAY = date(2026, 12, 16)
NOW = datetime(2026, 12, 16, 19, 24, 15, tzinfo=UTC)


def receipt(market="india", **overrides):
    return ChargeReceipt(**({
        "source": "zerodha_console_execution_charges" if market == "india" else "indmoney_order_details",
        "reference": "broker order receipt", "exchange": "NSE" if market == "india" else "US", "symbol": "FIXTURE",
        "trade_date": DAY, "side": "BUY", "currency": "INR" if market == "india" else "USD",
        "broker_order_id": "verified-order" if market == "india" else None,
        "quantity": "3", "notional": "300.00", "charges": "2.15", "cash_total": "302.15",
        "executed_at": NOW - timedelta(hours=5) if market == "india" else NOW,
    } | overrides))


def execution(market, trade_id, quantity):
    return Fill(trade_id=trade_id, symbol="FIXTURE", trade_date=DAY, executed_at=NOW, side="BUY",
                quantity=quantity, price=100, exchange="NSE" if market == "india" else "US",
                broker_order_id="verified-order" if market == "india" else None)


def test_india_charge_order_is_deduplicated_across_split_fills(history_db):
    save_fills(history_db, 1, "india", [execution("india", "A", 1), execution("india", "B", 2)])
    result = save_charges(history_db, 1, "india", [receipt()])
    assert result == save_charges(history_db, 1, "india", [receipt()])
    assert result[0]["fills"] == 2
    charges = [row.charge for row in read_executions(history_db, 1, "india", 0, 100).rows]
    assert {(c.receipt_id, c.order_charges, c.order_fill_count) for c in charges} == {
        (result[0]["id"], Decimal("2.15"), 2)}
    with pytest.raises(ValueError, match="conflict"):
        save_charges(history_db, 1, "india", [receipt(charges="5.00", cash_total="305")])
    with pytest.raises(ValueError, match="unambiguous"):
        save_charges(history_db, 2, "india", [receipt()])


def test_us_order_detail_requires_unique_confirmed_execution_and_preserves_zero(history_db):
    save_fills(history_db, 1, "us", [execution("us", "A", 3)])
    one = receipt("us", charges="0", cash_total="300")
    assert save_charges(history_db, 1, "indmoney_us", [one])[0]["charges"] == "0"
    save_fills(history_db, 1, "us", [execution("us", "B", 3)])
    with pytest.raises(ValueError, match="unambiguous"):
        save_charges(history_db, 1, "indmoney_us", [one])


def test_capture_records_zero_trades_and_exact_shadow_size():
    body = BasketCapture(sequence=1, final_id=10, revision_id=8, snapshot_id=9, checked_at=NOW,
                         assets=10_000, cash=800, maximum_stocks=25, score_days=5,
                         reserve_pct=5, max_weight_pct=9.5, rows=[{
                             "listing": "NSE:FIXTURE", "raw_action": "Trim", "raw_units": 5, "guarded_units": 0,
                             "weight_difference": "-0.03", "price": 100, "price_at": NOW, "price_source": "Upstox LTP",
                         }])
    review = {"rows": {"NSE:FIXTURE": {"decision": "Hold", "reason": "Protected FIFO", "chart_session": "2026-12-15"}},
              "shadow_rows": {5: {"NSE:FIXTURE": {"decision": "Trim", "max_sell_quantity": "2"}},
                              15: {}, 20: {}}}
    rows = freeze_lines(body, review, "india", NOW)
    assert rows[0]["raw_units"] == "5"
    assert rows[0]["guarded"] == {"5": "2", "10": "0", "15": "0", "20": "0"}
    assert rows[0]["price_verified"] is True


def test_paired_after_cost_values_require_observed_fees_and_full_outcome():
    listing = "NSE:FIXTURE"
    case = {"decision_day": DAY.isoformat(), "assets": "10000", "stocks": {listing: {"isin": "INE001A01013"}},
            "rows": [{"listing": listing, "raw_action": "Trim", "raw_units": "3", "guarded_units": "0",
                      "guarded": {"5": "3", "10": "0", "15": "0", "20": "0"},
                      "price_verified": True, "price": "100"}]}
    prices = {(listing, case["decision_day"], "INE001A01013"): {"return": 5}}
    fees = {"SELL": [(Decimal(300), Decimal(value)) for value in (1, 2, 3)]}
    assert fee_range(fees, "SELL", Decimal(800)) is None
    assert case_values(case, prices, {"SELL": fees["SELL"][:2]}, "india")[1] == "insufficient_comparable_actual_charges"
    assert case_values(case, {}, fees, "india")[1] == "unavailable_verified_prices"
    values, reason = case_values(case, prices, fees, "india")
    assert reason is None
    report = aggregate([values])
    assert report["raw"]["net_contribution_bps"] == -17
    assert report["10"]["net_contribution_bps"] == 0
    assert report["5"]["high_charge_lift_bps"] == -18
    case.update(final_id=10, entry_day="2026-12-17")
    executions = {(10, listing, "SELL", case["entry_day"]): [{"quantity": "3", "charges": "4.25"}]}
    actual, reason = case_values(case, prices, {}, "india", executions)
    assert reason is None
    assert aggregate([actual])["raw"]["actual_charge_legs"] == 1
    assert aggregate([actual])["raw"]["net_contribution_bps"] == -19.25


def test_same_next_market_session_counts_once_and_immature_case_waits():
    friday = date(2026, 12, 4)
    monday = friday + timedelta(days=3)
    sessions = {(friday + timedelta(days=i)).isoformat(): None for i in range(20)
                if (friday + timedelta(days=i)).weekday() < 5}
    entries = [SimpleNamespace(id=index, details={"decision_day": day.isoformat(), "snapshot_issue": None,
               "rows": [{"side": "SELL"}]}) for index, day in enumerate((friday, friday + timedelta(days=1),
                                                                        monday, date(2026, 12, 23)), 1)]
    cohorts, excluded = _cohorts(entries, sessions)
    assert [case["receipt_id"] for case in cohorts] == [1, 3]
    assert excluded == {"same_entry_session": 1, "forward_window_pending": 1}


@pytest.mark.parametrize(("market", "listing", "source"), [
    ("india", "NSE:FIXTURE", "Upstox /market-quote/quotes last_price · exact venue · exchange last trade time · "
     "older last trade; market may be closed or instrument illiquid · trade age 2722s · "
     "retrieved 2026-12-16T19:24:15.000000+00:00 · display only; not an execution quote"),
    ("us", "NASDAQ:FIXTURE", "US vendor Alpaca · IEX only · not consolidated US LTP · source last-trade time · "
     "display estimate · received 2026-12-16T19:24:15.000000+00:00 · older IEX last trade; market may be closed"),
])
def test_live_quote_provenance_is_preserved(market, listing, source):
    line = BasketLine(listing=listing, raw_action="Trim", raw_units="2", guarded_units="0",
                      weight_difference="-0.02", price="100", price_at=NOW, price_source=source)
    assert len(source) > 160
    assert quote_available(line, market, NOW)
    assert line.model_dump(mode="json")["price_source"] == source


def test_custom_policy_pairs_remain_frozen_but_not_in_default_holdout():
    from types import SimpleNamespace
    from app.domains.portfolio_trades.after_cost_calibration import _cohorts
    from app.domains.portfolio_trades.anti_churning_settings import PolicyValues

    custom = SimpleNamespace(id=1, details={"policy_settings": PolicyValues(protection_sessions=5).model_dump()})
    cases, exclusions = _cohorts([custom], {})
    assert not cases and exclusions["custom_policy"] == 1


def test_policy_settings_owner_market_isolation_and_stale_write(db):
    import asyncio
    from app.domains.auth.models import ActivityLog
    from app.domains.portfolio_trades.anti_churning_settings import (
        PolicyValues, PolicyUpdate, PolicyConflict, read_settings, save_settings,
    )
    ActivityLog.__table__.create(db.bind, checkfirst=True)

    class AsyncFacade:
        async def scalar(self, query):
            return db.scalar(query)

        async def run_sync(self, func, *args):
            return func(db, *args)

        def add(self, row):
            db.add(row)

        async def flush(self):
            db.flush()

    async def exercise():
        session = AsyncFacade()
        default = await read_settings(session, 1, "india")
        assert default["revision"] == 0
        values = PolicyValues(protection_sessions=5, decline_points=5)
        changed = await save_settings(session, 1, "india", PolicyUpdate(revision=0, values=values))
        assert changed["values"]["protection_sessions"] == 5
        assert changed["revision"] > 0
        assert (await read_settings(session, 1, "indmoney_us"))["values"]["protection_sessions"] == 10
        assert (await read_settings(session, 2, "india"))["values"]["protection_sessions"] == 10
        assert await save_settings(session, 1, "india", PolicyUpdate(revision=0, values=values)) == changed
        with pytest.raises(PolicyConflict):
            await save_settings(session, 1, "india", PolicyUpdate(revision=0, values=PolicyValues(protection_sessions=4)))
        reset = await save_settings(session, 1, "india", PolicyUpdate(revision=changed["revision"], values=PolicyValues()))
        assert reset["revision"] > changed["revision"] and reset["values"] == default["values"]

    asyncio.run(exercise())
