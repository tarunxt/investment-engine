from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.domains.bottom_fishing import upstox_data, upstox_screen as screen


NOW = datetime(2026, 12, 3, 12, 30, tzinfo=screen.INDIA)
NSE = "NSE_EQ|INE179A01014"
BSE = "BSE_EQ|INE121A01024"
REJECTED = "NSE_EQ|INE002A01018"
STALE = "NSE_EQ|INE101A01026"


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


class Cache:
    def __init__(self):
        self.data = {}

    async def mget(self, keys):
        return [self.data.get(key) for key in keys]

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, *, ex):
        assert ex > 0
        self.data[key] = value


def listing(key, name, series="EQ"):
    return {"isin": key.split("|")[1], "series": series, "name": name}


def quote(price, at=NOW):
    return {"price": price, "price_at": at.isoformat()}


@pytest.fixture
def providers(monkeypatch):
    master = {"NSE:ONE": listing(NSE, "One"), "BSE:ONE": listing(NSE, "One", "A"),
              "BSE:TWO": listing(BSE, "Two", "A"), "NSE:THREE": listing(REJECTED, "Three"),
              "NSE:FOUR": listing(STALE, "Four")}
    prices = {NSE: quote(110), BSE: quote(115), REJECTED: quote(50), STALE: quote(130, NOW - timedelta(days=1))}
    facts = AsyncMock(return_value={})
    history = AsyncMock(return_value={})
    monkeypatch.setattr(screen, "datetime", FixedTime)
    monkeypatch.setattr(screen, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(screen.market, "calendar", AsyncMock(return_value=[]))
    monkeypatch.setattr(upstox_data, "quotes", AsyncMock(return_value=prices))
    monkeypatch.setattr(upstox_data, "fundamentals", facts)
    monkeypatch.setattr(upstox_data, "history", history)
    return facts, history, prices


async def scan(cache, query, *, owner=123, latest_results=False, codes=()):
    return await screen.run_scan(None, None, cache, owner=owner, token="test-token", query_text=query,
                                 latest_results=latest_results, now=NOW, codes=codes)


@pytest.mark.asyncio
async def test_private_upstox_report_reconciles_universe_and_never_fills_missing_cap(providers):
    facts, history, _ = providers

    async def fetch(client, guard, token, isin, fields, *, as_of):
        assert fields == {"cap", "roce"}
        if isin == NSE.split("|")[1]:
            return {"shares": 40_000_000, "shares_period": "2026-03-31", "shares_as_of": as_of.isoformat(), "roce": 15}
        return {"roce": 30}  # No verified share count.

    facts.side_effect = fetch
    result = await scan(Cache(), "Current price > 100 AND Market Capitalization > 300 AND Return on capital employed > 10")
    assert result["universe"] == 4  # NSE is used for the dual listing.
    assert (result["matched"], result["rejected"], result["unresolved"]) == (1, 1, 2)
    assert result["evidence_gaps"] == {"Market Capitalization": 1, "Current-session quote": 1}
    assert result["market_session"] == "2026-12-03"
    assert result["markets"]["BSE"] == dict(universe=1, matched=0, rejected=0, unresolved=1)
    assert result["rows"] == [dict(symbol="ONE", exchange="NSE", name="One", price=110,
                                   price_at=NOW.isoformat(), roce=15)]
    assert facts.await_count == 2
    history.assert_not_awaited()


@pytest.mark.asyncio
async def test_intraday_requotes_and_reuses_only_the_owners_cached_evidence(providers):
    facts, _, prices = providers
    facts.return_value = {"roce": 15}
    cache = Cache()
    query = "Current price > 100 AND Return on capital employed > 10"

    first = await scan(cache, query)
    prices[NSE] = quote(70)
    second = await scan(cache, query)
    assert first["matched"] == 2 and second["matched"] == 1
    assert facts.await_count == 2
    assert upstox_data.quotes.await_count == 2
    assert (await scan(cache, query, owner=321))["matched"] == 1
    assert facts.await_count == 3


@pytest.mark.asyncio
async def test_cold_loading_rotates_across_listings_even_when_fields_are_missing(providers, monkeypatch):
    facts, _, _ = providers
    monkeypatch.setattr(screen, "COLD_LISTING_LIMIT", 1)
    cache = Cache()
    query = "Current price > 100 AND Market Capitalization > 300"
    first = await scan(cache, query)
    second = await scan(cache, query)
    assert first["cold_listings_attempted"] == second["cold_listings_attempted"] == 1
    assert first["cold_listings_waiting"] == second["cold_listings_waiting"] == 2
    assert [call.args[3] for call in facts.await_args_list] == [BSE.split("|")[1], NSE.split("|")[1]]


@pytest.mark.asyncio
async def test_macd_uses_completed_prior_days_and_latest_quarter_is_independent(providers):
    facts, history, _ = providers
    prior = date(2026, 12, 2)
    history.return_value = {**{prior - timedelta(days=i): 90.0 for i in range(60)}, NOW.date(): 10_000.0}
    facts.side_effect = lambda client, guard, token, isin, fields, **kwargs: (
        {"quarter": "Sep 2026"} if isin == NSE.split("|")[1] else {"quarter": "Jun 2026"})
    result = await scan(Cache(), "Current price > 100 AND MACD > MACD Previous Day", latest_results=True)
    assert result["matched"] == 1 and result["rejected"] == 2 and result["unresolved"] == 1
    assert result["rows"][0]["macd"] == pytest.approx(20 * (2 / 13 - 2 / 27))
    assert [call.args[4] for call in history.await_args_list] == [prior]


@pytest.mark.asyncio
async def test_quote_cooldown_reports_pending_instead_of_rejecting_market(providers):
    facts, _, _ = providers
    upstox_data.quotes.side_effect = upstox_data.UpstoxUnavailable("rate_limit")
    result = await scan(Cache(), "Current price > 100")
    assert (result["matched"], result["rejected"], result["unresolved"]) == (0, 0, 4)
    assert result["evidence_gaps"] == {"Current-session quote": 4}
    assert result["warnings"] == ["Upstox limited requests. Some evidence is pending."]
    facts.assert_not_awaited()


@pytest.mark.asyncio
async def test_targeted_comparison_preserves_decisive_filters_and_bse_identity(providers):
    facts, _, _ = providers
    facts.return_value = {"roce": 15}
    screen.technical_instruments.return_value["BSE:TWO"]["exchange_token"] = "543363"
    result = await scan(Cache(), "(Current price > 100 AND Return on capital employed > 10) OR Current price > 120",
                        codes=["THREE", "543363", "FOUR", "UNKNOWN"])
    assert list(upstox_data.quotes.await_args.args[-1]) == [BSE, STALE, REJECTED]
    assert (result["universe"], result["matched"], result["rejected"], result["unresolved"]) == (3, 1, 1, 1)
    assert result["comparison"] == [
        dict(code="THREE", listing="NSE:THREE", name="Three", status="rejected",
             reasons=["Current price > 100 (values 50, 100)", "Current price > 120 (values 50, 120)"]),
        dict(code="543363", listing="BSE:TWO", name="Two", status="matched", reasons=[]),
        dict(code="FOUR", listing="NSE:FOUR", name="Four", status="unresolved", reasons=["Current-session quote"]),
        dict(code="UNKNOWN", status="unmapped", reasons=["No unique eligible Upstox listing"]),
    ]


def test_preopen_uses_prior_session_and_rejects_future_trades():
    preopen = NOW.replace(hour=9, minute=0)
    assert screen.market_days(preopen, [], "NSE")[0] == date(2026, 12, 2)
    assert screen.valid_quote(quote(100, NOW + timedelta(seconds=1)), NOW.date(), NOW) == {}
