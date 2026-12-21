from base64 import b64encode
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from sqlalchemy import select

from app.domains.portfolio_trades.imports import parse_kite_fills, parse_tradebook
from app.domains.portfolio_trades.indmoney_workbook import parse_indmoney_workbook
from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.portfolio_trades.provenance import capture_order_buy_snapshots
from app.domains.portfolio_trades.reconciliation import reconcile_holdings, save_reconciliation
from app.domains.portfolio_trades.repository import save_fills
from app.domains.portfolio_trades.schemas import Fill, HoldingListing, ReconciliationIssue, ReconciliationStatus
from app.domains.portfolio_trades.service import read_executions, read_history
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from app.domains.zerodha.audit import ZerodhaAuditLog
from test_recommendation_audit_integration import db  # noqa: F401


@pytest.fixture
def history_db(db):
    for model in (PortfolioTrade, Workflow, Stage, ZerodhaAuditLog):
        model.__table__.create(db.bind)
    return db


def publish(db, owner, market, sequence, listing, at, score, *, action=None, screener=None, venues=None):
    workflow = db.scalar(select(Workflow).where(
        Workflow.sequence == sequence, Workflow.user_id == owner, Workflow.portfolio == market,
    ))
    if workflow is None:
        workflow = Workflow(user_id=owner, portfolio=market, sequence=sequence, label=str(sequence))
        db.add(workflow)
        db.flush()
    result = {"rows": [{"listing": listing, "final": score, "action": action}]}
    if venues:
        result["rows"][0]["venue_listings"] = venues
    if screener:
        revision = Stage(workflow_id=workflow.id, stage=f"sc1.r.{at.timestamp()}", status="completed",
                         summary_json={"manifest": {"screener_runs": {screener: {}}, "swing_job_ids": []}})
        db.add(revision)
        db.flush()
        result["rows"][0]["screener_runs"] = [screener]
        result["revision_id"] = revision.id
    stage = Stage(workflow_id=workflow.id, stage=f"sc1.f.{at.timestamp()}", status="completed",
                  created_at=at.replace(tzinfo=None), summary_json={"result": result})
    db.add(stage)
    db.flush()
    return stage.id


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
        "symbol,isin,trade_date,exchange,trade_type,quantity,price,trade_id,order_execution_time,order_id\n"
        "EXAMPLE,INE001A01013,2026-10-28,BSE,buy,4,250,123,2026-10-28T10:00:00,broker-42\n"
        "EXAMPLE,INE001A01013,2026-10-29,NSE,sell,1,275,456,2026-10-29T11:00:00,broker-43\n",
        "india",
    )
    assert ignored == 0
    assert save_fills(db, 1, "india", imported) == 1
    assert save_fills(db, 1, "india", imported) == 0
    assert db.scalar(select(PortfolioTrade.broker_order_id).where(PortfolioTrade.side == "BUY")) == "broker-42"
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


def test_kite_fill_with_verified_isin_matches_another_venue_in_the_basket(history_db):
    fills, invalid = parse_kite_fills([
        dict(trade_id="101", product="CNC", tradingsymbol="ALPHA", exchange="NSE", transaction_type="BUY",
             quantity=4, average_price=250, fill_timestamp="2026-10-28 10:00:00"),
    ], [dict(tradingsymbol="ALPHA", exchange="NSE", isin="INE001A01013")])
    assert invalid == 0
    assert save_fills(history_db, 1, "india", fills) == 1
    alias = HoldingListing(symbol="ALPHAB", exchange="BSE", isin="INE001A01013")
    fill, = read_history(history_db, 1, "india", [alias])["BSE:ALPHAB"]
    assert (fill.trade_date.isoformat(), fill.quantity) == ("2026-10-28", 4)


def test_reconciliation_repairs_saved_cross_venue_fills_once_and_preserves_owner_scope(history_db):
    db = history_db
    stamp = datetime(2026, 12, 16, 5, 9, 55, tzinfo=timezone.utc)
    saved = [Fill(trade_id=f"trade-{qty}", symbol="ALPHA", exchange="NSE", side="BUY", quantity=qty,
                  price="443.25", trade_date=stamp.date(), executed_at=stamp) for qty in (2, 6)]
    assert save_fills(db, 1, "india", saved) == 2
    assert save_fills(db, 2, "india", saved) == 2
    master = {
        "NSE:ALPHA": {"isin": "INE001A01013", "series": "EQ"},
        "BSE:ALPHAB": {"isin": "INE001A01013", "series": "EQ"},
    }
    holdings = [dict(tradingsymbol="ALPHAB", exchange="BSE", isin="INE001A01013",
                     quantity=2, t1_quantity=6, average_price=443.25)]
    snapshot = stamp + timedelta(days=1)
    assert reconcile_holdings(db, 1, "india", holdings, snapshot, snapshot, master) == (1, [], 2)
    assert reconcile_holdings(db, 1, "india", holdings, snapshot, snapshot, master) == (1, [], 0)
    assert save_fills(db, 1, "india", saved) == 0
    trades = read_history(db, 1, "india", [HoldingListing(symbol="ALPHAB", exchange="BSE", isin="INE001A01013")])
    assert sorted((fill.quantity, fill.price) for fill in trades["BSE:ALPHAB"]) == [(2, 443.25), (6, 443.25)]
    assert all(row.isin is None for row in db.scalars(select(PortfolioTrade).where(PortfolioTrade.user_id == 2)))


