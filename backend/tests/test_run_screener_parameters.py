import base64
import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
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
    sources = {"swing": "Swing Scan", "csv": "CSV Screener", "bottom": "Bottom Fishing",
               "tight-base": "Tight Base Scan", CUSTOM: "Value candidates"}
    manifest = {"market": market, "sequence": 46, "as_of": (now - timedelta(minutes=2)).isoformat(),
                "snapshot_at": as_of, "swing_job_ids": [23], "evidence": [],
                "screener_runs": {"swing:9": {"jobs": [23]}}, "screener_inputs": {"technical": {"swing": [9]}},
                "stocks": [
                    stock(exchange, "HOLD", origin="both", units=.25, sources=[23], screeners=["swing:9", "csv:8", "csv:9"]),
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
        assert [tab["id"] for tab in base["tabs"]] == ["holdings", "csv", "swing", "bottom", "tight-base", CUSTOM]
        assert [row["listing"] for row in base["rows"]] == [f"{exchange}:{key}" for key in ("HOLD", "FRESH", "MODEL", "RULE")]
        assert base["rows"][0]["sources"] == ["holdings", "swing", "csv"]
        assert base["blank_values"] == 132
        assert base == await routes.read_run(portfolio, Response(), None, db, OWNER)
        assert await routes.readiness(portfolio, original_id, Response(), db, OWNER) == {
            "revision_id": original_id, "base_revision_id": original_id,
            "holdings_as_of": base["holdings_as_of"], "uploaded": False,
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
            "revision_id": saved["revision_id"], "base_revision_id": original_id,
            "holdings_as_of": base["holdings_as_of"], "uploaded": True, "uploaded_at": saved["upload"]["uploaded_at"],
            "listing_breakdown": {
                "total": 4,
                "groups": [
                    {"sources": ["holdings"], "label": "Active Stocks", "count": 0},
                    {"sources": ["swing"], "label": "Swing Scan", "count": 1},
                    {"sources": ["bottom"], "label": "Bottom Fishing", "count": 0},
                    {"sources": ["csv"], "label": "CSV Screener", "count": 1},
                    {"sources": ["holdings", "swing", "csv"], "label": "Active Stocks + Swing Scan + CSV Screener (Common)", "count": 1},
                    {"sources": ["tight-base"], "label": "Tight Base Scan", "count": 0},
                    {"sources": [CUSTOM], "label": "Value candidates", "count": 0},
                    {"sources": ["bottom", CUSTOM], "label": "Bottom Fishing + Value candidates (Common)", "count": 1},
                ],
            },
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
                "revision_id": enriched["revision_id"], "base_revision_id": new_base.id,
                "holdings_as_of": enriched["holdings_as_of"], "uploaded": True,
                "requested_at": replacement_request["requested_at"], "uploaded_at": enriched["upload"]["uploaded_at"],
                "listing_breakdown": {"total": 1, "groups": [
                    {"sources": ["holdings"], "label": "Active Stocks", "count": 1},
                ]},
            }


@pytest.mark.anyio
@pytest.mark.parametrize("late_bse_close", [False, True])
async def test_india_run_freezes_same_venue_technical_evidence(audit_db, late_bse_close):
    from app.domains.bottom_fishing.archive_readiness import archive_scope
    from app.domains.scorecards import final, market_archive
    from app.domains.scorecards.csv_scorecard_schema import INPUTS
    from app.domains.scorecards.csv_scorecard_themes import CHANNEL_CARD
    from app.domains.scorecards.india_run_technicals import SESSIONS
    from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar
    from app.domains.scorecards.og_chart_advice import TIGHT_BASE_CHANNEL_POLICY
    from app.domains.scorecards.universe_scope import FULL_UNIVERSE

    async with audit_db.engine.begin() as conn:
        for model in (MarketDailyBar, MarketActionWindow):
            await conn.run_sync(model.__table__.create)
    captured = datetime(2026, 11, 30, 13, 20, tzinfo=timezone.utc)
    as_of = captured.isoformat()
    bse = [f"BSE:HOLD{i}" for i in range(1, 5)]
    sw = "swing:100"
    picks = [stock("NSE", f"TEST{i}", screeners=[sw]) for i in range(78)]
    holdings = [stock("BSE", key.split(":")[1], origin="holding", units=1) for key in bse]
    for index, holding in enumerate(holdings, 1):
        holding["isin"] = f"INEDEMO0102{index}"
    manifest = {
        "market": "india", "sequence": 46, "strategy": "og", "as_of": as_of, "snapshot_at": as_of,
        "scorecard_candidate_scope": FULL_UNIVERSE, "stocks": picks + holdings,
        "screener_runs": {"tight-base:300": {"tight_base_policy": TIGHT_BASE_CHANNEL_POLICY}},
        "run_parameters": {"sources": {"swing": "Swing Scan"}, "rows": {}},
    }
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio="india", sequence=46, label="Test #46")
        db.add(parent)
        await db.flush()
        base = await storage.append(db, parent.id, "revision", "workflow-46", {"manifest": manifest})
        schedule, *_ = await archive_scope(db, captured.date(), captured, None, None, SESSIONS)
        identities = {row["listing"]: row["isin"] for row in holdings}
        # The other exchange has plenty of history for the same ISIN. It must
        # supply neither the close nor the indicators for the BSE holding.
        identities["NSE:HOLD3"] = identities["BSE:HOLD3"]
        histories = {}
        for key, isin in identities.items():
            venue = key.split(":")[0]
            sessions = schedule[venue]
            assert len(sessions) == SESSIONS
            histories[key] = {}
            for i, (day, close) in enumerate(sessions.items()):
                value = 100 + i if venue == "BSE" else 750
                received = datetime.fromisoformat(close) + timedelta(minutes=30)
                if late_bse_close and key == "BSE:HOLD3" and day == next(reversed(sessions)):
                    received = captured + timedelta(minutes=1)
                histories[key][day] = {
                    "kind": "daily_bar", "isin": isin, "basis": "venue-raw", "as_of": close,
                    "received_at": received.isoformat(), "url": market_archive.india_bar_url(venue, day),
                    "open": value, "high": value + 2, "low": value - 2, "close": value, "volume": 1000,
                }
        await market_archive.store_bars(db, "india", identities, histories)
        first, last = min(schedule["BSE"]), max(schedule["BSE"])
        await market_archive.store_action_windows(
            db, identities, first, last, {isin: [] for isin in identities.values()},
            market_archive.nse_action_url(date.fromisoformat(first), date.fromisoformat(last)), captured,
        )
        await db.commit()

        rows = [[*row["cells"][:3], as_of, *(
            ["10"] * 33 if row["listing"] not in bse else
            ["25" if key == "market capitalization" else "" for key, _, _ in INPUTS]
        )] for row in (await routes.read_run("india", Response(), 46, db, OWNER))["rows"]]
        payload = upload(base.id, "india", rows)
        saved = await routes.publish_run("india", 46, payload, Response(), db, OWNER)
        assert saved == await routes.publish_run("india", 46, payload, Response(), db, OWNER)
        revision = await routes.latest_for_source(db, base)
        assert not base.manifest["run_parameters"]["rows"]
        actual = revision.manifest["run_parameters"]["rows"]
        assert len(actual) == 82
        weights = {key: weight for key, _, weight in csv_scorecard.factors_for(CHANNEL_CARD)}
        tight_base = csv_scorecard.calculate(revision.manifest, weights, CHANNEL_CARD)
        by_listing = {row["listing"]: row for row in tight_base}
        assessed = [final.mean_listing(key, {CHANNEL_CARD: by_listing}, {CHANNEL_CARD: {}})[1] for key in actual]
        assert sum(assessed) == (81 if late_bse_close else 82)
        for key in bse:
            assert by_listing[key]["channel_verified"] is False
            evidence = actual[key].get("technical_backfill")
            if late_bse_close and key == "BSE:HOLD3":
                assert evidence is None
                assert by_listing[key]["coverage"] == "Provisional"
                continue
            assert evidence["listing"] == key and evidence["last_session"] == last
            assert evidence["url"] == market_archive.india_bar_url("BSE", last)
            assert actual[key]["values"][0:2] == [149, 250_000_000]
            replay = csv_scorecard.explain(revision.manifest,
                {"id": 1, "card": CHANNEL_CARD, "weights": weights}, by_listing[key], "rsi")
            assert replay["inputs"]["dma 50"]["value"] == 124.5
            assert replay["inputs"]["rsi"]["value"] == 100
            imported = csv_evidence.manifest_context(revision.manifest, [key])[key]
            price = next(field for field in imported if field["field"] == "price")
            assert price["source"] == "BSE daily history" and price["as_of"] != as_of
            cap = next(field for field in imported if field["field"] == "market_cap")
            assert cap["source"] == "Run parameters CSV" and cap["as_of"] == as_of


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


def test_bse_recovery_resolves_scrip_on_the_original_venue_and_checks_isin():
    from app.domains.scorecards.india_run_technicals import _verified_listings

    info = {"isin": "INE917I01010", "series": "EQ"}
    master = {"BSE:BAJAJ-AUTO": {**info, "exchange_token": "532977"}, "NSE:BAJAJ-AUTO": info,
              "BSE:CONFLICT": {"isin": "INE000A01012", "series": "EQ", "exchange_token": "500002"}}
    stocks = [stock("BSE", "532977"), {**stock("BSE", "CONFLICT"), "isin": info["isin"]}]
    assert _verified_listings(stocks, master) == {"BSE:532977": ("BSE:BAJAJ-AUTO", info["isin"])}


def test_filing_recovery_uses_the_same_unit_and_reporting_period():
    from app.domains.scorecards.india_run_fundamentals import quarter_inputs

    document = {"scope": "consolidated", "facts": [
        {"period": ["2026-07-01", "2026-09-30"], "values": {"ProfitLossForPeriod": [125, "INR"]}},
        {"period": ["2026-04-01", "2026-06-30"], "values": {"ProfitLossForPeriod": [95, "USD"]}},
        {"period": ["2025-07-01", "2025-09-30"], "values": {"ProfitLossForPeriod": [100, "INR"]}},
        {"period": ["2025-10-01", "2026-09-30"], "values": {"ProfitLossForPeriod": [600, "INR"]}},
    ]}
    assert quarter_inputs(document) == {"net profit latest quarter": (125, "INR"), "yoy quarterly profit growth": (25, "%")}
    assert not quarter_inputs({**document, "scope": None})


@pytest.mark.anyio
async def test_us_recovery_refills_a_partial_seed_from_the_same_session(monkeypatch):
    from contextlib import asynccontextmanager

    import httpx
    from app.domains.scorecards import us_run_parameters
    from app.domains.scorecards.run_parameter_coverage import missing_keys

    cutoff = datetime(2026, 12, 16, 4, tzinfo=timezone.utc)
    close = next(reversed(us_run_parameters.sessions(cutoff, 1).values()))
    listing = "NASDAQ:GOOGL"
    security = {**stock("NASDAQ", "GOOGL"), "identity": 'us:["SEC:1652044:GOOGL","XNAS","GOOGL"]'}
    empty = parameters.receipt(2, cutoff.isoformat(), listing, [(None, None)] * 33)
    seed = parameters.receipt(2, close, listing, [(210, "USD"), *([(None, None)] * 32)])
    manifest = {"stocks": [security], "run_parameters": {"rows": {listing: seed}}}

    @asynccontextmanager
    async def cache():
        yield None

    def unexpected_request(request):
        pytest.fail(f"Unexpected network request to {request.url.host}")

    collect = AsyncMock(return_value=(close, {listing: {"current price": 211, "dma 50": 195, "rsi": 55}}))
    monkeypatch.setattr(us_run_parameters, "redis_client", cache)
    monkeypatch.setattr(us_run_parameters, "httpx", SimpleNamespace(
        AsyncClient=lambda **options: httpx.AsyncClient(transport=httpx.MockTransport(unexpected_request), **options)))
    monkeypatch.setattr(us_run_parameters, "us_directory", AsyncMock(return_value={}))
    monkeypatch.setattr(us_run_parameters, "collect", collect)
    recovered, reasons = await us_run_parameters.recover(OWNER.id, manifest, {listing: empty}, cutoff)
    assert not reasons and not missing_keys(recovered[listing])
    assert recovered[listing]["values"][0] == 210
    assert recovered[listing]["technical_backfill"]["as_of"] == us_run_parameters.timestamp(close).isoformat()
    assert collect.await_args.args[1][0]["identity"]["share_class"] == "GOOGL"


@pytest.mark.anyio
@pytest.mark.parametrize("market,portfolio,exchange,sequence,count", [
    ("india", "india", "BSE", 334, 79), ("us", "indmoney_us", "NASDAQ", 159, 41),
])
@pytest.mark.parametrize("available", [True, False])
async def test_shared_parameter_recovery_replays_frozen_roster(audit_db, monkeypatch, market, portfolio,
                                                        exchange, sequence, count, available):
    import httpx
    from app.domains.scorecards import board, final, run_parameter_work, screener_runs
    from app.domains.scorecards.csv_scorecard_runs import start
    from app.domains.scorecards.csv_scorecard_themes import THEMES
    from app.domains.scorecards.universe_scope import FULL_UNIVERSE

    rule_cards = [csv_scorecard.CARD, *THEMES]
    monkeypatch.setattr(board, "read_board", AsyncMock(return_value={"enabled": rule_cards, "version": 4}))
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda user: None)
    # Exercise the normal retry path without wall-clock waits.
    monkeypatch.setattr(run_parameter_work, "RETRY_DELAYS", (0,))
    symbols = ["BAJAJ-AUTO", "CONCORDBIO", "CROMPTON", "MPIMANIPAL", "TVSMOTOR"] if market == "india" else [
        "AVGO", "GOOGL", "META", "MSFT", "NVDA"]
    failed = {f"{exchange}:{symbol}" for symbol in symbols}
    stocks = [stock(exchange, symbol, origin="holding", units=2) for symbol in symbols]
    candidate_exchange = "NSE" if market == "india" else exchange
    stocks += [stock(candidate_exchange, f"TEST{i}", sources=[1]) for i in range(count - len(stocks))]
    for item in stocks:
        item["settled"] = item["units"]
    captured = datetime.now(timezone.utc) - timedelta(minutes=2)
    manifest = {"market": market, "sequence": sequence, "strategy": "og", "snapshot_at": captured.isoformat(),
                "as_of": captured.isoformat(), "stocks": stocks, "screener_runs": {}, "swing_job_ids": [1], "evidence": [],
                "scorecard_candidate_scope": FULL_UNIVERSE, "us_og_rule_capture": market == "us",
                "run_parameters": {"sources": {"swing": "Swing Scan"}, "eligible": count, "rows": {}}}

    calls = 0

    async def recover(_sessions, owner, frozen, capture, previous, cutoff):
        nonlocal calls
        calls += 1
        assert owner == OWNER.id and frozen["sequence"] == sequence and len(frozen["stocks"]) == count
        assert cutoff == captured and capture["records"] == count
        if calls == 1:
            request = httpx.Request("GET", "https://example.test/parameters")
            response = httpx.Response(504, request=request)
            raise httpx.HTTPStatusError("Gateway timeout", request=request, response=response)
        rows = run_parameter_work.initial_rows(frozen, capture, previous, cutoff)
        if available:
            unit = "INR" if market == "india" else "USD"
            for listing in failed:
                for index, value, measure in [(0, 100, unit), (7, 57, "number"), (15, 96, unit)]:
                    rows[listing]["values"][index], rows[listing]["units"][index] = value, measure
        return rows, dict.fromkeys(failed, "Verified exchange history is unavailable.")

    monkeypatch.setattr(run_parameter_work, "prepare", recover)
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=sequence, label="Recovery", status="processing")
        db.add(workflow)
        await db.flush()
        workflow_id = workflow.id
        source = await storage.append(db, workflow_id, "revision", "frozen", {"manifest": manifest, "digest": "frozen"})
        source_id = source.id
        await db.commit()
        plan = routes.ParameterPlan(cards=rule_cards, board_version=4)
        assert (await routes.request_run(portfolio, source_id, Response(), db, OWNER, plan))["input_state"] == "recovering"
        cells = []
        for item in (await routes.read_run(portfolio, Response(), sequence, db, OWNER))["rows"]:
            values = ["" if item["listing"] in failed else "10"] * 33
            cells.append([*item["cells"][:3], captured.isoformat(), *values])
        payload = upload(source_id, market, cells)
        staged = await routes.publish_run(portfolio, sequence, payload, Response(), db, OWNER)
        assert staged["revision_id"] == source_id and staged["input_readiness"]["uploaded"] is False
        assert set(row["listing"] for row in staged["input_readiness"]["coverage"]["unavailable"]) == failed
        assert await routes.publish_run(portfolio, sequence, payload, Response(), db, OWNER) == staged
        with pytest.raises(HTTPException, match="verified Stage 3 input revision"):
            await start(db, OWNER, source_id, SimpleNamespace(sequence=sequence, board_version=4), portfolio)
        await db.rollback()

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        pending = await routes.readiness(portfolio, source_id, Response(), db, OWNER)
        assert pending["input_state"] == "recovering" and pending["uploaded"] is False
        assert all("504" in row["reason"] for row in pending["coverage"]["unavailable"])
    retry = await screener_runs.claim(audit_db.sessions)
    assert retry[0] == job[0] and retry[2]["attempts"] == 2
    await screener_runs.execute(audit_db.sessions, *retry)
    # A stale lease redelivery must leave the same revision and attempts.
    await screener_runs.execute(audit_db.sessions, *retry)

    async with audit_db.sessions() as db:
        readiness = await routes.readiness(portfolio, source_id, Response(), db, OWNER)
        assert readiness["uploaded"] and readiness["input_state"] == ("ready" if available else "partial")
        assert readiness["coverage"]["ready"] == (count if available else count - 5)
        latest = await storage.lookup(db, OWNER.id, portfolio, "revision", readiness["revision_id"])
        assert latest.id != source_id and len(latest.manifest["run_parameters"]["rows"]) == count
        attempts = (await db.scalars(select(storage.Stage).where(storage.Stage.workflow_id == workflow_id,
                                     storage.of_kind("attempt", latest.id)))).all()
        assert {row.summary_json["card"] for row in attempts} == set(rule_cards)
        assert len(attempts) == 4 and calls == 2
        for attempt in attempts:
            result = attempt.summary_json["result"]
            assert result["scored"] == readiness["coverage"]["ready"]
            if not available:
                for row in result["rows"]:
                    if row["listing"] in failed:
                        assert row["coverage"] == "Unassessed" and "Verified exchange history" in row["reason"]
        outputs = {item.summary_json["card"]: item.summary_json["result"] for item in attempts}
        final_rows = final.calculate_final(latest.manifest, outputs, {"aggregation": final.SCORECARD_MEAN})
        if not available:
            for row in final_rows:
                if row["listing"] in failed:
                    assert not row["trade_eligible"] and row["action"] is None and row["status"] == "Unassessed"
        assert (await routes.request_run(portfolio, latest.id, Response(), db, OWNER, plan))["revision_id"] == latest.id
        assert await screener_runs.claim(audit_db.sessions) is None


