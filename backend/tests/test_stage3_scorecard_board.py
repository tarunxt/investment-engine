from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.domains.scorecards import board, custom, router, storage
from app.domains.scorecards.final import SCORECARD_MEAN, calculate_final, policy
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

KEY = "custom-" + "a" * 32
DEFINITION = dict(id=KEY, name="Liquidity", summary="Liquidity score", sources=["listings"],
                  inputs="Use the frozen listing.", prompt="Evaluate the price evidence.",
                  columns=["Listing","Score /100","Rationale"], target={"provider":"test","model":"model"})


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ("india", "indmoney_us"))
async def test_rule_scorecards_explain_saved_missing_inputs_without_rewriting_results(audit_db, portfolio, monkeypatch):
    from app.domains.scorecards import csv_scorecard, rebalance_identity, screener_parameters

    market = "india" if portfolio == "india" else "us"
    verified, blank = ("NSE:TMCV", "NSE:TATAMOTORS") if market == "india" else ("NASDAQ:AAPL", "NASDAQ:MSFT")
    names = {verified: "Tata Motors Limited" if market == "india" else "Apple Inc",
             blank: "Tata Motors" if market == "india" else "Microsoft Corp"}
    stamp = "2026-12-14T09:21:10+00:00"
    measures = screener_parameters.measures(market)
    cells = [(100, "number") if key == "current price" else (None, None) for key, _, _ in measures]
    manifest = {"market": market, "sequence": 42, "as_of": stamp, "stocks": [
        {"listing": key, "exchange": key.split(":")[0], "name": names[key], "origin": "contender",
         "sources": [91], "screener_runs": ["swing:12"]}
        for key in (verified, blank)
    ], "screener_runs": {}, "run_parameters": {"sources": {"swing": "Swing Scan"},
        "csv": {"source": "Run parameters CSV"}, "rows": {
            verified: screener_parameters.receipt(2, stamp, verified, cells),
            blank: screener_parameters.receipt(3, stamp, blank, [(None, None)] * len(measures)),
        }}}
    directory = AsyncMock(return_value={
        "NSE:TMCV": {"isin": "INE1TAE01010", "series": "EQ", "name": "Tata Motors Limited"},
        "NSE:TMPV": {"isin": "INE155A01022", "series": "EQ", "name": "Tata Motors Passenger Vehicles Limited"},
    })
    monkeypatch.setattr(rebalance_identity, "india_swing_directory", directory)
    card = csv_scorecard.CARD
    weights = {key: weight for key, _, weight in csv_scorecard.factors_for(card)}
    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        source = await storage.append(db, workflow.id, "revision", "archived", {"manifest": manifest, "digest": "fixture"})
        rows = csv_scorecard.calculate(manifest, weights)
        assert [(row["listing"], row["coverage"]) for row in rows] == [(verified, "Complete"), (blank, "Unassessed")]
        attempt = await storage.append(db, workflow.id, "attempt", "archived", {"card": card, "result": {
            "status": "partial", "rows": rows, "weights": weights, "scored": 1,
        }}, revision_id=source.id)
        attempt.row.status = "partial"
        await db.commit()
        user = SimpleNamespace(id=7)
        result = await router.attempt_result(portfolio, attempt.id, db, user, review_swing=True)
        assert result["status"] == "partial" and blank in result["error"] and blank in result["rows"][-1]["reason"]
        shown = await board.present(db, user.id, {"version": 0, "enabled": [card], "weights": {card: 100}, "custom": []},
                                    portfolio=portfolio)
        assert shown["latest"][card]["error"] == result["error"]
        if portfolio == "india":
            review = result["swing_listing_review"]
            assert (review["complete"], review["provisional"], review["unassessed"]) == (1, 0, 0)
            assert review["excluded"] == [{"listing": blank, "reason": rebalance_identity.AMBIGUOUS_TATA}]
            directory.assert_awaited_once()
        else:
            assert "swing_listing_review" not in result
            directory.assert_not_awaited()
        assert attempt.row.status == "partial" and attempt.result_json["rows"] == rows and "error" not in attempt.result_json


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ("india", "indmoney_us"))
@pytest.mark.parametrize("verified", (True, False))
async def test_tight_base_empty_scorecard_completion_requires_verified_chart_coverage(audit_db, portfolio, verified):
    from app.domains.scorecards import csv_scorecard, csv_scorecard_runs
    from app.domains.scorecards.og_chart_advice import TIGHT_BASE_CHANNEL_POLICY
    from app.domains.runs.models import AutoRebalanceWorkflow

    card = csv_scorecard.CHANNEL_CARD
    owner = SimpleNamespace(id=7)
    async with audit_db.sessions() as db:
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        workflow.portfolio = portfolio
        settings = await board.read_board(db, owner.id, portfolio)
        if card not in settings["enabled"]:
            settings = await board.save_board(db, owner.id, board.BoardChange(
                version=settings["version"], add=card, weights={**settings["weights"], card: 0}), portfolio=portfolio)
        revision = await storage.append(db, workflow.id, "revision", "tight-base", {"manifest": {
            "market": "india" if portfolio == "india" else "us", "stocks": [],
            "screener_runs": {"tight-base:5": {"tight_base_policy": TIGHT_BASE_CHANNEL_POLICY,
                                                 "verified_empty": verified}},
        }})
        launched = await csv_scorecard_runs.start(db, owner, revision.id,
            SimpleNamespace(sequence=42, board_version=settings["version"]), portfolio=portfolio, card=card)
        saved = await storage.lookup(db, owner.id, portfolio, "attempt", launched["id"])
        assert saved.result_json["scored"] == 0
        assert saved.result_json.get("no_matches", False) is verified
        assert ("error" not in saved.result_json) is verified
        shown = (await board.present(db, owner.id, settings, portfolio=portfolio))["latest"][card]
        assert shown["status"] == ("completed" if verified else "unassessed")
        if verified:
            assert shown["quality"] == "Complete · zero qualifying listings"