def test_reconciliation_keeps_conflicting_or_stale_listing_evidence_unresolved(history_db):
    db = history_db
    stamp = datetime(2026, 12, 16, 5, tzinfo=timezone.utc)
    fill = Fill(trade_id="trade-a", symbol="ALPHA", exchange="NSE", side="BUY", quantity=8,
                price="443.25", trade_date=stamp.date(), executed_at=stamp)
    conflicts = fill.model_copy(update={"trade_id": "known-other-security", "isin": "INE002A01013"})
    recycled = fill.model_copy(update={"trade_id": "old-symbol", "trade_date": (stamp - timedelta(days=90)).date(),
                                       "executed_at": stamp - timedelta(days=90)})
    save_fills(db, 1, "india", [fill, conflicts])
    save_fills(db, 2, "india", [recycled])
    directory = {f"{venue}:ALPHA": {"isin": "INE001A01013", "series": "EQ"} for venue in ("NSE", "BSE")}
    holdings = [dict(tradingsymbol="ALPHA", exchange="BSE", isin="INE001A01013", quantity=8, average_price=443.25)]
    for owner in (1, 2):
        _, issues, repaired = reconcile_holdings(db, owner, "india", holdings, stamp, stamp, directory)
        assert repaired == 0
        assert [issue.reason for issue in issues] == ["execution_missing"]


def test_us_reconciliation_preserves_fractional_fifo_and_snapshot_cutoff(history_db):
    db = history_db
    start = datetime(2026, 12, 15, 16, tzinfo=timezone.utc)
    trades = [Fill(trade_id=str(i), symbol="EXAMPLE", exchange="US", trade_date=start.date(),
                   executed_at=start + timedelta(minutes=i), side=side, quantity=qty, price=price)
              for i, (side, qty, price) in enumerate([("BUY", "0.25", 80), ("BUY", "0.5", 100),
                                                      ("SELL", "0.25", 110), ("BUY", "0.5", 120)])]
    save_fills(db, 1, "us", trades)
    as_of = start + timedelta(minutes=2, seconds=30)
    holding = dict(symbol="EXAMPLE", quantity=0.5, average_price=100)
    assert reconcile_holdings(db, 1, "us", [holding], as_of, as_of, {}) == (1, [], 0)
    _, issues, _ = reconcile_holdings(db, 1, "us", [{**holding, "average_price": 97}], as_of, as_of, {})
    assert [(issue.reason, issue.open_cost) for issue in issues] == [("cost_mismatch", Decimal(100))]
    assert len(read_history(db, 1, "indmoney_us", [HoldingListing(symbol="EXAMPLE", exchange="NYSE")],
                            as_of)["NYSE:EXAMPLE"]) == 3


def test_reconciliation_emits_one_new_incident_until_it_clears(history_db):
    db = history_db
    stamp = datetime(2026, 12, 17, 8, tzinfo=timezone.utc)
    issue = ReconciliationIssue(key="INE001A01013:cost_mismatch", listing="NSE:ALPHA", reason="cost_mismatch")
    first = ReconciliationStatus(checked_at=stamp, holding_count=1, issues=[issue.model_copy()])
    assert save_reconciliation(db, 1, "india", first) == {"cost_mismatch"}
    db.flush()
    repeat = ReconciliationStatus(checked_at=stamp + timedelta(minutes=5), holding_count=1, issues=[issue.model_copy()])
    assert save_reconciliation(db, 1, "india", repeat) == set()
    assert repeat.issues[0].first_seen == stamp
    assert len(list(db.scalars(select(ZerodhaAuditLog)))) == 1
    save_reconciliation(db, 1, "india", ReconciliationStatus(checked_at=stamp + timedelta(minutes=10),
                                                               holding_count=1, reconciled_count=1))
    db.flush()
    assert save_reconciliation(db, 1, "india", ReconciliationStatus(checked_at=stamp + timedelta(minutes=20),
                                                                     holding_count=1, issues=[issue.model_copy()])) == {"cost_mismatch"}


