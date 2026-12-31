"""Degraded merge safety contract; no live broker calls or paid model dispatch."""
from types import SimpleNamespace

import pytest

from app.domains.scorecards.degraded_stage2 import admit_identities
from app.domains.scorecards.degraded_stage2_policy import BLOCKER, classify, fence_rows


def source(status, id=5, count=4):
    return {"status": status, "id": id, "count": count, "error": "timeout" if status == "failed" else None}


@pytest.mark.parametrize("market", ["india", "us"])
def test_all_fail_and_missing_terminal_are_blocked(market):
    with pytest.raises(ValueError, match="All Stage 2"):
        classify(["one", "two"], {"one": source("failed"), "two": source("failed", id=6)})
    with pytest.raises(ValueError, match="terminal same-run"):
        classify(["one", "two"], {"one": source("failed"), "two": source("running")})
    with pytest.raises(ValueError, match="exact receipt ID"):
        classify(["one", "two"], {"one": source("failed"), "two": source("completed", id=None)})


@pytest.mark.parametrize("market", ["india", "us"])
def test_partial_and_full_recovery_are_distinct(market):
    failed = source("failed", count=12)
    success = source("completed", id=6, count=0)
    receipt = classify(["one", "two"], {"one": failed, "two": success})
    assert receipt["one"]["status"] == "failed" and receipt["one"]["count"] is None
    assert receipt["two"]["status"] == "completed" and receipt["two"]["count"] == 0
    assert failed["count"] == 12  # source failure history was not rewritten
    with pytest.raises(ValueError, match="standard verified merge"):
        classify(["one", "two"], {"one": source("completed"), "two": success})
    assert receipt["one"]["status"] == "failed"


@pytest.mark.parametrize("market", ["india", "us"])
def test_three_rule_timeouts_can_use_only_a_successful_same_run_swing(market):
    swing = {"id": 19, "status": "partial", "count": 20, "job_ids": [1, 5]}
    result = classify(["one", "two", "three"], {name: source("failed", id=6+i)
                      for i, name in enumerate(["one", "two", "three"])}, swing)
    assert result["swing"] == swing
    assert all(result[name]["count"] is None for name in ["one", "two", "three"])
    assert len([row for row in result.values() if row["status"] == "failed"]) == 3


def stock(market, name, identity, *, held=False):
    venue = "NSE" if market == "india" else "NASDAQ"
    return {"listing": f"{venue}:{name}", "exchange": venue, "symbol": name,
            "origin": "holding" if held else "contender", "units": 1 if held else 0,
            "settled": 1 if held else 0, "isin" if market == "india" else "identity": identity,
            "sources": [] if held else [25]}


@pytest.mark.parametrize("market", ["india", "us"])
def test_exact_identity_and_duplicate_exclusion_preserve_same_run_evidence(market):
    ids = ("IN0000000001", "IN0000000002") if market == "india" else (
        'us:["one","XNAS","common"]', 'us:["two","XNAS","common"]')
    held, good, duplicate, no_id = (
        stock(market, "HELD", ids[0], held=True),
        stock(market, "GOOD", ids[1]), stock(market, "DUP", ids[0]), stock(market, "BAD", None),
    )
    manifest = {"market": market, "stocks": [held, no_id, good, duplicate], "unresolved": [],
                "evidence": [{"listing": no_id["listing"], "job_id": 25},
                             {"listing": good["listing"], "job_id": 25}]}
    counts = admit_identities(manifest, 1)
    assert counts["holdings"] == 1 and counts["contenders"] == 1
    assert counts["exclusions"] == 2
    assert [row["listing"] for row in manifest["stocks"]] == sorted([held["listing"], good["listing"]])
    assert manifest["excluded_swing_evidence"] == [{"listing": no_id["listing"], "job_id": 25}]
    assert manifest["evidence"] == [{"listing": good["listing"], "job_id": 25}]


@pytest.mark.parametrize("market", ["india", "us"])
def test_unresolved_same_run_holdings_block_partial_publication(market):
    held = stock(market, "HELD", None, held=True)
    with pytest.raises(ValueError, match="identity"):
        admit_identities({"market": market, "stocks": [held], "unresolved": []}, 1)
    with pytest.raises(ValueError, match="did not reconcile"):
        admit_identities({"market": market, "stocks": [], "unresolved": []}, 1)
    identity = "IN0000000001" if market == "india" else 'us:["one","XNAS","common"]'
    with pytest.raises(ValueError, match="Duplicate held security identities"):
        admit_identities({"market": market, "stocks": [stock(market,"A",identity,held=True), stock(market,"B",identity,held=True)], "unresolved": []}, 2)


@pytest.mark.parametrize("market", ["india", "us"])
def test_analysis_rows_cannot_retain_executable_quantity_or_active_plan(market):
    rows = [{"listing": "X:Y", "action": "Buy New", "suggested_units": 10, "trade_eligible": True,
             "sizing_plan": {"gross_amount": 500}, "final": 90, "status": "Complete"},
            {"listing": "X:Z", "action": "Sell All", "suggested_units": 8, "trade_eligible": True,
             "sizing_plan": {}, "final": 10, "status": "Complete"}]
    assert fence_rows(rows) is rows
    assert all(row["action"] is None and row["suggested_units"] is None and not row["trade_eligible"]
               and row["sizing_reason"] == BLOCKER and row["status"] == "Provisional"
               and "sizing_plan" not in row for row in rows)
    assert [row["final"] for row in rows] == [90, 10]


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_stale_partial_final_cannot_pass_order_guard(monkeypatch, portfolio):
    from app.domains.portfolio_trades import anti_churning_service as service

    async def lookup(*args, **kwargs):
        return SimpleNamespace(result_json={"analysis_only": True, "revision_id": 1, "rows": []})

    monkeypatch.setattr(service.storage, "lookup", lookup)
    with pytest.raises(ValueError, match="ANALYSIS-ONLY"):
        await service.guard_saved_final(None, 7, portfolio, 11, [("X:Y", "BUY", 1, 100)])