@pytest.mark.anyio
async def test_legacy_bottom_no_setup_is_presented_as_assessed_without_rewriting(audit_db):
    async with audit_db.sessions() as db:
        saved_rows = [{"listing":"NSE:A", "score":None, "coverage":"Unassessed",
                       "setup_state":"no_setup", "output":{"Reason":"No qualifying support setup"}}]
        attempt = await storage.append(db,7001,"attempt","bottom",{"card":"bottom",
            "result":{"rows":saved_rows,"status":"unassessed","error":"No qualifying support setup (1 listings)"}})
        attempt.row.status = "unassessed"
        await db.commit()
        shown = await board.present(db,7,{"version":0,"enabled":["bottom"],"weights":{"bottom":100},"custom":[]})
        entry = shown["latest"]["bottom"]
        assert entry["status"] == "completed" and entry["assessed"] == 1
        assert entry["expected"] == entry["returned"] == 1
        assert entry["quality"] == "0 scored · 1 no setup · 0 unassessed" and "error" not in entry
        assert attempt.row.status == "unassessed" and attempt.result_json["rows"] == saved_rows


@pytest.mark.anyio
async def test_legacy_bottom_board_counts_reconcile_against_frozen_inputs(audit_db):
    async with audit_db.sessions() as db:
        revision = await storage.append(db, 7001, "revision", "bottom-intake", {"manifest": {
            "stocks":[{"listing":f"NSE:{symbol}"} for symbol in ("A", "B", "C")],
            "unresolved":[{"exchange":"NSE", "symbol":"D", "origin":"holding", "reason":"Ambiguous listing"}],
        }})
        saved_rows = [{"listing":"NSE:A", "score":0, "setup_state":"scored"},
                      {"listing":"NSE:B", "score":None, "setup_state":"no_setup"},
                      {"listing":"NSE:EXTRA", "score":90}]
        attempt = await storage.append(db, 7001, "attempt", "bottom-intake", {"card":"bottom",
            "result":{"rows":saved_rows, "status":"completed"}}, revision_id=revision.id)
        attempt.row.status = "completed"
        await db.commit()
        shown = await board.present(db, 7, {"version":0, "enabled":["bottom"], "weights":{"bottom":100}, "custom":[]})
        entry = shown["latest"]["bottom"]
        assert (entry["expected"], entry["returned"], entry["assessed"]) == (4, 4, 2)
        assert entry["status"] == "partial" and entry["quality"] == "1 scored · 1 no setup · 2 unassessed"
        assert "Ambiguous listing (1 listings)" in entry["error"]
        assert attempt.row.status == "completed" and attempt.result_json["rows"] == saved_rows


