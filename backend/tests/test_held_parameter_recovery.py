"""Offline regression: saved non-qualifier evidence never becomes a candidate."""
from copy import deepcopy

from app.domains.scorecards.csv_scorecard_schema import INPUTS
from app.domains.scorecards.held_parameter_recovery import select_rows


def fixture():
    ref = "trend:101"
    stamp = "2026-12-27T18:55:00+00:00"
    meta = {"source": "Screener.in", "portfolio_upload_id": 505, "request_id": 77,
            "data_as_of": stamp, "uploaded_at": stamp}
    held = {"listing": "NSE:HELD", "origin": "holding", "units": 3, "isin": "INE000A01000"}
    manifest = {"market": "india", "analysis_only": True, "stage2_coverage": {"analysis_only": True},
                "snapshot_at": "2026-12-27T18:45:00+00:00", "as_of": "2026-12-27T19:00:00+00:00",
                "stocks": [held], "workflow_screener_runs": {"trend": {"id": 101, "status": "partial"}},
                "screener_runs": {ref: {"csv": meta}}}
    values, units = [1] * 33, ["%" if m == "%" else "INR" if m in ("amount", "price") else "number"
                               for _, _, m in INPUTS]
    row = {"status": "valid", "security": {"exchange": "NSE", "symbol": "HELD", "isin": held["isin"]},
           "imported": {"reported_listing": held["listing"], "line": 2, "as_of": stamp,
                        "values": values, "units": units}}
    return manifest, {ref: {"summary": meta, "directory_unavailable": False,
                             "columns": [{"kind": "parameter", "name": name} for _, name, _ in INPUTS],
                             "rows": [row]}}


def test_raw_held_nonqualifier_gets_evidence_without_membership_or_quantity_change():
    m, a = fixture()
    before = deepcopy(m)
    row = select_rows(m, {}, a)["NSE:HELD"]
    assert row["evidence_only"] is True and row["as_of"] == a["trend:101"]["summary"]["data_as_of"]
    assert row["portfolio_upload_id"] == 505 and row["source_reference"] == "trend:101"
    assert m == before and m["stocks"][0]["origin"] == "holding"
    assert select_rows(m, {"NSE:HELD": {"values": [7]}}, a) == {}
    assert select_rows(m, {"NSE:HELD": {"values": [None]*33}}, a)["NSE:HELD"] == row


import pytest


@pytest.mark.parametrize("case", ["us", "full", "failed", "isin", "listing", "stale", "future",
                                  "wrong_request", "directory", "duplicate", "candidate", "bad_unit", "short"])
def test_fail_closed(case):
    m, a = fixture()
    row = a["trend:101"]["rows"][0]
    if case == "us": m["market"] = "us"
    if case == "full": m["analysis_only"] = False
    if case == "failed": m["workflow_screener_runs"]["trend"]["status"] = "failed"
    if case == "isin": row["security"]["isin"] = "OTHER"
    if case == "listing": row["imported"]["reported_listing"] = "BSE:HELD"
    if case == "stale": m["snapshot_at"] = "2026-12-27T18:56:00+00:00"
    if case == "future": m["as_of"] = "2026-12-27T18:54:00+00:00"
    if case == "wrong_request": a["trend:101"]["summary"] = {**a["trend:101"]["summary"], "request_id": 78}
    if case == "directory": a["trend:101"]["directory_unavailable"] = True
    if case == "duplicate": row["status"] = "duplicate"
    if case == "candidate": m["stocks"][0]["origin"] = "contender"
    if case == "bad_unit": row["imported"]["units"][0] = "USD"
    if case == "short": row["imported"]["values"].pop()
    assert select_rows(m, {}, a) == {}


def test_same_time_conflict_not_arbitrarily_chosen():
    m, a = fixture()
    m["workflow_screener_runs"]["tight"] = {"id": 102, "status": "completed"}
    m["screener_runs"]["tight:102"] = deepcopy(m["screener_runs"]["trend:101"])
    a["tight:102"] = deepcopy(a["trend:101"])
    a["tight:102"]["rows"][0]["imported"]["values"][0] = 999
    assert select_rows(m, {}, a) == {}