def test_indmoney_preserves_fractions_and_excludes_unverified_same_day_scores(history_db):
    db = history_db
    fills, _ = parse_tradebook(
        "transaction_id,ticker,trade_date,side,shares,price_usd\nref,EXAMPLE,2026-10-28,BUY,0.126413,75.43\n",
        "us",
    )
    assert fills[0].quantity == Decimal("0.126413")
    assert save_fills(db, 1, "us", fills) == 1
    day_start = datetime(2026, 10, 28, 4, tzinfo=timezone.utc)
    publish(db, 1, "indmoney_us", 1, "NASDAQ:EXAMPLE", day_start - timedelta(hours=2), 0,
            action="Buy New", screener="bottom:55")
    publish(db, 1, "indmoney_us", 1, "NASDAQ:EXAMPLE", day_start + timedelta(hours=10), 99,
            action="Buy New", screener="swing:56")
    db.commit()
    holding = HoldingListing(symbol="EXAMPLE", exchange="NASDAQ")
    row, = read_history(db, 1, "indmoney_us", [holding])["NASDAQ:EXAMPLE"]
    assert (row.quantity, row.purchase_score, row.executed_at) == (0.126413, 0, None)
    assert (row.buy_screeners, row.buy_screener_source) == (["Bottom Fishing"], "saved_buy_signal")
    assert read_history(db, 1, "indmoney_us", [holding, HoldingListing(symbol="EXAMPLE", exchange="NYSE")]) == {
        "NASDAQ:EXAMPLE": [], "NYSE:EXAMPLE": [],
    }


def test_executions_include_closed_positions_and_only_the_requested_account_and_market(history_db):
    fills, _ = parse_tradebook(
        "trade_id,symbol,trade_date,side,quantity,price\n"
        "buy,EXAMPLE,2026-10-28,BUY,0.25,80\n"
        "sell,EXAMPLE,2026-10-29,SELL,0.25,85\n", "us",
    )
    assert save_fills(history_db, 1, "us", fills) == 2
    assert save_fills(history_db, 2, "us", fills[1:]) == 1
    first = read_executions(history_db, 1, "indmoney_us", 0, 1)
    second = read_executions(history_db, 1, "indmoney_us", 1, 1)
    assert [(first.rows[0].side, first.has_more), (second.rows[0].side, second.has_more)] == [
        ("SELL", True), ("BUY", False),
    ]
    assert not read_executions(history_db, 1, "india", 0, 5).rows
    assert len(read_executions(history_db, 2, "indmoney_us", 0, 5).rows) == 1


def test_linked_order_preserves_the_original_screener_for_each_partial_fill(history_db):
    db = history_db
    filled_at = datetime(2026, 10, 28, 4, 30, tzinfo=timezone.utc)
    original = publish(db, 1, "india", 1, "BSE:EXAMPLE", filled_at - timedelta(hours=2), 78,
                       action="Buy New", screener="bottom:1")
    publish(db, 1, "india", 2, "BSE:EXAMPLE", filled_at - timedelta(hours=1), 60,
            action="Hold", screener="swing:2")
    fills, _ = parse_tradebook(
        "trade_id,symbol,exchange,trade_date,side,quantity,price,executed_at,order_id\n"
        "partial1,EXAMPLE,BSE,2026-10-28,BUY,1,250,10:00:00,O1\n"
        "partial2,EXAMPLE,BSE,2026-10-28,BUY,2,251,10:00:02,O1\n"
        "external,EXAMPLE,BSE,2026-10-28,BUY,3,252,10:00:03,O2\n",
        "india",
    )
    db.add_all([ZerodhaAuditLog(user_id=owner, action="place_protected_market_buy_phase",
                               created_at=filled_at, details={"buy_history": {"final_id": original, "orders": [
                                   {"listing": "BSE:EXAMPLE", "order_id": order},
                               ]}})
                for owner, order in [(1, "O1"), (2, "O2")]])
    save_fills(db, 1, "india", fills)
    db.commit()
    rows = read_history(db, 1, "india", [HoldingListing(symbol="EXAMPLE", exchange="BSE")])["BSE:EXAMPLE"]
    assert [(row.quantity, row.purchase_score, row.buy_screeners, row.buy_screener_source) for row in rows] == [
        (3, 69, ["Bottom Fishing"], "saved_buy_signal"),
        (2, 69, ["Bottom Fishing"], "linked_order"),
        (1, 69, ["Bottom Fishing"], "linked_order"),
    ]