@pytest.mark.anyio
async def test_migrate_install_save_and_isolate(audit_db):
    async with audit_db.sessions() as db:
        old = {"rebalance":55.25, "technical":30, "threats":9.75, "pairwise":5}
        await storage.append(db, 7001, "final", "old", {"result":{"policy":{"weights":old}}})
        await db.commit()
        assert (await board.read_board(db,7))["weights"] == old
        initial = await board.read_board(db, 8)
        assert set(initial["enabled"]) == {*board.CARDS, "bottom"}
        assert initial["investor_profile"] == board.DEFAULT_PROFILE
        request = board.BoardChange(version=0, add=KEY, definition=DEFINITION,
                                   weights={**dict.fromkeys(initial["enabled"], 0), "technical":65.25, KEY:34.75})
        saved = await board.save_board(db,8,request)
        assert saved["enabled"] == [*initial["enabled"], KEY]
        assert saved["custom"] == [DEFINITION]
        with pytest.raises(HTTPException,match="board changed"):
            await board.save_board(db,8,request)
        assert await board.read_board(db,8) == saved
        assert (await board.read_board(db,7))["custom"] == []
        assert (await board.read_board(db,8,"indmoney_us"))["custom"] == []
        assert (await board.present(db,8,saved))["latest"] == {}
        with pytest.raises(HTTPException,match="every enabled"):
            await board.save_board(db,8,board.BoardChange(version=saved["version"],weights={"threats":100}))
    with pytest.raises(ValidationError):
        board.BoardChange(version=0,add="pairwise",weights={"pairwise":99.99})


@pytest.mark.anyio
async def test_custom_workflow_dispatch_pin_result_and_allocate(audit_db,monkeypatch):
    owner=SimpleNamespace(id=7)
    stock={"listing":"NSE:A","units":1,"settled":1,"price":60}
    manifest={"market":"india","as_of":"2026-01-02T10:00:00Z","stocks":[stock],"evidence":[]}
    async with audit_db.sessions() as db:
        initial = await board.read_board(db, 7)
        current=await board.save_board(db,7,board.BoardChange(version=0,add=KEY,definition=DEFINITION,
            weights={**dict.fromkeys(initial["enabled"], 0), KEY:100}))
        rev=await storage.append(db,7001,"revision","source",{"manifest":manifest,"digest":"hash"})
        mock=AsyncMock(return_value=SimpleNamespace(id=54))
        monkeypatch.setattr(custom.CreateRunUseCase,"execute",mock)
        monkeypatch.setattr(router,"_get_redis",lambda:AsyncMock())
        launch=custom.Launch(sequence=42,board_version=current["version"])
        started=await custom.start(db,owner,rev.id,KEY,launch)
        command=mock.await_args.args[0]
        assert command.scorecard_batches[0]["scorecard_batch"]["custom_columns"] == DEFINITION["columns"]
        assert command.auto_rebalance_sequence==42 and command.user_id==7 and command.auto_rebalance_portfolio=="india"
        assert 'Evaluate the price evidence.' in command.prompt and 'NSE:A' in command.prompt and '"positions"' not in command.prompt
        doc=await storage.lookup(db,7,"india","attempt",started["id"])
        assert doc.data["settings"]["definition"]==DEFINITION
        assert (await custom.start(db,owner,rev.id,KEY,launch))["id"]==started["id"]
        mock.assert_awaited_once()
        job=SimpleNamespace(id=71,status="completed",response="| Listing | Score /100 | Rationale |\n|---|---|---|\n| NSE:A | 70 | Supported |")
        monkeypatch.setattr(router,"observations",AsyncMock(return_value=[(job,0,["NSE:A"],[],None)]))
        output=await router.attempt_result("india",doc.id,db,owner)
        assert output["rows"][0]["score"]==70 and output["rows"][0]["output"]["Rationale"]=="Supported"
        weights={**dict.fromkeys(current["enabled"],0),KEY:100}
        final=await router.finalize("india",rev.id,router.Finalize(sequence=42,weights=weights,attempts={KEY:doc.id}),db,owner)
        assert final["rows"][0]["final"]==70 and final["rows"][0]["contributions"][KEY]==20
        assert final["attempts"]=={KEY:doc.id}
        shown=await board.present(db,7,current)
        assert shown["latest"][KEY]["id"]==doc.id
        assert (await router.saved_policy("india",db,owner))["weights"]==weights


def test_incomplete_custom_evidence_and_methodologies():
    stocks=[{"listing":"NSE:A","settled":1,"units":1},{"listing":"NSE:B","settled":0,"units":0}]
    manifest={"stocks":stocks}
    rows="| Listing | Score /100 | Rationale |\n|---|---|---|\n| NSE:A | 0 | Observed |\n| NSE:B | 90 | One |\n| NSE:B | 95 | Two |"
    projected=custom.project(DEFINITION,manifest,[(SimpleNamespace(id=2,status="completed",response=rows),0,["NSE:A","NSE:B"],[],None)])
    assert [r["score"] for r in projected["rows"]]==[0,None] and projected["errors"]
    weights={**dict.fromkeys(board.CARDS,0),"rebalance":50,KEY:50}
    outputs={"rebalance":{"rows":[{"listing":s["listing"],"score":80,"coverage":"Complete"} for s in stocks]},KEY:projected}
    final=calculate_final(manifest,outputs,policy(weights,{},custom_cards=[KEY]))
    assert [(r["final"],r["available_weight"],r["status"]) for r in final]==[(40,100,"Complete"),(80,50,"Provisional")]
    for key in board.CARDS:
        method=board.methodology(key)
        assert method["inputs"] and method["prompt"] and method["columns"]
        assert "[INDEPENDENT_SCORECARD" not in method["prompt"]


