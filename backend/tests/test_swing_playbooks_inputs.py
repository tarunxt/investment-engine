import base64
import json
from datetime import datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, INPUTS
from app.domains.swing_playbooks import inputs

CUTOFF = datetime.fromisoformat("2026-12-07T15:45:00+05:30")
ISIN = "INE361B01024"


def test_only_exact_pre_cutoff_venue_history_reaches_factors():
    calendar = {
        "2026-12-03": "2026-12-03T15:30:00+05:30",
        "2026-12-04": "2026-12-04T15:30:00+05:30",
        "2026-12-07": "2026-12-07T15:30:00+05:30",
    }
    base = {"kind": "daily_bar", "url": "https://example.test/daily", "isin": ISIN, "basis": "venue-raw",
            "open": 102.0, "high": 104.0, "low": 100.0, "close": 101.0, "volume": 75}
    available = {**base, "as_of": calendar["2026-12-03"], "published_at": "2026-12-03T17:00:00+05:30"}
    wrong_issuer = {**available, "as_of": calendar["2026-12-04"], "isin": "INE192R01011"}
    unverified_basis = {**available, "as_of": calendar["2026-12-04"], "basis": "unverified-provider"}
    late = {**available, "as_of": calendar["2026-12-07"], "received_at": "2026-12-07T16:00:00+05:30",
            "published_at": None}
    lineage = {"instrument": ISIN, "action_url": "https://example.test/actions",
               "actions": [{"date": "2026-12-04", "multiplier": 2}]}
    bars, receipt = inputs.verified_bars([available, wrong_issuer, unverified_basis, late], calendar, lineage, CUTOFF)
    assert len(bars) == 1
    assert (bars[0]["close"], bars[0]["volume"]) == (50.5, 150)
    assert receipt["missingSessions"] == ["2026-12-04", "2026-12-07"]
    assert inputs.verified_bars([available], calendar, {**lineage, "action_url": None}, CUTOFF) == ([], None)


def test_missing_business_evidence_cannot_contribute_a_neutral_score():
    values = dict.fromkeys(key for key, _, _ in INPUTS)
    values["return on capital employed"] = 0.10
    values["debt to equity"] = 0.25
    factors = inputs.combine_factors(values, {"trend_strength": 75})
    assert factors["trend_strength"] == 75
    assert factors["profitability"] == 0
    assert "leverage" not in factors
    assert "valuation" not in factors
    assert "return_on_equity" not in factors


def test_quotes_require_real_offer_depth_and_trade_times():
    now = datetime.fromisoformat("2026-12-07T13:01:00+05:30")
    close = datetime.fromisoformat("2026-12-07T15:30:00+05:30")
    row = {"timestamp": "2026-12-07 13:00:58", "last_trade_time": "2026-12-07 13:00:54",
           "last_price": 100.00, "depth": {"sell": [{"price": 100.05, "quantity": 7}]}}
    candidates = {key: {"lotSize": 1, "tickSize": .05} for key in ("NSE:ABC", "NSE:STALE", "NSE:LTP")}
    raw = {"NSE:ABC": row, "NSE:STALE": {**row, "last_trade_time": "2026-12-07 12:50:00"},
           "NSE:LTP": {**row, "depth": {}}}
    quotes = inputs.quote_rows(raw, candidates, now, close)
    assert len(quotes) == 1
    assert quotes[0]["price"] == 100.05
    assert quotes[0]["availableQuantity"] == 7
    assert quotes[0]["marketClosesAt"] == close.isoformat()
    assert quotes[0]["lastTradeAt"] == "2026-12-07T13:00:54+05:30"


