import asyncio
import base64
import json
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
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
CSV_FIXTURES = Path(__file__).parent / "fixtures" / "csv_screeners"


@pytest.mark.anyio
async def test_new_india_parameter_roster_verifies_swing_symbols_before_scoring(audit_db, monkeypatch):
    from datetime import timezone

    from app.domains.auth.models import ActivityLog
    from app.domains.jobs.models import Job, JobStatus
    from app.domains.runs.models import Run, RunJob
    from app.domains.scorecards import rebalance_identity, router, screener_parameters, workflow_screeners
    from app.domains.zerodha import cash_evidence
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    current = {
        "NSE:VBL": {"isin": "INE200M01039", "name": "VARUN BEVERAGES LIMITED", "series": "EQ"},
        "NSE:TMCV": {"isin": "INE1TAE01010", "name": "TATA MOTORS LIMITED", "series": "EQ"},
        "NSE:TMPV": {"isin": "INE155A01022", "name": "TATA MOTORS PASSENGER VEHICLES LIMITED", "series": "EQ"},
    }
    directory = AsyncMock(return_value=current)
    monkeypatch.setattr(rebalance_identity, "india_swing_directory", directory)
    monkeypatch.setattr(cash_evidence, "read_equity_delivery_receipt", AsyncMock(return_value=None))
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    response = (
        "| Exchange Symbol | Stock Symbol | Stock Name | Technical Setup | Entry Range | Units to Buy |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| NSE | VARUNBEV | Varun Beverages | Pullback | 480–490 | 1 |\n"
        "| NSE | VBL | Varun Beverages Limited | Pullback | 480–490 | 1 |\n"
        "| NSE | TATAMOTORS | Tata Motors | Pullback | 390–400 | 1 |\n"
        "| NSE | TMCV | Tata Motors Limited | Pullback | 390–400 | 1 |\n"
        "| NSE | TMPV | Tata Motors Passenger Vehicles | Pullback | 290–300 | 1 |\n"
        "| NSE | UNKNOWN | Unverified pick | Pullback | 10–12 | 1 |"
    )
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(ZerodhaPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        stamp = datetime.now(timezone.utc)
        workflow = await router.workflow(db, OWNER.id, "india", 42)
        run = Run(id=520, user_id=OWNER.id, prompt="India Swing Scan", prompt_preview="India Swing Scan",
                  status=JobStatus.COMPLETED, auto_rebalance_portfolio="india", auto_rebalance_sequence=42)
        job = Job(id=521, user_id=OWNER.id, provider="test", model="test", prompt="India Swing Scan",
                  response=response, status=JobStatus.COMPLETED)
        db.add_all([run, job, RunJob(run=run, job=job), ZerodhaPortfolioSnapshot(user_id=OWNER.id, captured_at=stamp,
                    snapshot_date=stamp.date(), holdings_count=0, holdings=[]),
                    ActivityLog(user_id=OWNER.id, resource_id=workflow.id, action=workflow_screeners.BATCH, details="{}")])
        await db.commit()
        document = await router.publish("india", router.Publication(
            sequence=42, request_key="verified-swing", strategy="og", include_run_parameters=True,
            swing_job_ids=[], use_screeners=True, workflow_screen_batch=True, workflow_swing_id=run.id,
        ), db, OWNER)
        manifest = document["manifest"]
        assert [(row["listing"], row["isin"]) for row in manifest["stocks"]] == [
            (listing, current[listing]["isin"]) for listing in sorted(current)]
        assert all(row["screener_runs"] == [f"swing:{run.id}"] for row in manifest["stocks"])
        assert manifest["listing_aliases"] == {"NSE:VARUNBEV": "NSE:VBL"}
        assert [row.get("reported_listing") for row in manifest["evidence"] if row["listing"] == "NSE:VBL"] == [
            "NSE:VARUNBEV", None]
        assert {row["symbol"] for row in manifest["unresolved"]} == {"TATAMOTORS", "UNKNOWN"}
        assert {row["job_id"] for row in manifest["unresolved"]} == {job.id}
        dataset = screener_parameters.dataset(manifest)
        assert {row["listing"] for row in dataset["rows"]} == set(current)
        assert any("TMPV" in warning and "TMCV" in warning for warning in dataset["warnings"])
        directory.assert_awaited_once()


def test_csv_identifies_the_explicit_venue_when_company_name_matches_both_exchanges():
    from app.domains.scorecards.csv_import_identity import ListingIndex

    nse = {"exchange": "NSE", "symbol": "EXAMPLE", "name": "Example Ltd", "isin": "INE123A01016"}
    bse = {**nse, "exchange": "BSE", "exchange_token": "500001"}
    index = ListingIndex([nse, bse], "india")
    assert index.resolve({"nse": "EXAMPLE", "name": "Example Ltd"}) == (nse, nse, None)
    assert index.resolve({"bse": "500001", "name": "Example Ltd"}) == (nse, bse, None)
    assert index.resolve({"nse": "EXAMPLE", "bse": "500001", "name": "Example Ltd"}) == (nse, None, None)
    assert index.resolve({"isin": "INE123A01016", "name": "Example Ltd"}) == (nse, None, None)


@pytest.mark.anyio
async def test_saved_screener_history_and_receipts_are_owner_scoped(audit_db):
    from app.domains.auth.models import ActivityLog

    key = "custom-" + "a" * 32
    async with audit_db.sessions() as db:
        first = ActivityLog(user_id=OWNER.id, action=runs.FINISHED, resource_type=key,
                            details=json.dumps({"status": "completed", "report": {"total": 2}}))
        second = ActivityLog(user_id=OWNER.id, action=runs.FINISHED, resource_type=key,
                             details=json.dumps({"status": "completed", "report": {"total": 5}}))
        other = ActivityLog(user_id=OTHER.id, action=runs.FINISHED, resource_type=key,
                            details=json.dumps({"status": "completed", "report": {"total": 9}}))
        db.add_all([first, second, other])
        await db.commit()
        history = await runs.custom_history(key, db=db, user=OWNER)
        assert [item["matches"] for item in history["items"]] == [5, 2]
        earlier = await runs.custom_history(key, before=second.id, db=db, user=OWNER)
        assert [item["id"] for item in earlier["items"]] == [first.id]
        assert (await runs.result(key, db, OWNER, record=first.id))["report"]["total"] == 2
        with pytest.raises(HTTPException) as inaccessible:
            await runs.result(key, db, OWNER, record=other.id)
        assert inaccessible.value.status_code == 404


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
        assert initial["assigned"] == {"og": ["swing", "bottom", "csv"], "bfs": ["bottom", "csv"]}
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
        assert set(batch) == set(board["assigned"]["og"]) - {"swing", "csv"}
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


def csv_directory(market):
    from app.domains.scorecards.csv_import_identity import india_rows, us_rows

    if market == "india":
        return india_rows({
            "NSE:RELIANCE": {"isin": "INE002A01018", "name": "Reliance Industries Limited", "series": "EQ"},
            "BSE:RELIANCE": {"isin": "INE002A01018", "name": "Reliance Industries", "exchange_token": "500325"},
            "NSE:HAL": {"isin": "INE066F01020", "name": "Hindustan Aeronautics Limited", "series": "EQ"},
            "BSE:HAL": {"isin": "INE066F01020", "name": "Hindustan Aeronautics", "exchange_token": "541154"},
        })
    names = {"AAPL": "Apple Inc. Common Stock", "GOOG": "Alphabet Inc. Class C", "GOOGL": "Alphabet Inc. Class A"}
    return us_rows({key: [{"symbol": key, "name": value, "venue": "NASDAQ", "cap": 500, "as_of": "2026-12-03"}]
                    for key, value in names.items()}, {f"NASDAQ:{key}": 320193 if key == "AAPL" else 1652044 for key in names},
                   datetime(2026, 12, 4).date())


def csv_upload(name, body=None, version=0):
    from app.domains.scorecards.csv_imports import Upload

    content = body.encode() if body is not None else (CSV_FIXTURES / name).read_bytes()
    return Upload(filename=name, content=base64.b64encode(content).decode(), version=version)


@pytest.mark.anyio
async def test_new_india_og_runs_wait_for_a_new_screener_capture(audit_db, monkeypatch):
    import csv
    import io
    from datetime import timedelta, timezone

    from fastapi import Response
    from sqlalchemy import select

    from app.domains.auth.models import ActivityLog
    from app.domains.mails import scorecard_wakeup, tasks
    from app.domains.mails.service import MAIL_PREFERENCES_ACTION, MAIL_PREFERENCES_RESOURCE_TYPE
    from app.domains.runs.models import AutoRebalanceWorkflow
    from app.domains.scorecards import fresh_scan, gpt_csv_output, workflow_screeners
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, EDITION_PREFIX, INPUTS

    def snapshot(name, code, captured):
        data = io.StringIO(newline="")
        csv.writer(data).writerows([CSV_HEADERS, [name, code, "", captured.isoformat(), *(["10"] * len(INPUTS))]])
        return csv_upload(f"{EDITION_PREFIX}{captured:%Y-%m-%d-%H%M%S}.csv", data.getvalue())

    calls = []
    monkeypatch.setattr(tasks.deliver_scorecard_wakeup, "delay", calls.append)
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda user: "private-inbox@example.test" if user.id == OWNER.id else None)
    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    workflow_req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    selected = workflow_screeners.ScreenSelection(screen_ids=["csv"])
    portfolio = "india"
    async with audit_db.sessions() as db:
        db.add(ActivityLog(user_id=OWNER.id, action=MAIL_PREFERENCES_ACTION, resource_type=MAIL_PREFERENCES_RESOURCE_TYPE,
                           details=json.dumps({"preferences": {scorecard_wakeup.PREFERENCE: True}})))
        await db.commit()
        now = datetime.now(timezone.utc)
        old_payload = snapshot("Reliance", "RELIANCE", now - timedelta(days=3))
        old = await gpt_csv_output.publish(portfolio, old_payload, Response(), db, OWNER)

        waiting = await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected)
        assert waiting["csv"]["waiting_for_fresh_scan"]
        assert await workflow_screeners.read_runs(42, db, OWNER) == waiting
        pending, = await gpt_csv_output.fresh_scan_requests(portfolio, Response(), db, OWNER)
        assert pending["sequence"] == 42
        assert await gpt_csv_output.fresh_scan_requests(portfolio, Response(), db, OTHER) == []
        assert await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected) == waiting
        assert len(calls) == 1
        event = await db.scalar(select(ActivityLog).where(ActivityLog.id == calls[0]))
        relay_workflow_id = event.resource_id
        message = json.loads(event.details)
        assert message == {"kind": scorecard_wakeup.FRESH_SCAN_KIND, "request_id": waiting["csv"]["id"]}
        assert tasks.build_completion_email(message)[0] == "Cred-X: India Stage 2 Screener.in Rule-Based Scan Requested"
        assert (await workflow_screeners.read_runs(42, db, OWNER, include_fresh_scan_email=True)) == {
            "outputs": waiting, "fresh_scan_email_status": None,
        }
        assert await db.run_sync(
            lambda session: fresh_scan.still_waiting(session, OWNER.id, event.resource_id, message["request_id"])
        )
        assert await gpt_csv_output.publish(portfolio, old_payload, Response(), db, OWNER) == old
        assert await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected) == waiting

        with monkeypatch.context() as clock:
            clock.setattr(fresh_scan, "RELAY_RETRY_AFTER", timedelta(0))
            overdue = await workflow_screeners.read_runs(42, db, OWNER)
            assert overdue["csv"]["capture_overdue"] and not overdue["csv"]["relay_retried"]
            retried = await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected)
            assert retried["csv"]["id"] == pending["request_id"] and retried["csv"]["relay_retried"]
            assert await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected) == retried
            assert len(calls) == 2
            retry_event = await db.get(ActivityLog, calls[1])
            assert retry_event.resource_id == relay_workflow_id
            assert json.loads(retry_event.details) == message

        event.action = "completion.processed"
        event.details = json.dumps({**message, "delivery_status": "sent"})
        await db.commit()
        assert (await workflow_screeners.read_runs(42, db, OWNER, include_fresh_scan_email=True))[
            "fresh_scan_email_status"] == "sent"
        new_payload = snapshot("Hindustan Aeronautics", "HAL", datetime.now(timezone.utc))
        new = await gpt_csv_output.publish(portfolio, new_payload, Response(), db, OWNER)
        assert new["id"] != old["id"]
        assert await gpt_csv_output.fresh_scan_requests(portfolio, Response(), db, OWNER) == []
        assert await fresh_scan.gmail_status(db, OWNER.id, relay_workflow_id) == "sent"
        accepted = await workflow_screeners.start_runs(42, workflow_req, db, OWNER, selected)
        assert accepted["csv"]["status"] == "completed"
        assert accepted["csv"]["portfolio_upload_id"] == new["id"]
        assert accepted["csv"]["market_as_of"] == new["data_as_of"]
        assert (await workflow_screeners.read_runs(42, db, OWNER, include_fresh_scan_email=True)) == {
            "outputs": accepted, "fresh_scan_email_status": "processed",
        }
        assert not await db.run_sync(
            lambda session: fresh_scan.still_waiting(session, OWNER.id, event.resource_id, message["request_id"])
        )

        next_run = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio=portfolio, sequence=43, label="India Run #43")
        db.add(next_run)
        await db.commit()
        assert (await workflow_screeners.start_runs(43, workflow_req, db, OWNER, selected))["csv"]["waiting_for_fresh_scan"]
        assert await workflow_screeners.read_runs(42, db, OWNER) == accepted
        assert (await workflow_screeners.read_runs(43, db, OWNER, include_fresh_scan_email=True))[
            "fresh_scan_email_status"] is None
        assert len(calls) == 3
        next_run.status = "cancelled"
        await db.commit()
        assert await gpt_csv_output.fresh_scan_requests(portfolio, Response(), db, OWNER) == []
        assert await workflow_screeners.read_runs(43, db, OWNER) == {}