# Real SQLite persistence and owned snapshot selection, with only the captured
# source response stubbed. The fixture prohibits any outbound network.
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio,retrospective,mode", [
    ("india", False, "mixed"), ("indmoney_us", False, "mixed"), ("indmoney_us", True, "mixed"),
    ("indmoney_us", "pre_run", "mixed"),
    ("india", False, "all_failed"), ("indmoney_us", False, "all_failed"),
    ("india", False, "missing"), ("indmoney_us", False, "missing"),
    ("india", False, "source_only"), ("indmoney_us", False, "source_only"),
    ("india", False, "source_identity"), ("indmoney_us", False, "source_identity"),
])
async def test_partial_revision_persists_own_source_and_never_promotes_failed_workflow(audit_db, monkeypatch, portfolio, retrospective, mode):
    from datetime import datetime, timedelta, timezone
    import json
    from unittest.mock import AsyncMock
    from fastapi import FastAPI, HTTPException
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import func, select
    from app.core.deployment_bridge import DeploymentBridgeMiddleware
    from app.core.recovery import RecoveryMiddleware
    from app.domains.auth import dependencies as auth
    from app.infrastructure.database.session import get_async_db
    from app.domains.api_usage.models import ApiUsageAttemptEvent
    from app.domains.auth.models import ActivityLog
    from app.domains.jobs.models import Job
    from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage, Run
    from app.domains.scorecards import board, csv_imports, csv_scorecard, router as routes, storage, universe
    from app.domains.scorecards.coverage import available

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    from app.domains.scorecards.screener_library import CSV_SCREENER, UPSTOX_SCREENER
    from app.domains.scorecards.screener_parameters import measures, units_for
    from app.domains.scorecards.screener_runs import FINISHED, PENDING
    from app.domains.scorecards.us_rule_screeners import RESOURCE
    from app.domains.scorecards.workflow_screeners import BATCH
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    india = portfolio == "india"
    market = "india" if india else "us"
    source_only = mode in ("source_only", "source_identity")
    broken_identity = mode == "source_identity"
    missing_sync = mode == "source_only"
    now = datetime.now(timezone.utc)
    sync_at = now - timedelta(minutes=4)
    capture_at = now - timedelta(minutes=2)
    model = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(model.__table__.create)
    identity = {"instrument": "NASDAQ:HELD", "symbol": "HELD", "listing_mic": "XNAS",
                "security_id": "SEC:1:HELD", "share_class": "common"}
    new_identity = {**identity, "instrument": "NASDAQ:NEW", "symbol": "NEW", "security_id": "SEC:2:NEW"}
    monkeypatch.setattr(universe, "read_verified_listings", lambda _: {"listings": [] if retrospective or broken_identity else [identity]})
    from app.domains.scorecards import us_official_identity
    proof = {"snapshot_sha256": "c"*64, "observed_at": now.isoformat()}
    replay = AsyncMock(return_value=[
        {"identity": {**identity, "share_class": "HELD"}, "identity_proof": proof},
        {"identity": {**identity, "instrument": "NASDAQ:OUTSIDE", "symbol": "OUTSIDE",
                      "security_id": "SEC:3:OUTSIDE", "share_class": "OUTSIDE"}, "identity_proof": proof}
    ])
    if broken_identity:
        replay.return_value = []
        from app.domains.scorecards import market_archive

        monkeypatch.setattr(market_archive, "read_india_identities", AsyncMock(return_value={}))
    monkeypatch.setattr(us_official_identity, "retrospective_identity_rows", replay)
    pre_run = retrospective == "pre_run"
    prior_proof = {**proof, "observed_at": (sync_at - timedelta(seconds=1)).isoformat()}
    prior_lookup = AsyncMock(return_value=[
        {**row, "identity_proof": prior_proof} for row in replay.return_value
    ] if pre_run else [])
    monkeypatch.setattr(us_official_identity, "pre_run_identity_rows", prior_lookup)
    # No external identity recovery or active broker sync may be reached.
    monkeypatch.setattr(universe, "add_us_input_directory", AsyncMock(side_effect=AssertionError("network identity lookup")))
    from app.domains.scorecards.partial_parameter_handoff import RULES

    enabled = list(RULES) if not india and mode == "mixed" else [csv_scorecard.CARD]
    monkeypatch.setattr(board, "read_board", AsyncMock(return_value={"version": 1, "enabled": enabled}))
    from app.domains.portfolio_events import native_threat

    native_branch = AsyncMock(return_value=None)
    monkeypatch.setattr(native_threat, "enqueue_stage", native_branch)
    venue = "NSE" if india else "NASDAQ"
    columns = [{"name": header} for _, header, _ in measures(market)]
    units = [sorted(units_for(measure, market))[0] for _, _, measure in measures(market)]
    values = [55 if key == "rsi" else 100 for key, _, _ in measures(market)]
    imported = {"reported_listing": f"{venue}:NEW", "as_of": capture_at.isoformat(),
                "line": 2, "values": values, "units": units}
    csv = {"source": "Synthetic verified same-run capture", "columns": columns,
           "uploaded_at": capture_at.isoformat(), "data_as_of": capture_at.isoformat()}
    candidate = {"exchange": venue, "symbol": "NEW", "name": "New equity", "csv": imported,
                 **({"isin": "IN0000000002"} if india else {"identity": new_identity})}
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=7, portfolio=portfolio, sequence=99,
                                      label="Partial #99", status="failed", completed_at=now,
                                      created_at=sync_at - timedelta(minutes=1))
        holdings = ([{"exchange": "NSE", "tradingsymbol": "HELD", "isin": None if broken_identity else "IN0000000001", "quantity": 1,
                      "t1_quantity": 0, "last_price": 100, "average_price": 90}] if india else
                    [{"symbol": "NASDAQ:HELD", "quantity": 1, "market_price": 100,
                      "current_value": 100, "average_price": 90}])
        snapshot = model(user_id=7, snapshot_date=sync_at.date(), captured_at=sync_at, holdings_count=1,
                         holdings=holdings, **({} if india else {"raw_text": "Test snapshot"}))
        db.add_all([parent, snapshot])
        await db.flush()
        db.add(AutoRebalanceWorkflowStage(workflow_id=parent.id, stage="sync", status="failed" if missing_sync else "completed",
               summary_json=({"error": "Sync timeout"} if missing_sync else
                             {"final_inputs": {"snapshot_at": sync_at.isoformat(), "snapshot_id": snapshot.id}} if india else
                             {"portfolio_snapshot_at": sync_at.isoformat(), "portfolio_stock_count": 1}), completed_at=sync_at + timedelta(seconds=1)))
        if missing_sync:
            from app.domains.scorecards import degraded_stage2

            unexpected_snapshot = AsyncMock(side_effect=AssertionError("candidate-only replay must not query any broker snapshot"))
            monkeypatch.setattr(universe, "publication_snapshot", unexpected_snapshot)
            monkeypatch.setattr(degraded_stage2, "publication_snapshot", unexpected_snapshot)
        if india:
            capture_id = 41
            monkeypatch.setattr(csv_imports, "output", AsyncMock(return_value={"rows": [candidate],
                "jobs": [], "csv": csv, "unmatched": []}))
            batch = {"screen_ids": [CSV_SCREENER, UPSTOX_SCREENER],
                     "csv_import": {"id": capture_id, "started_at": (sync_at+timedelta(seconds=1)).isoformat(),
                                     "valid": 1, "unmatched": 0, "data_as_of": capture_at.isoformat()}}
            failed = ActivityLog(user_id=7, resource_id=parent.id, resource_type=UPSTOX_SCREENER,
                                action=FINISHED, details=json.dumps({"status": "failed", "error": "timeout"}))
        else:
            batch = {"screen_ids": ["trend-pullback", "tight-base"], "us_og_rule_capture": True}
            failed = ActivityLog(user_id=7, resource_id=parent.id, resource_type=RESOURCE, action=FINISHED,
                details=json.dumps({"status": "partial", "directory_provenance": {"status": "live", "observed_at": capture_at.isoformat(), "sha256": "a"*64}, "us_rule_queries": {"trend-pullback": "q", "tight-base": "q"},
                    "report": {"scans": {"trend-pullback": {"status": "completed", "total": 1, "rows": [candidate], "csv": csv},
                                          "tight-base": {"status": "failed", "error": "timeout"}}}}))
        if mode not in ("mixed", "source_only", "source_identity"):
            if india:
                batch.pop("csv_import")
                if mode == "all_failed":
                    db.add(ActivityLog(user_id=7, resource_id=parent.id, resource_type=CSV_SCREENER,
                        action=FINISHED, details=json.dumps({"status": "failed", "error": "CSV capture failed"})))
            else:
                data = json.loads(failed.details)
                if mode == "all_failed":
                    data["report"]["scans"]["trend-pullback"] = {"status": "failed", "error": "directory timeout"}
                else:
                    data["report"]["scans"].pop("trend-pullback")
                    data["us_rule_queries"].pop("trend-pullback")
                failed.details = json.dumps(data)
        db.add_all([ActivityLog(user_id=7, resource_id=parent.id, action=BATCH, details=json.dumps(batch)), failed])
        await db.commit()
        source_hash = failed.details
        async def financial_activity():
            return tuple([await db.scalar(select(func.count()).select_from(model))
                          for model in (Job, Run, ApiUsageAttemptEvent)])

        before = await financial_activity()
        with pytest.raises(HTTPException) as foreign:
            await routes.degraded_merge(portfolio, 99, db, SimpleNamespace(id=8))
        assert foreign.value.status_code == 404
        parent.status = "processing"
        with pytest.raises(HTTPException, match="terminal failed or interrupted") as active:
            await routes.degraded_merge(portfolio, 99, db, SimpleNamespace(id=7))
        assert active.value.status_code == 409
        parent.status = "failed"
        parent.completed_at = None
        with pytest.raises(HTTPException, match="terminal failed or interrupted"):
            await routes.degraded_merge(portfolio, 99, db, SimpleNamespace(id=7))
        parent.completed_at = now
        terminal_status = "interrupted" if mode == "missing" else "failed"
        parent.status = terminal_status
        pending = ActivityLog(user_id=7, resource_id=parent.id, resource_type="test", action=PENDING,
                              details=json.dumps({"status": "queued"}))
        db.add(pending)
        await db.flush()
        with pytest.raises(HTTPException, match="active worker receipts"):
            await routes.degraded_merge(portfolio, 99, db, SimpleNamespace(id=7))
        await db.delete(pending)
        await db.flush()
        # Test the real successful persistence path through both deployed
        # middleware layers, not just direct calls to the authenticated handler.
        app = FastAPI()
        app.include_router(routes.router)
        app.add_middleware(RecoveryMiddleware)
        app.add_middleware(DeploymentBridgeMiddleware)
        monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "0")
        monkeypatch.setattr(auth, "is_auth_disabled", lambda: False)

        async def request_session():
            yield db

        app.dependency_overrides[get_async_db] = request_session
        app.dependency_overrides[auth.get_current_user] = lambda: SimpleNamespace(id=7)
        path = f"/runs/scorecards/{portfolio}/workflows/99/degraded-merge"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get(path)).status_code == 405
            other = "indmoney_us" if india else "india"
            assert (await client.post(f"/runs/scorecards/{other}/workflows/99/degraded-merge")).status_code == 404
            monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "1")
            blocked = await client.post(path)
            assert blocked.status_code == 503
            assert blocked.json()["code"] == "DEPLOYMENT_HANDOFF"
            assert blocked.headers["Retry-After"] == "5"
            monkeypatch.setenv("CREDX_DEPLOYMENT_BRIDGE", "0")
            response = await client.post(path)
            assert response.status_code == 200, response.text
            first = response.json()
            response = await client.post(path)
            assert response.status_code == 200, response.text
            second = response.json()
        assert first == second
        assert native_branch.await_count == 2
        assert all(call.args[2].id == first["revision_id"] for call in native_branch.await_args_list)
        assert await financial_activity() == before
        audit_db.dispatch.assert_not_called()
        assert parent.status == terminal_status and failed.details == source_hash
        revision = await storage.lookup(db, 7, portfolio, "revision", first["revision_id"])
        final = await storage.lookup(db, 7, portfolio, "final", first["final_id"])
        assert revision.manifest["snapshot_id"] == (None if source_only else snapshot.id)
        assert revision.manifest["sequence"] == 99
        assert revision.manifest["analysis_only"] and final.row.status == "partial"
        coverage = revision.manifest["stage2_coverage"]
        assert coverage["failed"] == (2 if mode == "all_failed" else 1)
        assert coverage["missing"] == (1 if mode == "missing" else 0)
        assert coverage["successful"] == (1 if mode in ("mixed", "source_only", "source_identity") else 0)
        if mode not in ("mixed", "source_only", "source_identity"):
            assert "Holdings-only" in coverage["reason"]
            assert all(row["count"] is None for row in coverage["sources"].values())
        assert revision.manifest["stage2_coverage"]["snapshot_age_at_sync_seconds"] == (None if source_only else 1)
        admitted = 2 if mode == "mixed" else 1
        if source_only:
            if missing_sync:
                unexpected_snapshot.assert_not_awaited()
            if broken_identity:
                rejected = coverage["rejected_holdings_receipt"]
                assert rejected["snapshot_id"] == snapshot.id and rejected["expected"] == 1
                assert rejected["snapshot_at"] == sync_at.isoformat() and rejected["reason"]
                if not india:
                    identity = rejected["identity_coverage"]
                    assert identity["holdings_expected"] == 1 and identity["holdings_resolved"] == 0
                    assert identity["holdings_unresolved"] == 1
            assert coverage["holdings"] is None and not coverage["holdings_available"]
            assert revision.manifest["snapshot_at"] is None
            assert revision.manifest["funds"]["value"] is None
            assert revision.manifest["holdings_reconciliation"] == "unavailable"
            assert "Candidate-only" in coverage["reason"]
            assert [row["listing"] for row in revision.manifest["stocks"]] == [f"{venue}:NEW"]
            assert all(row["position_status"] == "unknown" and all(row[key] is None for key in ("units", "settled", "value", "weight"))
                       for row in final.result_json["rows"])
        assert revision.manifest["stage2_coverage"]["admitted"] == admitted
        if pre_run:
            prior_lookup.assert_awaited_once()
            assert prior_lookup.await_args.args[1:] == (sync_at, now, {"HELD"})
            receipt = revision.manifest["pre_run_identity"]
            assert receipt["receipts"] == {"NASDAQ:HELD": prior_proof}
            assert receipt["snapshot_at"] == sync_at.isoformat()
            assert final.result_json["stage2_coverage"]["pre_run_identity"] == receipt
            assert "retrospective_identity" not in revision.manifest
            assert all(row["listing"] != "NASDAQ:OUTSIDE" for row in revision.manifest["stocks"])
        elif retrospective:
            replay.assert_awaited_once()
            assert replay.await_args.args[2] == {"HELD"}
            receipt = revision.manifest["retrospective_identity"]
            assert receipt["receipts"] == {"NASDAQ:HELD": proof}
            assert receipt["original_completed_at"] == now.isoformat()
            assert "not original-run evidence or market-cap data" in final.result_json["stage2_coverage"]["reason"]
            assert final.result_json["stage2_coverage"]["retrospective_identity"] == receipt
            assert all(row["listing"] != "NASDAQ:OUTSIDE" for row in revision.manifest["stocks"])
        else:
            if broken_identity and not india:
                assert replay.await_count >= 1
            else:
                replay.assert_not_awaited()
            assert "retrospective_identity" not in revision.manifest
        assert len(final.result_json["rows"]) == admitted
        assert final.result_json["analysis_only"]
        if mode in ("mixed", "source_only", "source_identity"):
            assert any(row["final"] is not None for row in final.result_json["rows"])
        assert all(row["suggested_units"] is None and not row["trade_eligible"]
                   and row["status"] != "Complete" for row in final.result_json["rows"])
        assert await storage.lookup(db, 8, portfolio, "revision", first["revision_id"]) is None
        from app.domains.scorecards import basket_preview, rebalance_identity
        monkeypatch.setattr(rebalance_identity, "verified_dual_venues", AsyncMock(side_effect=AssertionError("partial preview must not query live instruments")))
        preview = await basket_preview.workflow_basket_preview(db, 7, 99, portfolio)
        assert preview["id"] == final.id and preview["analysis_only"]
        assert all(not row["trade_eligible"] and row.get("suggested_units") is None for row in preview["rows"])
        assert await basket_preview.workflow_basket_preview(db, 8, 99, portfolio) is None

        # Real upload against the frozen partial roster: preserve the original
        # failure, CSV revision, four deterministic cards and zero eligibility.
        from fastapi import Response
        from app.domains.scorecards import screener_parameters_routes as parameter_routes
        from test_run_screener_parameters import upload

        owner = SimpleNamespace(id=7)
        requested = await parameter_routes.pending_runs(portfolio, Response(), db, owner)
        assert requested == [{"sequence": 99, "base_revision_id": revision.id}]
        if not india and mode == "mixed":
            from app.domains.scorecards import market_archive, us_market

            schedule = us_market.sessions(universe.utc(parent.created_at), 50)
            quote_history = {day: {"kind": "daily_bar", "as_of": close, "received_at": close,
                                   "url": "https://query1.finance.yahoo.com/v8/finance/chart/HELD",
                                   "basis": "provider-split-adjusted", "feed": "yahoo-venue-chart",
                                   "open": 100 + index, "low": 100 + index, "high": 100 + index,
                                   "close": 100 + index, "volume": 1000}
                             for index, (day, close) in enumerate(schedule.items())}
            vintage = next(reversed(schedule.values()))
            for candle in quote_history.values():
                candle["received_at"] = vintage
            saved_bars = AsyncMock(return_value={"NASDAQ:HELD": [quote_history]})
            monkeypatch.setattr(market_archive, "read_us_coherent_captures", saved_bars)
            monkeypatch.setattr(market_archive, "read_bars", AsyncMock(return_value={}))
            view = await parameter_routes.read_run(portfolio, Response(), 99, db, owner)
            assert view["saved_recovery"] == {"available": True}
            replay = await parameter_routes.recover_saved_run(portfolio, 99, None, Response(), db, owner)
            saved_bars.assert_awaited_once()
            assert "NASDAQ:HELD" in saved_bars.await_args.args[1]
            assert replay["saved_recovery"]["status"] == "completed", replay
            assert replay["revision_id"] != revision.id
            scored = await storage.latest_final(db, 7, portfolio, 99)
            assert scored.row.status == "partial" and len(scored.result_json["attempts"]) == 4
            assert all(row["action"] is None and not row["trade_eligible"] for row in scored.result_json["rows"])
            replayed = await storage.lookup(db, 7, portfolio, "revision", replay["revision_id"])
            recovered = replayed.manifest["run_parameters"]["rows"]["NASDAQ:HELD"]
            from app.domains.scorecards.run_parameter_coverage import missing_keys
            assert not missing_keys(recovered)
            assert not replayed.manifest["run_parameters"].get("csv")
            again = await parameter_routes.recover_saved_run(portfolio, 99, None, Response(), db, owner)
            assert again["revision_id"] == replay["revision_id"]
        captured = datetime.now(timezone.utc)
        timestamp = captured.isoformat()
        archive_test = india and mode == "mixed"
        available_listings = {"NSE:NEW"}
        if archive_test:
            from app.domains.bottom_fishing import archive_readiness
            from app.domains.scorecards import og_advice_sources

            dates = [(captured.date() - timedelta(days=51 - i)).isoformat() for i in range(50)]
            bars = [(day, (100 + i, 102 + i, 99 + i, 101 + i, 1000))
                    for i, day in enumerate(dates)]
            archived = {"bars": bars, "session": dates[-1], "source": "https://www.nseindia.com/verified-archive",
                        "decision_at": (captured - timedelta(days=2)).isoformat(), "received_at": timestamp}

            async def read_archive(db, market, identities, cutoff, known_at, *, gaps, allowed_feeds, **kwargs):
                assert market == "india" and cutoff == captured and known_at >= cutoff
                assert allowed_feeds == {"nse-bhavcopy", "bse-bhavcopy"}
                gaps.update(dict.fromkeys(identities.keys() - available_listings, "bars"))
                return {listing: archived for listing in identities.keys() & available_listings}

            monkeypatch.setattr(archive_readiness, "archive_scope", AsyncMock(return_value=({}, None, None, None)))
            monkeypatch.setattr(og_advice_sources, "archived_windows", read_archive)

        def csv_line(stock):
            exchange, symbol = stock["listing"].split(":", 1)
            identity = [symbol, exchange] if not india else [symbol, ""] if exchange == "NSE" else ["", symbol]
            cells = [str(value) if archive_test and key not in ("dma 50", "rsi") else ""
                     for value, (key, _, _) in zip(values, measures(market), strict=True)]
            return [stock["name"], *identity, timestamp, *cells]
        lines = [csv_line(stock) for stock in revision.manifest["stocks"]]
        body = upload(revision.id, market, lines)
        wrong_base = upload(revision.id + 100000, market, lines)
        with pytest.raises(HTTPException, match="merged Stage 2 inputs changed"):
            await parameter_routes.publish_run(portfolio, 99, wrong_base, Response(), db, owner)
        stale_lines = [[*line[:3], (now - timedelta(days=2)).isoformat(), *line[4:]] for line in lines]
        with pytest.raises(HTTPException) as stale:
            await parameter_routes.publish_run(portfolio, 99, upload(revision.id, market, stale_lines), Response(), db, owner)
        assert stale.value.status_code == 422
        saved = await parameter_routes.publish_run(portfolio, 99, body, Response(), db, owner)
        assert saved["base_revision_id"] == revision.id and saved["revision_id"] != revision.id
        assert saved["analysis_only"] and saved["upload"]["records"] == admitted
        assert saved["input_readiness"]["rule_recovery"]["saved"] == 4
        repeated = await parameter_routes.publish_run(portfolio, 99, body, Response(), db, owner)
        assert repeated["revision_id"] == saved["revision_id"]
        assert not await parameter_routes.pending_runs(portfolio, Response(), db, owner)
        enriched_final = await storage.latest_final(db, 7, portfolio, 99)
        assert enriched_final.data["revision_id"] == saved["revision_id"]
        published = (await available(db, 7, portfolio, 99))["final_summary"]
        assert published["id"] == enriched_final.id and published["analysis_only"] is True
        assert published["published_at"] == universe.utc(enriched_final.row.created_at).isoformat()
        assert set(enriched_final.result_json["attempts"]) == set(RULES)
        assert enriched_final.result_json["analysis_only"] and enriched_final.row.status == "partial"
        assert all(not row["trade_eligible"] and row["suggested_units"] is None for row in enriched_final.result_json["rows"])
        if archive_test:
            from app.domains.runs.router import verify_saved_india_score
            from app.domains.scorecards.india_run_technicals import POSITIONS

            before_replay = await verify_saved_india_score(99, db, owner, portfolio)
            assert before_replay["verified"] is False and "analysis_only_replay" not in before_replay
            readiness = saved["input_readiness"]["coverage"]
            assert readiness["ready"] == 1
            assert [(row["listing"], row["missing"]) for row in readiness["unavailable"]] == [
                ("NSE:HELD", ["DMA 50 (INR)", "RSI (14)"]),
            ]
            assert "completed-session history" in readiness["unavailable"][0]["reason"]
            view = await parameter_routes.read_run(portfolio, Response(), 99, db, owner)
            assert view["saved_recovery"] == {"available": True}
            unchanged = await parameter_routes.recover_saved_run(portfolio, 99, None, Response(), db, owner)
            assert unchanged["revision_id"] == saved["revision_id"]
            assert unchanged["saved_recovery"]["status"] == "unchanged"
            db.add(AutoRebalanceWorkflow(user_id=7, portfolio=portfolio, sequence=100, label="Newer run"))
            await db.commit()
            historical = await parameter_routes.read_run(portfolio, Response(), 99, db, owner)
            assert historical["saved_recovery"] == {"available": True}
            available_listings.add("NSE:HELD")
            repaired = await parameter_routes.recover_saved_run(portfolio, 99, None, Response(), db, owner)
            assert repaired["analysis_only"] and repaired["revision_id"] != saved["revision_id"]
            assert repaired["upload"]["recovered_from"] == saved["revision_id"]
            assert repaired["input_readiness"]["coverage"] == {"expected": 2, "ready": 2, "unavailable": []}
            corrected = await storage.lookup(db, 7, portfolio, "revision", repaired["revision_id"])
            inputs = corrected.manifest["run_parameters"]["rows"]["NSE:HELD"]
            assert inputs["values"][POSITIONS["current price"]] == 100
            assert inputs["values"][POSITIONS["dma 50"]] == 125.5
            assert inputs["values"][POSITIONS["rsi"]] == 100
            original = await storage.lookup(db, 7, portfolio, "revision", saved["revision_id"])
            assert original.manifest["run_parameters"]["rows"]["NSE:HELD"]["values"][POSITIONS["rsi"]] is None
            rechecked_final = await storage.latest_final(db, 7, portfolio, 99)
            assert repaired["saved_recovery"]["final_id"] == rechecked_final.id
            assert rechecked_final.row.status == "partial" and rechecked_final.result_json["analysis_only"]
            assert all(row["action"] is None and row["suggested_units"] is None and not row["trade_eligible"]
                       for row in rechecked_final.result_json["rows"])
            for card, attempt_id in rechecked_final.result_json["attempts"].items():
                attempt = await storage.lookup(db, 7, portfolio, "attempt", attempt_id)
                assert attempt.data["recovered_from"] == enriched_final.result_json["attempts"][card]
                assert attempt.result_json["scored"] == 2 and attempt.result_json["jobs"] == 0
                assert all(row["coverage"] == "Provisional" for row in attempt.result_json["rows"])
            verified = await verify_saved_india_score(99, db, owner, portfolio)
            assert verified["verified"] is False
            assert verified["analysis_only_replay"] == {
                "final_id": rechecked_final.id, "revision_id": corrected.id,
                "prior_revision_id": original.id, "attempts": rechecked_final.result_json["attempts"],
                "listings": 2,
            }
            with pytest.raises(HTTPException) as wrong_owner:
                await verify_saved_india_score(99, db, SimpleNamespace(id=8), portfolio)
            assert wrong_owner.value.status_code == 404
            prior_summary = rechecked_final.data
            changed_rows = [{**rechecked_final.result_json["rows"][0], "final": -1},
                            *rechecked_final.result_json["rows"][1:]]
            rechecked_final.row.summary_json = {
                **prior_summary, "result": {**rechecked_final.result_json, "rows": changed_rows},
            }
            rejected = await verify_saved_india_score(99, db, owner, portfolio)
            assert "analysis_only_replay" not in rejected
            rechecked_final.row.summary_json = prior_summary
            reread = await parameter_routes.read_run(portfolio, Response(), 99, db, owner)
            assert "saved_recovery" not in reread
            retry = await parameter_routes.recover_saved_run(portfolio, 99, None, Response(), db, owner)
            assert retry["revision_id"] == repaired["revision_id"]
            assert await storage.latest_final(db, 7, portfolio, 100) is None

        assert parent.status == terminal_status and failed.details == source_hash
        assert await financial_activity() == before
        audit_db.dispatch.assert_not_called()
        # A later run still prevents a fresh upload to an older run.
        if not archive_test:
            db.add(AutoRebalanceWorkflow(user_id=7, portfolio=portfolio, sequence=100, label="Newer run"))
            await db.commit()
        with pytest.raises(HTTPException) as superseded:
            await parameter_routes.publish_run(portfolio, 99, body, Response(), db, owner)
        assert superseded.value.status_code == 409



