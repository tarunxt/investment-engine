import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.domains.scorecards import screener_library as library, screener_runs as runs
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

OWNER = SimpleNamespace(id=7, username="owner")
OTHER = SimpleNamespace(id=8, username="other")
DEFINITION = dict(name="Value candidates", summary="Test positive prices.", query="Current price > 0")


@pytest.mark.anyio
async def test_bottom_resumes_verified_same_account_query_across_manual_and_ogs(audit_db):
    import json
    from app.domains.auth.models import ActivityLog
    from app.domains.bottom_fishing import store

    stamp = datetime.fromisoformat("2026-11-26T15:30:00+05:30")
    settings = store.Settings(screen_query="Current price > 55").model_dump()
    spec = dict(text=settings["screen_query"], latest_results=False)
    manual = dict(market_as_of=stamp.isoformat(), screen_query=spec,
                  original_results=dict(source="Cred-X cloud", rows=[], unknown=3))
    async with audit_db.sessions() as db:
        store.append(db, OWNER.id, store.STAGE_OUTPUT + "screen", {"state": manual})
        await db.commit()
        assert await store.screen_progress(db, OWNER.id, settings, stamp) == manual
        assert await store.screen_progress(db, OTHER.id, settings, stamp) is None
        assert await store.screen_progress(db, OWNER.id, {**settings, "latest_results": True}, stamp) is None
        report = dict(rows=[{"symbol": "A"}], unknown=1)
        receipt = dict(source="Cred-X cloud", pending_inputs={"NSE:B": {"missing": ["Current price"]}})
        db.add(ActivityLog(user_id=OWNER.id, resource_id=7001, resource_type="bottom", action=runs.FINISHED,
                           details=json.dumps(dict(market_as_of=stamp.isoformat(), report=report, status="partial",
                                                   screen_progress=dict(screen_query=spec, receipt=receipt)))))
        await db.commit()
        result = await store.screen_progress(db, OWNER.id, settings, stamp)
        assert result["original_results"] == {**report, **receipt}


@pytest.mark.anyio
async def test_two_boards_share_definitions_but_keep_assignments_and_owners_separate(audit_db):
    async with audit_db.sessions() as db:
        initial = await library.library(db, OWNER)
        assert initial["assigned"] == {"og": ["swing", "bottom"], "bfs": ["bottom"]}
        created = await library.add(library.AddScreener(strategy="bfs", version=0, definition=DEFINITION), db, OWNER)
        key = created["assigned"]["bfs"][-1]
        assert created["assigned"]["og"] == initial["assigned"]["og"]
        assert created["screeners"][-1]["query"] == DEFINITION["query"]
        with pytest.raises(HTTPException, match="changed"):
            await library.add(library.AddScreener(strategy="og", version=0, existing=key), db, OWNER)
        assigned = await library.add(library.AddScreener(strategy="og", version=created["version"], existing=key), db, OWNER)
        assert assigned["assigned"]["og"] == [*initial["assigned"]["og"], key]
        assert (await library.library(db, OWNER)) == assigned
        assert (await library.library(db, OTHER)) == initial
        with pytest.raises(HTTPException, match="unavailable"):
            await library.add(library.AddScreener(strategy="og", version=0, existing=key), db, OTHER)
        with pytest.raises(HTTPException, match="already exists"):
            await library.add(library.AddScreener(strategy="og", version=assigned["version"], definition=DEFINITION), db, OWNER)
    with pytest.raises(ValidationError, match="Unsupported"):
        library.Definition(**{**DEFINITION, "query": "unknown > 0"})


