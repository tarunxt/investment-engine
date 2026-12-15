"""Every OG Stage 3 card receives the exact same frozen Stage 1/2 roster."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.domains.scorecards import board, csv_scorecard, screener_manifest, screener_parameters
from app.domains.scorecards.csv_scorecard_schema import INPUTS
from app.domains.scorecards.csv_scorecard_themes import CHANNEL_CARD, CHANNEL_SCORE_VERSION, THEMES
from app.domains.scorecards.og_chart_advice import TIGHT_BASE_CHANNEL_POLICY
from app.domains.scorecards.universe_scope import FULL_UNIVERSE, uses_full_universe


def fixture(market):
    venue = "NSE" if market == "india" else "NASDAQ"
    stamp = datetime.now(timezone.utc).isoformat()
    refs = {
        "swing:1": {"jobs": [10]}, "trend-pullback:2": {"jobs": []},
        "tight-base:3": {"jobs": [], "tight_base_policy": TIGHT_BASE_CHANNEL_POLICY},
        "base-reclaim:4": {"jobs": []}, "csv:5": {"jobs": []},
    }
    chart = {"policy": TIGHT_BASE_CHANNEL_POLICY, "status": "Fits",
             "metrics": {"channel_position_pct": 5, "channel_low": 90, "channel_high": 150,
                         "width_pct": 3, "range_ratio": .5, "true_range_ratio": .6, "volume_ratio": .7}}
    stocks, parameters = [], {}
    cases = [
        ("HELD", "holding", [], []), ("SWING", "contender", [], [10]),
        ("TREND", "contender", ["trend-pullback:2"], []),
        ("TIGHT", "contender", ["tight-base:3"], []),
        ("RECLAIM", "contender", ["base-reclaim:4"], []),
        ("CSV", "contender", ["csv:5"], []),
        ("OVERLAP", "both", ["trend-pullback:2", "base-reclaim:4"], [10]),
        ("UNKNOWN", "holding", [], []), ("BLANK", "contender", ["csv:5"], []),
    ]
    for i, (symbol, origin, sources, jobs) in enumerate(cases, 2):
        listing = f"{venue}:{symbol}"
        stocks.append({"listing": listing, "name": symbol, "origin": origin,
                       "units": None if symbol == "UNKNOWN" else int(origin != "contender"),
                       "sources": jobs, "screener_runs": sources,
                       "csv_inputs": {"tight-base:3": {"tight_base_chart": chart}} if symbol == "TIGHT" else {}})
        if symbol != "BLANK":
            cells = [(100, "number") if key in ("current price", "dma 50", "dma 200") else
                     (55, "number") if key == "rsi" else (None, None) for key, _, _ in INPUTS]
            parameters[listing] = screener_parameters.receipt(i, stamp, listing, cells)
    return {"market": market, "strategy": "og", "as_of": stamp, "snapshot_at": stamp,
            "scorecard_candidate_scope": FULL_UNIVERSE, "stocks": stocks, "swing_job_ids": [10],
            "screener_runs": refs, "screener_inputs": {CHANNEL_CARD: {"tight-base": [3]}},
            "evidence": [{"job_id": 10, "listing": f"{venue}:SWING"}], "unresolved": [],
            "run_parameters": {"sources": {"swing": "Swing Scan", "trend-pullback": "Trend & Pullback Scan",
                                           "tight-base": "Tight Base Scan", "base-reclaim": "Base & Reclaim Scan",
                                           "csv": "CSV Screener"},
                               "rows": parameters, "eligible": len(stocks), "csv": {"filename": "run.csv"}}}


@pytest.mark.parametrize("market", ["india", "us"])
def test_every_enabled_card_uses_full_manifest_and_rule_scores_are_replayable(market):
    manifest = fixture(market)
    original = deepcopy(manifest)
    expected = {stock["listing"] for stock in manifest["stocks"]}
    for card in board.INTRO:
        projected = screener_manifest.project(manifest, card)
        assert {stock["listing"] for stock in projected["stocks"]} == expected
        assert projected["screener_runs"] == manifest["screener_runs"]
        assert projected["evidence"] == manifest["evidence"]
        assert projected["run_parameters"] == manifest["run_parameters"]
    assert manifest == original
    incomplete = deepcopy(manifest)
    incomplete_row = incomplete["run_parameters"]["rows"][next(key for key in incomplete["run_parameters"]["rows"] if key.endswith(":HELD"))]
    incomplete_row["values"][0] = None
    incomplete_row["units"][0] = None
    tight_weights = dict((key, weight) for key, _, weight in csv_scorecard.factors_for(CHANNEL_CARD))
    incomplete_scores = csv_scorecard.calculate(screener_manifest.project(incomplete, CHANNEL_CARD), tight_weights, CHANNEL_CARD)
    held = next(row for row in incomplete_scores if row["listing"].endswith(":HELD"))
    assert held["score"] is not None and held["coverage"] == "Provisional" and held["channel_verified"] is False
    assert {row["listing"] for row in screener_parameters.dataset(manifest)["rows"]} == expected
    for card in (csv_scorecard.CARD, *THEMES):
        projected = screener_manifest.project(manifest, card)
        weights = {key: value for key, _, value in csv_scorecard.factors_for(card)}
        rows = csv_scorecard.calculate(projected, weights, card)
        assert len(rows) == len(expected)
        assert {row["listing"] for row in rows} == expected
        for row in rows:
            if row["listing"].endswith(":BLANK"):
                assert row["score"] is None and row["coverage"] == "Unassessed"
                continue
            assert row["score"] is not None
            if card == CHANNEL_CARD:
                if row["listing"].endswith(":TIGHT"):
                    assert row["coverage"] == "Complete" and row["channel_verified"] is True
                    assert row.get("method", csv_scorecard.method_version(projected, card)) == CHANNEL_SCORE_VERSION
                else:
                    assert row["coverage"] == "Complete"
                    assert row["channel_verified"] is False
                    assert row["method"] == THEMES[card].version
                    assert "channel not verified" in row["output"]["Input source"]
            result = {"id": 1, "card": card, "method": csv_scorecard.method_version(projected, card), "weights": weights}
            assert csv_scorecard.explain(projected, result, row)["score"] == row["score"]


@pytest.mark.parametrize("market", ["india", "us"])
def test_empty_tight_base_scan_does_not_make_the_scorecard_empty(market):
    manifest = fixture(market)
    manifest["stocks"] = [stock for stock in manifest["stocks"] if not stock["listing"].endswith(":TIGHT")]
    manifest["screener_runs"]["tight-base:3"]["verified_empty"] = True
    projected = screener_manifest.project(manifest, CHANNEL_CARD)
    rows = csv_scorecard.calculate(projected, dict((key, weight) for key, _, weight in
                                                   csv_scorecard.factors_for(CHANNEL_CARD)), CHANNEL_CARD)
    assert len(rows) == len(manifest["stocks"])
    assert all(row["channel_verified"] is False for row in rows)
    assert all(row["coverage"] == "Complete" for row in rows if row["score"] is not None)
    # Old immutable revision projections remain unchanged.
    del manifest["scorecard_candidate_scope"]
    assert screener_manifest.project(manifest, CHANNEL_CARD)["stocks"] == []


def test_candidate_scope_is_versioned_and_intentional():
    from types import SimpleNamespace
    assert uses_full_universe(SimpleNamespace(strategy="og", include_run_parameters=True))
    assert uses_full_universe(SimpleNamespace(strategy="og", workflow_screen_batch=True))
    assert uses_full_universe(SimpleNamespace(strategy="og", use_screeners=True))
    assert not uses_full_universe(SimpleNamespace(strategy="bfs", include_run_parameters=True))
    assert not uses_full_universe(SimpleNamespace(strategy=None))


@pytest.mark.parametrize("market", ["india", "us"])
def test_explicit_pinned_merge_without_new_parameter_capture_remains_replayable(market):
    from datetime import timedelta
    from app.domains.scorecards.csv_scorecard_schema import US_INPUTS

    manifest = fixture(market)
    del manifest["run_parameters"]
    stamp = (datetime.fromisoformat(manifest["as_of"]) - timedelta(days=10)).isoformat()
    stock = manifest["stocks"][0]
    market_inputs = INPUTS if market == "india" else US_INPUTS
    cells = [(40, "number") if key == "rsi" else (None, None) for key, _, _ in market_inputs]
    stock["screener_runs"] = ["csv:5"]
    stock["csv_inputs"] = {"csv:5": screener_parameters.receipt(2, stamp, stock["listing"], cells)}
    manifest["screener_runs"]["csv:5"]["csv"] = {
        "source": "Fixture", "uploaded_at": stamp,
        "columns": [{"name": header} for _, header, _ in market_inputs],
    }
    assert not screener_parameters.seed_rows(manifest, {"csv": "CSV Screener"})
    weights = {key: 100 if key == "rsi" else 0 for key in csv_scorecard.DEFAULTS}
    rows = csv_scorecard.calculate(manifest, weights)
    assert len(rows) == len(manifest["stocks"])
    assert rows[0]["listing"] == stock["listing"] and rows[0]["score"] == 100
    assert rows[0]["output"]["Input source"] == "Pinned Fixture"
    assert rows[0]["output"]["Data as of"] == stamp
    assert all(row["score"] is None for row in rows[1:])
