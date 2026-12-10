import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.bottom_fishing import bulk_screen
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import final, router, screener_inputs, screener_library, screener_runs, workflow_screeners
from app.domains.scorecards.basket_screeners import row_labels
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


OWNER = SimpleNamespace(id=7)
BULK = screener_library.BULK_SCREENER
STAMP = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)


@pytest.fixture
def workflow_request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))


@pytest.mark.anyio
@pytest.mark.parametrize(("market", "portfolio"), [("india", "india"), ("us", "indmoney_us")])
async def test_bulk_workflow_is_opt_in_and_keeps_its_frozen_market_when_deferred(
    audit_db, monkeypatch, workflow_request, market, portfolio,
):
    plan = {"session": "2026-12-02", "market_as_of": STAMP.isoformat(), "settings": {}, "rule_hash": "frozen"}
    freeze = AsyncMock(return_value=plan)
    remember = AsyncMock()
    evaluate = AsyncMock(return_value={
        "status": "partial", "error": "Awaiting delivery",
        "report": {"complete": False, "rows": [{"symbol": "PREVIEW"}], "edition": {"ready": False}},
    })
    monkeypatch.setattr(bulk_screen, "freeze", freeze)
    monkeypatch.setattr(bulk_screen, "remember", remember)
    monkeypatch.setattr(bulk_screen, "workflow_output", evaluate)
    async with audit_db.sessions() as db:
        db.add_all([AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=sequence, label=f"Run {sequence}")
                    for sequence in (44, 45)])
        await db.commit()
        if market == "india":
            await screener_library.add(screener_library.AddScreener(strategy="og", version=0, existing=BULK), db, OWNER)
        else:
            await screener_library.add_us(screener_library.AddUsScreener(strategy="og", version=0, existing=BULK), db, OWNER)
        default = await workflow_screeners.start_workflow_runs(44, workflow_request, db, OWNER, None, portfolio)
        expected = {"bottom"} if market == "india" else {"trend-pullback", "tight-base", "base-reclaim"}
        assert set(default) == expected
        freeze.assert_not_awaited()
        selected = workflow_screeners.ScreenSelection(screen_ids=[BULK])
        explicit = await workflow_screeners.start_workflow_runs(45, workflow_request, db, OWNER, selected, portfolio)
        assert set(explicit) == {BULK}
        assert (await db.get(ActivityLog, explicit[BULK]["id"])).action == screener_runs.BULK_PENDING
        assert await workflow_screeners.start_workflow_runs(45, workflow_request, db, OWNER, selected, portfolio) == explicit
        freeze.assert_awaited_once()
        assert freeze.await_args.args[1:3] == (OWNER.id, market)
        remember.assert_awaited_once_with(db, OWNER.id, market, plan)
    default_job, bulk = await screener_runs.claim(audit_db.sessions), await screener_runs.claim(audit_db.sessions)
    assert {default_job[0]} == {item["id"] for item in default.values()}
    assert "bulk" not in default_job[2]
    assert bulk[0] == explicit[BULK]["id"] and bulk[2]["rule_hash"] == "frozen"
    await screener_runs.execute(audit_db.sessions, *bulk)
    evaluate.assert_awaited_once_with(audit_db.sessions, OWNER.id, market, bulk[2])
    async with audit_db.sessions() as db:
        record = await db.get(ActivityLog, bulk[0])
        receipt = json.loads(record.details)
        assert record.action == screener_runs.FINISHED
        assert receipt["report"]["rows"] == [] and receipt["report"]["deferred"]
        status = (await workflow_screeners.outputs(db, OWNER.id, record.resource_id))[BULK]
        assert status["status"] == "partial" and status["count"] == 0
        assert status["error"] == "Awaiting delivery"


@pytest.mark.anyio
async def test_india_scoring_uses_only_the_explicit_current_bulk_receipt_and_qualified_rows(audit_db):
    qualified = {"exchange": "NSE", "symbol": "ONE", "name": "One", "isin": "INE123A01016", "qualified": True}
    unqualified = {**qualified, "symbol": "OTHER", "qualified": False}
    report = {"complete": True, "edition": {"ready": True, "id": "frozen"}, "rows": [qualified, unqualified]}
    async with audit_db.sessions() as db:
        records = [
            ActivityLog(user_id=OWNER.id, action=screener_runs.FINISHED, resource_type=source,
                        details=json.dumps({"status": "completed", "market_as_of": STAMP.isoformat(), "report": report}))
            for source in ("india-bottom-bulk", "india-bottom-bulk", "us-bottom-bulk")
        ]
        db.add_all(records)
        await db.flush()
        previous, selected, us = (record.id for record in records)
        await screener_library.add(screener_library.AddScreener(strategy="og", version=0, existing=BULK), db, OWNER)
        groups = await screener_inputs.inputs("og", "bottom", db, OWNER)
        group = next(group for group in groups["groups"] if group["id"] == BULK)
        assert group["selected"] == [] and [r["id"] for r in group["runs"]] == [selected, previous]
        await screener_inputs.save_inputs("og", "bottom",
            screener_inputs.Selection(version=0, selected={BULK: [previous]}), db, OWNER)
        choices, outputs, _ = await screener_inputs.selections(db, OWNER.id, "og", ["bottom"], workflow_outputs={BULK: selected})
        assert choices["bottom"][BULK] == [selected]
        assert outputs[BULK] == {selected: {"jobs": [], "market_as_of": STAMP.isoformat(),
            "edition": {"ready": True, "id": "frozen"}, "rows": [{k: v for k, v in qualified.items() if k != "qualified"}]}}
        assert not await screener_inputs.source_outputs(db, OWNER.id, BULK, [us])