@pytest.mark.anyio
@pytest.mark.parametrize("aggregation", [None, SCORECARD_MEAN])
async def test_final_reports_numeric_contributors_for_the_saved_aggregation(audit_db, aggregation):
    from app.domains.scorecards import coverage
    owner = SimpleNamespace(id=7)
    stocks = [{"listing":"NSE:A","settled":0,"units":0}, {"listing":"NSE:B","settled":0,"units":0}]
    manifest = {"stocks": stocks, **({"strategy": "og"} if aggregation == SCORECARD_MEAN else {})}
    async with audit_db.sessions() as db:
        rev = await storage.append(db,7001,"revision","weights",{"digest":"weights","manifest":manifest})
        attempts = {}
        for card, values in {"rebalance":[None,None], "technical":[60,70], "threats":[0,None], "pairwise":[99,99]}.items():
            result = {"status":"completed","rows":[{"listing":s["listing"],"score":v,"coverage":"Complete" if v is not None else "Unassessed"} for s,v in zip(stocks,values)]}
            attempt = await storage.append(db,7001,"attempt",card,{"card":card,"result":result},revision_id=rev.id)
            attempts[card] = attempt.id
        final = await router.finalize("india",rev.id,router.Finalize(sequence=42,attempts=attempts,
            weights={"rebalance":50,"technical":25,"threats":25,"pairwise":0}),db,owner)
        listing = {r["listing"]:r for r in final["rows"]}
        if aggregation == SCORECARD_MEAN:
            assert listing["NSE:A"]["final"] == 53 and listing["NSE:B"]["final"] == 84.5
        else:
            assert listing["NSE:A"]["final"] == 30 and listing["NSE:A"]["available_weight"] == 50
            assert listing["NSE:B"]["final"] == 70 and listing["NSE:B"]["available_weight"] == 25
            assert all(r["status"]=="Provisional" and not r["trade_eligible"] for r in listing.values())
        # No Pairwise packet is needed to compute the frozen final provenance.
        from sqlalchemy import select
        from app.domains.scorecards.coverage import Stage, Workflow
        def scoped(*columns):
            return select(*columns).select_from(Stage).join(Workflow).where(Workflow.id==7001)
        _,summary = await coverage.rebalance_summary(db,scoped,rev.id,False,7,"india")
        expected = {"technical":{"output_id":attempts["technical"],"listings":2},
                    "threats":{"output_id":attempts["threats"],"listings":1}}
        if aggregation == SCORECARD_MEAN:
            expected["pairwise"] = {"output_id": attempts["pairwise"], "listings": 2}
        assert summary["contributors"] == expected
        assert "tight_base_chart" not in summary


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ("india", "indmoney_us"))
async def test_final_chart_evidence_uses_the_selected_attempt_without_inferred_qualification(audit_db, portfolio):
    from app.domains.scorecards.coverage import available
    from app.domains.scorecards.csv_scorecard_themes import CHANNEL_CARD

    async with audit_db.sessions() as db:
        workflow = await db.get(storage.Workflow, 7001)
        workflow.portfolio = portfolio
        rev = await storage.append(db, workflow.id, "revision", "chart-evidence", {
            "manifest": {"stocks": [{}, {}, {}]}, "digest": "fixture",
        })
        scores = [
            {"score": 80, "channel_verified": True},
            {"score": 70, "channel_verified": False},
            {"score": 60},
        ]
        selected = await storage.append(db, workflow.id, "attempt", "selected-tight-base", {
            "card": CHANNEL_CARD, "result": {"rows": scores},
        }, revision_id=rev.id)
        newer = await storage.append(db, workflow.id, "attempt", "newer-tight-base", {
            "card": CHANNEL_CARD, "result": {"rows": [{"score": 90, "channel_verified": True}]},
        }, revision_id=rev.id)
        frozen = await storage.append(db, workflow.id, "final", "frozen-final", {"result": {
            "attempts": {CHANNEL_CARD: selected.id}, "policy": {"weights": {CHANNEL_CARD: 100}},
            "rows": [{"status": "Complete", "final": row["score"], "scores": {CHANNEL_CARD: row["score"]}}
                     for row in scores],
        }}, revision_id=rev.id)
        await db.commit()
        summary = (await available(db, 7, portfolio, workflow.sequence))["final_summary"]
        assert (summary["scored"], summary["complete"]) == (3, 3)
        assert summary["contributors"][CHANNEL_CARD] == {"output_id": selected.id, "listings": 3}
        assert summary["tight_base_chart"] == {"verified": 1, "csv_only": 1, "unknown": 1}

        await storage.append(db, workflow.id, "final", "later-final", {"result": {
            "attempts": {CHANNEL_CARD: newer.id}, "policy": {"weights": {CHANNEL_CARD: 100}},
            "rows": [{"status": "Complete", "final": 90, "scores": {CHANNEL_CARD: 90}}],
        }}, revision_id=rev.id)
        legacy_attempt = await storage.append(db, workflow.id, "attempt", "legacy-tight-base", {
            "card": CHANNEL_CARD, "result": {"rows": [{"score": 64}]},
        }, revision_id=rev.id)
        legacy = await storage.append(db, workflow.id, "final", "legacy-final", {"result": {
            "attempts": {CHANNEL_CARD: legacy_attempt.id},
        }}, revision_id=rev.id)
        await db.commit()

        user = SimpleNamespace(id=7)
        result = await router.saved_final_tight_base_chart(portfolio, frozen.id, db=db, user=user)
        assert result == {"output_id": selected.id, "counts": summary["tight_base_chart"]}
        assert await router.saved_final_tight_base_chart(portfolio, legacy.id, db=db, user=user) == {
            "output_id": legacy_attempt.id, "counts": {"verified": 0, "csv_only": 0, "unknown": 1},
        }
        wrong_market = "indmoney_us" if portfolio == "india" else "india"
        with pytest.raises(HTTPException) as denied:
            await router.saved_final_tight_base_chart(wrong_market, frozen.id, db=db, user=user)
        assert denied.value.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize(("portfolio", "exchange"), [("india", "NSE"), ("indmoney_us", "NASDAQ")])
