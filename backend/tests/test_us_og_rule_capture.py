import asyncio
from datetime import datetime, timezone
from statistics import mean
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, Response

from app.core.recovery import RecoveryMiddleware
from app.domains.auth.dependencies import get_current_user
from app.domains.bottom_fishing import store
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import board, router, screener_parameters_routes, screener_queries
from app.domains.scorecards import screener_runs, storage, us_market, us_rule_screeners, workflow_screeners
from app.domains.scorecards.csv_scorecard_themes import US_OG_CARDS
from app.domains.scorecards.final import SCORECARD_MEAN
from app.domains.scorecards.us_rule_metrics import price_metrics
from app.infrastructure.database.session import get_async_db
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


def test_us_metrics_use_one_consecutive_split_consistent_window():
    days = [str(day) for day in range(252)]
    rows = {day: {"close": 25 + i / 10, "high": 26 + i / 10, "low": 24 + i / 10, "volume": 100_000}
            for i, day in enumerate(days)}
    metrics = price_metrics(rows, days)
    assert metrics["low price"] == 24 and metrics["high price"] == 51.1
    assert metrics["dma 50"] > metrics["dma 200"] > 25
    assert metrics["volume 1month average"] == 100_000
    assert metrics["rsi"] == 100
    del rows[days[-3]]
    assert "dma 200" not in price_metrics(rows, days)
    rows[days[-1]]["feed"] = "alpaca-iex"
    assert price_metrics(rows, days)["volume"] is None


@pytest.mark.anyio
async def test_us_og_workflow_pins_queries_parameters_scores_and_final(audit_db, monkeypatch):
    owner = SimpleNamespace(id=7)
    market = "indmoney_us"
    now = datetime.now(timezone.utc)
    close = next(reversed(us_market.sessions(now, 1).values()))
    identity = {"instrument": "NASDAQ:ABC", "symbol": "ABC", "listing_mic": "XNAS",
                "security_id": "SEC:1:ABC", "share_class": "ABC"}
    listing = {"venue": "NASDAQ", "symbol": "ABC", "name": "ABC Inc", "identity": identity}
    monkeypatch.setattr(us_rule_screeners, "current_universe", AsyncMock(return_value=([listing], set())))
    prices = {"market capitalization": 500_000_000, "current price": 45, "dma 50": 43,
              "rsi": 55, "return over 1week": 2.5, "volume 1month average": 170_000}
    monkeypatch.setattr(us_rule_screeners, "collect", AsyncMock(return_value=(close, {"NASDAQ:ABC": prices})))

    async with audit_db.engine.begin() as connection:
        await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    queries = {scan: "Market Capitalization > 300 AND RSI > 50" for scan in screener_queries.NAMES}
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7031, user_id=owner.id, portfolio=market, sequence=42,
                                     label="US OG #42", status="running"))
        db.add(snapshot := IndMoneyUsPortfolioSnapshot(user_id=owner.id, captured_at=now, snapshot_date=now.date(),
            raw_text="Test", holdings_count=1, holdings=[{"symbol": "NASDAQ:ABC", "quantity": .75,
                "market_price": 45, "current_value": 33.75}]))
        for scan, query in queries.items():
            store.append(db, owner.id, screener_queries.action(scan, "us"), {"query": query})
        await db.commit()
        snapshot_id = snapshot.id
        chosen = workflow_screeners.ScreenSelection(screen_ids=list(queries), us_rule_capture=True)
        outputs = await workflow_screeners.start_workflow_runs(42, request, db, owner, chosen, market)
        assert set(outputs) == set(queries)
        assert {row["status"] for row in outputs.values()} == {"queued"}
        store.append(db, owner.id, screener_queries.action("csv", "us"), {"query": "Current price < 1"})
        await db.commit()

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        capture = await us_rule_screeners.saved_capture("csv", job[0], db, owner)
        assert capture["query"] == queries["csv"] and capture["records"] == 1
        assert len(capture["columns"]) == 37 and "Market Capitalization (USD Million)" in capture["columns"]
        assert capture["rows"][0]["cells"][5] == "500.0"
        assert not await us_rule_screeners.saved_capture("csv", job[0], db, SimpleNamespace(id=8))
        merged = await router.publish(market, router.Publication(sequence=42, request_key="native-og",
            snapshot_id=snapshot_id, captured_at=now, strategy="og", swing_job_ids=[],
            workflow_screen_batch=True, include_run_parameters=True), db, owner)
        assert merged["manifest"]["stocks"][0]["units"] == .75
        assert all(merged["manifest"]["workflow_screener_runs"][scan]["status"] == "completed" for scan in queries)
        pending = await screener_parameters_routes.request_run(market, merged["id"], Response(), db, owner)
        assert not pending["uploaded"]
        assert await screener_parameters_routes.pending_runs(market, Response(), db, owner) == []

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        table = await screener_parameters_routes.read_run(market, Response(), 42, db, owner)
        assert table["upload"]["records"] == 1 and table["revision_id"] != merged["id"]
        assert table["blank_values"] == 33 - len(prices)
        attempt_ids, scores = {}, []
        monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
        app = FastAPI()
        app.add_middleware(RecoveryMiddleware)
        app.include_router(router.router)
        app.dependency_overrides[get_current_user] = lambda: owner

        async def session():
            yield db

        app.dependency_overrides[get_async_db] = session
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for card in US_OG_CARDS:
                response = await client.post(
                    f"/runs/scorecards/{market}/revisions/{table['revision_id']}/custom/{card}/start",
                    json={"sequence": 42, "board_version": 0})
                assert response.status_code == 200, response.text
                launched = response.json()
                assert launched["run_id"] is None
                attempt = await storage.lookup(db, owner.id, market, "attempt", launched["id"])
                assert len(attempt.result_json["rows"]) == 1 and attempt.row.status == "completed"
                attempt_ids[card] = attempt.id
                scores.append(attempt.result_json["rows"][0]["score"])
        settings = await board.read_board(db, owner.id, market)
        result = await router.finalize(market, table["revision_id"], router.Finalize(sequence=42, attempts=attempt_ids,
            weights={**dict.fromkeys(board.CARDS, 0), **settings["weights"]}, redistribute_unavailable=True), db, owner)
        assert result["policy"]["aggregation"] == SCORECARD_MEAN
        assert result["attempts"] == attempt_ids
        assert result["rows"][0]["final"] == mean(scores)
        assert (await router.us_basket(42, db, owner))["rows"][0]["units"] == .75