@pytest.mark.anyio
@pytest.mark.parametrize("bulk_ready", [True, False])
async def test_us_publication_merges_only_verified_screener_candidates(audit_db, monkeypatch, bulk_ready):
    monkeypatch.setattr("app.domains.scorecards.universe.read_verified_listings", lambda owner: {"listings": []})
    async with audit_db.engine.begin() as connection:
        await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)

    def match(symbol):
        return dict(exchange="NASDAQ", symbol=symbol, name=symbol, identity=dict(
            instrument=f"NASDAQ:{symbol}", symbol=symbol, listing_mic="XNAS", security_id=symbol, share_class=symbol,
        ))

    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(id=7040, user_id=OWNER.id, portfolio="indmoney_us", sequence=47, label="US #47")
        snapshot = IndMoneyUsPortfolioSnapshot(user_id=OWNER.id, captured_at=STAMP, snapshot_date=STAMP.date(), raw_text="test",
            holdings_count=1, holdings=[{"symbol": "SAME", "quantity": 1, "market_price": 20, "current_value": 20}])
        db.add_all([workflow, snapshot])
        db.add(ActivityLog(user_id=OWNER.id, resource_id=workflow.id, action=workflow_screeners.BATCH,
                           details=json.dumps({"screen_ids": ["bottom", BULK]})))
        for source, listing in (("bottom", "OLD"), (BULK, "BULK")):
            rows = [match("SAME"), match(listing)]
            ready = source == "bottom" or bulk_ready
            report = {"rows": rows, "complete": ready, "total": 2, "edition": {"ready": ready, "id": source}}
            db.add(ActivityLog(user_id=OWNER.id, resource_id=workflow.id, resource_type=source,
                               action=screener_runs.FINISHED, details=json.dumps({"status": "completed" if ready else "partial",
                                   "market_as_of": STAMP.isoformat(), "report": report})))
        await db.commit()
        body = router.Publication(sequence=47, request_key="two-verified-sources", captured_at=STAMP, snapshot_id=snapshot.id,
                                  swing_job_ids=[], workflow_screen_batch=True)
        manifest = (await router.publish("indmoney_us", body, db, OWNER))["manifest"]
        stocks = {row["symbol"]: row for row in manifest["stocks"]}
        bulk_ref = next(ref for ref in manifest["screener_runs"] if ref.startswith(f"{BULK}:"))
        if not bulk_ready:
            assert set(stocks) == {"SAME", "OLD"}
            assert row_labels(stocks["SAME"], set(), {}) == ["Bottom Fishing"]
            assert manifest["screener_runs"][bulk_ref]["review_only"]
            return
        assert set(stocks) == {"SAME", "OLD", "BULK"}
        assert stocks["SAME"]["origin"] == "both" and stocks["SAME"]["units"] == 1
        assert row_labels(stocks["SAME"], set(), {}) == ["Bottom Fishing", screener_library.BULK_NAME]
        assert row_labels(stocks["OLD"], set(), {}) == ["Bottom Fishing"]
        assert row_labels(stocks["BULK"], set(), {}) == [screener_library.BULK_NAME]
        assert {ref for ref in stocks["SAME"]["screener_runs"]} == set(manifest["screener_runs"])
        references = await db.scalars(select(ActivityLog.id).where(ActivityLog.resource_type == BULK))
        assert list(references) == [int(stocks["BULK"]["screener_runs"][0].split(":")[1])]


@pytest.mark.parametrize("sources", [("bottom:1",), ("bottom-bulk:2",), ("bottom:1", "bottom-bulk:2")])
def test_reversal_entry_gate_applies_with_any_bottom_fishing_source(monkeypatch, sources):
    monkeypatch.setattr(final, "score_listing", lambda *args, **kwargs: ({"final": 100, "score_details": {}}, True))
    inputs = {"market": "india", "stocks": [
        {"listing": "NSE:ONE", "units": 0, "settled": 0, "screener_runs": list(sources)},
    ]}
    outputs = {"bottom": {"rows": [{"listing": "NSE:ONE", "entry_state": "ineligible"}]}}
    row = final.calculate_final(inputs, outputs, {"weights": dict(final.DEFAULT_WEIGHTS)})[0]
    assert row["action"] is None and row["trade_eligible"] is False
    assert "qualified support setup" in row["sizing_reason"]