async def test_progressive_final_expands_only_when_this_run_outputs_are_ready(audit_db, portfolio, exchange):
    from sqlalchemy import select
    from app.domains.scorecards.coverage import available

    owner = SimpleNamespace(id=7)
    listing = f"{exchange}:A"
    manifest = {"sequence": 42, "market": "india" if portfolio == "india" else "us",
                "snapshot_id": 12, "snapshot_at": "2026-01-01T00:00:00Z",
                "stocks": [{"listing": listing, "settled": 0, "units": 0}]}
    async with audit_db.sessions() as db:
        parent = await db.scalar(select(storage.Workflow).where(storage.Workflow.id == 7001))
        parent.portfolio = portfolio
        rev = await storage.append(db, parent.id, "revision", "progressive", {"digest": "progressive", "manifest": manifest})

        async def save(card, score, status):
            attempt = await storage.append(db, parent.id, "attempt", card, {
                "card": card, "result": {"rows": [{"listing": listing, "score": score, "coverage": "Complete"}]},
            }, revision_id=rev.id)
            attempt.row.status = status
            return attempt.id

        technical = await save("technical", 80, "completed")
        threats = await save("threats", 0, "processing")
        request = router.Finalize(sequence=42, weights={"rebalance": 25, "technical": 50, "threats": 25, "pairwise": 0},
                                  attempts={"technical": technical}, pending_cards=["threats"], redistribute_unavailable=True)
        first = await router.finalize(portfolio, rev.id, request, db, owner)
        assert first["rows"][0]["final"] == 80
        assert first["available_weights"]["technical"] == 100
        assert first["pending_cards"] == ["threats"]
        assert (await available(db, owner.id, portfolio, 42))["final_summary"]["pending_cards"] == ["threats"]
        assert (await router.finalize(portfolio, rev.id, request, db, owner))["id"] == first["id"]
        next_request = request.model_copy(update={"attempts": {"technical": technical, "threats": threats}, "pending_cards": []})
        with pytest.raises(HTTPException, match="must be terminal"):
            await router.finalize(portfolio, rev.id, next_request, db, owner)
        threat_row = await db.get(storage.Stage, threats)
        threat_row.status = "completed"
        second = await router.finalize(portfolio, rev.id, next_request, db, owner)
        assert second["rows"][0]["final"] == pytest.approx(53.336)
        assert second["available_weights"]["threats"] == 33.33
        assert second["pending_cards"] == []
        assert second["id"] != first["id"]