def test_order_buy_snapshot_freezes_score_and_tags_across_broker_venues(history_db):
    db = history_db
    ordered = datetime(2026, 12, 7, 4, 30, tzinfo=timezone.utc)
    prior = ordered - timedelta(hours=1)
    final_id = publish(db, 1, "india", 1, "NSE:EXAMPLE", prior, 80, action="Add More", screener="swing:1",
                       venues=["NSE:EXAMPLE", "BSE:EXAMPLE"])
    publish(db, 1, "india", 2, "NSE:EXAMPLE", prior + timedelta(minutes=1), 60)
    snapshot = capture_order_buy_snapshots(db, 1, final_id, {"BSE:EXAMPLE"}, ordered)["BSE:EXAMPLE"]
    assert snapshot["buy_screeners"] == ["Swing Scan"]
    assert snapshot["buy_screener_source"] == "linked_order"
    assert (snapshot["purchase_score"], snapshot["purchase_score_count"]) == (70, 2)
    assert (snapshot["purchase_final_score"], snapshot["purchase_workflow_sequence"]) == (80, 1)
    legacy = {key: value for key, value in snapshot.items() if key not in
              {"purchase_final_score", "purchase_workflow_sequence", "purchase_workflow_final_id"}}
    db.add(ZerodhaAuditLog(user_id=1, action="place_protected_market_buy_phase", created_at=ordered,
        details={"buy_history": {"final_id": final_id, "orders": [
            {"listing": "BSE:EXAMPLE", "order_id": "O1", "snapshot": legacy},
        ]}}))
    publish(db, 1, "india", 3, "NSE:EXAMPLE", ordered + timedelta(minutes=1), 40, action="Hold", screener="bottom:2")
    fills, _ = parse_tradebook(
        "trade_id,symbol,exchange,trade_date,side,quantity,price,executed_at,order_id,isin\n"
        "order1,EXAMPLE,BSE,2026-12-07,BUY,5,100,10:05:00,O1,INE001A01013\n"
        "order2,EXAMPLE,NSE,2026-12-07,BUY,2,100,10:10:00,O2,INE001A01013\n",
        "india",
    )
    save_fills(db, 1, "india", fills)
    db.commit()
    manual, linked = read_history(db, 1, "india", [
        HoldingListing(symbol="EXAMPLE", exchange="NSE", isin="INE001A01013"),
    ])["NSE:EXAMPLE"]
    assert (linked.purchase_score, linked.purchase_score_count, linked.purchase_score_at) == (70, 2, ordered)
    assert (linked.buy_screeners, linked.buy_screener_source) == (["Swing Scan"], "linked_order")
    assert (linked.purchase_final_score, linked.purchase_workflow_sequence, linked.purchase_workflow_final_id) == (80, 1, final_id)
    assert (manual.purchase_score, manual.purchase_score_at, manual.buy_screener_source) == (60, None, "saved_buy_signal")
    assert manual.purchase_workflow_sequence is None


def test_manual_purchase_can_show_prior_screener_from_non_buy_workflow(history_db):
    db = history_db
    at = datetime(2026, 12, 7, 4, 30, tzinfo=timezone.utc)
    publish(db, 1, "india", 1, "NSE:EXAMPLE", at - timedelta(minutes=1), 55, action="Hold", screener="bottom:2")
    publish(db, 1, "india", 2, "NSE:EXAMPLE", at + timedelta(minutes=1), 95, action="Buy New", screener="swing:4")
    fills, _ = parse_tradebook(
        "trade_id,symbol,exchange,trade_date,side,quantity,price,executed_at\n"
        "manual,EXAMPLE,NSE,2026-12-07,BUY,1,100,10:00:00\n", "india",
    )
    save_fills(db, 1, "india", fills)
    db.commit()
    row, = read_history(db, 1, "india", [HoldingListing(symbol="EXAMPLE", exchange="NSE")])["NSE:EXAMPLE"]
    assert (row.purchase_score, row.buy_screeners, row.buy_screener_source) == (55, ["Bottom Fishing"], "prior_screener")


def test_csv_reports_invalid_rows_before_any_write():
    with pytest.raises(ValueError, match="CSV row 3"):
        parse_tradebook("trade_id,symbol,trade_date,side,quantity,price\n"
                        "okay,AAPL,2026-10-28,BUY,.5,120\n"
                        "bad,TSLA,2026-10-30,SELL,-1,230\n", "us")


def test_indmoney_excel_report_preserves_verified_fill_time_fraction_and_currency(history_db):
    text_xml = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    values = [
        ["US Stocks Trades Report"],
        ["Stock Ticker", "Trade Date", "Buy/Sell", "Qty Traded", "Price per Unit ($)", "Price (INR)",
         "Execution Timestamp"],
        ["EXAMPLE", "46323", "B", "0.126413", "75.43", "6340.62", "2026-10-28T22:10:31+05:30"],
        ["EXAMPLE", "29/10/2026", "S", "0.026413", "80", "6740.62", ""],
    ]
    rows = []
    for number, row in enumerate(values, start=1):
        cells = "".join(f'<c t="inlineStr" r="{chr(65+i)}{number}"><is><t>{escape(value)}</t></is></c>'
                        for i, value in enumerate(row))
        rows.append(f'<row r="{number}">{cells}</row>')
    content = BytesIO()
    with ZipFile(content, "w", ZIP_DEFLATED) as zip_file:
        zip_file.writestr("xl/workbook.xml", f'<workbook xmlns="{text_xml}"/>')
        zip_file.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{text_xml}"><sheetData>'
                          + "".join(rows) + '</sheetData></worksheet>')
    data = b64encode(content.getvalue()).decode("ascii")
    first, second = parse_indmoney_workbook(data)
    assert (first.side, first.quantity, first.price, first.executed_at) == (
        "BUY", Decimal("0.126413"), Decimal("75.43"), datetime(2026, 10, 28, 16, 40, 31, tzinfo=timezone.utc),
    )
    assert (second.side, second.trade_date.isoformat(), second.executed_at) == ("SELL", "2026-10-29", None)
    assert save_fills(history_db, 1, "us", [first, second]) == 2
    assert save_fills(history_db, 1, "us", parse_indmoney_workbook(data)) == 0
    pasted, _ = parse_tradebook(
        "symbol,trade_date,side,quantity,price,executed_at\n"
        "EXAMPLE,2026-10-28,BUY,0.126413,75.43,2026-10-28T22:10:31+05:30\n"
        "EXAMPLE,2026-10-29,SELL,0.026413,80,\n",
        "us",
    )
    assert [fill.trade_id for fill in pasted] == [first.trade_id, second.trade_id]
    assert save_fills(history_db, 1, "us", pasted) == 0



