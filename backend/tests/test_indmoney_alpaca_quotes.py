"""No credentials, network or account operations; only fake market-data transport."""
import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from app.domains.indmoney_us import alpaca_quotes as quotes

NOW = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
LISTING = {"instrument": "NASDAQ:ABC", "symbol": "ABC", "listing_mic": "XNAS", "share_class": "common", "security_id": "fixture:ABC:common:XNAS", "vendor_symbol": "ABC", "currency": "USD", "verified": True}


def test_request_is_fixed_read_only_iex_usd_no_trading_endpoints():
    with httpx.Client() as client:
        request = quotes.build_request(client, ["ABC", "ABC"], "dummy-id", "dummy-secret")
    assert request.method == "GET"
    assert str(request.url).startswith("https://data.alpaca.markets/v2/stocks/snapshots?")
    assert dict(request.url.params) == {"symbols": "ABC", "feed": "iex", "currency": "USD"}
    assert request.headers["APCA-API-KEY-ID"] == "dummy-id"


def test_verified_mapping_requires_mic_usd_class_and_unique_vendor_symbol():
    assert quotes.verified_listings([LISTING]) == {"NASDAQ:ABC": LISTING}
    for patch in ({"verified": False}, {"listing_mic": "XNYS"}, {"currency": "INR"}, {"share_class": ""}, {"security_id": ""}, {"instrument": "US:ABC"}):
        assert quotes.verified_listings([{**LISTING, **patch}]) == {}
    assert quotes.verified_listings([LISTING, LISTING]) == {}
    other = {**LISTING, "instrument": "NYSE:ABC", "listing_mic": "XNYS"}
    assert quotes.verified_listings([LISTING, other]) == {}


def normalize(trade):
    return quotes.normalize_snapshots({"ABC": {"latestTrade": trade}}, {"NASDAQ:ABC": LISTING}, NOW)


def test_trade_timestamp_receipt_iex_execution_and_primary_listing_are_distinct():
    row = normalize({"p": 123.5, "t": (NOW - timedelta(seconds=2)).isoformat(), "x": "V"})[0]
    assert row["price"] == 123.5
    assert row["feed"] == "iex" and row["currency"] == "USD"
    assert row["listing_mic"] == "XNAS"
    assert row["as_of"] != row["received_at"]
    assert row["coverage"] == "IEX only; not consolidated US market LTP"
    assert row["eligible_for_readiness"] is False  # no verified holiday/calendar gate


def test_only_current_scope_and_valid_two_sided_iex_prices_can_supply_a_midpoint():
    top = {"bp": 123, "ap": 124, "bx": "V", "ax": "V", "bs": 3, "as": 2, "t": NOW.isoformat()}

    def normalize_top(quote):
        return quotes.normalize_snapshots({"ABC": {"latestQuote": quote}}, {"NASDAQ:ABC": LISTING}, NOW)

    row, = normalize_top(top)
    assert row["price"] == 123.5 and row["price_kind"] == "bid_ask_midpoint"
    assert row["as_of"] == top["t"] and row["listing_mic"] == "XNAS"
    assert row["eligible_for_readiness"] is False
    for patch in ({"bp": 0}, {"ap": 122}, {"as": 0}, {"bs": True}, {"ax": "Q"}, {"t": None}, {"t": (NOW + timedelta(seconds=1)).isoformat()}):
        assert normalize_top({**top, **patch}) == []


@pytest.mark.parametrize("patch", [{"p": 0}, {"p": -1}, {"p": True}, {"p": float("inf")}, {"p": float("nan")}, {"t": None}, {"t": "2026-11-02T15:00:00"}, {"t": "2026-11-02T15:00:01Z"}, {"x": "Q"}])
def test_invalid_or_undated_or_other_feed_trades_stay_unavailable(patch):
    assert normalize({"p": 1, "t": NOW.isoformat(), "x": "V", **patch}) == []


def test_missing_or_extra_vendor_symbol_rejects_scope():
    assert quotes.normalize_snapshots({}, {"NASDAQ:ABC": LISTING}, NOW) == []
    assert quotes.normalize_snapshots({"OTHER": {"latestTrade": {"p": 1, "t": NOW.isoformat(), "x": "V"}}}, {"NASDAQ:ABC": LISTING}, NOW) == []


def test_unconfigured_or_other_owner_never_reaches_transport(monkeypatch):
    monkeypatch.delenv("ALPACA_LTP_ENABLED", raising=False)
    result = asyncio.run(quotes.read_alpaca_quotes(999, ["NASDAQ:ABC"]))
    assert result["quotes"] == [] and "not configured" in result["missing"][0]["reason"]
    monkeypatch.setenv("ALPACA_LTP_ENABLED", "true")
    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "123")
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "dummy")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "dummy")
    assert quotes.configured_for(999) is False
    assert quotes.configured_for(123) is True


def test_instrument_validation_is_bounded_and_does_not_guess_us_venue():
    for instruments in ([], ["US:ABC"], ["NASDAQ:ABC"] * 51, ["NASDAQ:../orders"]):
        with pytest.raises(ValueError):
            quotes.validate_instruments(instruments)