@pytest.mark.anyio
async def test_publish_saved_actionables_closes_only_a_settled_run(audit_db, monkeypatch):
    from app.domains.runs import router as history_router

    owner = SimpleNamespace(id=7)
    states = [SimpleNamespace(stage=stage, status="completed") for stage in ("sync", "swing", *board.CARDS)]
    monkeypatch.setattr(history_router, "_build_auto_rebalance_history",
                        AsyncMock(return_value=[(SimpleNamespace(stages=states), [], [])]))
    async with audit_db.sessions() as db:
        parent = await db.get(storage.Workflow, 7001)
        parent.status = "processing"
        stock = {"listing": "NSE:A", "settled": 0, "units": 0}
        source = await storage.append(db, parent.id, "revision", "recovery-source", {
            "digest": "recovery-source", "manifest": {"stocks": [stock]},
        })
        attempt = await storage.append(db, parent.id, "attempt", "technical", {
            "card": "technical", "result": {"rows": [{"listing": "NSE:A", "score": 80, "coverage": "Complete"}]},
        }, revision_id=source.id)
        attempt.row.status = "completed"
        await db.flush()
        states[0].status = "processing"
        with pytest.raises(HTTPException, match="still awaiting"):
            await router.publish_saved_actionables("india", 42, db, owner)
        states[0].status = "completed"
        result = await router.publish_saved_actionables("india", 42, db, owner)
        assert result["rows"][0]["final"] is not None
        assert parent.current_stage == "actionables"
        assert parent.status in {"completed", "partial"}
        assert parent.completed_at is not None
        with pytest.raises(HTTPException, match="no longer awaiting"):
            await router.publish_saved_actionables("india", 42, db, owner)


def test_pair_citations_are_scoped_to_the_assigned_side():
    import json
    from app.domains.scorecards.pair_records import records
    a,b="NSE:LEFT","NSE:RIGHT"
    cutoff="2026-11-27T15:30:00+05:30"
    packet={key:{"sources":{"1":{"as_of":cutoff,"url":"https://example.com/"+key}}} for key in (a,b)}
    def read(x,y):
        return records(json.dumps([1,a,"Supported verdict",x,y]),[(a,b)],packet,cutoff)
    assert read([a+":1"],[b+":1"]) == read(["1"],["1"])
    assert read(["1"],["1"])
    assert not read([b+":1"],[b+":1"])
    assert not read([a+":2"],[b+":1"])


@pytest.mark.anyio
async def test_bottom_fishing_install_runs_native_score_once_and_can_feed_final(audit_db, monkeypatch):
    from fastapi import BackgroundTasks
    from app.domains.scorecards import bottom, tasks
    from app.infrastructure.database import session
    from unittest.mock import Mock
    owner = SimpleNamespace(id=7,username="fixture")
    dispatch = Mock()
    monkeypatch.setattr(tasks.run_india_bottom_scorecard, "apply_async", dispatch)
    monkeypatch.setattr(bottom,"equity_analysis_configured_for",lambda *_:True)
    monkeypatch.setattr(session,"AsyncSessionLocal",audit_db.sessions)
    cutoff="2026-11-27T10:00:00+00:00"
    saved={"market_as_of":cutoff,"scored_at":cutoff,"score_status":"completed",
           "rows":[{"symbol":"NSE:A","score":75,"reason":"Score above threshold","points":{"bounce":10}}]}
    evaluate=AsyncMock(return_value=saved)
    monkeypatch.setattr(bottom,"evaluate",evaluate)
    async with audit_db.sessions() as db:
        installed=await board.read_board(db, 7)
        stocks=[{"listing":"NSE:A","settled":0,"units":0},{"listing":"BSE:B","settled":0,"units":0}]
        rev=await storage.append(db,7001,"revision","bottom",{"digest":"bottom","manifest":{"as_of":cutoff,"stocks":stocks}})
        bg=BackgroundTasks()
        launch=custom.Launch(sequence=42,board_version=installed["version"])
        submitted=await bottom.start(db,owner,rev.id,launch,bg)
        assert (await bottom.start(db,owner,rev.id,launch,bg))==submitted
        dispatch.assert_called_once()
        pending = await router.attempt_result("india", submitted["id"], db, owner)
        assert pending["status"] == "processing" and [r["listing"] for r in pending["rows"]] == ["NSE:A", "BSE:B"]
        await db.rollback()
        await bottom.execute(*dispatch.call_args.args[0])
        db.expire_all()
        output=await router.attempt_result("india",submitted["id"],db,owner)
        assert output["status"]=="partial" and output["scored"]==1
        assert output["native_output"]["state"]["rows"]==saved["rows"]
        assert output["rows"][1]["score"] is None
        weights={**dict.fromkeys(board.CARDS,0),"bottom":100}
        final=await router.finalize("india",output["revision_id"],router.Finalize(sequence=42,weights=weights,attempts={"bottom":output["id"]}),db,owner)
        assert final["rows"][0]["final"]==75 and final["rows"][1]["final"] is None
    evaluate.assert_awaited_once()