@pytest.mark.anyio
async def test_fresh_capture_timeout_freezes_missing_sibling_and_keeps_valid_capture(audit_db, monkeypatch):
    from datetime import timedelta, timezone
    from sqlalchemy import select
    from app.domains.auth.models import ActivityLog
    from app.domains.mails import scorecard_wakeup
    from app.domains.mails.completion_events import RESOURCE
    from app.domains.scorecards import fresh_scan, workflow_screeners as workflow, csv_imports, tight_base_refresh

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    selected = workflow.ScreenSelection(screen_ids=["csv", "tight-base"], auto_partial_merge=True)
    now = datetime.now(timezone.utc)
    async with audit_db.sessions() as db:
        board = await library.add(library.AddScreener(strategy="og", version=0, existing="tight-base"), db, OWNER)
        key = await workflow.workflow_id(db, OWNER.id, 42)
        chosen = sorted(selected.screen_ids)
        for scan in chosen:
            await workflow.fresh_scan.storage.append(db, key, fresh_scan.KIND,
                str(key) if scan == "csv" else f"{key}:{scan}",
                {"scan": scan, "requested_at": (now - timedelta(minutes=31)).isoformat(), "selected": chosen})
        first = await fresh_scan.request_for(db, key, "csv")
        db.add(ActivityLog(user_id=OWNER.id, resource_id=key, resource_type=RESOURCE, action="completion.processed",
                           details=json.dumps({"kind": scorecard_wakeup.FRESH_SCAN_KIND,
                                               "request_id": first.id, "delivery_status": "sent"})))
        await db.commit()
        accepted = {"id": 91, "uploaded_at": now.isoformat(), "valid": 2, "data_as_of": now.isoformat()}
        monkeypatch.setattr(fresh_scan, "accepted_capture", AsyncMock(side_effect=lambda db, owner, rid, data:
            accepted if data["scan"] == "csv" else None))
        monkeypatch.setattr(tight_base_refresh, "wait_for_charts", lambda *_: False)
        monkeypatch.setattr(csv_imports, "freeze_portfolio_csv", AsyncMock(return_value={
            "id": 91, "valid": 2, "unmatched": 0, "data_as_of": now.isoformat()}))
        result = await workflow.start_runs(42, request, db, OWNER, selected)
        assert result["csv"]["status"] == "completed" and result["csv"]["count"] == 2
        assert result["tight-base"]["status"] == "failed" and "timed out" in result["tight-base"]["error"]
        assert await fresh_scan.gmail_status(db, OWNER.id, key) == "sent"
        assert await workflow.start_runs(42, request, db, OWNER, selected) == result
        assert await fresh_scan.pending(db, OWNER.id) == []
        with pytest.raises(HTTPException, match="no longer waiting"):
            await fresh_scan.validate_publication(db, OWNER.id, "tight-base", result["tight-base"]["id"], now)
        assert len(list(await db.scalars(select(ActivityLog).where(ActivityLog.resource_id==key,
                                                                   ActivityLog.action==workflow.BATCH)))) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("analysis_only", [False, True])
async def test_terminal_india_capture_retry_appends_receipts_under_containment(audit_db, monkeypatch, analysis_only):
    import csv
    import io
    from datetime import timedelta, timezone

    import httpx
    from fastapi import FastAPI, Response
    from sqlalchemy import select

    from app.core.recovery import RecoveryMiddleware
    from app.domains.auth.dependencies import get_current_user
    from app.domains.auth.models import ActivityLog
    from app.domains.mails import scorecard_wakeup, tasks
    from app.domains.mails.service import MAIL_PREFERENCES_ACTION, MAIL_PREFERENCES_RESOURCE_TYPE
    from app.domains.runs.models import AutoRebalanceWorkflowEvent
    from app.domains.scorecards import fresh_scan, gpt_csv_output, og_advice_sources, storage, workflow_screeners
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, EDITION_PREFIX
    from app.infrastructure.database.session import get_async_db

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    wakeups = []
    monkeypatch.setattr(tasks.deliver_scorecard_wakeup, "delay", wakeups.append)
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda user: "private-inbox@example.test" if user.id == OWNER.id else None)
    monkeypatch.setattr(og_advice_sources, "india_tight_base_assessment", AsyncMock(return_value=(
        {}, {"candidates": 0, "qualified": 0, "unverified": 0, "excluded": 0},
    )))
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(library.router)
    app.include_router(gpt_csv_output.router)

    async def db_session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides.update({get_async_db: db_session, get_current_user: lambda: OWNER})
    now = datetime.now(timezone.utc)
    scans = fresh_scan.screener_queries.PLAYBOOKS
    original_ids = {}
    async with audit_db.sessions() as db:
        workflow_id = await workflow_screeners.workflow_id(db, OWNER.id, 42)
        workflow = await db.get(storage.Workflow, workflow_id)
        workflow.status = "failed"
        workflow.completed_at = now - timedelta(hours=1)
        if analysis_only:
            workflow.side_effect_policy_json = {"version": 1, "mode": "analysis_only"}
        db.add(ActivityLog(user_id=OWNER.id, action=MAIL_PREFERENCES_ACTION, resource_type=MAIL_PREFERENCES_RESOURCE_TYPE,
                           details=json.dumps({"preferences": {scorecard_wakeup.PREFERENCE: True}})))
        for index, scan in enumerate(scans, 1):
            original = await storage.append(db, workflow_id, fresh_scan.KIND, f"{workflow_id}:{scan}", {
                "scan": scan, "query": f"Current price > {index}",
                "requested_at": (now - timedelta(hours=2)).isoformat(),
                "capture_closed_at": workflow.completed_at.isoformat(),
            })
            original_ids[scan] = original.id
        failures = {scan: {"id": identifier, "status": "failed"} for scan, identifier in original_ids.items()}
        db.add(ActivityLog(user_id=OWNER.id, resource_id=workflow_id, action=workflow_screeners.BATCH,
                           details=json.dumps({"screen_ids": list(scans), "capture_failures": failures})))
        await db.commit()

    route = "/runs/scorecards/india/screeners/workflow/42"
    retry = {"screen_ids": "retry-expired-captures"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(route, json={**retry, "auto_partial_merge": True})).status_code == 422
        response = await client.post(route, json=retry)
        assert response.status_code == 202, response.text
        requests = response.json()["waiting"]
        assert {item["scan"] for item in requests} == set(scans)
        assert all(item["sequence"] == 42 and item["request_id"] != original_ids[item["scan"]] for item in requests)
        assert [item["query"] for item in requests] == [f"Current price > {i}" for i in range(1, 4)]
        assert (await client.post(route, json=retry)).json() == response.json()
        assert len(wakeups) == (0 if analysis_only else 1)

        async with audit_db.sessions() as db:
            assert await fresh_scan.pending(db, OWNER.id) == requests
            assert await fresh_scan.pending(db, OTHER.id) == []
            with pytest.raises(HTTPException, match="no longer waiting"):
                await fresh_scan.validate_publication(db, OWNER.id, "tight-base", original_ids["tight-base"], now)
            with pytest.raises(HTTPException, match="after this run requested"):
                await fresh_scan.validate_publication(db, OWNER.id, requests[0]["scan"], requests[0]["request_id"], now)

        data = io.StringIO(newline="")
        csv.writer(data).writerow(CSV_HEADERS)
        output2 = "/runs/scorecards/india/gpt-output-2"
        for item in requests:
            captured = datetime.now(timezone.utc)
            result = await client.post(output2, params={"scan": item["scan"]}, json={
                "filename": f"{EDITION_PREFIX}{captured:%Y-%m-%d-%H%M%S}.csv",
                "content": base64.b64encode(data.getvalue().encode()).decode(),
                "request_id": item["request_id"], "empty_as_of": captured.isoformat(),
            })
            assert result.status_code == 201, result.text
            saved = result.json()
            assert saved["workflow_sequence"] == 42 and saved["retry_of_request_id"] == original_ids[item["scan"]]
            assert saved["request_id"] == item["request_id"] and saved["records"] == 0
            assert saved["parameters"] == 33 and saved["query"] == item["query"]
            assert (await client.get(output2, params={"scan": item["scan"]})).json()[0]["id"] == saved["id"]

        assert (await client.post(route, json=retry)).json() == {"waiting": [], "published": 3}
    async with audit_db.sessions() as db:
        assert await fresh_scan.pending(db, OWNER.id) == []
        assert await workflow_screeners.read_runs(42, db, OWNER) == failures
        assert (await db.get(storage.Workflow, workflow_id)).status == "failed"
        assert len(wakeups) == (0 if analysis_only else 1)
        recovery_events = (await db.scalars(select(AutoRebalanceWorkflowEvent).where(
            AutoRebalanceWorkflowEvent.workflow_id == workflow_id,
            AutoRebalanceWorkflowEvent.event_type == "fresh_scan.recovery_requested",
        ))).all()
        assert len(recovery_events) == len(scans)
        assert {event.details["retry_of_request_id"] for event in recovery_events} == set(original_ids.values())