def test_us_overlapping_date_only_report_does_not_duplicate_receipt(history_db):
    db = history_db
    receipts, _ = parse_tradebook(
        "symbol,trade_date,executed_at,side,quantity,price\n"
        "EXAMPLE,2026-12-15,2026-12-16T00:29:00+05:30,BUY,0.147721348,1415.706\n", "us")
    report, _ = parse_tradebook(
        "symbol,trade_date,side,quantity,price\n"
        "EXAMPLE,2026-12-15,BUY,0.147721348,1415.706\n", "us")
    assert save_fills(db, 1, "us", receipts) == 1
    assert save_fills(db, 1, "us", report) == 0
    assert save_fills(db, 1, "us", receipts) == 0
    fill, = read_executions(db, 1, "indmoney_us", 0, 10).rows
    assert fill.quantity == 0.147721348
    assert fill.executed_at == datetime(2026, 12, 15, 18, 59, tzinfo=timezone.utc)
    assert save_fills(db, 2, "us", report) == 1


def test_us_repeated_distinct_trade_references_preserved(history_db):
    db = history_db
    for reference in ("one", "two"):
        fills, _ = parse_tradebook(
            "trade_id,symbol,trade_date,executed_at,side,quantity,price\n"
            f"{reference},EXAMPLE,2026-12-15,2026-12-15T18:59:00Z,BUY,0.5,100\n", "us")
        assert save_fills(db, 1, "us", fills) == 1
    assert len(read_executions(db, 1, "indmoney_us", 0, 10).rows) == 2


def test_us_snapshot_coverage_excludes_later_fills_and_other_accounts(history_db):
    from app.domains.portfolio_trades.sync import us_snapshot_trade_coverage
    db = history_db
    fills, _ = parse_tradebook(
        "symbol,trade_date,executed_at,side,quantity,price\n"
        "EXAMPLE,2026-12-15,2026-12-15T18:59:00Z,BUY,0.147721348,1415.706\n"
        "LATER,2026-12-15,2026-12-15T20:00:00Z,BUY,1,100\n", "us")
    save_fills(db, 1, "us", fills)
    save_fills(db, 2, "us", fills)
    cutoff = datetime(2026, 12, 15, 19, tzinfo=timezone.utc)
    assert us_snapshot_trade_coverage(db, 1, [
        {"symbol": "EXAMPLE", "quantity": 0.14772134},
        {"symbol": "LATER", "quantity": 1},
    ], cutoff) == (2, ["LATER"])


def test_india_older_fill_without_isin_uses_nearby_corroborated_venue(history_db):
    fills, _ = parse_tradebook(
        "trade_id,symbol,exchange,trade_date,side,quantity,price,isin\n"
        "old,EXAMPLE,NSE,2026-10-24,BUY,27,598.80,\n"
        "recent,EXAMPLE,NSE,2026-10-28,BUY,3,586.20,INE001A01013\n"
        "unverified,EXAMPLE,NSE,2026-07-01,BUY,10,500,\n",
        "india",
    )
    save_fills(history_db, 1, "india", fills)
    holding = HoldingListing(symbol="EXAMPLE", exchange="BSE", isin="INE001A01013")
    assert [row.quantity for row in read_history(history_db, 1, "india", [holding])["BSE:EXAMPLE"]] == [3, 27]

    # A conflicting security identifier defeats implicit cross-venue matching.
    conflicting, _ = parse_tradebook(
        "trade_id,symbol,exchange,trade_date,side,quantity,price,isin\n"
        "other,EXAMPLE,NSE,2026-10-20,BUY,1,90,INE002A01013\n",
        "india",
    )
    save_fills(history_db, 1, "india", conflicting)
    assert [row.quantity for row in read_history(history_db, 1, "india", [holding])["BSE:EXAMPLE"]] == [3]