@pytest.mark.anyio
async def test_refresh_weights_republishes_pinned_final_and_verifies_basket(audit_db):
    owner = SimpleNamespace(id=7)
    stocks = [{"listing":"NSE:A", "units":2, "settled":2}]
    async with audit_db.sessions() as db:
        rev = await storage.append(db,7001,"revision","weights-edit",{"digest":"test","manifest":{"stocks":stocks}})
        attempts = {}
        for card, score in [("technical",20), ("threats",80)]:
            output = {"rows":[{"listing":"NSE:A","score":score,"coverage":"Complete"}]}
            attempt = await storage.append(db,7001,"attempt",card,{"card":card,"result":output},revision_id=rev.id)
            attempts[card] = attempt.id
        old = {"rebalance":0,"technical":100,"threats":0,"pairwise":0}
        original = await router.finalize("india",rev.id,router.Finalize(sequence=42,weights=old,attempts=attempts),db,owner)
        version = 0
        prior = original
        for weights, expected in [({**old,"technical":25,"threats":75},65), (old,20)]:
            refreshed = await router.refresh_weights(router.RefreshWeights(version=version, weights=weights, expected_final_id=prior["id"]),db,owner)
            version = refreshed["board"]["version"]
            current = refreshed["final"]
            assert current["attempts"] == attempts and current["id"] > prior["id"]
            assert current["rows"][0]["final"] == expected
            assert (await router.latest_final("india",42,db,owner))["id"] == current["id"]
            prior = current
        with pytest.raises(HTTPException,match="newer final"):
            await router.refresh_weights(router.RefreshWeights(version=version, weights=old, expected_final_id=original["id"]),db,owner)
        await db.rollback()
        assert (await board.read_board(db,7))["version"] == version
        assert (await router.saved_final("india",original["id"],db,owner))["rows"][0]["final"] == 20


