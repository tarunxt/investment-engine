from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.domains.portfolio_trades.imports import parse_kite_fills, parse_tradebook
from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.portfolio_trades.repository import save_fills
from app.domains.portfolio_trades.schemas import HoldingListing
from app.domains.portfolio_trades.service import read_history
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from test_recommendation_audit_integration import db  # noqa: F401


@pytest.fixture
def history_db(db):
    for model in (PortfolioTrade, Workflow, Stage):
        model.__table__.create(db.bind)
    return db


def publish(db, owner, market, sequence, listing, at, score):
    workflow = db.scalar(select(Workflow).where(
        Workflow.sequence == sequence, Workflow.user_id == owner, Workflow.portfolio == market,
    ))
    if workflow is None:
        workflow = Workflow(user_id=owner, portfolio=market, sequence=sequence, label=str(sequence))
        db.add(workflow)
        db.flush()
    db.add(Stage(workflow_id=workflow.id, stage=f"sc1.f.{at.timestamp()}", status="completed",
                 created_at=at.replace(tzinfo=None), summary_json={"result": {"rows": [
                     {"listing": listing, "final": score},
                 ]}}))


def test_kite_and_tradebook_merge_once_and_purchase_scores_use_original_cutoff(history_db):
    db = history_db
    fills, invalid = parse_kite_fills([
        dict(trade_id="123", product="CNC", tradingsymbol="EXAMPLE", exchange="BSE", transaction_type="BUY",
             quantity=4, average_price=250, fill_timestamp="2026-10-28 10:00:00"),
        dict(trade_id="intraday", product="MIS"),
    ])
    assert invalid == 0
    assert save_fills(db, 1, "india", fills) == 1
    imported, ignored = parse_tradebook(
        "Zerodha Equity Tradebook\n"
        "symbol,isin,trade_date,exchange,trade_type,quantity,price,trade_id,order_execution_time\n"
        "EXAMPLE,INE001A01013,2026-10-28,BSE,buy,4,250,123,2026-10-28T10:00:00\n"
        "EXAMPLE,INE001A01013,2026-10-29,NSE,sell,1,275,456,2026-10-29T11:00:00\n",
        "india",
    )
    assert ignored == 0
    assert save_fills(db, 1, "india", imported) == 1
    assert save_fills(db, 1, "india", imported) == 0
    assert save_fills(db, 2, "india", imported[1:]) == 1
    buy_time = datetime(2026, 10, 28, 4, 30, tzinfo=timezone.utc)
    publish(db, 1, "india", 1, "NSE:EXAMPLE", buy_time - timedelta(hours=2), 72)
    publish(db, 1, "india", 1, "NSE:EXAMPLE", buy_time + timedelta(seconds=1), 99)
    publish(db, 1, "india", 2, "NSE:EXAMPLE", buy_time, 48)
    publish(db, 1, "india", 3, "NSE:EXAMPLE", buy_time - timedelta(days=5), 10)
    publish(db, 2, "india", 1, "NSE:EXAMPLE", buy_time, 1)
    db.commit()
    holding = HoldingListing(symbol="EXAMPLE", exchange="NSE", isin="INE001A01013")
    sales, buy = read_history(db, 1, "india", [holding])["NSE:EXAMPLE"]
    assert sales.side == "SELL" and sales.purchase_score is None
    assert (buy.quantity, buy.price, buy.executed_at, buy.purchase_score, buy.purchase_score_count) == (4, 250, buy_time, 60, 2)
    assert len(read_history(db, 2, "india", [holding])["NSE:EXAMPLE"]) == 1


def test_indmoney_preserves_fractions_and_excludes_unverified_same_day_scores(history_db):
    db = history_db
    fills, _ = parse_tradebook(
        "transaction_id,ticker,trade_date,side,shares,price_usd\nref,EXAMPLE,2026-10-28,BUY,0.126413,75.43\n",
        "us",
    )
    assert fills[0].quantity == Decimal("0.126413")
    assert save_fills(db, 1, "us", fills) == 1
    day_start = datetime(2026, 10, 28, 4, tzinfo=timezone.utc)
    publish(db, 1, "indmoney_us", 1, "NASDAQ:EXAMPLE", day_start - timedelta(hours=2), 0)
    publish(db, 1, "indmoney_us", 1, "NASDAQ:EXAMPLE", day_start + timedelta(hours=10), 99)
    db.commit()
    holding = HoldingListing(symbol="EXAMPLE", exchange="NASDAQ")
    row, = read_history(db, 1, "indmoney_us", [holding])["NASDAQ:EXAMPLE"]
    assert (row.quantity, row.purchase_score, row.executed_at) == (0.126413, 0, None)
    assert read_history(db, 1, "indmoney_us", [holding, HoldingListing(symbol="EXAMPLE", exchange="NYSE")]) == {
        "NASDAQ:EXAMPLE": [], "NYSE:EXAMPLE": [],
    }


def test_csv_reports_invalid_rows_before_any_write():
    with pytest.raises(ValueError, match="CSV row 3"):
        parse_tradebook("trade_id,symbol,trade_date,side,quantity,price\n"
                        "okay,AAPL,2026-10-28,BUY,.5,120\n"
                        "bad,TSLA,2026-10-30,SELL,-1,230\n", "us")
