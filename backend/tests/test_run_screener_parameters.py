import base64
import csv
import io
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

from app.core.recovery import SCORECARD_WAKEUP_TASK, recovery_http_allowed, recovery_tasks
from app.domains.auth.models import ActivityLog
from app.domains.mails import scorecard_wakeup
from app.domains.mails.service import MAIL_PREFERENCES_ACTION, MAIL_PREFERENCES_RESOURCE_TYPE
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import csv_evidence, csv_scorecard, router, screener_inputs, screener_manifest, storage, workflow_selection
from app.domains.scorecards import screener_parameters as parameters
from app.domains.scorecards import screener_parameters_routes as routes
from app.domains.scorecards.csv_scorecard_schema import headers_for
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


OWNER = SimpleNamespace(id=7)
OTHER = SimpleNamespace(id=8)
CUSTOM = "custom-" + "a" * 32


def stock(exchange, symbol, *, origin="contender", units=0, sources=(), screeners=()):
    return {"listing": f"{exchange}:{symbol}", "name": symbol.title(), "origin": origin, "units": units,
            "sources": list(sources), "screener_runs": list(screeners)}


def upload(base_id, market, rows):
    csvfile = io.StringIO()
    writer = csv.writer(csvfile)
    writer.writerows([headers_for(market), *rows])
    return routes.Capture(base_revision_id=base_id, filename="run-parameters.csv",
                          content=base64.b64encode(csvfile.getvalue().encode()).decode())


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_live_merge_uses_current_holdings_and_accepts_parameter_request(audit_db, monkeypatch, portfolio):
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.scorecards import tasks, universe, workflow_screeners
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    india = portfolio == "india"
    exchange = "NSE" if india else "NASDAQ"
    model = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    monkeypatch.setattr(tasks.warm_rebalance_sources, "delay", lambda *args: None)
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda user: None)
    monkeypatch.setattr(universe, "read_verified_listings", lambda owner: {"listings": [
        {"symbol": symbol, "instrument": f"NASDAQ:{symbol}", "security_id": symbol, "listing_mic": "XNAS", "share_class": "Common"}
        for symbol in ("OLD", "CURRENT", "NEXT")
    ]})
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(model.__table__.create)
    start = datetime(2026, 12, 8, 3, 29, tzinfo=timezone.utc)
    later = start + timedelta(minutes=3)
    newest = start + timedelta(minutes=6)

    def holding(symbol, quantity):
        if india:
            return {"exchange": exchange, "tradingsymbol": symbol, "quantity": quantity, "last_price": 50}
        return {"symbol": f"{exchange}:{symbol}", "quantity": quantity, "market_price": 50, "current_value": 50 * quantity}

    def snapshot(owner, at, symbol, quantity):
        return model(user_id=owner, snapshot_date=at.date(), captured_at=at, holdings_count=1,
                     holdings=[holding(symbol, quantity)], **({} if india else {"raw_text": "fixture"}))

    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=46,
                                       label="Active workflow #46", status="running")
        original = snapshot(OWNER.id, start, "OLD", 1)
        db.add_all([parent, original, snapshot(OTHER.id, newest, "OTHER", 9)])
        await db.flush()
        original_id = original.id
        db.add(ActivityLog(user_id=OWNER.id, resource_id=parent.id, action=workflow_screeners.BATCH,
                           resource_type=portfolio, details=json.dumps({"screen_ids": []})))
        if india:
            # The daily Kite refresh replaces the original row in place.
            original.captured_at, original.holdings = later, [holding("CURRENT", 2)]
        else:
            db.add(snapshot(OWNER.id, later, "CURRENT", 2))
        await db.commit()
        request = router.Publication(sequence=46, request_key="workflow-46", swing_job_ids=[],
                                     **({"captured_at": start, "snapshot_id": original_id} if india else {}),
                                     workflow_screen_batch=True,
                                     use_screeners=True, include_run_parameters=True, strategy="og")
        first = await router.publish(portfolio, request, db, OWNER)
        from app.domains.scorecards.universe_scope import FULL_UNIVERSE
        assert first["manifest"]["scorecard_candidate_scope"] == FULL_UNIVERSE
        assert first["manifest"]["snapshot_at"] == later.isoformat()
        assert first["manifest"]["stocks"][0]["units"] == 2
        table = await routes.read_run(portfolio, Response(), 46, db, OWNER)
        assert table["holdings_as_of"] == later.isoformat()
        assert [row["listing"] for row in table["rows"]] == [f"{exchange}:CURRENT"]
        assert (await routes.request_run(portfolio, first["id"], Response(), db, OWNER))["requested_at"]

        if india:
            original.captured_at, original.holdings = newest, [holding("NEXT", 3)]
        else:
            db.add(snapshot(OWNER.id, newest, "NEXT", 3))
        await db.commit()
        assert await router.publish(portfolio, request, db, OWNER) == first
        current = await router.publish(portfolio, router.Publication(sequence=46, request_key="new-calculation",
                                                                     swing_job_ids=[]), db, OWNER)
        assert current["manifest"]["snapshot_at"] == newest.isoformat()
        assert current["manifest"]["stocks"][0]["units"] == 3
        reviewed = router.Publication(sequence=46, request_key="reviewed", swing_job_ids=[],
                                      snapshot_id=original_id, captured_at=start,
                                      workflow_screen_batch=not india, use_screeners=not india)
        if india:
            with pytest.raises(HTTPException, match="Portfolio snapshot changed"):
                await router.publish(portfolio, reviewed, db, OWNER)
        else:
            historical = await router.publish(portfolio, reviewed, db, OWNER)
            assert historical["manifest"]["snapshot_at"] == start.isoformat()
            assert historical["manifest"]["stocks"][0]["units"] == 1
            assert await router.publish(portfolio, reviewed, db, OWNER) == historical


