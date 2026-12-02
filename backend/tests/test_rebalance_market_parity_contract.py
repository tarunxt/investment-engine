import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.domains.scorecards import financials_us
from app.domains.scorecards.rebalance_prompt_input import compact_model_packet
from test_auto_rebalance_audit_durability import anyio_backend


@pytest.mark.parametrize("market,listing,currency", [
    ("india", "NSE:EXAMPLE", "INR"),
    ("us", "NASDAQ:EXAMPLE", "USD"),
])
def test_rebalance_paid_prompt_compacts_both_markets_without_losing_evidence_keys(market, listing, currency):
    as_of = "2026-12-02T03:30:00+00:00"
    packet = {"market": market, "units": 0, "settled": 0, "price": 50, "last_session": "2026-12-01",
              "refs": {
                  "trend": {"kind": "history", "as_of": as_of, "sessions": 20, "start": 44, "close": 50,
                            "url": "https://source.example/technical", "start_url": "https://source.example/start"},
                  "filing": {"kind": "results", "as_of": as_of, "url": "https://source.example/filing",
                             "facts": [{"period": ["2026-07-01", "2026-09-30"], "values": {"sales": [80, currency]},
                                        "accessions": ["accession"]}]},
                  "notice": {"kind": "exchange_notice", "as_of": as_of, "summary": "filing " * 300,
                             "url": "https://source.example/notice"},
              },
              "allowed": {"technical-short": ["trend"], "fundamentals-short": ["filing"], "cruxx": ["notice"]}}
    envelope = {"as_of": as_of, "portfolio": {"currency": currency}, "listings": {listing: packet}}
    model = compact_model_packet(envelope)
    row = model["listings"][listing]
    assert row["allowed"] == packet["allowed"]
    assert set(row["refs"]) == set(packet["refs"])
    assert row["refs"]["trend"]["close"] == 50
    assert row["refs"]["filing"]["facts"][0]["values"]["sales"] == [80, currency]
    assert len(row["refs"]["notice"]["summary"]) == 600
    assert "https://" not in json.dumps(model)
    assert "https://" in json.dumps(envelope)
    repair = compact_model_packet(envelope, {listing: ["technical-short"]})
    assert set(repair["listings"][listing]["refs"]) == {"trend"}


def test_rebalance_us_annual_evidence_retains_native_reporting_currency_and_cutoff():
    def observation(start, end, filed, accession, value, form):
        return {"start": start, "end": end, "filed": filed, "accn": accession, "val": value, "form": form}

    q1 = observation("2026-01-01", "2026-03-31", "2026-04-12", "q1", 50, "6-K")
    q2 = observation("2026-04-01", "2026-06-30", "2026-07-12", "q2", 55, "6-K")
    annual1 = observation("2024-01-01", "2024-12-31", "2025-02-20", "annual1", 180, "20-F")
    annual2 = observation("2025-01-01", "2025-12-31", "2026-03-10", "annual2", 200, "20-F")
    future = observation("2025-01-01", "2025-12-31", "2026-07-13", "future", 300, "20-F")
    issuer = {"facts_url": "https://data.sec.gov/example",
              "index": [{"accession": "q2", "as_of": "2026-07-12T17:00:00+00:00", "url": "https://www.sec.gov/example"}],
              "facts": {"ifrs-full": {"Revenue": {"units": {"EUR": [q1, q2, future]}}}}}
    cutoff = datetime(2026, 7, 13, 12, tzinfo=timezone.utc)

    [quarterly] = financials_us.rebalance_reports(issuer, cutoff)
    assert quarterly["reporting_currency"] == "EUR"
    assert not quarterly["medium_long_comparable"]

    issuer["facts"]["ifrs-full"]["Revenue"]["units"]["EUR"].extend([annual1, annual2])
    [report] = financials_us.rebalance_reports(issuer, cutoff)
    assert report["medium_long_comparable"]
    assert report["taxonomy"] == "ifrs-full"
    fact = next(row for row in report["facts"] if row["period"][1] == "2025-12-31")
    assert fact["values"]["Revenue"] == [200, "EUR"]
    assert fact["accessions"] == ["annual2"]


@pytest.mark.anyio
async def test_rebalance_india_uses_fresh_comparable_archive_before_network(monkeypatch):
    from app.domains.scorecards import filing_archive, rebalance_evidence, rebalance_filings

    cutoff = datetime.fromisoformat("2026-12-02T12:00:00+05:30")
    archived = {"kind": "results", "scope": "consolidated", "as_of": "2026-12-02T10:00:00+05:30",
                "url": "https://example.test/firm", "facts": [
                    {"period": ["2026-07-01", "2026-09-30"], "values": {"Revenue": [12, "INR"]}},
                    {"period": ["2025-07-01", "2025-09-30"], "values": {"Revenue": [10, "INR"]}},
                ]}
    monkeypatch.setattr(filing_archive, "lookup", AsyncMock(return_value=[archived]))
    nse, bse = AsyncMock(), AsyncMock()
    monkeypatch.setattr(rebalance_evidence, "filings", nse)
    monkeypatch.setattr(rebalance_filings, "bse_filings", bse)
    docs, gaps = await rebalance_filings.issuer_results(object(), None, "INE123456789", "FIRM", "123456", cutoff)
    assert docs == [archived] and gaps == []
    nse.assert_not_awaited()
    bse.assert_not_awaited()