@pytest.mark.anyio
async def test_upstox_assignment_runs_through_both_india_boards(audit_db, monkeypatch):
    from fastapi import Response

    from app.domains.auth.models import User
    from app.domains.bottom_fishing import store, upstox_routes, upstox_runs, upstox_screen
    from app.domains.scorecards import screener_inputs, workflow_screeners

    key = library.UPSTOX_SCREENER
    monkeypatch.setattr(upstox_runs, "OWNER_EMAIL", "owner@example.test")
    monkeypatch.setattr(upstox_runs.private_india, "configured_for", lambda owner: owner == 7)
    scan = AsyncMock(return_value={"as_of": "2026-12-03T10:00:00Z", "matched": 1, "unresolved": 1,
                                   "rows": [{"symbol": "EXAMPLE", "exchange": "NSE", "name": "Example"}]})
    monkeypatch.setattr(upstox_screen, "scan", scan)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    query = "Current price > 55"
    async with audit_db.sessions() as db:
        owner = await db.get(User, OWNER.id)
        other = await db.get(User, OTHER.id)
        assert key in {item["id"] for item in (await library.library(db, owner))["screeners"]}
        assert key not in {item["id"] for item in (await library.library(db, other))["screeners"]}
        with pytest.raises(HTTPException, match="unavailable"):
            await library.add(library.AddScreener(strategy="og", version=0, existing=key), db, other)
        store.append(db, owner.id, store.CONFIG, store.Settings(screen_query=query).model_dump())
        board = await library.add(library.AddScreener(strategy="og", version=0, existing=key), db, owner)
        with pytest.raises(HTTPException, match="no longer on the Bottom Fishing board"):
            await runs.run_bfs_tile(key, request, db, owner)
        board = await library.add(library.AddScreener(strategy="bfs", version=board["version"], existing=key), db, owner)
        assert await library.add(library.AddScreener(strategy="bfs", version=board["version"], existing=key), db, owner) == board
        batch = await workflow_screeners.start_runs(42, request, db, owner, workflow_screeners.ScreenSelection(screen_ids=[key]))
        assert batch[key]["status"] == "queued"

        job = await runs.claim(audit_db.sessions)
        assert job[0] == batch[key]["id"]
        await runs.execute(audit_db.sessions, *job)
        receipt = await upstox_routes.current(Response(), db, owner, record=job[0])
        assert (receipt["status"], receipt["query"]) == ("partial", query)
        assert (await workflow_screeners.read_runs(42, db, owner))[key]["count"] == 1
        inputs = await screener_inputs.source_outputs(db, owner.id, key, [job[0]])
        assert inputs[job[0]]["rows"][0]["symbol"] == "EXAMPLE"
        assert (await upstox_routes.current(Response(), db, other, record=job[0]))["status"] == "unavailable"

        assert (await runs.run_bfs_tile(key, request, db, owner))["status"] == "queued"
        bfs_job = await runs.claim(audit_db.sessions)
        await runs.execute(audit_db.sessions, *bfs_job)
        assert (await runs.result(key, db, owner))["report"]["matched"] == 1
        assert (await upstox_routes.current(Response(), db, owner))["id"] == bfs_job[0]
        assert [call.kwargs["query_text"] for call in scan.await_args_list] == [query, query]


@pytest.mark.anyio
async def test_bottom_defaults_reach_inputs_manual_and_workflow_without_copying_account_settings(audit_db, monkeypatch):
    from app.domains.auth.models import User
    from app.domains.bottom_fishing import store
    from app.domains.scorecards import workflow_screeners
    from app.domains.zerodha.upstox_quotes import configured_for

    monkeypatch.setenv("UPSTOX_LTP_OWNER_USER_ID", "8")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "fixture")
    monkeypatch.delenv("UPSTOX_LTP_ALLOWED_USERNAMES", raising=False)
    assert not configured_for(OWNER.id, OWNER.username)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        screener_wake=asyncio.Event(), bottom_review_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        assert (await store.read_settings(db, OWNER.id))[1]["screen_query"] == store.DEFAULT_SCREEN_QUERY
        (await db.get(User, OTHER.id)).email = store.OWNER_EMAIL
        legacy = store.append(db, OWNER.id, store.CONFIG, store.Settings(capital=35000).model_dump())
        preset = store.append(db, OTHER.id, store.CONFIG, store.Settings(
            screen_query="Current price > 55", latest_results=True, discovery={"lookback": 30},
            capital=200000, inputs=[]).model_dump())
        await db.commit()
        page = await store.read(db, OWNER)
        settings = page["settings"]
        assert page["version"] == preset.id
        assert settings["screen_query"] == "Current price > 55" and settings["latest_results"]
        assert settings["discovery"]["lookback"] == 30
        assert settings["capital"] == 35000 and settings["inputs"] == ["bottom"]
        assert (await store.latest(db, OWNER.id, store.CONFIG, {}))[0] == legacy.id
        await store.request_run(request, db, OWNER, store.RunInputs(stages=["screen"], version=page["version"]))
        assert (await store.latest(db, OWNER.id, store.MANUAL, {}))[1]["settings"] == settings
        await workflow_screeners.start_runs(42, request, db, OWNER)
        await store.change(store.Change(version=page["version"], screen_query="Current price > 90"), db, OWNER)
        assert (await store.read_settings(db, OWNER.id))[1]["screen_query"] == "Current price > 90"
        assert (await store.read_settings(db, OTHER.id))[1]["screen_query"] == "Current price > 55"
    job = await runs.claim(audit_db.sessions)
    assert job[2]["bottom_settings"] == settings