def test_frozen_approved_basket_links_verified_fills_without_recomputing_purchase_evidence(history_db):
    from uuid import uuid4
    from app.domains.portfolio_trades.basket_receipts import (
        ApprovalRequest, LinkRequest, approve_basket, approval_view, link_basket_fills,
    )
    from app.domains.portfolio_trades.imports import MARKET_TIME
    from app.domains.portfolio_trades.schemas import Fill
    db = history_db
    now = datetime.now(timezone.utc)
    approved = now - timedelta(minutes=10)
    final = publish(db, 1, "indmoney_us", 99, "NYSE:SYNTH", approved - timedelta(minutes=1), 67.45)
    body = ApprovalRequest(request_id=uuid4(), final_id=final, sequence=99, rows=[{
        "listing": "NYSE:SYNTH", "action": "Buy New", "side": "BUY", "quantity": "2.5", "amount": "250",
        "order_type": "Market", "final_score": 67.45, "mean_score": 68.055, "mean_count": 4, "mean_days": 5,
        "screeners": ["Base & Reclaim Scan"],
    }])
    receipt = approve_basket(db, 1, "indmoney_us", body)
    assert approve_basket(db, 1, "indmoney_us", body)["id"] == receipt["id"]
    # Simulate a prior approval without relying on wall-clock test ordering.
    db.get(ZerodhaAuditLog, receipt["id"]).created_at = approved
    db.flush()
    fill_at = now - timedelta(minutes=5)
    def fill(ref, at, side="BUY", order_id=None, quantity="2.5"):
        return Fill(trade_id=ref, symbol="SYNTH", exchange="US",
                    trade_date=at.astimezone(MARKET_TIME["us"]).date(), executed_at=at,
                    quantity=quantity, price="99.7", side=side, broker_order_id=order_id)
    assert save_fills(db, 1, "us", [fill("before", approved - timedelta(seconds=1)),
                                    fill("after", fill_at, order_id="buy-order"), fill("wrong-side", fill_at, "SELL")]) == 3
    assert save_fills(db, 2, "us", [fill("other-owner", fill_at)]) == 1
    view = approval_view(db, 1, "indmoney_us", receipt["id"])
    assert len(view["rows"][0]["candidates"]) == 1
    key = view["rows"][0]["candidates"][0]["id"]
    with pytest.raises(ValueError):
        approval_view(db, 2, "indmoney_us", receipt["id"])
    with pytest.raises(ValueError):
        link_basket_fills(db, 1, "indmoney_us", receipt["id"], LinkRequest(listing="NYSE:SYNTH", fill_ids=["x" * 64]))
    link = LinkRequest(listing="NYSE:SYNTH", fill_ids=[key])
    actual = link_basket_fills(db, 1, "indmoney_us", receipt["id"], link)
    assert actual["rows"][0]["status"] == "amount_review"
    assert Decimal(actual["rows"][0]["filled_notional"]) == Decimal("249.25")
    assert link_basket_fills(db, 1, "indmoney_us", receipt["id"], link)["rows"][0]["linked"] == actual["rows"][0]["linked"]
    publish(db, 1, "indmoney_us", 100, "NYSE:SYNTH", fill_at - timedelta(seconds=1), 5)
    trades = read_history(db, 1, "indmoney_us", [HoldingListing(exchange="NYSE", symbol="SYNTH")])["NYSE:SYNTH"]
    linked = next(trade for trade in trades if trade.id == key)
    assert (linked.purchase_final_score, linked.purchase_score, linked.purchase_approval_id) == (67.45, 68.055, receipt["id"])
    assert linked.buy_screener_source == "approved_basket"
    assert linked.buy_screeners == ["Base & Reclaim Scan"]
    assert all(trade.purchase_approval_id is None for trade in trades if trade.id != key)
    assert save_fills(db, 1, "us", [fill("split", fill_at + timedelta(seconds=1), order_id="buy-order", quantity="0.1"),
                                   fill("unrelated", fill_at + timedelta(seconds=1), order_id="other-order", quantity="0.2")]) == 2
    later = read_history(db, 1, "indmoney_us", [HoldingListing(exchange="NYSE", symbol="SYNTH")])["NYSE:SYNTH"]
    assert next(trade for trade in later if trade.quantity == 0.1).purchase_approval_id == receipt["id"]
    assert next(trade for trade in later if trade.quantity == 0.2).purchase_approval_id is None
    second = approve_basket(db, 1, "indmoney_us", body.model_copy(update={"request_id": uuid4()}))
    db.get(ZerodhaAuditLog, second["id"]).created_at = approved
    db.flush()
    with pytest.raises(ValueError, match="already linked"):
        link_basket_fills(db, 1, "indmoney_us", second["id"], link)


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio,zone_name", [("india", "Asia/Kolkata"), ("indmoney_us", "America/New_York")])
async def test_strategy_analytics_owner_scope_and_utc_timestamp_bindings(history_db, monkeypatch, portfolio, zone_name):
    from datetime import date
    from zoneinfo import ZoneInfo
    from sqlalchemy.dialects.postgresql import asyncpg
    from app.domains.scorecards import strategy_performance as analytics

    db = history_db
    session_day = date(2026, 10, 28)
    stamp = datetime(2026, 10, 28, 12)
    listing = "NSE:ALPHA" if portfolio == "india" else "NASDAQ:ALPHA"
    benchmark = "NSE:NIFTYBEES" if portfolio == "india" else "NYSEARCA:SPY"
    for owner in (1, 2):
        wf = Workflow(user_id=owner, portfolio=portfolio, sequence=1, label="analytics")
        db.add(wf)
        db.flush()
        revision = Stage(workflow_id=wf.id, stage="sc1.r.fixture", status="completed", created_at=stamp,
            summary_json={"manifest": {"stocks": [{"listing": listing, "screener_runs": ["swing:1"]}]}})
        db.add(revision)
        db.flush()
        db.add(Stage(workflow_id=wf.id, stage="sc1.f.fixture", status="completed", created_at=stamp,
            summary_json={"result": {"revision_id": revision.id, "rows": [{"listing": listing, "status": "Complete",
                "action": "Buy New", "scores": {"csv-scorecard": 70}, "coverage": {"csv-scorecard": "Complete"}}]}}))
    db.commit()
    days = ["2026-10-28", "2026-10-29"]

    async def archive(*args, listings):
        assert listings == {listing}
        return benchmark, ZoneInfo(zone_name), {k: {days[1]: {"open": 100, "close": 101}}
            for k in (benchmark, listing)}, days

    monkeypatch.setattr(analytics, "archived_market_data", archive)

    class Adapter:
        async def execute(self, stmt):
            # PostgreSQL's asyncpg timestamp-without-time-zone codec rejects
            # aware datetime parameters even though SQLite accepts them.
            compiled = stmt.compile(dialect=asyncpg.dialect())
            assert all(not isinstance(v, datetime) or v.tzinfo is None for v in compiled.params.values())
            return db.execute(stmt)

        async def run_sync(self, fn, *args):
            return fn(db, *args)

    result = await analytics.evaluate_strategy(Adapter(), 1, portfolio, session_day,
        date(2026, 10, 29), 1, ZoneInfo(zone_name))
    assert result["workflow_cohorts"] == result["final_workflows"] == 1
    assert result["screeners"][0]["name"] == "swing"
    assert result["screeners"][0]["measured"] == 1
    assert result["execution"]["verified_buy_fill_count"] == 0