@pytest.mark.anyio
async def test_portfolio_csv_archive_preserves_every_row_and_is_isolated(audit_db, monkeypatch):
    import httpx
    from fastapi import FastAPI

    from app.domains.scorecards import csv_imports, gpt_csv_output as archive

    monkeypatch.setattr(archive, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    app = FastAPI()
    app.include_router(archive.router)

    async def database():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[archive.get_async_db] = database
    app.dependency_overrides[archive.get_current_user] = lambda: OWNER
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = "/runs/scorecards/india/gpt-output-2"
        us = "/runs/scorecards/indmoney_us/gpt-output-2"
        payload = csv_upload("screener-in-fixture.csv").model_dump(exclude={"version"})
        first = await client.post(path, json=payload)
        assert first.status_code == 201
        assert first.headers["Cache-Control"] == "private, no-store"
        upload_id = first.json()["id"]
        detail = (await client.get(f"{path}/{upload_id}")).json()
        assert detail["columns"][5] == "Custom Signal"
        assert len(detail["rows"]) == 4
        assert detail["rows"][0]["cells"][5] == "Above range, watch"
        assert [row["listing"] for row in detail["rows"]] == ["NSE:RELIANCE", "BSE:RELIANCE", "NSE:HAL", None]
        assert detail["name_column"] == 0
        assert (await client.get(f"{us}/{upload_id}")).status_code == 404
        assert (await client.get(us)).json() == []

        invalid = csv_upload("broken.csv", "Name,Value").model_dump(exclude={"version"})
        assert (await client.post(path, json=invalid)).status_code == 422
        assert (await client.get(path)).json() == [first.json()]
        second = await client.post(path, json={**payload, "filename": "next.csv"})
        assert second.status_code == 201
        assert (await client.get(path)).json() == [second.json(), first.json()]
        assert (await client.get(f"{path}/{upload_id}")).json() == detail

        app.dependency_overrides[archive.get_current_user] = lambda: OTHER
        assert (await client.get(path)).json() == []
        assert (await client.get(f"{path}/{upload_id}")).status_code == 404

    async with audit_db.sessions() as db:
        assert (await csv_imports.read("india", "og", db, OWNER))["active"] is None


@pytest.mark.anyio
async def test_csv_defaults_upgrade_saved_libraries_and_persist_remove_and_readd(audit_db):
    from app.domains.bottom_fishing import store

    async with audit_db.sessions() as db:
        store.append(db, OWNER.id, library.ACTION, {"assigned": {"og": ["swing"], "bfs": [], "future": []}, "custom": []})
        await db.commit()
        india = await library.library(db, OWNER)
        us = await library.us_library(db, OWNER)
        assert india["assigned"]["future"] == ["csv"]
        assert all("csv" in data["assigned"][strategy] for data in (india, us) for strategy in ("og", "bfs"))
        for data in (india, us):
            assert any(card["name"] == "CSV Screener" for card in data["screeners"])
        removed = await library.remove_us_csv(library.RemoveCsv(strategy="bfs", version=us["version"]), db, OWNER)
        assert removed["assigned"]["bfs"] == [] and "csv" in removed["assigned"]["og"]
        assert (await library.us_library(db, OTHER))["assigned"]["bfs"] == ["csv"]
    async with audit_db.sessions() as db:
        assert (await library.us_library(db, OWNER))["assigned"]["bfs"] == []
        restored = await library.add_us(library.AddUsScreener(strategy="bfs", version=removed["version"], existing="csv"), db, OWNER)
        assert restored["assigned"]["bfs"] == ["csv"]


@pytest.mark.anyio
async def test_remove_screener_preserves_other_strategies_catalogue_and_us_standalone_mode(audit_db):
    async with audit_db.sessions() as db:
        removed = await library.remove_india(library.RemoveScreener(strategy="og", version=0, id="bottom"), db, OWNER)
        assert "bottom" not in removed["assigned"]["og"]
        assert "bottom" in removed["assigned"]["bfs"]
        assert any(card["id"] == "bottom" for card in removed["screeners"])
        with pytest.raises(HTTPException) as stale:
            await library.remove_india(library.RemoveScreener(strategy="og", version=0, id="swing"), db, OWNER)
        assert stale.value.status_code == 409

    async with audit_db.sessions() as db:
        other = await library.library(db, OTHER)
        assert "bottom" in other["assigned"]["og"]
        restored = await library.add(library.AddScreener(strategy="og", version=removed["version"], existing="bottom"), db, OWNER)
        assert "bottom" in restored["assigned"]["og"]
        us = await library.remove_us(library.RemoveScreener(strategy="bfs", version=0, id="bottom-bulk"), db, OWNER)
        assert us["hidden_tiles"] == {"bfs": ["bottom-bulk"]}
        assert us["assigned"]["og"] == list(library.US_OG_SCREENERS)
        restored_us = await library.add_us(library.AddUsScreener(strategy="bfs", version=us["version"], existing="bottom-bulk"), db, OWNER)
        assert restored_us["hidden_tiles"]["bfs"] == []
        assert "bottom-bulk" not in restored_us["assigned"]["bfs"]


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "name", "expected", "cap"), [
    ("india", "screener-in-fixture.csv", {"RELIANCE", "HAL"}, 1_200_005_000_000),
    ("indmoney_us", "finviz-fixture.csv", {"AAPL", "GOOG", "GOOGL"}, 3_250_000_000_000),
])
async def test_csv_formats_preserve_rejected_rows_and_all_stock_parameters(audit_db, monkeypatch, portfolio, name, expected, cap):
    from app.domains.scorecards import csv_imports

    market = csv_imports.market_for(portfolio)
    monkeypatch.setattr(csv_imports, "directory_for", AsyncMock(return_value=(csv_directory(market), [])))
    async with audit_db.sessions() as db:
        initial = await csv_imports.read(portfolio, "og", db, OWNER)
        assert initial["active"] is None and initial["output"] is None
        uploaded = await csv_imports.upload(portfolio, "og", csv_upload(name), db, OWNER)
        summary = uploaded["active"]
        assert (summary["valid"], summary["duplicate"], summary["unmatched"]) == (len(expected), 1, 1)
        assert set(summary) >= {"filename", "uploaded_at", "source", "parameters"}
        analytical = await csv_imports.details(portfolio, "og", summary["id"], offset=0, view="preview", db=db, user=OWNER)
        assert any(row["status"] == "unmatched" and row["reason"] for row in analytical["rows"])
        assert any(row["status"] == "duplicate" and row["raw"] for row in analytical["rows"])
        fields = [col["field"] for col in analytical["columns"] if col["kind"] == "parameter"]
        assert analytical["rows"][0]["imported"]["values"][fields.index("market_cap")] == cap
        assert analytical["rows"][0]["imported"]["units"][fields.index("market_cap")] == ("INR" if market == "india" else "USD")
        if market == "india":
            assert "Above range, watch" in analytical["rows"][0]["raw"]
        assert not (await csv_imports.read(portfolio, "bfs", db, OWNER))["active"]
        assert not (await csv_imports.read(portfolio, "og", db, OTHER))["active"]
        with pytest.raises(HTTPException, match="unavailable"):
            await csv_imports.output(db, OTHER.id, market, "og", summary["id"])
        with pytest.raises(HTTPException, match="unavailable"):
            await csv_imports.output(db, OWNER.id, market, "bfs", summary["id"])
        with pytest.raises(HTTPException, match="unavailable"):
            await csv_imports.output(db, OWNER.id, "us" if market == "india" else "india", "og", summary["id"])
        published = await csv_imports.run(portfolio, "og", csv_imports.Change(version=uploaded["version"]), db, OWNER)
        assert published["output"]["id"] == summary["id"]
    async with audit_db.sessions() as db:
        assert await csv_imports.read(portfolio, "og", db, OWNER) == published
        rows = (await csv_imports.output(db, OWNER.id, market, "og", summary["id"]))["rows"]
        assert {row["symbol"] for row in rows} == expected
        if market == "us":
            assert len({row["identity"]["security_id"] for row in rows}) == len(expected)
        cleared = await csv_imports.clear(portfolio, "og", csv_imports.Change(version=published["version"]), db, OWNER)
        assert cleared["active"] is None and cleared["output"] is None
        saved = await csv_imports.history(portfolio, "og", before=None, db=db, user=OWNER)
        assert saved["items"][0]["id"] == summary["upload_id"]
        restored = await csv_imports.reuse(portfolio, "og", csv_imports.Reuse(version=cleared["version"], upload_id=summary["upload_id"]), db, OWNER)
        assert restored["active"]["filename"] == name