@pytest.mark.anyio
async def test_og_basket_uses_latest_selected_outputs_before_actionables(audit_db):
    from sqlalchemy import func, select

    owner = SimpleNamespace(id=7)
    a = {"listing": "NSE:A", "symbol": "A", "exchange": "NSE", "settled": 0, "units": 0}
    b = {**a, "listing": "NSE:B", "symbol": "B"}
    async with audit_db.sessions() as db:
        db.add_all([storage.Workflow(id=7002, user_id=7, portfolio="india", sequence=43, label="Standalone scorecard"),
                    storage.Workflow(id=7003, user_id=8, portfolio="india", sequence=43, label="Other account")])
        await db.flush()

        async def add(workflow, card, stock, score, *, status="completed"):
            inputs = [stock]
            if card == "technical":
                inputs.append({**stock, "listing": "NSE:MISSING", "symbol": "MISSING"})
            rev = await storage.append(db, workflow, "revision", f"{card}:{score}:{status}",
                                       {"manifest": {"market": "india", "stocks": inputs}, "digest": "fixture"})
            row = {"listing": stock["listing"], "score": score, "coverage": "Complete"}
            attempt = await storage.append(db, workflow, "attempt", f"{card}:{rev.id}", {
                "card": card, "result": {"rows": [row], "scored": int(score is not None), "status": status},
            }, revision_id=rev.id)
            attempt.row.status = status
            return attempt

        tech = await add(7001, "technical", a, 80)
        current = await board.save_board(db, 7, board.BoardChange(
            version=0, weights={"bottom": 50, "technical": 30, "rebalance": 20, "pairwise": 0, "threats": 0}
        ))
        previous = await add(7001, "bottom", a, 65)
        bottom = await add(7002, "bottom", b, 72, status="partial")
        await add(7002, "bottom", b, None, status="failed")
        await add(7003, "bottom", a, 99)
        await db.commit()

        assert (await board.present(db, 7, current, sequence=42))["latest"]["bottom"]["id"] == previous.id
        assert (await board.present(db, 7, current, sequence=999))["latest"] == {}
        assert await router.latest_basket(["rebalance"], db, owner) is None
        assert await router.latest_basket(["technical"], db, SimpleNamespace(id=8)) is None
        result = await router.latest_basket(["rebalance", "technical", "bottom"], db, owner)
        assert result["id"] is None and result["preview"]
        assert result["attempts"] == {"bottom": bottom.id, "technical": tech.id}
        assert result["source_sequences"] == {"bottom": 43, "technical": 42}
        assert set(result["selected_cards"]) == {"rebalance", "technical", "bottom"}
        assert result["assigned_weights"] == {"bottom": 50, "technical": 30, "rebalance": 20}
        assert result["scorecard_input_count"] == 3
        assert result["policy"]["weights"] == {"bottom": 62.5, "technical": 37.5, "rebalance": 0, "pairwise": 0, "threats": 0}
        assert {row["listing"]: row["final"] for row in result["rows"]} == {"NSE:A": 61.25, "NSE:B": 63.75}
        assert all(not row["trade_eligible"] for row in result["rows"])

        standalone = await router.latest_basket(["bottom"], db, owner)
        assert standalone["attempts"] == {"bottom": bottom.id}
        assert [(row["listing"], row["final"]) for row in standalone["rows"]] == [("NSE:B", 72)]
        assert await db.scalar(select(func.count()).select_from(storage.Stage).where(storage.of_kind("final"))) == 0

        change = router.RefreshWeights(version=current["version"], settings_only=True,
            preview_cards=["rebalance", "technical", "pairwise", "bottom"],
            weights={"bottom": 20, "technical": 60, "rebalance": 20, "pairwise": 0, "threats": 0})
        updated = await router.refresh_weights(change, db, owner)
        preview = updated["preview"]
        assert updated["final"] is None and preview["id"] is None
        assert preview["attempts"] == result["attempts"]
        assert set(preview["selected_cards"]) == {"rebalance", "technical", "pairwise", "bottom"}
        assert preview["assigned_weights"] == {"bottom": 20, "technical": 60, "rebalance": 20, "pairwise": 0}
        assert preview["policy"]["weights"]["technical"] == 75
        assert {row["listing"]: row["final"] for row in preview["rows"]} == {"NSE:A": 72.5, "NSE:B": 55.5}

        rejected = change.model_copy(update={"version": updated["board"]["version"], "preview_cards": ["pairwise"]})
        with pytest.raises(HTTPException, match="no usable scores"):
            await router.refresh_weights(rejected, db, owner)
        await db.rollback()
        assert (await board.read_board(db, 7))["version"] == updated["board"]["version"]
        from app.domains.scorecards.investor_profiles import PRESETS
        profile = "Very aggressive / 3–6 months"
        reweighted = await router.refresh_weights(router.RefreshWeights(version=updated["board"]["version"],
            settings_only=True, preview_cards=change.preview_cards, investor_profile=profile, weights=PRESETS[profile]), db, owner)
        assert reweighted["preview"]["policy"]["investor_profile"] == profile
        assert reweighted["preview"]["assigned_weights"] == {"rebalance": 45, "technical": 25, "pairwise": 5, "bottom": 10}
        assert reweighted["preview"]["policy"]["weights"]["technical"] == 71.43
        assert await db.scalar(select(func.count()).select_from(storage.Stage).where(storage.of_kind("final"))) == 0


@pytest.mark.anyio
async def test_og_basket_reopens_matching_published_final(audit_db):
    from app.domains.scorecards.investor_profiles import VERSION
    owner = SimpleNamespace(id=7)
    stock = {"listing": "NSE:A", "symbol": "A", "exchange": "NSE", "settled": 0, "units": 0}
    async with audit_db.sessions() as db:
        enabled = (await board.read_board(db, 7))["enabled"]
        await board.save_board(db, 7, board.BoardChange(version=0, weights={**dict.fromkeys(enabled, 0), "technical": 100}))
        rev = await storage.append(db, 7001, "revision", "current", {
            "manifest": {"market": "india", "stocks": [stock]}, "digest": "fixture",
        })
        attempt = await storage.append(db, 7001, "attempt", "technical", {"card": "technical",
            "result": {"rows": [{"listing": "NSE:A", "score": 80, "coverage": "Complete"}], "status": "completed"},
        }, revision_id=rev.id)
        attempt.row.status = "completed"
        saved = await router.finalize("india", rev.id, router.Finalize(sequence=42, attempts={"technical": attempt.id},
            weights={**dict.fromkeys(board.CARDS, 0), "technical": 100}, formula_version=VERSION), db, owner)
        assert await router.latest_basket(["technical"], db, owner) == saved
        assert (await router.latest_basket(["technical", "pairwise"], db, owner))["selected_cards"] == ["technical", "pairwise"]

        wider = await router.finalize("india", rev.id, router.Finalize(sequence=42, attempts={"technical": attempt.id},
            weights=saved["policy"]["weights"], formula_version=VERSION, selected_cards=["technical", "pairwise"]), db, owner)
        assert wider["id"] != saved["id"]
        assert set(wider["selected_cards"]) == {"technical", "pairwise"}
        assert wider["rows"] == saved["rows"]
        assert await router.latest_basket(["technical", "pairwise"], db, owner) == wider