def test_broker_corroborated_delivery_netting_preserves_raw_fills(history_db):
    db = history_db
    stamp = datetime(2026, 12, 10, 5, tzinfo=timezone.utc)
    rows = [
        (0, "BUY", 42, "491.75"), (1, "SELL", 8, "491.90"),
        (5, "SELL", 8, "492.00"), (6, "BUY", 1, "496.70"),
        (6, "SELL", 26, "495.10"), (7, "BUY", 17, "489.80"),
    ]
    fills = []
    for i, (day, side, qty, price) in enumerate(rows):
        at = stamp + timedelta(days=day, minutes=i)
        fills.append(Fill(trade_id=str(i), symbol="HEXT", exchange="BSE" if day == 5 else "NSE",
                          isin="INE001A01013", trade_date=at.date(), executed_at=at,
                          side=side, quantity=qty, price=price))
    save_fills(db, 1, "india", fills)
    snapshot = stamp + timedelta(days=11)
    holding = dict(tradingsymbol="HEXT", exchange="BSE", isin="INE001A01013",
                   quantity=18, average_price="489.91")
    receipts = []
    count, issues, repairs = reconcile_holdings(db, 1, "india", [holding], snapshot, snapshot, {}, receipts)
    assert (count, issues, repairs) == (1, [], 0)
    receipt, = receipts
    assert round(receipt.fifo_average, 2) == Decimal("490.18")
    assert round(receipt.delivery_average, 2) == Decimal("489.91")
    assert sorted(receipt.quantities.values()) == [Decimal(0), Decimal(25)]
    save_reconciliation(db, 1, "india", ReconciliationStatus(checked_at=snapshot, snapshot_at=snapshot,
                         holding_count=1, reconciled_count=1, delivery_netting=receipts))
    db.flush()
    listings = [HoldingListing(symbol="HEXT", exchange="BSE", isin="INE001A01013")]
    raw = read_executions(db, 1, "india", 0, 100).rows
    history = read_history(db, 1, "india", listings, snapshot)["BSE:HEXT"]
    assert sorted((row.quantity, row.delivery_quantity) for row in history if row.delivery_quantity is not None) == [(1, 0), (26, 25)]
    assert sorted(row.quantity for row in raw) == sorted(row.quantity for row in history)
    assert all(row.delivery_quantity is None for row in read_history(db, 1, "india", listings, snapshot + timedelta(minutes=1))["BSE:HEXT"])
    from app.domains.portfolio_trades.anti_churning import open_lots
    lots, issue = open_lots(history)
    assert not issue
    assert [(float(fill.price), int(q)) for fill, q in lots] == [(491.75, 1), (489.8, 17)]
    for cost in ("490.18", "488.00"):
        receipts = []
        _, issues, _ = reconcile_holdings(db, 1, "india", [{**holding, "average_price": cost}], snapshot, snapshot, {}, receipts)
        assert not receipts
        assert bool(issues) == (cost == "488.00")


