from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta

import httpx
import pytest

from app.domains.bottom_fishing import private_us
from app.domains.scorecards.us_market_sessions import NEW_YORK, session_schedule


def verified(ticker, exchange="NASDAQ", vendor=None):
    venue_mic = {"NASDAQ": "XNAS", "NYSE": "XNYS"}
    return {"instrument": f"{exchange}:{ticker}", "symbol": ticker, "vendor_symbol": vendor or ticker,
            "listing_mic": venue_mic[exchange], "security_id": f"CID-{exchange}-{ticker}", "share_class": "common"}


def test_shortened_us_session_and_no_backdated_adjustment_window():
    # Friday after Thanksgiving has the published 1 p.m. Eastern close.
    end = session_schedule(date(2026, 11, 27))[-1][1]
    assert end.hour == 13
    with pytest.raises(private_us.DataUnavailable, match="16 minutes"):
        private_us.session_window(end, end + timedelta(minutes=15))
    days = private_us.session_window(end, end + timedelta(minutes=16))
    assert len(days) == 21 and days[-1] == end.date() and date(2026, 11, 26) not in days
    with pytest.raises(private_us.DataUnavailable, match="current US session"):
        private_us.session_window(end, datetime(2026, 11, 30, 9, 30, tzinfo=NEW_YORK))


def test_ambiguous_alias_and_duplicate_cannot_be_assessed_twice():
    selected, missing = private_us.watchlist_mappings(
        ["SHARED", "NASDAQ:SHARED", "NASDAQ:SHARED"],
        [verified("SHARED"), verified("SHARED", "NYSE", "SHARED-B")],
    )
    assert list(selected) == ["NASDAQ:SHARED"]
    assert len(missing) == 2
    assert private_us.report(missing)["rows"] == []
    assert private_us.report([])["complete"] is False


@pytest.mark.asyncio
async def test_owner_mismatch_never_reads_alpaca(monkeypatch):
    monkeypatch.setenv("ALPACA_LTP_OWNER_USER_ID", "permitted")
    monkeypatch.setenv("ALPACA_LTP_ENABLED", "true")
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "placeholder")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "placeholder")
    monkeypatch.setattr(private_us, "redis_client", lambda: pytest.fail("A different owner cannot start provider operations"))
    assert private_us.available_symbols("another-user") == []
    result = await private_us.evaluate(None, "another-user", None, ["AAPL"])
    assert result["unknown"] == 1 and not result["complete"] and result["rows"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("anomaly", [None, "forward_adjustment", "missing_session", "duplicate_session"])
async def test_verified_close_uses_delayed_sip_and_retains_only_derived_metrics(monkeypatch, anomaly):
    close = session_schedule(date(2026, 11, 27))[-1][1]
    now = close + timedelta(minutes=20)
    days = private_us.session_window(close, now)
    prices = [100] + [80] * 19 + [85]
    fixture = [verified("EXAMPLE")]
    monkeypatch.setattr(private_us, "configured_for", lambda owner: owner == "test-owner")
    monkeypatch.setattr(private_us.alpaca_quotes, "read_verified_listings", lambda owner: {"listings": fixture})
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "placeholder")
    monkeypatch.setenv("ALPACA_DATA_SECRET_KEY", "placeholder")

    @asynccontextmanager
    async def redis():
        yield object()

    class Guard:
        def __init__(self, *args):
            self.base = self.cache = self.lock = self.stats = self.cooldown = "upstox:full-quotes:v1:example"

        async def admit(self):
            assert self.base == "alpaca:iex-display:v1:example"
            return True

    monkeypatch.setattr(private_us, "redis_client", redis)
    monkeypatch.setattr(private_us, "QuoteGuard", Guard)
    requests = []

    def response(request):
        assert request.method == "GET" and request.url.host == "data.alpaca.markets"
        assert request.url.path == "/v2/stocks/bars"
        query = request.url.params
        assert (query["symbols"], query["feed"], query["end"]) == ("EXAMPLE", "sip", close.isoformat())
        adjustment = query["adjustment"]
        requests.append(adjustment)
        bars = [{"t": datetime.combine(day, time.min, NEW_YORK).isoformat(), "c": price}
                for day, price in zip(days, prices, strict=True)]
        if adjustment != "raw":
            if anomaly == "forward_adjustment":
                bars[-1]["c"] = 84
            elif anomaly == "missing_session":
                bars.pop(1)
            elif anomaly == "duplicate_session":
                bars[1] = bars[0]
        return httpx.Response(200, json={"bars": {"EXAMPLE": bars}, "next_page_token": None})

    client = httpx.AsyncClient
    monkeypatch.setattr(private_us.httpx, "AsyncClient", lambda **args: client(transport=httpx.MockTransport(response), **args))
    assert private_us.available_symbols("test-owner") == ["NASDAQ:EXAMPLE"]
    result = await private_us.evaluate(None, "test-owner", close, ["EXAMPLE"], now=now)
    assert requests == ["raw", "split,dividend"]
    if anomaly:
        assert result["unknown"] == 1 and not result["complete"] and result["rows"] == []
    else:
        assert result["complete"] and result["total"] == 1
        assert result["rows"][0]["drawdown_percent"] == 15
        assert "close" not in result["rows"][0] and "prices" not in result["rows"][0]