@pytest.mark.anyio
async def test_csv_remap_keeps_more_than_twenty_parameters_and_does_not_replace_on_error(audit_db, monkeypatch):
    from app.domains.scorecards import csv_imports
    from app.domains.scorecards.csv_import_format import ColumnMapping, Mapping

    monkeypatch.setattr(csv_imports, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    header = ["Security ID from export", "Capitalisation (Cr)", *(f"Custom {i}" for i in range(25))]
    values = ["RELIANCE", "125.7", *(str(value) for value in range(25))]
    data = ";".join(header) + "\n" + ";".join(values) + "\n"
    async with audit_db.sessions() as db:
        uploaded = await csv_imports.upload("india", "bfs", csv_upload("custom.csv", data), db, OWNER)
        assert uploaded["active"]["unmatched"] == 1
        with pytest.raises(HTTPException, match="quoting"):
            await csv_imports.upload("india", "bfs", csv_upload("broken.csv", 'Ticker,Value\nHAL,"unclosed', uploaded["version"]), db, OWNER)
        assert (await csv_imports.read("india", "bfs", db, OWNER))["active"] == uploaded["active"]
        mapping = Mapping(columns={0: ColumnMapping(field="symbol"), 1: ColumnMapping(field="market_cap", unit="crore")})
        remapped = await csv_imports.remap("india", "bfs", csv_imports.Remap(version=uploaded["version"], mapping=mapping), db, OWNER)
        assert (remapped["active"]["valid"], remapped["active"]["parameters"]) == (1, 26)
        with pytest.raises(HTTPException, match="changed"):
            await csv_imports.clear("india", "bfs", csv_imports.Change(version=uploaded["version"]), db, OWNER)
        frozen = await csv_imports.output(db, OWNER.id, "india", "bfs", remapped["active"]["id"])
        assert frozen["rows"][0]["csv"]["values"] == [1_257_000_000, *range(25)]
        await csv_imports.run("india", "bfs", csv_imports.Change(version=remapped["version"]), db, OWNER)
        from app.domains.bottom_fishing import score_inputs, store
        plan = await score_inputs.plan(db, OWNER.id, store.Settings().model_dump())
        assert plan["sources"] == {"NSE:RELIANCE": ["csv"]}
        assert plan["csv_stocks"]["NSE:RELIANCE"]["csv_inputs"]


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
@pytest.mark.parametrize("source", ["strategy", "portfolio", "legacy_portfolio"])
async def test_csv_run_pins_input_before_replacement_and_exposes_it_to_scorecards(audit_db, monkeypatch, portfolio, source):
    import json
    from datetime import timezone
    from fastapi import Response
    from app.domains.auth.models import ActivityLog
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.runs.models import AutoRebalanceWorkflow
    from app.domains.scorecards import csv_imports, gpt_csv_output, screener_manifest, router, workflow_screeners
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    india = portfolio == "india"
    market = csv_imports.market_for(portfolio)
    directory = AsyncMock(return_value=(csv_directory(market), []))
    monkeypatch.setattr(csv_imports, "directory_for", directory)
    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(csv_directory(market), [])))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    snapshot_type = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(snapshot_type.__table__.create)
    async with audit_db.sessions() as db:
        if not india:
            db.add(AutoRebalanceWorkflow(id=7031, user_id=OWNER.id, portfolio=portfolio, sequence=42, label="US #42"))
        stamp = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)
        db.add(snap := snapshot_type(user_id=OWNER.id, captured_at=stamp, snapshot_date=stamp.date(), holdings_count=0,
                                    holdings=[], **({"raw_text": "fixture"} if not india else {})))
        await db.commit()
        snapshot_id = snap.id
        filename = "screener-in-fixture.csv" if india else "finviz-fixture.csv"
        upload_id = None
        if source == "strategy":
            intake = await csv_imports.upload(portfolio, "og", csv_upload(filename), db, OWNER)
        else:
            upload = await gpt_csv_output.publish(portfolio, csv_upload(filename), Response(), db, OWNER)
            upload_id = upload["id"]
            if source == "legacy_portfolio":
                query = csv_imports.records(OWNER.id, market, gpt_csv_output.SCOPE, "raw")
                raw = await db.scalar(query.where(ActivityLog.resource_id == upload_id))
                content = json.loads(raw.details)
                raw.details = json.dumps({key: value for key, value in content.items()
                                          if key not in ("resolutions", "directory_warnings")})
                await db.commit()
            assert (await csv_imports.read(portfolio, "og", db, OWNER))["portfolio_csv"] == upload
        selected = workflow_screeners.ScreenSelection(screen_ids=["csv"])
        response = await workflow_screeners.start_workflow_runs(42, request, db, OWNER, selected, portfolio)
        intake = await csv_imports.read(portfolio, "og", db, OWNER)
        assert response["csv"]["status"] == "partial" and response["csv"]["id"] == intake["active"]["id"]
        assert intake["active"].get("portfolio_upload_id") == upload_id
        if upload_id:
            assert directory.await_count == (1 if source == "legacy_portfolio" else 0)
            replacement = await gpt_csv_output.publish(portfolio, csv_upload(filename).model_copy(update={"filename": "replacement.csv"}),
                                                       Response(), db, OWNER)
            assert replacement["id"] != upload_id
        await csv_imports.clear(portfolio, "og", csv_imports.Change(version=intake["version"]), db, OWNER)
        assert await workflow_screeners.start_workflow_runs(42, request, db, OWNER, selected, portfolio) == response
        body = router.Publication(sequence=42, request_key="csv-publication", captured_at=stamp, snapshot_id=snapshot_id,
                                  swing_job_ids=[], use_screeners=True, strategy="og", workflow_screen_batch=True)
        workflow = await router.workflow(db, OWNER.id, portfolio, 42)
        manifest = await (screener_manifest.publish_with_screeners if india else screener_manifest.publish_us_with_screeners)(db, OWNER.id, workflow, body)
        refs = set(manifest["screener_runs"])
        assert refs == {f"csv:{intake['active']['id']}"}
        view = screener_manifest.project(manifest, "technical")
        assert len(view["stocks"]) == intake["active"]["valid"]
        assert all(set(row["csv_inputs"]) == refs for row in view["stocks"])
        assert all(row["screener_runs"] == list(refs) for row in view["stocks"])
        assert len(view["unresolved"]) == 1
        if upload_id:
            csv = view["screener_runs"][next(iter(refs))]["csv"]
            assert csv["portfolio_upload_id"] == upload_id and csv["filename"] == filename
            dataset = await gpt_csv_output.dataset(upload_id, portfolio, Response(), db, OWNER)
            assert len(dataset["rows"]) == csv["records"] == intake["active"]["records"]
            assert len(dataset["rows"]) > len(view["stocks"])
            assert len(dataset["rows"][0]["cells"]) == len(dataset["columns"])
            assert (await csv_imports.read(portfolio, "og", db, OTHER))["portfolio_csv"] is None


@pytest.mark.anyio
async def test_india_bottom_fishing_pins_portfolio_csv_at_screen_start(audit_db, monkeypatch):
    from fastapi import Response

    from app.domains.bottom_fishing import score_inputs, store
    from app.domains.scorecards import gpt_csv_output
    from app.domains.zerodha import upstox_quotes

    monkeypatch.setattr(upstox_quotes, "equity_analysis_configured_for", lambda *args: True)
    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bottom_review_wake=asyncio.Event())))
    async with audit_db.sessions() as db:
        uploaded = await gpt_csv_output.publish("india", csv_upload("screener-in-fixture.csv"), Response(), db, OWNER)
        await store.request_run(request, db, OWNER, store.RunInputs(stages=["screen", "score"]))
        _, job = await store.latest(db, OWNER.id, store.MANUAL, {})
        assert job["settings"]["csv_import"]["portfolio_upload_id"] == uploaded["id"]
        await gpt_csv_output.publish("india", csv_upload("new.csv", "Ticker\nHAL\n"), Response(), db, OWNER)
        plan = await score_inputs.plan(db, OWNER.id, job["settings"])
        assert set(plan["csv_stocks"]) == {"NSE:RELIANCE", "NSE:HAL"}
        scored = {"rows": []}
        score_inputs.record_inputs(scored, {**job["settings"], "score_inputs": plan}, set())
        assert scored["scorecard_inputs"]["csv_imports"][0]["portfolio_upload_id"] == uploaded["id"]


