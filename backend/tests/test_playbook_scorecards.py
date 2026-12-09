from datetime import datetime, timezone
from statistics import mean
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.core.recovery import RecoveryMiddleware
from app.domains.auth.dependencies import get_current_user
from app.domains.runs import workflow_final_history, workflow_score_replay
from app.domains.scorecards import board, csv_scorecard, final, router, screener_parameters, storage
from app.domains.scorecards.csv_scorecard_themes import THEMES
from app.infrastructure.database.session import get_async_db
from test_auto_rebalance_audit_durability import audit_db, anyio_backend


@pytest.mark.anyio
async def test_playbook_scorecards_scope_weights_and_published_mean(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(router.router)
    owner = SimpleNamespace(id=7)
    app.dependency_overrides[get_current_user] = lambda: owner

    async def session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[get_async_db] = session
    trend, tight, reclaim = THEMES
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    symbols = {
        "SWING": ([], [100]), "TREND": (["trend-pullback:2"], []),
        "BOTH": (["trend-pullback:2"], [100]), "TIGHT": (["tight-base:3"], []),
        "RECLAIM": (["base-reclaim:4"], []), "CSV": (["csv:5"], []),
        "HOLDING": ([], []), "OLDER": (["trend-pullback:20", "swing:10"], [200]),
    }
    stocks = [{"listing": f"NSE:{symbol}", "symbol": symbol, "exchange": "NSE", "name": symbol,
               "origin": "holding" if symbol == "HOLDING" else "contender",
               "units": int(symbol == "HOLDING"), "settled": int(symbol == "HOLDING"),
               "sources": jobs, "screener_runs": refs}
              for symbol, (refs, jobs) in symbols.items()]
    rows = {}
    for line, stock in enumerate(stocks, 2):
        listing = stock["listing"]
        cells = [(0 if listing == "NSE:SWING" else 55, "number") if key == "rsi" else (None, None)
                 for key, _, _ in csv_scorecard.INPUTS]
        rows[listing] = screener_parameters.receipt(line, stamp, listing, cells)
    manifest = {
        "market": "india", "strategy": "og", "sequence": 42, "as_of": stamp,
        "snapshot_id": 12, "snapshot_at": stamp, "swing_job_ids": [100, 200],
        "workflow_swing_id": 1, "workflow_screener_runs": {"swing": 1, "trend-pullback": 2, "tight-base": 3, "base-reclaim": 4, "csv": 5},
        "screener_runs": {ref: {"jobs": []} for refs, _ in symbols.values() for ref in refs},
        "evidence": [{"job_id": 100}, {"job_id": 200}], "unresolved": [], "stocks": stocks,
        "portfolio_csv_holdings": {"reference": "holdings-csv:1", "csv": {"portfolio_upload_id": None}, "rows": {}},
        "run_parameters": {"sources": {"swing": "Swing Scan", "trend-pullback": "Trend & Pullback Scan",
                                        "tight-base": "Tight Base Scan", "base-reclaim": "Base & Reclaim Scan", "csv": "CSV Screener"},
                           "rows": rows, "csv": {"filename": "run.csv"}, "eligible": len(rows)},
    }
    manifest["screener_runs"].update({"swing:1": {"jobs": [100]}, "swing:10": {"jobs": [200]}})
    async with audit_db.sessions() as db:
        revision = await storage.append(db, 7001, "revision", "frozen-scans", {
            "manifest": manifest, "digest": "inputs",
        })
        await db.commit()
        revision_id = revision.id

    base = "/runs/scorecards/india"
    csv_card = csv_scorecard.CARD
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        current = (await client.get(base + "/board")).json()
        assert set(THEMES) <= {card["id"] for card in current["catalog"]}
        us = (await client.get("/runs/scorecards/indmoney_us/board")).json()
        assert set(THEMES) <= {card["id"] for card in us["catalog"]}
        assert us["enabled"] == [csv_card, *THEMES]
        for card in (csv_card, *THEMES):
            response = await client.post(base + "/board", json={"add": card, "version": current["version"], "weights": {}})
            assert response.status_code == 200, response.text
            current = response.json()
        assert all(current["weights"][card] == 0 for card in THEMES)
        path = f"{base}/{trend}/weights"
        settings = (await client.get(path)).json()
        rsi_only = dict.fromkeys(csv_scorecard.DEFAULTS, 0) | {"rsi": 100}
        saved = await client.post(path, json={"version": settings["version"], "weights": rsi_only})
        assert saved.status_code == 200 and saved.json()["weights"] == rsi_only
        assert (await client.get(path.replace("/india/", "/indmoney_us/"))).json()["weights"] != rsi_only
        assert (await client.get(f"{base}/{tight}/weights")).json()["weights"] != rsi_only
        assert (await client.get(f"{base}/{csv_card}/weights")).json()["weights"] == csv_scorecard.DEFAULTS

        expected = {trend: {"SWING", "TREND", "BOTH"}, tight: {"SWING", "BOTH", "TIGHT"}, reclaim: {"SWING", "BOTH", "RECLAIM"}}
        attempts, scores = {}, {}
        for card in (csv_card, *THEMES):
            path = f"{base}/revisions/{revision_id}/custom/{card}/start"
            request = {"sequence": 42, "board_version": current["version"]}
            started = await client.post(path, json=request)
            assert started.status_code == 200, started.text
            assert (await client.post(path, json=request)).json() == started.json()
            attempt = attempts[card] = started.json()["id"]
            output = (await client.get(f"{base}/attempts/{attempt}")).json()
            assert output["status"] == "completed" and output["jobs"] == 0
            scores[card] = {row["listing"]: row["score"] for row in output["rows"]}
            if card in THEMES:
                assert {key.split(":")[1] for key in scores[card]} == expected[card]
                overlap = next(row for row in output["rows"] if row["listing"] == "NSE:BOTH")
                assert overlap["output"]["Universe"] == ("Swing Scan + Trend & Pullback Scan" if card == trend else "Swing Scan")
                source = (await client.get(f"{base}/revisions/{revision_id}", params={"card": card})).json()["manifest"]
                assert set(source["run_parameters"]["rows"]) == set(scores[card])
                assert not source.get("portfolio_csv_holdings") and source["swing_job_ids"] == [100]
                assert set(source["screener_inputs"][card]) == {"swing", THEMES[card].screener}
                breakdown = await client.get(f"{base}/attempts/{attempt}/csv-calculation",
                                             params={"listing": "NSE:SWING", "factor": "rsi"})
                assert breakdown.status_code == 200, breakdown.text
                assert breakdown.json()["score"] == scores[card]["NSE:SWING"]
        assert scores[trend]["NSE:SWING"] == 0
        latest = (await client.get(f"{base}/board", params={"sequence": 42})).json()["latest"]
        assert set(THEMES) <= set(latest)

        request = router.Finalize(sequence=42, attempts=attempts, weights={**dict.fromkeys(board.CARDS, 0), **current["weights"]},
                                  redistribute_unavailable=True)
        async with audit_db.sessions() as db:
            result = await router.finalize("india", revision_id, request, db, owner)
        assert result["policy"]["aggregation"] == final.SCORECARD_MEAN
        assert result["attempts"] == attempts
        for row in result["rows"]:
            available = [score[row["listing"]] for score in scores.values() if row["listing"] in score]
            assert row["final"] == (mean(available) if available else None)
            assert row["status"] == ("Complete" if available else "Unassessed")
        swing = next(row for row in result["rows"] if row["listing"] == "NSE:SWING")
        history = list(workflow_final_history.entries("independent", [swing], result["policy"], None, None, None, now))
        assert history[0][2]["kind"] == "mean" and history[0][2]["divisor"] == 4
        assert workflow_score_replay.replay([swing], {}, 7001, revision_id, attempts, {}, result["policy"]) == [swing]


@pytest.mark.parametrize(("card", "fit", "weak"), [
    ("trend-pullback-scorecard", {"current price": 102, "dma 200": 90, "return over 1month": .09},
     {"current price": 125, "dma 200": 125, "return over 1month": -.12}),
    ("tight-base-scorecard", {"return over 1week": .005, "return over 1month": .018, "volume 1week average": 60_000},
     {"return over 1week": .09, "return over 1month": .22, "volume 1week average": 160_000}),
    ("base-reclaim-scorecard", {"current price": 103, "high price": 150, "low price": 89, "return over 1week": .06},
     {"current price": 92, "high price": 150, "low price": 91, "return over 1week": -.08}),
])
def test_theme_factors_favour_the_corresponding_setup(card, fit, weak):
    values = {key: None for key, _, _ in csv_scorecard.INPUTS}
    values.update({"current price": 103, "dma 50": 100, "dma 200": 95, "rsi": 55,
                   "return over 1day": .006, "volume 1month average": 100_000})
    weights = {key: weight for key, _, weight in csv_scorecard.factors_for(card)}
    assert sum(weights.values()) == 100
    scores = []
    for evidence in (values | fit, values | weak):
        factors = csv_scorecard.scores_from_parts(csv_scorecard.parts_for(card, evidence, 50_000_000))
        scores.append(sum(score * weights[key] / 100 for key, score in factors.items()))
    assert 0 <= scores[1] < scores[0] <= 100