@pytest.mark.asyncio
async def test_owned_run_without_verified_sources_exposes_fail_closed_results(monkeypatch):
    quote = AsyncMock(return_value=([], CUTOFF))
    history = AsyncMock()
    monkeypatch.setattr(inputs, "execution_quotes", quote)
    monkeypatch.setattr(inputs.technical_sources, "collect", history)
    db = SimpleNamespace(scalar=AsyncMock(return_value=None), scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [])))
    payload = await inputs.collect_inputs(db, owner_id=12, username="viewer", cutoff=CUTOFF, settings={})
    assert payload["sourceLineage"]["listingsAttempted"] == 0
    assert payload["portfolio"]["holdings"] == []
    assert payload["prices"] == payload["csvRecords"] == payload["quotes"] == []
    assert "No verified fresh candidate publication." in " ".join(payload["sourceIssues"])
    history.assert_not_awaited()


@pytest.mark.asyncio
async def test_live_adapter_assembles_the_owner_cash_filing_and_verified_history(monkeypatch):
    market = "NSE:DIVISLAB"
    as_of = CUTOFF - timedelta(minutes=3)
    snapshot = SimpleNamespace(id=23, holdings_count=1, captured_at=as_of, net_positions_count=0, net_positions=[],
                               holdings=[{"exchange": "NSE", "tradingsymbol": "DIVISLAB", "isin": ISIN,
                                          "quantity": 3, "t1_quantity": 1, "last_price": 120}])
    cash = AsyncMock(return_value={"amount": 40000, "as_of": as_of.isoformat()})
    monkeypatch.setattr(inputs, "read_equity_delivery_receipt", cash)
    exact = {"exchange": "NSE", "symbol": "DIVISLAB", "isin": ISIN, "name": "Divi's Laboratories"}
    raw = (",".join(CSV_HEADERS) + "\n" + ",".join(["Divi's Laboratories", "DIVISLAB", "", as_of.isoformat()]
                                                    + ["12"] * len(INPUTS))).encode()
    entry = SimpleNamespace(id=42, details=json.dumps({"data_as_of": as_of.isoformat(), "uploaded_at": as_of.isoformat(),
                                                        "content_sha256": sha256(raw).hexdigest()}))
    archive = {"content": base64.b64encode(raw).decode(), "resolutions": [[exact, exact, None]]}
    monkeypatch.setattr(inputs.gpt_csv_output, "load_upload", AsyncMock(return_value=(
        archive, CSV_HEADERS, [(2, raw.decode().splitlines()[1].split(","))], [],
    )))
    prior = AsyncMock(return_value={})
    monkeypatch.setattr(inputs.technical_history, "prior_bars", prior)
    inherited = {"instrument": "INF204KB14I2", "bars": [], "stock": {}, "packetIds": [39]}
    monkeypatch.setattr(inputs, "prior_benchmark", AsyncMock(return_value=inherited))
    calendar = {(CUTOFF.date() - timedelta(days=60 - offset)).isoformat():
                (CUTOFF - timedelta(days=60 - offset, minutes=15)).isoformat() for offset in range(61)}

    def bars(isin, gain):
        return [{"kind": "daily_bar", "url": "https://example.test/daily", "isin": isin, "basis": "venue-raw",
                 "as_of": stamp, "published_at": stamp,
                 "open": 100 + i * gain, "high": 101 + i * gain, "low": 99 + i * gain,
                 "close": 100 + i * gain, "volume": 1000 + i}
                for i, stamp in enumerate(calendar.values())]

    stock = {"instrument": ISIN, "action_url": "https://example.test/actions", "actions": [], "tick": .05}
    benchmark_isin = "INF204KB14I2"
    history = AsyncMock(return_value={"calendars": {"NSE": calendar},
        "listings": {market: bars(ISIN, .5), inputs.BENCHMARK: bars(benchmark_isin, .05)},
        "technical": {market: {"sources": {"stock": stock, "benchmark": {**stock, "instrument": benchmark_isin}}}}})
    monkeypatch.setattr(inputs.technical_sources, "collect", history)
    monkeypatch.setattr(inputs, "industries", AsyncMock(return_value=({ISIN: "Healthcare"}, {(market, ISIN)}, as_of.isoformat())))
    monkeypatch.setattr(inputs, "execution_quotes", AsyncMock(return_value=([], CUTOFF)))
    db = SimpleNamespace(scalar=AsyncMock(return_value=snapshot), scalars=AsyncMock(side_effect=[
        SimpleNamespace(all=lambda: [entry]), SimpleNamespace(all=lambda: []),
    ]))
    result = await inputs.collect_inputs(db, owner_id=12, username="viewer", cutoff=CUTOFF,
                                         settings={"holdingStops": {market: 120}})
    assert prior.await_args.args[1]["owner_id"] == 12
    assert history.await_args.kwargs["durable"] is True
    assert history.await_args.args[2]["prior_bars"][inputs.BENCHMARK] == inherited
    assert result["dailySession"] == CUTOFF.date().isoformat()
    assert result["sourceLineage"]["publications"][0]["uploadId"] == 42
    assert result["sourceLineage"]["benchmarkPriorPackets"] == [39]
    assert result["sourceLineage"]["benchmarkRecordsKnownAtCutoff"] == 61
    assert result["universe"][0]["lotSize"] == 1
    assert result["universe"][0]["sector"] == "Healthcare"
    assert len(result["prices"][0]["bars"]) == 61
    assert len(result["csvRecords"][0]["rawInputs"]) == 33
    assert result["csvRecords"][0]["values"]["return_on_capital"] == .12
    assert result["portfolio"]["availableCash"] == 40000
    assert result["portfolio"]["holdings"][0]["openRisk"] is None
    assert result["portfolio"]["holdings"][0]["stopStatus"] == "Stop breached"