@pytest.mark.anyio
async def test_resume_active_us_run_repairs_the_saved_revision_once(audit_db, monkeypatch):
    from app.domains.scorecards import board, run_parameter_work, screener_runs
    from app.domains.scorecards.universe_scope import FULL_UNIVERSE

    card = csv_scorecard.CARD
    monkeypatch.setattr(board, "read_board", AsyncMock(return_value={"enabled": [card], "version": 8}))
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    stocks = [stock("NASDAQ", symbol, origin="holding", units=2) for symbol in ("AXON", "MELI", "GOOGL")]
    manifest = {"market": "us", "sequence": 159, "strategy": "og", "snapshot_at": stamp.isoformat(),
                "as_of": stamp.isoformat(), "stocks": stocks, "screener_runs": {}, "swing_job_ids": [], "evidence": [],
                "us_og_rule_capture": True, "scorecard_candidate_scope": FULL_UNIVERSE,
                "run_parameters": {"sources": {}, "eligible": 3, "rows": {}}}
    calls = 0

    async def recover(_sessions, owner, frozen, capture, previous, cutoff):
        nonlocal calls
        calls += 1
        assert owner == OWNER.id and cutoff == stamp and capture["filename"] == "original.csv"
        rows = run_parameter_work.initial_rows(frozen, capture, previous, cutoff)
        for listing in ("NASDAQ:AXON", "NASDAQ:MELI"):
            rows[listing]["values"][15], rows[listing]["units"][15] = 90, "USD"
        return rows, {}

    monkeypatch.setattr(run_parameter_work, "prepare", recover)
    async with audit_db.sessions() as db:
        workflow = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio="indmoney_us", sequence=159,
                                         label="Waiting US run", status="processing")
        db.add(workflow)
        await db.flush()
        base = await storage.append(db, workflow.id, "revision", "merged", {"manifest": manifest, "digest": "merged"})
        await storage.append(db, workflow.id, "parameters_request", str(base.id), {}, revision_id=base.id)
        values = ["10"] * 33
        incomplete = values.copy()
        incomplete[15] = ""
        supplied = [[item["name"], item["listing"].split(":")[1], "NASDAQ", stamp.isoformat(),
                     *(values if item["listing"].endswith("GOOGL") else incomplete)] for item in stocks]
        cutoff, rows = parameters.upload_rows(manifest, headers_for("us"), list(enumerate(supplied, 2)))
        legacy = await routes.save_capture(db, base, "original.csv", b"legacy", cutoff, rows)
        base_id, legacy_id = base.id, legacy.id
        await db.commit()
        plan = routes.ParameterPlan(cards=[card], board_version=8, resume_saved=True)
        assert (await routes.request_run("indmoney_us", legacy_id, Response(), db, OWNER, plan))["input_state"] == "recovering"
        assert not (await routes.readiness("indmoney_us", base_id, Response(), db, OWNER))["uploaded"]

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        ready = await routes.readiness("indmoney_us", base_id, Response(), db, OWNER)
        new = await storage.lookup(db, OWNER.id, "indmoney_us", "revision", ready["revision_id"])
        previous = await storage.lookup(db, OWNER.id, "indmoney_us", "revision", legacy_id)
        assert calls == 1 and ready["input_state"] == "ready" and ready["coverage"]["ready"] == 3
        assert ready["rule_recovery"] == {"legacy": True, "planned": 1, "saved": 1}
        assert await routes.readiness("indmoney_us", legacy_id, Response(), db, OWNER) == ready
        assert new.manifest["run_parameters"]["csv"]["recovered_from"] == legacy_id
        assert previous.manifest["run_parameters"]["rows"]["NASDAQ:AXON"]["values"][15] is None
        assert new.manifest["run_parameters"]["rows"]["NASDAQ:AXON"]["values"][15] == 90

def test_india_quarter_recovery_is_independent_of_minimum_technical_coverage():
    from app.domains.scorecards.india_run_fundamentals import missing_quarter_inputs, POSITIONS
    from app.domains.scorecards.run_parameter_coverage import missing_keys
    row = {"values": [100] * 33}
    row["values"][POSITIONS["yoy quarterly sales growth"][0]] = None
    assert not missing_keys(row)
    assert missing_quarter_inputs(row) == {"yoy quarterly sales growth"}

def test_us_optional_recovery_does_not_count_unsupported_fields_as_recoverable():
    from app.domains.scorecards.us_run_parameters import missing_supported_inputs
    from app.domains.scorecards.csv_scorecard_schema import US_INPUTS
    row = {"values": [None if key in ("market capitalization", "industry pe", "historical pe 3years", "pledged percentage") else 100
                      for key, _, _ in US_INPUTS]}
    assert missing_supported_inputs(row) == {"market capitalization"}