@pytest.mark.anyio
@pytest.mark.parametrize("market,portfolio,exchange", [
    ("india", "india", "NSE"), ("us", "indmoney_us", "NASDAQ"),
])
async def test_run_parameters_bind_every_selected_source_and_freeze_stage_three(audit_db, market, portfolio, exchange):
    now = datetime.now(timezone.utc)
    as_of = (now - timedelta(minutes=1)).isoformat()
    sources = {"swing": "Swing Scan", "csv": "CSV Screener", "bottom": "Bottom Fishing", CUSTOM: "Value candidates"}
    manifest = {"market": market, "sequence": 46, "as_of": (now - timedelta(minutes=2)).isoformat(),
                "snapshot_at": as_of, "swing_job_ids": [23], "evidence": [],
                "screener_runs": {"swing:9": {"jobs": [23]}}, "screener_inputs": {"technical": {"swing": [9]}},
                "stocks": [
                    stock(exchange, "HOLD", origin="both", units=.25, sources=[23], screeners=["swing:9", "csv:8"]),
                    stock(exchange, "FRESH", screeners=["csv:8"]),
                    stock(exchange, "MODEL", sources=[23], screeners=["swing:9"]),
                    stock(exchange, "RULE", screeners=["bottom:11", f"{CUSTOM}:12"]),
                    stock(exchange, "ZERO", origin="holding"),
                    stock(exchange, "EXCLUDED", screeners=["bottom-upstox:77"]),
                ], "run_parameters": {"sources": sources, "rows": {}}}
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=46, label="Test #46")
        db.add(parent)
        await db.flush()
        original = await storage.append(db, parent.id, "revision", "workflow-46", {"manifest": manifest, "digest": "base"})
        original_id = original.id
        await db.commit()

        response = Response()
        base = await routes.read_run(portfolio, response, 46, db, OWNER)
        assert response.headers["Cache-Control"] == "private, no-store"
        assert [tab["id"] for tab in base["tabs"]] == ["holdings", "csv", "swing", "bottom", CUSTOM]
        assert [row["listing"] for row in base["rows"]] == [f"{exchange}:{key}" for key in ("HOLD", "FRESH", "MODEL", "RULE")]
        assert base["rows"][0]["sources"] == ["holdings", "swing", "csv"]
        assert base["blank_values"] == 132
        assert base == await routes.read_run(portfolio, Response(), None, db, OWNER)
        assert await routes.readiness(portfolio, original_id, Response(), db, OWNER) == {
            "revision_id": original_id, "uploaded": False,
        }
        with pytest.raises(HTTPException, match="No merged") as private:
            await routes.read_run(portfolio, Response(), 46, db, OTHER)
        assert private.value.status_code == 404
        with pytest.raises(HTTPException, match="No merged"):
            await routes.read_run("india" if market == "us" else "indmoney_us", Response(), 46, db, OWNER)

        rows = []
        for row in base["rows"]:
            cells = [*row["cells"][:3], as_of, *(["10"] * 33)]
            if row["listing"].endswith(":MODEL"):
                cells[11] = ""
            rows.append(cells)
        with pytest.raises(HTTPException, match="Missing 1"):
            await routes.publish_run(portfolio, 46, upload(original_id, market, rows[:-1]), Response(), db, OWNER)
        await db.rollback()
        with pytest.raises(HTTPException, match="distinct listing"):
            await routes.publish_run(portfolio, 46, upload(original_id, market, [*rows, rows[0]]), Response(), db, OWNER)
        await db.rollback()
        with pytest.raises(HTTPException, match="changed"):
            await routes.publish_run(portfolio, 46, upload(original_id + 1, market, rows), Response(), db, OWNER)
        await db.rollback()

        payload = upload(original_id, market, rows)
        saved = await routes.publish_run(portfolio, 46, payload, Response(), db, OWNER)
        assert saved["base_revision_id"] == original_id and saved["revision_id"] != original_id
        assert saved["blank_values"] == 1 and saved["upload"]["records"] == 4
        assert saved["rows"][0]["cells"][5] == "10.0"
        assert saved == await routes.publish_run(portfolio, 46, payload, Response(), db, OWNER)
        assert saved == await routes.read_run(portfolio, Response(), 46, db, OWNER)
        assert await routes.readiness(portfolio, original_id, Response(), db, OWNER) == {
            "revision_id": saved["revision_id"], "uploaded": True, "uploaded_at": saved["upload"]["uploaded_at"],
        }
        assert (await router.detail(portfolio, original_id, db, OWNER))["manifest"]["run_parameters"]["rows"] == {}

        stage3 = await router.detail(portfolio, original_id, db, OWNER, latest_parameters=True)
        assert stage3["id"] == saved["revision_id"]
        view = screener_manifest.project(stage3["manifest"], csv_scorecard.CARD)
        scores = csv_scorecard.calculate(view, csv_scorecard.DEFAULTS)
        assert {row["listing"] for row in scores} == {row["listing"] for row in saved["rows"]}
        hold_score = next(row for row in scores if row["listing"] == f"{exchange}:HOLD")
        explain = csv_scorecard.explain(view, {"id": 1, "weights": csv_scorecard.DEFAULTS}, hold_score, "rsi")
        assert explain["input_source"] == "Run parameters CSV"
        assert explain["inputs"]["rsi"]["value"] == 10

        technical = screener_manifest.project(stage3["manifest"], "technical")
        assert set(technical["run_parameters"]["rows"]) == {f"{exchange}:HOLD", f"{exchange}:MODEL"}
        model = f"{exchange}:MODEL"
        imported = csv_evidence.manifest_context(technical, [model])
        assert len(imported[model]) == 32
        assert all(item["reference"] == parameters.REFERENCE for item in imported[model])