def test_csv_financial_reuse_requires_exact_units_dates_basis_and_periods():
    from app.domains.scorecards import csv_evidence, csv_imports
    from app.domains.scorecards.csv_import_format import Mapping, read_csv

    cutoff = datetime.fromisoformat("2026-12-04T15:30:00+05:30")
    parsed = read_csv(b"Ticker,Data Date,Fiscal Year End,Reporting Basis,Annual ROCE,Market Cap Rs Cr\n"
                      b"RELIANCE,2026-12-03,2026-03-31,Consolidated,14.2%,120000\n")
    analysis = csv_imports.analyze(parsed, csv_directory("india"), [], "india", Mapping(), "Screener.in", cutoff)
    columns = [col for col in analysis["columns"] if col["kind"] == "parameter"]
    row = {"listing": "NSE:RELIANCE", "csv_inputs": {"csv:1": analysis["rows"][0]["imported"]}}
    refs = {"csv:1": {"csv": {"columns": columns, "uploaded_at": cutoff.isoformat(), "source": "Screener.in"}}}
    weights = {"roce": 12, "leverage": 8, "sales": 10}
    imported = csv_evidence.bottom_facts(row, refs, cutoff, "india", weights)
    result = csv_evidence.merge_bottom_facts(imported, {"leverage": 0.4, "source": "provider"}, weights)
    assert result["roce"] == 14.2
    assert result["provenance"]["roce"]["kind"] == "imported"
    assert result["provenance"]["leverage"]["kind"] == "calculated"
    assert result["provenance"]["sales"]["kind"] == "missing"
    assert not csv_evidence.bottom_facts(row, refs, cutoff.replace(year=2027), "india", weights)
    assert csv_evidence.compatible(row, refs, cutoff, "market_cap", "USD") is None


@pytest.mark.anyio
async def test_33_input_portfolio_csv_drives_only_the_installed_csv_scorecard(audit_db, monkeypatch):
    import csv
    from datetime import timezone
    import io

    from fastapi import BackgroundTasks, HTTPException, Response
    from app.domains.scorecards import board, csv_imports, csv_scorecard, csv_scorecard_runs, final, gpt_csv_output
    from app.domains.scorecards import router, storage, workflow_screeners
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, INPUTS
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    stamp = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)
    raw = io.StringIO(newline="")
    writer = csv.writer(raw)
    writer.writerow(CSV_HEADERS)
    values = {"current price": "100", "rsi": "40", "pledged percentage": "0"}
    writer.writerow(["Reliance", "RELIANCE", "", stamp.isoformat(),
                     *(values.get(key, "10") for key, _, _ in INPUTS)])
    payload = csv_upload("screener-in-india-33-input-fixture.csv", raw.getvalue())
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(ZerodhaPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        snapshot = ZerodhaPortfolioSnapshot(user_id=OWNER.id, captured_at=stamp, snapshot_date=stamp.date(),
                                           holdings_count=0, holdings=[])
        db.add(snapshot)
        await db.commit()
        snapshot_id = snapshot.id
        initial = await board.read_board(db, OWNER.id)
        assert csv_scorecard.CARD not in initial["enabled"]
        installed = await board.save_board(db, OWNER.id,
            board.BoardChange(version=initial["version"], add=csv_scorecard.CARD, weights={}))
        assert installed["weights"][csv_scorecard.CARD] == 4
        assert csv_scorecard.CARD not in (await board.read_board(db, OTHER.id))["enabled"]

        weights = {key: 100 if key == "rsi" else 0 for key in csv_scorecard.DEFAULTS}
        prefs = await csv_scorecard_runs.save_settings(db, OWNER.id, csv_scorecard_runs.FactorWeights(version=0, weights=weights))
        assert prefs["weights"] == weights
        with pytest.raises(ValidationError, match="13 factor weights"):
            csv_scorecard_runs.FactorWeights(version=0, weights={"rsi": 100})
        assert (await csv_scorecard_runs.settings(db, OTHER.id))["weights"] == csv_scorecard.DEFAULTS

        upload = await gpt_csv_output.publish("india", payload, Response(), db, OWNER)
        assert upload["parameters"] == 33
        assert upload == await gpt_csv_output.publish("india", payload, Response(), db, OWNER)
        selection = workflow_screeners.ScreenSelection(screen_ids=["csv"])
        batch = await workflow_screeners.start_workflow_runs(42, request, db, OWNER, selection, "india")
        await gpt_csv_output.publish("india", csv_upload("replacement.csv", "Ticker\nHAL\n"), Response(), db, OWNER)
        assert (await csv_imports.read("india", "og", db, OWNER))["output"]["portfolio_upload_id"] == upload["id"]
        assert batch["csv"]["status"] == "completed"
        source = await router.publish("india", router.Publication(
            sequence=42, request_key="csv-33-input-test", captured_at=stamp, snapshot_id=snapshot_id,
            swing_job_ids=[], use_screeners=True, strategy="og", workflow_screen_batch=True), db, OWNER)
        manifest = source["manifest"]
        assert manifest["screener_inputs"][csv_scorecard.CARD] == {"csv": [batch["csv"]["id"]]}
        assert manifest["screener_runs"][f"csv:{batch['csv']['id']}"]["csv"]["parameters"] == 33
        # Every merged listing is assessed; a holding without pinned data
        # is retained as unassessed rather than silently omitted.
        unrelated = {**manifest["stocks"][0], "listing": "NSE:HAL", "origin": "holding", "screener_runs": [],
                     "csv_inputs": {}}
        source_with_other = {**manifest, "stocks": [*manifest["stocks"], unrelated]}
        evaluated = csv_scorecard.calculate(source_with_other, weights)
        assert [(r["listing"], r["score"]) for r in evaluated] == [("NSE:RELIANCE", 100), ("NSE:HAL", None)]
        assert evaluated[1]["coverage"] == "Unassessed"

        workflow = await router.workflow(db, OWNER.id, "india", 42)
        previous_policy = final.policy({**dict.fromkeys(board.CARDS, 0), "technical": 100}, {})
        previous_policy["redistribute_unavailable"] = True
        await storage.append(db, workflow.id, "final", "previous-workflow-result", {
            "result": {"sequence": 42, "revision_id": source["id"], "attempts": {}, "policy": previous_policy},
        }, revision_id=source["id"])
        await db.commit()
        allocations = {key: 100 if key == csv_scorecard.CARD else 0 for key in installed["enabled"]}
        saved = await router.refresh_weights(router.RefreshWeights(version=installed["version"], weights=allocations),
                                             db, OWNER, "india")
        assert saved["final"] is None and saved["board"]["weights"] == allocations

        from app.domains.scorecards.custom import Launch
        body = Launch(sequence=42, board_version=saved["board"]["version"])
        attempt = await router.start_custom(BackgroundTasks(), source["id"], csv_scorecard.CARD, body, db, OWNER)
        assert attempt == await router.start_custom(BackgroundTasks(), source["id"], csv_scorecard.CARD, body, db, OWNER)
        assert attempt["run_id"] is None
        result = await router.attempt_result("india", attempt["id"], db, OWNER)
        assert [(r["listing"], r["score"]) for r in result["rows"]] == [("NSE:RELIANCE", 100)]
        overall = await router.csv_attempt_calculation("india", attempt["id"], "NSE:RELIANCE", None, db, OWNER)
        assert len(overall["factors"]) == 13 and sum(part["contribution"] for part in overall["factors"]) == 100
        rsi = await router.csv_attempt_calculation("india", attempt["id"], "NSE:RELIANCE", "rsi", db, OWNER)
        assert rsi["inputs"]["rsi"]["value"] == 40
        assert rsi["factors"][0]["components"][0]["score"] == 100
        assert rsi["factors"][0]["weight"] == 100
        with pytest.raises(HTTPException, match="not found"):
            await router.csv_attempt_calculation("india", attempt["id"], "NSE:RELIANCE", "rsi", db, OTHER)
        assert result["attempt_elapsed_seconds"] >= 0
        history = await router.card_history("india", csv_scorecard.CARD, db, OWNER)
        assert history[0]["id"] == attempt["id"] and history[0]["revision_id"] == source["id"]
        assert await router.card_history("india", csv_scorecard.CARD, db, OTHER) == []
        assert await router.card_history("indmoney_us", csv_scorecard.CARD, db, OWNER) == []
        refreshed = await router.refresh_weights(router.RefreshWeights(version=saved["board"]["version"], weights=allocations),
                                                 db, OWNER, "india")
        assert refreshed["final"]["attempts"] == {csv_scorecard.CARD: attempt["id"]}
        config = final.policy({**dict.fromkeys(board.CARDS, 0), csv_scorecard.CARD: 100}, {},
                              custom_cards={csv_scorecard.CARD})
        config.update(formula_version="coverage-adjusted-v1", redistribute_unavailable=True)
        outputs = final.calculate_final(source_with_other, {csv_scorecard.CARD: result}, config)
        assert outputs[0]["status"] == "Complete" and outputs[0]["final"] == 100
        assert outputs[1]["status"] == "Unassessed" and outputs[1]["final"] is None


def test_partial_screener_diagnostics_use_the_saved_run_receipt():
    legacy = {"status": "partial", "report": {"total": 0, "unknown": 412}}
    assert runs.screen_diagnostic(legacy) == "412 listings have missing query inputs."
    legacy["report"].update(missing_counts={"MACD": 7}, discovery_undecided=2)
    cause = runs.screen_diagnostic(legacy)
    assert "MACD (7)" in cause and "2 listings" in cause
    assert runs.screen_diagnostic({"status": "completed", "report": {"total": 0}}) is None


@pytest.mark.parametrize("market", ["india", "us"])
@pytest.mark.anyio
async def test_holdings_csv_is_private_pinned_and_ranked_with_fresh_scan(audit_db, monkeypatch, market):
    import csv
    import io
    from datetime import timezone
    from fastapi import HTTPException, Response
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.scorecards import csv_scorecard, gpt_csv_output, portfolio_csv_holdings, screener_manifest
    from app.domains.scorecards.csv_scorecard_schema import headers_for
    from app.domains.scorecards.csv_import_format import columns_for, normalize

    india = market == "india"
    model = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    portfolio = "india" if india else "indmoney_us"
    symbols = ("HAL", "RELIANCE") if india else ("AAPL", "GOOG")
    exchange = "NSE" if india else "NASDAQ"
    stamp = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)
    directory = csv_directory(market)
    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(directory, [])))

    def body(name, symbol, rsi):
        raw = io.StringIO(newline="")
        writer = csv.writer(raw)
        writer.writerow(headers_for(market))
        writer.writerow([symbol, symbol, "" if india else exchange, stamp.isoformat(),
                         *(rsi if key == "rsi" else 100 for key, _, _ in csv_scorecard.INPUTS)])
        return csv_upload(name, raw.getvalue())

    held, fresh = symbols
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(model.__table__.create, checkfirst=True)
    async with audit_db.sessions() as db:
        broker_row = {"tradingsymbol": held, "exchange": exchange, "t1_quantity": 1, "quantity": 0,
                      "isin": "INE066F01020"} if india else {"symbol": held, "quantity": 1}
        snapshot = model(user_id=OWNER.id, captured_at=stamp, snapshot_date=stamp.date(), holdings_count=1,
                         holdings=[broker_row], **({} if india else {"raw_text": "fixture"}))
        db.add(snapshot)
        await db.commit()
        snapshot_id = snapshot.id
        first = await gpt_csv_output.publish(portfolio, body("fresh.csv", fresh, 30), Response(), db, OWNER)
        saved = await gpt_csv_output.publish(portfolio, body("current-portfolio.csv", held, 40), Response(), db, OWNER, "holdings")
        assert (await gpt_csv_output.latest_upload(db, OWNER.id, market))["id"] == first["id"]
        table = await gpt_csv_output.current_portfolio(portfolio, Response(), db, OWNER)
        assert len(table["columns"]) == 37 and len(table["rows"]) == 1
        assert table["rows"][0]["holding"] and table["rows"][0]["listing"] == f"{exchange}:{held}"
        assert (await gpt_csv_output.current_portfolio(portfolio, Response(), db, OTHER))["rows"] == []
        with pytest.raises(HTTPException, match="distinct active holding"):
            await gpt_csv_output.publish(portfolio, body("invalid.csv", fresh, 40), Response(), db, OWNER, "holdings")
        await db.rollback()
        identity = "INE066F01020" if india else None
        ref = f"csv:{first['id']}"
        columns = columns_for(headers_for(market), market, {})[4:]
        cells = [30 if key == "rsi" else 100 for key, _, _ in csv_scorecard.INPUTS]
        imported = [normalize(str(value), col, market) for value, col in zip(cells, columns, strict=True)]
        frozen_row = {"line": 2, "as_of": stamp.isoformat(), "values": [v for v, _ in imported],
                      "units": [u for _, u in imported]}
        manifest = {"market": market, "snapshot_id": snapshot_id, "evidence": [], "screener_runs": {
            ref: {"jobs": [], "csv": {"portfolio_upload_id": first["id"], "columns": columns}}},
            "screener_inputs": {csv_scorecard.CARD: {"csv": [first["id"]]}},
            "stocks": [{"listing": f"{exchange}:{held}", "isin": identity, "name": held, "units": 1, "origin": "both",
                        "screener_runs": [ref], "sources": [], "csv_inputs": {ref: frozen_row}},
                       {"listing": f"{exchange}:{fresh}", "name": fresh, "units": 0, "origin": "contender",
                        "screener_runs": [ref], "sources": [], "csv_inputs": {ref: frozen_row}}]}
        await portfolio_csv_holdings.attach(db, OWNER.id, manifest)
        assert manifest["portfolio_csv_holdings"]["reference"] == f"holdings-csv:{saved['id']}"
        weights = {key: 100 if key == "rsi" else 0 for key in csv_scorecard.DEFAULTS}
        results = csv_scorecard.calculate(screener_manifest.project(manifest, csv_scorecard.CARD), weights)
        assert [(row["listing"], row["output"]["Input source"]) for row in results] == [
            (f"{exchange}:{held}", "Current Portfolio"), (f"{exchange}:{fresh}", "Fresh Scan")]
        assert results[0]["score"] == 100 and results[0]["output"]["Universe"] == "Current Portfolio + Fresh Scan"