@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_partial_recovery_never_admits_paid_threats_via_scheduler_or_direct_service(monkeypatch, portfolio):
    from fastapi import HTTPException
    from unittest.mock import AsyncMock
    from app.domains.portfolio_trades import anti_churning_risk as risk
    from app.domains.scorecards import threat_workflow
    final = SimpleNamespace(id=42, result_json={"analysis_only": True})
    revision = SimpleNamespace(manifest={"analysis_only": True})
    monkeypatch.setattr(risk, "enabled_for", AsyncMock(return_value=True))
    monkeypatch.setattr(risk.storage, "lookup", AsyncMock(return_value=final))
    monkeypatch.setattr(risk.storage, "latest_final", AsyncMock(return_value=final))
    user = SimpleNamespace(id=5)
    assert (await risk.settings(None, 5, portfolio, 42))["status"] == "admission_blocked"
    for call in (risk.risk_preflight(None, 5, portfolio, final), risk.enqueue(None, user, portfolio, 42),
                 risk.configure(None, user, portfolio, 42, True), threat_workflow.admit(None, user, portfolio, revision, None, risk_only=True)):
        with pytest.raises(HTTPException, match="ANALYSIS-ONLY") as err:
            await call
        assert err.value.status_code == 409


@pytest.mark.parametrize("market", ["india", "us"])
def test_terminal_replay_holds_only_distinguishes_missing_failed_and_zero(market):
    selected = ["one", "two"]
    states = {"one": source("failed", count=12)}
    receipt = classify(selected, states, terminal_replay=True, verified_holdings=1)
    assert receipt["one"]["count"] is None
    assert receipt["two"] == {"id": None, "status": "missing", "count": None,
                               "error": "No saved same-run screener receipt"}
    assert states["one"]["count"] == 12
    with pytest.raises(ValueError, match="no verified holdings"):
        classify(selected, states, terminal_replay=True, verified_holdings=0)
    with pytest.raises(ValueError, match="terminal same-run"):
        classify(selected, {**states, "two": source("running")}, terminal_replay=True, verified_holdings=1)
    with pytest.raises(ValueError, match="Duplicate"):
        classify(["one", "one"], states, terminal_replay=True, verified_holdings=1)
    with pytest.raises(ValueError, match="standard verified merge"):
        classify(selected, {"one": source("completed"), "two": source("completed")},
                 terminal_replay=True, verified_holdings=1)
    zero = classify(selected, {"one": source("completed", count=0)}, terminal_replay=True)
    assert zero["one"]["count"] == 0 and zero["two"]["count"] is None
    from app.domains.runs.log_safety import partial_source_receipts, severity
    logs = partial_source_receipts({"analysis_only": True, "stage2_coverage": {"sources": receipt}})
    assert logs[1]["status"] == "missing" and logs[1]["error_code"] == "stage2_source_missing"
    assert severity("merge.source_outcome", logs[1]) == "error"