@pytest.mark.anyio
@pytest.mark.parametrize("market,portfolio,exchange", [
    ("india", "india", "NSE"), ("us", "indmoney_us", "NASDAQ"),
])
async def test_pending_parameters_follow_the_exact_active_run(audit_db, market, portfolio, exchange):
    as_of = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    manifest = {"market": market, "sequence": 46, "as_of": as_of, "snapshot_at": as_of,
                "stocks": [stock(exchange, "HOLD", origin="holding", units=1)],
                "run_parameters": {"sources": {}, "rows": {}, "eligible": 1}}
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=46, label="Test #46")
        db.add(parent)
        await db.flush()
        original = await storage.append(db, parent.id, "revision", "initial", {"manifest": manifest, "digest": "base"})
        await db.commit()
        assert await routes.pending_runs(portfolio, Response(), db, OWNER) == []
        requested = await routes.request_run(portfolio, original.id, Response(), db, OWNER)
        assert requested["revision_id"] == original.id and requested["uploaded"] is False
        assert datetime.fromisoformat(requested["requested_at"]).tzinfo is not None
        assert await routes.request_run(portfolio, original.id, Response(), db, OWNER) == requested
        assert await routes.readiness(portfolio, original.id, Response(), db, OWNER) == requested
        assert await routes.pending_runs(portfolio, Response(), db, OTHER) == []
        assert await routes.pending_runs(portfolio, Response(), db, OWNER) == [
            {"sequence": 46, "base_revision_id": original.id},
        ]

        new_base = await storage.append(db, parent.id, "revision", "replacement", {"manifest": manifest, "digest": "new"})
        await db.commit()
        assert await routes.pending_runs(portfolio, Response(), db, OWNER) == []
        assert "requested_at" not in await routes.readiness(portfolio, new_base.id, Response(), db, OWNER)
        replacement_request = await routes.request_run(portfolio, new_base.id, Response(), db, OWNER)
        cells = ["Hold", "HOLD", exchange if market == "us" else "", as_of, *(["10"] * 33)]
        payload = upload(new_base.id, market, [cells]).model_copy(update={"waiting_run_only": True})
        parent.status = "cancelled"
        await db.commit()
        with pytest.raises(HTTPException, match="no longer waiting"):
            await routes.publish_run(portfolio, 46, payload, Response(), db, OWNER)
        await db.rollback()
        assert await routes.pending_runs(portfolio, Response(), db, OWNER) == []
        parent.status = "processing"
        await db.commit()
        enriched = await routes.publish_run(portfolio, 46, payload, Response(), db, OWNER)
        assert enriched["revision_id"] != enriched["base_revision_id"]
        assert await routes.pending_runs(portfolio, Response(), db, OWNER) == []
        for revision in (new_base.id, enriched["revision_id"]):
            assert await routes.readiness(portfolio, revision, Response(), db, OWNER) == {
                "revision_id": enriched["revision_id"], "uploaded": True,
                "requested_at": replacement_request["requested_at"], "uploaded_at": enriched["upload"]["uploaded_at"],
            }