@pytest.mark.anyio
async def test_scan_queue_deduplicates_claims_and_reports_partial_matches_only_to_owner(audit_db, monkeypatch):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    monkeypatch.setattr(runs, "configured_for", lambda *args: True)
    async with audit_db.sessions() as db:
        board = await library.add(library.AddScreener(strategy="og", version=0, definition=DEFINITION), db, OWNER)
        key = board["assigned"]["og"][-1]
        assert await runs.request_run(key, request, db, OWNER) == {"status": "queued"}
        assert await runs.request_run(key, request, db, OWNER) == {"status": "queued"}
        with pytest.raises(HTTPException, match="unavailable"):
            await runs.request_run(key, request, db, OTHER)
    job = await runs.claim(audit_db.sessions)
    assert job and await runs.claim(audit_db.sessions) is None
    @asynccontextmanager
    async def cache():
        yield object()
    monkeypatch.setattr(runs, "redis_client", cache)
    monkeypatch.setattr(runs.httpx, "AsyncClient", lambda **kwargs: cache())
    monkeypatch.setattr(runs.market, "calendar", AsyncMock(return_value={}))
    stamp = datetime.fromisoformat("2026-11-26T15:30:00+05:30")
    monkeypatch.setattr(runs, "candle_cutoff", lambda *_: (stamp, {}))
    scanned = AsyncMock(return_value=(dict(rows=[dict(exchange="NSE",symbol="TEST",name="Test")], total=1,
                                         unknown=3, universe_size=10, complete=False), {}, None))
    monkeypatch.setattr(runs, "query_matches", scanned)
    await runs.execute(audit_db.sessions, *job)
    assert scanned.await_args.args[3] == {"screen_query": DEFINITION["query"], "latest_results": False}
    async with audit_db.sessions() as db:
        assert (await runs.result(key, db, OWNER))["report"]["total"] == 1
        saved = await runs.result(key, db, OWNER)
        assert saved["status"] == "partial"
        assert "3 listings have missing query inputs" in saved["error"]
        assert await runs.result(key, db, OTHER) is None
        assert await runs.claim(audit_db.sessions) is None