@pytest.mark.parametrize("market", ["india", "us"])
def test_candidate_only_never_treats_missing_holdings_as_successful_zero(market):
    with pytest.raises(ValueError, match="no verified holdings"):
        classify(["one"], {"one": source("failed")}, terminal_replay=True, holdings_unavailable=True)
    receipts = classify(["one"], {"one": source("completed")}, terminal_replay=True, holdings_unavailable=True)
    assert receipts["one"]["status"] == "completed"
    assert receipts["one"]["count"] == 4
    with pytest.raises(ValueError, match="standard verified merge"):
        classify(["one"], {"one": source("completed")}, terminal_replay=True)


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_strict_complete_merge_checks_frozen_sources_and_latest_run(audit_db, monkeypatch, portfolio):
    from datetime import datetime, timezone
    import json
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.domains.auth.models import ActivityLog
    from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowStage
    from app.domains.scorecards import workflow_merge_admission as admission
    from app.domains.scorecards.workflow_screeners import BATCH

    now = datetime.now(timezone.utc)
    async with audit_db.sessions() as db:
        parent = AutoRebalanceWorkflow(user_id=7, portfolio=portfolio, sequence=99, label="Strict run", status="running")
        db.add(parent)
        await db.flush()
        db.add_all([
            ActivityLog(user_id=7, resource_id=parent.id, action=BATCH, details=json.dumps({"screen_ids": ["one", "two", "three"]})),
            AutoRebalanceWorkflowStage(workflow_id=parent.id, stage="swing", status="skipped"),
        ])
        await db.commit()
        monkeypatch.setattr(admission, "exact_sync_receipt", AsyncMock(return_value=(now, 1, now)))
        monkeypatch.setattr(admission, "swing_receipt", AsyncMock(return_value=(None, [], None)))
        completed = {name: source("completed", id=index+1, count=0)
                     for index, name in enumerate(["one", "two", "three"])}
        outputs = AsyncMock(return_value=completed)
        monkeypatch.setattr(admission, "outputs", outputs)
        body = SimpleNamespace(workflow_swing_id=None, swing_job_ids=[], captured_at=now)
        assert await admission.verify_inputs(db, 7, parent, body) == (now, 1, completed)
        listing = "NSE:HELD" if portfolio == "india" else "NASDAQ:HELD"
        manifest = {"snapshot_at": now.isoformat(), "stocks": [
            {"listing": listing, "origin": "holding", "units": 1, "settled": 1}],
            "run_parameters": {"eligible": 1}}
        admission.validate_manifest(manifest, now, 1)
        with pytest.raises(HTTPException) as no_roster:
            admission.validate_manifest({**manifest, "stocks": []}, now, 1)
        assert no_roster.value.status_code == 409
        outputs.return_value = {**completed, "two": source("failed", id=2)}
        with pytest.raises(HTTPException, match="two: timeout"):
            await admission.verify_inputs(db, 7, parent, body)
        outputs.return_value = completed
        db.add(AutoRebalanceWorkflow(user_id=7, portfolio=portfolio, sequence=100, label="Superseding run"))
        await db.commit()
        with pytest.raises(HTTPException, match="superseded"):
            await admission.verify_inputs(db, 7, parent, body)