@pytest.mark.anyio
async def test_parameter_request_queues_one_wakeup_after_commit(audit_db, monkeypatch):
    from app.domains.mails.tasks import deliver_scorecard_wakeup

    calls = []
    monkeypatch.setattr(deliver_scorecard_wakeup, "delay", lambda event_id: calls.append(event_id))
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda user: "private-inbox@example.net")
    manifest = {"market": "india", "sequence": 46, "stocks": [],
                "run_parameters": {"sources": {}, "rows": {}, "eligible": 1}}
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio="india", sequence=46, label="Test #46")
        db.add(parent)
        db.add(ActivityLog(user_id=OWNER.id, action=MAIL_PREFERENCES_ACTION, resource_type=MAIL_PREFERENCES_RESOURCE_TYPE,
                          details=json.dumps({"preferences": {scorecard_wakeup.PREFERENCE: True}})))
        await db.flush()
        base = await storage.append(db, parent.id, "revision", "workflow-46", {"manifest": manifest, "digest": "base"})
        await db.commit()
        await routes.request_run("india", base.id, Response(), db, OWNER)
        await routes.request_run("india", base.id, Response(), db, OWNER)
        assert len(calls) == 1
        event = await db.scalar(select(ActivityLog).where(ActivityLog.id == calls[0]))
        assert event.resource_id == parent.id and event.user_id == OWNER.id
        assert json.loads(event.details) == {"kind": scorecard_wakeup.KIND, "base_revision_id": base.id}


@pytest.mark.anyio
async def test_workflow_selected_swing_remains_in_merge_with_only_csv_scorecard(audit_db, monkeypatch):
    observations = {10: {"rows": [stock("NSE", "MODEL")], "jobs": [20]}}
    mocked = AsyncMock(return_value=observations)
    monkeypatch.setattr(screener_inputs, "source_outputs", mocked)
    async with audit_db.sessions() as db:
        choices, outputs, _ = await screener_inputs.selections(db, OWNER.id, "og", [csv_scorecard.CARD],
            workflow_outputs={"swing": 10}, include_workflow_candidates=True)
    mocked.assert_awaited_once_with(db, OWNER.id, "swing", {10})
    assert choices == {csv_scorecard.CARD: {}}
    assert outputs == {"swing": observations}


@pytest.mark.anyio
async def test_parameter_wait_defaults_and_preferences_are_market_scoped(audit_db):
    async with audit_db.sessions() as db:
        set_wait = workflow_selection.EditSelection(tiles=["parameters"], selected=True)
        assert await workflow_selection.update(db, OWNER.id, "india", set_wait) == {
            "excluded": [], "wait_for_parameters": True,
        }
        assert await workflow_selection.read(db, OWNER.id, "indmoney_us") == {"excluded": [], "wait_for_parameters": True}
        assert await workflow_selection.read(db, OTHER.id, "india") == {"excluded": []}
        assert await workflow_selection.update(db, OWNER.id, "india", set_wait.model_copy(update={"selected": False})) == {
            "excluded": [],
        }


@pytest.mark.parametrize("market", ["india", "indmoney_us"])
def test_recovery_allows_only_the_run_csv_publication_write(market):
    path = f"/runs/scorecards/{market}/screener-parameters"
    assert recovery_http_allowed("POST", path)
    assert not recovery_http_allowed("POST", path + "/ready")
    assert not recovery_http_allowed("DELETE", path)


def test_recovery_allows_the_exact_trigger_and_keeps_general_mail_blocked():
    assert SCORECARD_WAKEUP_TASK in recovery_tasks()
    assert "app.domains.mails.tasks.deliver_completion_email" not in recovery_tasks()
    assert recovery_http_allowed("PUT", "/runs/scorecards/india/screener-parameters/gpt-trigger")
    assert not recovery_http_allowed("PUT", "/mails/preferences")