@pytest.mark.anyio
async def test_next_run_selections_are_private_and_independent_by_market(audit_db):
    from app.domains.scorecards import router, workflow_selection

    async with audit_db.sessions() as db:
        assert await router.read_workflow_selection("india", db, OWNER) == {"excluded": []}
        command = workflow_selection.EditSelection
        selected = await router.update_workflow_selection("india", command(
            tiles=["swing", "technical", "screen/csv", "card/csv-scorecard"], selected=False), db, OWNER)
        assert selected == {"excluded": ["card/csv-scorecard", "screen/csv", "swing", "technical"]}
        await router.update_workflow_selection("india", command(tiles=["technical", "screen/csv"], selected=True), db, OWNER)
        await router.update_workflow_selection("indmoney_us", command(tiles=["rebalance"], selected=False), db, OWNER)
    async with audit_db.sessions() as db:
        assert await router.read_workflow_selection("india", db, OWNER) == {"excluded": ["card/csv-scorecard", "swing"]}
        assert await router.read_workflow_selection("indmoney_us", db, OWNER) == {
            "excluded": ["rebalance"], "wait_for_parameters": True,
        }
        assert await router.read_workflow_selection("india", db, OTHER) == {"excluded": []}


@pytest.mark.anyio
@pytest.mark.parametrize("recovered_before_freeze", [False, True])
async def test_playbook_queries_and_captures_are_pinned_for_stage3(audit_db, monkeypatch, recovered_before_freeze):
    import csv
    import io
    from datetime import timedelta, timezone

    import httpx
    from fakeredis.aioredis import FakeRedis
    from fastapi import FastAPI, Response

    from app.core.recovery import RecoveryMiddleware
    from app.domains.auth.dependencies import get_current_user
    from app.domains.scorecards import (
        csv_scorecard, gpt_csv_output, og_advice_sources, router, screener_manifest, screener_parameters,
        tight_base_refresh, workflow_screeners,
    )
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, EDITION_PREFIX, INPUTS
    from app.domains.scorecards.og_chart_advice import TIGHT_BASE_CHANNEL_POLICY
    from app.domains.zerodha.audit import ZerodhaAuditLog
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    from app.infrastructure.database.session import get_async_db

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(library.router)
    app.include_router(gpt_csv_output.router)

    async def db_session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[get_async_db] = db_session
    app.dependency_overrides[get_current_user] = lambda: OWNER
    monkeypatch.setattr(gpt_csv_output, "directory_for", AsyncMock(return_value=(csv_directory("india"), [])))
    chart = {"listing": "NSE:RELIANCE", "policy": TIGHT_BASE_CHANNEL_POLICY, "status": "Fits", "reasons": [],
             "metrics": {"channel_position_pct": 12.5, "channel_low": 100, "channel_high": 108,
                         "width_pct": 3.0, "range_ratio": .7, "true_range_ratio": .7, "volume_ratio": .8}}
    # Exercise captures from an already-frozen pre-v2 request as a compatibility contract.
    monkeypatch.setattr(workflow_screeners.screener_queries, "india_run_query", lambda scan, query: {"query": query})
    india_assessment = AsyncMock(return_value=(
        {"NSE:RELIANCE": chart}, {"candidates": 3, "qualified": 1, "unverified": 1, "excluded": 1},
    ))
    monkeypatch.setattr(og_advice_sources, "india_tight_base_assessment", india_assessment)
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(ZerodhaPortfolioSnapshot.__table__.create)
        await conn.run_sync(ZerodhaAuditLog.__table__.create)

    selected = ["csv", "trend-pullback", "tight-base", "base-reclaim"]
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=asyncio.Event())))
    path = "/runs/scorecards/india/screeners/query/trend-pullback"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for scan in selected:
            scan_path = f"/runs/scorecards/india/screeners/query/{scan}"
            saved = await client.get(scan_path)
            assert saved.status_code == 200
            assert (await client.post(scan_path, json={"query": saved.json()["query"], "version": 0})).status_code == 200
        assert (await client.post("/runs/scorecards/india/screeners/query/unknown",
                                  json={"query": "Current price > 60", "version": 0})).status_code == 503
        initial = (await client.get(path)).json()
        assert initial["name"] == "Trend & Pullback Scan" and initial["version"] == 0
        assert (await client.post(path, json={"query": "Current price > 60", "version": 0})).status_code == 200
        assert (await client.post(path, json={"query": "Current price > 80", "version": 0})).status_code == 409
        version = (await client.get(path)).json()["version"]
        async with audit_db.sessions() as db:
            catalog = await library.library(db, OWNER)
            assert set(selected) <= {card["id"] for card in catalog["screeners"]}
            for scan in selected[1:]:
                catalog = await library.add(library.AddScreener(strategy="og", version=catalog["version"], existing=scan), db, OWNER)
            stamp = datetime.now(timezone.utc)
            snap = ZerodhaPortfolioSnapshot(user_id=OWNER.id, captured_at=stamp, snapshot_date=stamp.date(),
                                            holdings_count=0, holdings=[])
            db.add(snap)
            await db.commit()
            selection = workflow_screeners.ScreenSelection(screen_ids=selected)
            waits = await workflow_screeners.start_runs(42, req, db, OWNER, selection)
            assert set(waits) == set(selected)
            assert all(row["status"] == "running" and row["waiting_for_fresh_scan"] for row in waits.values())
            assert all(row["captures_received"] == 0 and row["captures_total"] == 4 for row in waits.values())
            assert len({row["started_at"] for row in waits.values()}) == 1
            assert await workflow_screeners.read_runs(42, db, OWNER) == waits

        assert (await client.post(path, json={"query": "Current price > 80", "version": version})).status_code == 200
        async with audit_db.sessions() as db:
            waiting = {row["scan"]: row for row in await gpt_csv_output.fresh_scan_requests("india", Response(), db, OWNER)}
            assert waiting["trend-pullback"]["query"] == "Current price > 60"
            assert await gpt_csv_output.fresh_scan_requests("india", Response(), db, OTHER) == []
            for scan, symbols in zip(selected, [("HAL",), ("HAL", "RELIANCE"), ("HAL", "RELIANCE", "UNKNOWN"), ()], strict=True):
                captured = datetime.now(timezone.utc)
                data = io.StringIO(newline="")
                csv.writer(data).writerows([CSV_HEADERS, *[[code, code, "", captured.isoformat(),
                        *(["10"] * len(INPUTS))] for code in symbols]])
                payload = gpt_csv_output.PublishedCsv(
                    filename=f"{EDITION_PREFIX}{captured:%Y-%m-%d-%H%M%S}.csv",
                    content=base64.b64encode(data.getvalue().encode()).decode(),
                    request_id=waiting[scan]["request_id"], empty_as_of=None if symbols else captured.isoformat(),
                )
                if scan == "trend-pullback":
                    with pytest.raises(HTTPException, match="unavailable"):
                        await gpt_csv_output.publish("india", payload, Response(), db, OWNER, scan="tight-base")
                    await db.rollback()
                saved = await gpt_csv_output.publish("india", payload, Response(), db, OWNER, scan=scan)
                assert saved["query"] == waiting[scan]["query"] and saved["records"] == len(symbols)
                dataset = await gpt_csv_output.dataset(saved["id"], "india", Response(), db, OWNER, scan=scan)
                assert dataset["columns"] == list(CSV_HEADERS)
                if scan == "tight-base":
                    assert india_assessment.await_args.kwargs["allow_network"] is False
                    assert saved["valid"] == 1
                    assert [row["listing"] for row in dataset["rows"]] == ["NSE:RELIANCE"]
                    assert "126 day channel position <= 25" in dataset["capture"]["required_query"]
                    assert dataset["capture"]["tight_base_coverage"]["unverified"] == 1
                    result_path = f"/runs/scorecards/india/gpt-output-2/{saved['id']}"
                    source = (await client.get(result_path, params={"scan": scan, "view": "source"})).json()
                    assert [row["listing"] for row in source["rows"]] == ["NSE:HAL", "NSE:RELIANCE", None]
                    assert "could not be verified" in source["rows"][2]["listing_issue"]
                    assert source["capture"] == dataset["capture"]
                    recheck_path = result_path + "/recheck-tight-base"
                else:
                    assert len(dataset["rows"]) == len(symbols)
                if scan == "csv":
                    progress = await workflow_screeners.read_runs(42, db, OWNER)
                    assert progress == await workflow_screeners.start_runs(42, req, db, OWNER, selection)
                    assert all(row["captures_received"] == 1 for row in progress.values())
                    assert progress["csv"]["capture_received_at"] == saved["uploaded_at"]
                    assert progress["csv"]["count"] == 1
                    assert "capture_received_at" not in progress["tight-base"]
                    assert progress["csv"]["started_at"] == waits["csv"]["started_at"]

            assert await gpt_csv_output.fresh_scan_requests("india", Response(), db, OWNER) == []
            pending_charts = await workflow_screeners.start_runs(42, req, db, OWNER, selection)
            assert pending_charts["tight-base"]["checking_tight_base_charts"]
            assert pending_charts["tight-base"]["captures_received"] == 4
            if recovered_before_freeze:
                revised = {**chart, "metrics": {**chart["metrics"], "channel_position_pct": 20}}
                india_assessment.return_value = (
                    {"NSE:RELIANCE": revised}, {"candidates": 3, "qualified": 1, "unverified": 0, "excluded": 1},
                )
                monkeypatch.setattr(tight_base_refresh, "redis_client", lambda: FakeRedis(decode_responses=True))
                assert await tight_base_refresh.retry_recent_capture(audit_db.sessions)
                assert india_assessment.await_args.kwargs.get("allow_network", True)
            else:
                monkeypatch.setattr(tight_base_refresh, "REPAIR_GRACE", timedelta(0))
                assert (await workflow_screeners.start_runs(42, req, db, OWNER, selection))["tight-base"]["checking_tight_base_charts"]
                monkeypatch.setattr(tight_base_refresh, "FIRST_RECHECK_GRACE", timedelta(0))
            outputs = await workflow_screeners.start_runs(42, req, db, OWNER, selection)
            assert {scan: row["count"] for scan, row in outputs.items()} == dict(zip(selected, [1, 2, 1, 0]))
            expected = "completed" if recovered_before_freeze else "partial"
            assert ("tight_base_evidence_id" in outputs["tight-base"]) == recovered_before_freeze
            assert all(row["status"] == (expected if scan == "tight-base" else "completed")
                       and row["finished_at"] > row["started_at"] and "waiting_for_fresh_scan" not in row
                       for scan, row in outputs.items())
            assert await workflow_screeners.start_runs(42, req, db, OWNER, selection) == outputs
            workflow = await router.workflow(db, OWNER.id, "india", 42)
            body = router.Publication(sequence=42, request_key="scan-publication", captured_at=stamp, snapshot_id=snap.id,
                                      swing_job_ids=[], use_screeners=True, strategy="og", workflow_screen_batch=True,
                                      include_run_parameters=True)
            manifest = await screener_manifest.publish_with_screeners(db, OWNER.id, workflow, body)
            sources = screener_parameters.selected_sources(manifest)
            assert set(sources) == set(selected)
            rows = {stock["listing"]: set(tabs) for stock, tabs in screener_parameters.roster(manifest, sources)}
            assert rows == {"NSE:HAL": {"csv", "trend-pullback"}, "NSE:RELIANCE": {"trend-pullback", "tight-base"}}
            card = csv_scorecard.CHANNEL_CARD
            projection = screener_manifest.project(manifest, card)
            assert csv_scorecard.method_version(projection, card) == csv_scorecard.CHANNEL_SCORE_VERSION
            weights = {factor: weight for factor, _, weight in csv_scorecard.factors_for(card)}
            scored, = csv_scorecard.calculate(projection, weights, card)
            assert scored["listing"] == "NSE:RELIANCE"
            explanation = csv_scorecard.explain(projection, {
                "id": 1, "weights": weights, "card": card, "method": csv_scorecard.CHANNEL_SCORE_VERSION,
            }, scored, "moving_average")
            assert explanation["inputs"]["channel position"]["value"] == (0.2 if recovered_before_freeze else 0.125)
        assert india_assessment.await_count == (2 if recovered_before_freeze else 1)
        expected_args = {"recover": True, "directory_unavailable": False, "owner": OWNER.id}
        if not recovered_before_freeze:
            expected_args.update(allow_network=False, setup=None)
        assert india_assessment.await_args.kwargs["resolved_receipts"] == []
        assert {key: value for key, value in india_assessment.await_args.kwargs.items()
                if key not in {"recovery", "resolved_receipts"}} == expected_args
        assert india_assessment.await_args.kwargs["recovery"].batches == 0
        india_assessment.return_value = ({}, {"candidates": 3, "qualified": 0, "unverified": 0, "excluded": 1})
        rechecked = await client.post(recheck_path)
        assert rechecked.status_code == 200
        assert rechecked.json()["coverage"]["unverified"] == 0
        assert rechecked.json()["error"] is None
        assert rechecked.json()["qualified_listings"] == (["NSE:RELIANCE"] if recovered_before_freeze else [])
        revision_id = rechecked.json()["chart_revision"]
        assert revision_id and (await client.post(recheck_path)).json()["chart_revision"] == revision_id
        assert india_assessment.await_count == 2
        revised_dataset = (await client.get(result_path, params={"scan": "tight-base", "chart_revision": revision_id})).json()
        original_dataset = (await client.get(result_path, params={"scan": "tight-base", "chart_revision": 0})).json()
        assert revised_dataset["capture"]["chart_revision"] == revision_id
        assert original_dataset["capture"]["tight_base_coverage"]["unverified"] == 1
        assert original_dataset["capture"]["recovered_chart_revision"] == revision_id
        assert len(revised_dataset["rows"]) == int(recovered_before_freeze)
        async with audit_db.sessions() as db:
            current = (await workflow_screeners.read_runs(42, db, OWNER))["tight-base"]
            recovery = current.pop("chart_recovery", None)
            assert current == outputs["tight-base"]
            if recovered_before_freeze:
                assert recovery is None
            else:
                assert recovery == {"checked_at": rechecked.json()["checked_at"], "unverified": 0, "qualified": 0,
                                    "query_unverified": 0, "revision": revision_id}
        app.dependency_overrides[get_current_user] = lambda: OTHER
        assert (await client.post(recheck_path)).status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("scan", ["trend-pullback", "base-reclaim"])