@pytest.mark.parametrize("status", [200, 401, 403, 429])
def test_mock_transport_is_data_only_and_rate_errors_fail_closed(monkeypatch, status):
    import json
    from app.domains.zerodha import upstox_quote_guard as guard_module
    monkeypatch.setenv("ALPACA_LTP_ENABLED", "true")
    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "123")
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "dummy-id")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "dummy-secret")
    monkeypatch.setenv("ALPACA_LTP_LISTINGS_JSON", json.dumps([LISTING]))
    seen, cooldown = [], []
    class Context:
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
    class Guard:
        def __init__(self, *_):
            for field in ("base", "cache", "lock", "stats", "cooldown"):
                setattr(self, field, "upstox:full-quotes:v1:fixture:" + field)
        async def run(self, fetch): return await fetch(self)
        async def admit(self): return True
        async def backoff(self, value): cooldown.append(value)
    monkeypatch.setattr(guard_module, "redis_client", Context)
    monkeypatch.setattr(guard_module, "QuoteGuard", Guard)
    def transport(request):
        seen.append(request)
        current = datetime.now(timezone.utc)
        trade = {"p": 123.5, "t": (current - timedelta(minutes=3)).isoformat(), "x": "V"}
        top = {"bp": 124, "ap": 125, "bx": "V", "ax": "V", "bs": 3, "as": 2, "t": current.isoformat()}
        return httpx.Response(status, headers={"Retry-After": "61"}, json={"ABC": {"latestTrade": trade, "latestQuote": top}})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(quotes.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(transport), **kwargs))
    result = asyncio.run(quotes.read_alpaca_quotes(123, ["NASDAQ:ABC"]))
    assert len(seen) == 1 and seen[0].method == "GET"
    assert seen[0].url.host == "data.alpaca.markets"
    assert seen[0].url.params["feed"] == "iex"
    assert bool(result["quotes"]) is (status == 200)
    assert bool(result["quote_estimates"]) is (status == 200)
    if status == 200:
        trade, = result["quotes"]
        midpoint, = result["quote_estimates"]
        assert (trade["price"], trade["stale"]) == (123.5, True)
        assert (midpoint["price"], midpoint["stale"]) == (124.5, False)
        assert trade["as_of"] < midpoint["as_of"] <= result["checked_at"]
    assert cooldown == (["61"] if status == 429 else [])
    assert "dummy-secret" not in json.dumps(result)


def test_existing_nonsecret_listing_metadata_is_owner_bound_and_does_not_read_credentials(monkeypatch):
    import json
    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "123")
    monkeypatch.setenv("ALPACA_LTP_LISTINGS_JSON", json.dumps([{**LISTING, "unexpected_private_field": "not returned"}]))
    monkeypatch.delenv("ALPACA_DATA_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_DATA_SECRET_KEY", raising=False)
    monkeypatch.delenv("ALPACA_LTP_ENABLED", raising=False)
    assert quotes.read_verified_listings(123) == {"listings": [LISTING], "reason": None}
    assert quotes.read_verified_listings(456)["listings"] == []
    monkeypatch.setenv("ALPACA_LTP_LISTINGS_JSON", "invalid")
    assert quotes.read_verified_listings(123)["listings"] == []


def test_display_listing_fallback_uses_only_unique_exact_equity_rows(monkeypatch):
    import json
    from app.domains.scorecards import csv_import_identity

    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "123")
    monkeypatch.setenv("ALPACA_LTP_LISTINGS_JSON", json.dumps([LISTING]))
    reads = []

    def equity(instrument):
        venue, symbol = instrument.split(":")
        return {"symbol": symbol, "directory": "Nasdaq and SEC equity directories", "identity": {
            "instrument": instrument, "symbol": symbol, "listing_mic": quotes.MIC[venue],
            "security_id": f"SEC:1000:{symbol}", "share_class": symbol,
        }}

    async def directory_for(market, owner, now, *, requested_symbols):
        reads.append((market, owner))
        assert "NEW" in requested_symbols and "ABC" not in requested_symbols
        return [equity(key) for key in ("NASDAQ:NEW", "NASDAQ:MOVED", "NASDAQ:DUAL", "NYSE:DUAL", "NYSE:ABC", "NYSE:CL.A")], []

    monkeypatch.setattr(csv_import_identity, "directory_for", directory_for)
    requested = ["NASDAQ:ABC", "NASDAQ:NEW", "NYSE:MOVED", "NYSE:DUAL", "NYSE:ABC", "NYSE:CL.A"]
    assert asyncio.run(quotes.resolve_display_listings(321, requested)) == {}
    assert asyncio.run(quotes.resolve_display_listings(123, ["NASDAQ:ABC"])) == {"NASDAQ:ABC": LISTING}
    assert reads == []

    result = asyncio.run(quotes.resolve_display_listings(123, requested))
    assert reads == [("us", 123)]
    assert result == {"NASDAQ:ABC": LISTING, "NASDAQ:NEW": {
        **equity("NASDAQ:NEW")["identity"], "vendor_symbol": "NEW", "verified": True, "currency": "USD",
    }}