@pytest.mark.anyio
async def test_automatic_merge_sweep_keeps_recovery_containment(audit_db, monkeypatch):
    from app.domains.scorecards import automatic_partial_merge as auto
    from unittest.mock import AsyncMock

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    consume = AsyncMock(side_effect=AssertionError("no recovery-mode normal scheduler dispatch"))
    monkeypatch.setattr(auto, "consume", consume)
    await auto.sweep(audit_db.sessions)
    consume.assert_not_called()


@pytest.mark.anyio
async def test_partial_wakeup_retries_exact_pending_receipt_without_duplicates(audit_db, monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from sqlalchemy import select
    from app.domains.auth.models import ActivityLog
    from app.domains.mails import scorecard_wakeup, service, tasks
    from app.domains.mails.completion_events import RESOURCE, PENDING_ACTION
    from app.domains.scorecards import partial_parameter_handoff as partial, screener_parameters_routes as routes

    base = SimpleNamespace(id=202)
    parent = SimpleNamespace(id=7001)
    owner = SimpleNamespace(id=7)
    receipt = SimpleNamespace(id=203)
    monkeypatch.setattr(routes, "latest_for_source", AsyncMock(return_value=base))
    monkeypatch.setattr(scorecard_wakeup, "recipient", lambda _: "relay@example.test")
    monkeypatch.setattr(service, "get_mail_preferences_from_session", lambda *args: {scorecard_wakeup.PREFERENCE: True})
    dispatch = Mock(side_effect=RuntimeError("isolated transport unavailable"))
    monkeypatch.setattr(tasks.deliver_scorecard_wakeup, "delay", dispatch)

    async with audit_db.sessions() as db:
        await partial.queue_wakeup(db, owner, parent, base, receipt)
        await db.commit()
        events = list(await db.scalars(select(ActivityLog).where(ActivityLog.resource_type == RESOURCE)))
        assert len(events) == 1 and events[0].action == PENDING_ACTION
        event_id = events[0].id
        dispatch.assert_called_once_with(event_id)
        dispatch.side_effect = None
        await partial.queue_wakeup(db, owner, parent, base, receipt)
        await partial.queue_wakeup(db, owner, parent, base, receipt)
        await db.commit()
        assert dispatch.call_count == 2
        assert dispatch.call_args.args == (event_id,)
        events = list(await db.scalars(select(ActivityLog).where(ActivityLog.resource_type == RESOURCE)))
        assert len(events) == 1 and events[0].id == event_id
        events[0].action = "completion.processed"
        await db.commit()
        await partial.queue_wakeup(db, owner, parent, base, receipt)
        await db.commit()
        assert dispatch.call_count == 2