async def test_india_chart_recovery_pins_a_verified_child_for_the_waiting_run(audit_db, monkeypatch, scan):
    from datetime import timedelta, timezone
    from fakeredis.aioredis import FakeRedis
    from fastapi import Response

    from app.domains.runs.models import AutoRebalanceWorkflow
    from app.domains.scorecards import csv_imports, fresh_scan, gpt_csv_output, og_advice_sources, storage, tight_base_refresh
    from app.domains.scorecards.basket_screeners import saved_chart_rechecks
    from app.domains.scorecards.csv_imports import add
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, EDITION_PREFIX
    from app.domains.scorecards.og_setup_gate import POLICY

    verified = {"exchange": "NSE", "symbol": "RELIANCE", "isin": "INE002A01018", "name": "Reliance"}
    recovered = {"listing": "NSE:RELIANCE", "setup_chart": {"status": "Fits", "reasons": [], "metrics": {}}}
    read = AsyncMock(return_value=({"NSE:RELIANCE": recovered}, {"candidates": 1, "qualified": 1, "unverified": 0}))
    monkeypatch.setattr(og_advice_sources, "india_tight_base_assessment", read)
    monkeypatch.setattr(tight_base_refresh, "redis_client", lambda: FakeRedis(decode_responses=True))
    monkeypatch.setattr(csv_imports, "prepare", AsyncMock(side_effect=AssertionError("use frozen identities only")))
    now = datetime.now(timezone.utc)
    data = ",".join(CSV_HEADERS) + "\n" + ",".join(["Reliance", "RELIANCE", "", now.isoformat(), *(["100"] * 33)]) + "\n"
    scope = gpt_csv_output.scan_scope(scan)
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=OWNER.id, portfolio="india", sequence=335, label="Waiting India run", status="running")
        db.add(parent)
        await db.flush()
        request = await storage.append(db, parent.id, "fresh_scan_request", f"{parent.id}:{scan}", {
            "requested_at": (now - timedelta(minutes=1)).isoformat(), "scan": scan,
        })
        upload = add(db, OWNER.id, "india", scope, "upload", {
            "scan": scan, "filename": EDITION_PREFIX + "verified.csv", "source": "Screener.in", "parameters": 33,
            "data_as_of": now.isoformat(), "uploaded_at": now.isoformat(), "records": 1, "valid": 0, "setup_policy": POLICY,
            "setup_coverage": {"candidates": 1, "qualified": 0, "unverified": 1},
        }, request.id)
        await db.flush()
        add(db, OWNER.id, "india", scope, "raw", {"content": base64.b64encode(data.encode()).decode(),
            "charts": ["NSE:RELIANCE"], "warnings": [], "name_column": 0, "resolutions": [(verified, None, None)],
            "setup_charts": {}}, upload.id)
        await db.commit()
        capture_id, request_id, parent_id = upload.id, request.id, parent.id
        capture = await fresh_scan.accepted_capture(db, OWNER.id, request_id, request.data)
        assert fresh_scan.workflow_progress({scan: (request, capture)})[scan]["checking_setup_charts"]
        analysis = await csv_imports.freeze_portfolio_csv(db, OWNER.id, "india", "og", source=capture, scan=scan)
        original_state = {scan: {**analysis, "status": "partial", "market_as_of": now.isoformat(),
                                 "finished_at": now.isoformat()}}
        assert await tight_base_refresh.repin_completed_workflow_charts(db, OWNER.id, parent_id, original_state) == original_state
        await db.commit()
    await tight_base_refresh.retry_recent_capture(audit_db.sessions)
    await tight_base_refresh.retry_recent_capture(audit_db.sessions)
    async with audit_db.sessions() as db:
        rebuilt = await gpt_csv_output.dataset(capture_id, "india", Response(), db, OWNER, scan=scan)
        original = await gpt_csv_output.dataset(capture_id, "india", Response(), db, OWNER, scan=scan, chart_revision=0)
        assert len(original["rows"]) == 0 and rebuilt["rows"][0]["listing"] == "NSE:RELIANCE"
        assert original["capture"]["recovered_chart_revision"] == rebuilt["capture"]["chart_revision"]
        assert read.await_count == 1 and read.await_args.kwargs["setup"] == scan
        checks = await saved_chart_rechecks(db, OWNER.id, original_state,
                                           {f"{scan}:{analysis['id']}": {"csv": analysis}})
        assert checks[scan]["revision"] == rebuilt["capture"]["chart_revision"]
        assert checks[scan]["unverified"] == 0
        assert await saved_chart_rechecks(db, OTHER.id, original_state,
                                         {f"{scan}:{analysis['id']}": {"csv": analysis}}) == {}
        assert await tight_base_refresh.repin_completed_workflow_charts(db, OWNER.id, parent_id + 1, original_state) == original_state
        wrong_date = {scan: {**original_state[scan], "market_as_of": (now - timedelta(days=1)).isoformat()}}
        assert await tight_base_refresh.repin_completed_workflow_charts(db, OWNER.id, parent_id, wrong_date) == wrong_date
        updated = await tight_base_refresh.repin_completed_workflow_charts(db, OWNER.id, parent_id, original_state)
        assert updated[scan]["status"] == "completed" and updated[scan]["count"] == 1
        assert updated[scan]["id"] != analysis["id"] and original_state[scan]["status"] == "partial"
        updated_csv = await csv_imports.output(db, OWNER.id, "india", scan, updated[scan]["id"])
        assert [row["symbol"] for row in updated_csv["rows"]] == ["RELIANCE"]
        assert not (await csv_imports.output(db, OWNER.id, "india", scan, analysis["id"]))["rows"]
        assert (await csv_imports.state(db, OWNER.id, "india", scan))[1]["output"]["id"] == analysis["id"]
        assert await tight_base_refresh.repin_completed_workflow_charts(db, OWNER.id, parent_id, original_state) == updated