@pytest.mark.anyio
async def test_card_specific_runs_are_owned_frozen_and_used_by_the_scorecard(audit_db, monkeypatch):
    from datetime import datetime, timezone
    from app.domains.bottom_fishing import store, score_inputs
    from app.domains.scorecards import screener_inputs as inputs, screener_manifest, router, storage
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    from app.domains.auth.models import ActivityLog
    import json

    stamp = datetime(2026, 11, 26, 10, tzinfo=timezone.utc)
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(ZerodhaPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        board = await library.add(library.AddScreener(strategy="og", version=0, definition=DEFINITION), db, OWNER)
        key = board["assigned"]["og"][-1]
        await library.add(library.AddScreener(strategy="bfs", version=board["version"], existing=key), db, OWNER)
        ids = []
        for index in range(6):
            report = dict(rows=[dict(symbol=f"TEST{index}",name="Test",exchange="NSE")],total=1)
            record = ActivityLog(user_id=7, resource_type=key, action=runs.FINISHED, details=json.dumps(dict(status="completed",report=report)))
            db.add(record)
            await db.flush()
            ids.append(record.id)
        state = (await inputs.inputs("og","technical",db,OWNER))["groups"][-1]
        assert [r["id"] for r in state["runs"]] == list(reversed(ids[1:]))
        assert state["automatic"] and state["selected"] == [ids[-1]]
        change = inputs.Selection(version=0,selected={key:ids[1:3], "swing":[]})
        await inputs.save_inputs("og","technical",change,db,OWNER)
        with pytest.raises(HTTPException,match="changed"):
            await inputs.save_inputs("og","technical",change,db,OWNER)
        with pytest.raises(HTTPException,match="available"):
            await inputs.save_inputs("og","technical",inputs.Selection(version=0, selected={key:[ids[-1]]}),db,OTHER)
        await inputs.save_inputs("bfs","bottom",inputs.Selection(version=0,selected={key:[ids[1]],"bottom":[]}),db,OWNER)
        bfs = await score_inputs.plan(db,7,store.Settings().model_dump())
        assert not bfs["current"] and bfs["sources"] == {"NSE:TEST1":[key]}
        assert score_inputs.apply_candidates({"score_inputs":bfs},{"NSE:NATIVE"},{"NSE:TEST1":1,"NSE:NATIVE":2}) == {"NSE:TEST1":1}
        snap = ZerodhaPortfolioSnapshot(user_id=7,captured_at=stamp,snapshot_date=stamp.date(),holdings_count=1,
            holdings=[dict(exchange="NSE",tradingsymbol="HELD",quantity=2,last_price=100)])
        db.add(snap)
        await db.commit()
        publication = router.Publication(sequence=42, request_key="test", captured_at=stamp,
            use_screeners=True, snapshot_id=snap.id, swing_job_ids=[])
        wf = await router.workflow(db,7,"india",42)
        manifest = await screener_manifest.publish_with_screeners(db,7,wf,publication)
        doc = await storage.append(db,wf.id,"revision","test-freeze",dict(manifest=manifest,digest="test"))
        await db.commit()
        def listings(view): return [row["listing"] for row in view["stocks"]]
        assert listings((await router.detail("india",doc.id,db,OWNER,card="technical"))["manifest"]) == ["NSE:HELD","NSE:TEST1","NSE:TEST2"]
        for card in ("rebalance","pairwise","threats"):
            assert listings((await storage.lookup(db,7,"india","revision",doc.id,card=card)).manifest) == ["NSE:HELD","NSE:TEST5"]
        prior = (await inputs.inputs("og","technical",db,OWNER))["version"]
        await inputs.save_inputs("og","technical",inputs.Selection(version=prior,selected={key:[]}),db,OWNER)
        assert listings((await storage.lookup(db,7,"india","revision",doc.id,card="technical")).manifest) == ["NSE:HELD","NSE:TEST1","NSE:TEST2"]
        newer = await screener_manifest.refresh(db,OWNER,doc.id)
        assert newer != doc.id and listings((await storage.lookup(db,7,"india","revision",newer,card="technical")).manifest) == ["NSE:HELD"]

@pytest.mark.anyio
async def test_assigned_screeners_launch_together_and_replay_the_same_batch(audit_db):
    from app.domains.scorecards import workflow_screeners
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        board = await library.add(library.AddScreener(strategy="og", version=0, existing="bottom"), db, OWNER)
        board = await library.add(library.AddScreener(strategy="og", version=board["version"], definition=DEFINITION), db, OWNER)
        batch = await workflow_screeners.start_runs(42, request, db, OWNER)
        assert set(batch) == set(board["assigned"]["og"]) - {"swing"}
        assert all(row["status"] == "queued" for row in batch.values())
        assert await workflow_screeners.start_runs(42, request, db, OWNER) == batch
        with pytest.raises(HTTPException, match="Unknown OGS workflow"):
            await workflow_screeners.read_runs(42, db, OTHER)
    first = await runs.claim(audit_db.sessions)
    second = await runs.claim(audit_db.sessions)
    assert first[0] != second[0] and await runs.claim(audit_db.sessions) is None


@pytest.mark.anyio
async def test_workflow_freezes_only_checked_screeners(audit_db):
    from app.domains.scorecards import workflow_screeners as workflow
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        await library.add(library.AddScreener(strategy="og",version=0,existing="bottom"), db, OWNER)
        none = workflow.ScreenSelection(screen_ids=[])
        assert await workflow.start_runs(42, request, db, OWNER, none) == {}
        assert await workflow.start_runs(42, request, db, OWNER, none) == {}
        with pytest.raises(HTTPException, match="different screener selection"):
            await workflow.start_runs(42,request,db,OWNER,workflow.ScreenSelection(screen_ids=["bottom"]))
    assert await runs.claim(audit_db.sessions) is None


def test_partial_screener_diagnostics_use_the_saved_run_receipt():
    legacy = {"status": "partial", "report": {"total": 0, "unknown": 412}}
    assert runs.screen_diagnostic(legacy) == "412 listings have missing query inputs."
    legacy["report"].update(missing_counts={"MACD": 7}, discovery_undecided=2)
    cause = runs.screen_diagnostic(legacy)
    assert "MACD (7)" in cause and "2 listings" in cause
    assert runs.screen_diagnostic({"status": "completed", "report": {"total": 0}}) is None