@pytest.mark.asyncio
async def test_legacy_33_column_archive_is_verified_despite_newer_generic_upload(monkeypatch):
    captured = "2026-12-04T19:20:57+05:30"
    upload = "2026-12-04T20:18:00+05:30"
    cells = ["Divi's Laboratories", "DIVISLAB", "", captured] + ["12"] * len(INPUTS)
    content = (",".join(CSV_HEADERS) + "\n" + ",".join(cells)).encode()
    archive = {"content": base64.b64encode(content).decode()}
    malformed = (archive, ("Name", "NSE Code"), [(2, cells[:2])], [])
    mismatched = SimpleNamespace(id=55, details=json.dumps({"uploaded_at": upload, "content_sha256": "wrong"}))
    newer = SimpleNamespace(id=54, details=json.dumps({"uploaded_at": upload}))
    canonical = SimpleNamespace(id=53, details=json.dumps({"uploaded_at": upload}))
    files = AsyncMock(side_effect=[(archive, CSV_HEADERS, [(2, cells)], []), malformed,
                                  (archive, CSV_HEADERS, [(2, cells)], [])])
    monkeypatch.setattr(inputs.gpt_csv_output, "load_upload", files)
    exact_listing = {"exchange": "NSE", "symbol": "DIVISLAB", "isin": ISIN, "name": "Divi's Laboratories"}
    directory = AsyncMock(return_value=([exact_listing], []))
    monkeypatch.setattr(inputs.gpt_csv_output, "directory_for", directory)
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [mismatched, newer, canonical])))
    issues = []

    rows = await inputs.import_revision(db, 12, CUTOFF, inputs.gpt_csv_output.SCOPE, issues)

    assert len(rows) == 1
    listing, meta, _, receipt = rows[0]
    assert listing == "NSE:DIVISLAB" and meta["isin"] == ISIN
    assert receipt["uploadId"] == 53
    assert receipt["metadataBasis"] == "Archive validated"
    assert receipt["asOf"] == "2026-12-04T13:50:57+00:00"
    assert receipt["contentSha256"] == sha256(content).hexdigest()
    assert "newer uploads did not pass validation" in issues[0]
    assert directory.await_count == 1