@pytest.mark.anyio
async def test_manual_recheck_resumes_an_older_capture_without_changing_its_pinned_rows(audit_db, monkeypatch):
    import csv
    import io
    from datetime import timezone
    from fakeredis.aioredis import FakeRedis
    from fastapi import Response

    from app.domains.scorecards import csv_imports, gpt_csv_output, og_advice_sources, tight_base_refresh
    from app.domains.scorecards.csv_imports import add
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS
    from app.domains.scorecards.og_chart_advice import TIGHT_BASE_CHANNEL_POLICY

    now = datetime.now(timezone.utc)
    scan = "tight-base"
    scope = gpt_csv_output.scan_scope(scan)
    keys = {"NSE:HAL": "INE066F01020", "NSE:RELIANCE": "INE002A01018"}
    source = [({"exchange": "NSE", "symbol": key.split(":")[1], "isin": isin}, None, None) for key, isin in keys.items()]
    data = io.StringIO(newline="")
    csv.writer(data).writerows([CSV_HEADERS, *[[key, key.split(":")[1], "", now.isoformat(), *(["10"] * 33)] for key in keys]])
    batch_calls = []

    async def assess(db, resolutions, cutoff, *, recovery, **kwargs):
        batch_calls.append(list(recovery.decisions))
        key = "NSE:RELIANCE" if not recovery.decisions else "NSE:HAL"
        recovery.decisions[key] = {"chart": {"listing": key}}
        charts, coverage, _ = recovery.coverage(keys, 0, None)
        return charts, coverage

    monkeypatch.setattr(og_advice_sources, "india_tight_base_assessment", assess)
    monkeypatch.setattr(tight_base_refresh, "redis_client", lambda: FakeRedis(decode_responses=True))
    async with audit_db.sessions.begin() as db:
        captures = []
        for request_id in (100, 101):
            upload = add(db, OWNER.id, "india", scope, "upload", {
                "scan": scan, "uploaded_at": now.isoformat(), "data_as_of": now.isoformat(),
                "filename": "frozen.csv", "source": "Screener.in", "parameters": 33,
                "tight_base_policy": TIGHT_BASE_CHANNEL_POLICY,
                "tight_base_coverage": {"candidates": 2, "qualified": 0, "unverified": 2},
                "required_query": "Tight base chart fit = 1",
            }, request_id)
            await db.flush()
            captures.append(upload.id)
            add(db, OWNER.id, "india", scope, "raw", {"content": base64.b64encode(data.getvalue().encode()).decode(),
                "charts": list(keys), "warnings": [], "name_column": 0, "resolutions": source,
                "tight_base_charts": {}}, upload.id)
    older = captures[0]
    async with audit_db.sessions() as db:
        outcome = await gpt_csv_output.recheck_tight_base("india", older, Response(), db, OWNER)
        assert outcome["coverage"]["unverified"] == 1 and not outcome["chart_revision"]
        pinned = await gpt_csv_output.dataset(older, "india", Response(), db, OWNER, scan=scan, chart_revision=0)
        assert not pinned["rows"] and pinned["capture"]["tight_base_coverage"]["unverified"] == 2
        assert pinned["capture"]["chart_recovery"]["coverage"]["unverified"] == 1
        upload = await gpt_csv_output.latest_upload(db, OWNER.id, "india", scope=scope, request_id=100)
        source = await tight_base_refresh.pin_progress(db, OWNER.id, upload)
        evidence_id = source["tight_base_evidence_id"]
        receipt = await csv_imports.freeze_portfolio_csv(db, OWNER.id, "india", "og", source=source, scan=scan)
        assert receipt["valid"] == receipt["tight_base_coverage"]["unverified"] == 1
        assert await tight_base_refresh.revision(db, OWNER.id, older) is None
        await db.commit()

    await tight_base_refresh.retry_recent_capture(audit_db.sessions)
    async with audit_db.sessions() as db:
        source_rows = await gpt_csv_output.dataset(older, "india", Response(), db, OWNER, scan=scan, view="source", chart_revision=0)
        repaired = await gpt_csv_output.dataset(older, "india", Response(), db, OWNER, scan=scan)
        assert len(source_rows["rows"]) == 2
        assert source_rows["capture"]["recovered_chart_revision"] == repaired["capture"]["chart_revision"]
        assert repaired["capture"]["tight_base_coverage"]["unverified"] == 0
        assert {row["listing"] for row in repaired["rows"]} == set(keys)
        frozen = await gpt_csv_output.dataset(older, "india", Response(), db, OWNER, scan=scan, chart_revision=evidence_id)
        assert [row["listing"] for row in frozen["rows"]] == ["NSE:RELIANCE"]
        assert frozen["capture"]["tight_base_coverage"]["unverified"] == 1
        assert frozen["capture"]["recovered_chart_revision"] == repaired["capture"]["chart_revision"]
    assert batch_calls == [[], ["NSE:RELIANCE"]]


def test_india_v2_selection_respects_chart_pass_and_frozen_query():
    from app.domains.scorecards import screener_queries
    from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, INPUTS
    from app.domains.scorecards.india_setup_selection import recovery_priority, select
    from app.domains.scorecards.og_setup_gate import POLICY

    scan = "trend-pullback"
    request = screener_queries.india_run_query(scan, screener_queries.DEFAULTS[scan])
    assert request["setup_policy"] == POLICY
    fields = {"current price": 100, "market capitalization": 500, "dma 50": 100, "dma 200": 90,
              "volume 1month average": 100000, "return over 1month": 2, "return over 1week": 1,
              "macd": 1, "macd previous day": 0, "rsi": 55}
    def row(code, rsi):
        return [code, code, "", "2026-12-15T22:00:00+05:30",
                *(str(rsi if field == "rsi" else fields.get(field, "")) for field, _, _ in INPUTS)]
    rows = [(2, row("PASS", 55)), (3, row("RELAX", 44)), (4, row("REJECT", 55)), (5, row("WATCH", 33))]
    resolutions = [({"exchange": "NSE", "symbol": code}, None, None) for code in ("PASS", "RELAX", "REJECT", "WATCH")]
    charts = {f"NSE:{code}": {"setup_chart": {"policy": POLICY, "status": "Fits"}} for code in ("PASS", "RELAX", "WATCH")}
    qualified, coverage = select(scan, charts, {"candidates": 4, "qualified": 3, "unverified": 0},
                                 CSV_HEADERS, rows, resolutions, request)
    assert {key: chart["match_tier"] for key, chart in qualified.items()} == {"NSE:PASS": "strict", "NSE:RELAX": "relaxed"}
    assert coverage["selection"]["shortfall"] == 23
    assert coverage["selection"]["minimum_shortfall"] == 8
    assert coverage["selection"]["watchlist"] == ["NSE:WATCH"]
    priorities = recovery_priority(scan, CSV_HEADERS, rows, resolutions, request)
    assert set(priorities) == {"NSE:PASS", "NSE:RELAX", "NSE:REJECT", "NSE:WATCH"}
    assert priorities["NSE:PASS"] < priorities["NSE:RELAX"]