def test_delivery_candidate_never_guesses_cross_venue_or_partial_session_offsets(history_db):
    db = history_db
    stamp = datetime(2026, 12, 10, 5, tzinfo=timezone.utc)
    holding = dict(tradingsymbol="HEXT", exchange="NSE", isin="INE001A01013",
                   quantity=10, average_price="100")
    for owner, same_day_buy, sell_exchange in [(1, 2, "BSE"), (2, 7, "NSE")]:
        quantities = [10, same_day_buy, same_day_buy if owner == 1 else 2]
        holding["quantity"] = sum(quantities[:2]) - quantities[2]
        rows = [("BUY", stamp, "NSE", 100), ("BUY", stamp + timedelta(days=1), "NSE", 120),
                ("SELL", stamp + timedelta(days=1, minutes=1), sell_exchange, 125)]
        fills = [Fill(trade_id=str(i), symbol="HEXT", exchange=exchange, isin="INE001A01013",
                       trade_date=at.date(), executed_at=at, side=side, quantity=qty, price=price)
                 for i, ((side, at, exchange, price), qty) in enumerate(zip(rows, quantities))]
        save_fills(db, owner, "india", fills)
        snapshot = stamp + timedelta(days=2)
        receipts = []
        _, issues, _ = reconcile_holdings(db, owner, "india", [holding], snapshot, snapshot, {}, receipts)
        assert not receipts
        assert [issue.reason for issue in issues] == ["cost_mismatch"]


def test_closed_positions_reconcile_recent_verified_cross_venue_fills_without_fabricating_holdings(history_db):
    db = history_db
    stamp = datetime(2026, 12, 11, 8, 43, tzinfo=timezone.utc)
    isin = "INE001A01013"
    buy = Fill(trade_id="closed-buy", symbol="ALPHA", exchange="NSE", side="BUY", quantity=4,
               price="100", trade_date=(stamp-timedelta(days=4)).date(), executed_at=stamp-timedelta(days=4))
    sell = Fill(trade_id="closed-sell", symbol="ALPHAB", exchange="BSE", side="SELL", quantity=4,
                price="110", trade_date=stamp.date(), executed_at=stamp)
    old = buy.model_copy(update={"trade_id": "old", "trade_date": (stamp-timedelta(days=90)).date(),
                                 "executed_at": stamp-timedelta(days=90)})
    master = {"NSE:ALPHA": {"isin": isin, "series": "EQ"},
              "BSE:ALPHAB": {"isin": isin, "series": "EQ"}}
    save_fills(db, 1, "india", [buy, sell, old])
    save_fills(db, 2, "india", [buy, sell])
    snapshot = stamp + timedelta(days=1)
    assert reconcile_holdings(db, 1, "india", [], snapshot, snapshot, master) == (0, [], 2)
    assert reconcile_holdings(db, 1, "india", [], snapshot, snapshot, master) == (0, [], 0)
    owner_trades = list(db.scalars(select(PortfolioTrade).where(PortfolioTrade.user_id == 1)))
    assert sum(trade.isin == isin for trade in owner_trades) == 2
    assert all(trade.isin is None for trade in db.scalars(select(PortfolioTrade).where(PortfolioTrade.user_id == 2)))
    assert [(fill.side, fill.quantity, fill.price) for fill in read_history(
        db, 1, "india", [HoldingListing(symbol="ALPHA", exchange="NSE", isin=isin)],
        as_of=snapshot)["NSE:ALPHA"]][:2] == [("SELL", 4, 110), ("BUY", 4, 100)]


def test_closed_position_identity_repair_requires_two_venues_and_no_conflicting_broker_isin(history_db):
    db = history_db
    stamp = datetime(2026, 12, 11, 8, 43, tzinfo=timezone.utc)
    buy = Fill(trade_id="buy", symbol="ALPHA", exchange="NSE", side="BUY", quantity=4,
               price="100", trade_date=stamp.date(), executed_at=stamp)
    sell = Fill(trade_id="sell", symbol="ALPHA", exchange="BSE", side="SELL", quantity=4,
                price="110", trade_date=stamp.date(), executed_at=stamp)
    master = {f"{venue}:ALPHA": {"isin": "INE001A01013", "series": "EQ"} for venue in ("NSE", "BSE")}
    save_fills(db, 1, "india", [buy])
    save_fills(db, 2, "india", [buy, sell.model_copy(update={"isin": "INE002A01013"})])
    snapshot = stamp + timedelta(days=1)
    assert reconcile_holdings(db, 1, "india", [], snapshot, snapshot, master) == (0, [], 0)
    assert reconcile_holdings(db, 2, "india", [], snapshot, snapshot, master) == (0, [], 0)
