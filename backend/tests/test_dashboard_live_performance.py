from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from fakeredis import FakeServer
from fakeredis.aioredis import FakeRedis
import pytest

from app.core.recovery import recovery_http_allowed
from app.domains.dashboard import live_performance, tasks
from app.domains.dashboard.benchmarks import INDICES
from app.domains.dashboard.live_performance import india_portfolio, keep_newest, latest_window, live_key, us_portfolio
from app.domains.dashboard.live_quotes import (
    add_cached_equity_closes, broker_indices, public_quote_key, source_mark, upstox_indices, yahoo_mark, yahoo_listing_symbol,
)
from app.domains.dashboard.pnl_benchmarks import PRICE_MAP, index_key
from app.domains.dashboard.schemas import DashboardLiveData, DashboardLiveIndex, DashboardLivePortfolio
from app.domains.zerodha.upstox_quotes import INDEX_KEYS, normalize_indices


INDIA_NOW = datetime(2026, 12, 11, 3, 49, tzinfo=UTC)
US_NOW = datetime(2026, 12, 11, 14, 35, tzinfo=UTC)


def test_first_india_quotes_and_sensex_identity():
    window = latest_window("india", INDIA_NOW)
    assert window.day == date(2026, 12, 11)
    raw = {
        "NSE:NIFTY 50": dict(timestamp="2026-12-11 09:18:57", last_price=25250, ohlc={"close": 25000}),
        "BSE:SENSEX": dict(timestamp="2026-12-10 15:29:59", last_price=84000, ohlc={"close": 83000}),
    }
    result = broker_indices(raw, window, INDIA_NOW)
    assert set(result) == {"nifty"}
    assert result["nifty"].benchmark().change_pct == pytest.approx(1)
    assert result["nifty"].benchmark().as_of.hour == 9
    row = dict(instrument_token=INDEX_KEYS["sensex"], timestamp="2026-12-11T09:18:59+05:30",
               last_price=83000, ohlc={"close": 82900})
    assert normalize_indices({"BSE_INDEX:SENSEX": row}, INDEX_KEYS)[0]["instrument"] == "sensex"
    assert normalize_indices({"first": row, "duplicate": row}, INDEX_KEYS) == []


@pytest.mark.asyncio
async def test_upstox_index_moves_use_the_previous_session_close():
    window = latest_window("india", INDIA_NOW)
    levels = {"nifty": 25_649.70, "sensex": 83_625.26}
    previous_closes = {"nifty": 25_719.45, "sensex": 83_839.77}
    raw = {
        key: dict(instrument_token=instrument, last_price=levels[key],
                  timestamp="2026-12-11T09:18:59+05:30", ohlc={"close": levels[key]})
        for key, instrument in INDEX_KEYS.items()
    }
    marks = upstox_indices(normalize_indices(raw, INDEX_KEYS), window, INDIA_NOW)
    assert {key: mark.benchmark().level for key, mark in marks.items()} == levels
    assert all(mark.benchmark().change_pct is None for mark in marks.values())

    async with FakeRedis(decode_responses=True) as cache:
        for key, close in previous_closes.items():
            await cache.set(index_key("india", key), PRICE_MAP.dump_json({
                window.previous: close, window.day: levels[key],
            }))
            await cache.set(index_key("india", key) + ":checked", "1")
        await live_performance.add_india_index_closes(cache, None, marks, window, INDIA_NOW)

    for key, mark in marks.items():
        assert mark.previous_close == previous_closes[key]
        assert mark.benchmark().change_pct == pytest.approx(100 * (levels[key] / previous_closes[key] - 1))


def test_us_index_uses_regular_market_time_before_first_complete_bar():
    window = latest_window("us", US_NOW)
    index = INDICES["us"][0]
    previous = datetime(2026, 12, 10, 14, 30, tzinfo=UTC)
    payload = {
        "meta": {
            "symbol": index.symbol, "exchangeName": "NIM", "currency": "USD", "instrumentType": "INDEX",
            "exchangeTimezoneName": "America/New_York",
            "regularMarketTime": int(US_NOW.timestamp()), "regularMarketPrice": 10100,
        },
        "timestamp": [int(previous.timestamp()), int(window.opening.timestamp())],
        "indicators": {"quote": [{"close": [10000, 9999]}]},
    }
    result = yahoo_mark(payload, index, window, US_NOW)
    assert result.as_of == US_NOW
    assert result.benchmark().change_pct == pytest.approx(1)
    payload["meta"]["regularMarketTime"] = int(previous.timestamp())
    assert yahoo_mark(payload, index, window, US_NOW) is None


@pytest.mark.asyncio
async def test_kite_day_and_total_pnl_count_unsettled_shares():
    raw = [dict(tradingsymbol="TEST", exchange="NSE", quantity=2, t1_quantity=3,
                last_price=110, close_price=100, average_price=80, pnl=150, day_change=10)]
    model = await india_portfolio(raw, latest_window("india", INDIA_NOW), INDIA_NOW)
    assert model.day_pnl == 50
    assert model.day_pct == 10
    assert model.market_value == 550
    assert model.total_pnl == 150
    assert model.total_pct == 37.5
    assert model.movers.gainers[0].symbol == "TEST"
    assert model.holdings[0].quantity == 5
    assert model.holdings[0].value == 550
    assert model.holdings[0].cost == 400
    assert model.holdings[0].day_pnl == 50


@pytest.mark.asyncio
async def test_us_daily_and_total_estimates_require_complete_quotes():
    window = latest_window("us", US_NOW)
    snapshot = SimpleNamespace(captured_at=window.opening)
    positions = {"NYSE:TEST": 2.5, "NASDAQ:OTHER": 1}
    rows = [
        {"listing": "NYSE:TEST", "symbol": "TEST", "name": "Test", "cost": 240},
        {"listing": "NASDAQ:OTHER", "symbol": "OTHER", "name": "Other", "cost": 40},
    ]
    first = source_mark(110, 100, window.opening, "alpaca_iex", window, US_NOW)
    other = source_mark(50, 45, US_NOW, "yahoo_finance", window, US_NOW)
    assert await us_portfolio(snapshot, positions, rows, {"NYSE:TEST": first}) is None
    model = await us_portfolio(snapshot, positions, rows, {"NYSE:TEST": first, "NASDAQ:OTHER": other})
    assert model.day_pnl == 30
    assert model.total_pnl == 45
    assert model.market_value == 325
    assert model.as_of == window.opening
    assert model.sources == ["alpaca_iex", "yahoo_finance"]
    assert len(model.movers.gainers) == 2
    assert model.holdings[0].value == 275
    assert model.holdings[0].day_pct == pytest.approx(10)
    partial = await live_performance.partial_us_portfolio(snapshot, positions, rows, {"NYSE:TEST": first})
    assert partial.day_pct is None
    assert partial.partial_day_pnl == 25
    assert partial.partial_day_pct == 10
    assert partial.market_value is None
    assert partial.movers.missing_changes == 1
    assert partial.holdings[1].price is None
    legacy = DashboardLiveData(portfolio=model).model_dump_json(exclude={"portfolio": {"market_value"}})
    assert live_performance.cached_data(legacy).portfolio.market_value == 325


@pytest.mark.asyncio
async def test_saved_kite_units_are_repriced_with_exact_venue_closes(monkeypatch):
    from app.infrastructure.database import all_models  # noqa: F401

    window = latest_window("india", INDIA_NOW)
    captured = datetime(2026, 12, 10, 16, tzinfo=UTC)
    rows = [
        dict(tradingsymbol="FIRST", exchange="NSE", isin="INE000000001", quantity=2, t1_quantity=1, average_price=50),
        dict(tradingsymbol="SECOND", exchange="BSE", isin="INE000000002", quantity=2, t1_quantity=0, average_price=40),
    ]
    snapshot = SimpleNamespace(holdings=rows, holdings_count=2, captured_at=captured)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def scalar(self, query):
            assert 42 in query.compile().params.values()
            return snapshot

    async def quote(cache, client, listing, window, **kwargs):
        price = 110 if listing == "NSE:FIRST" else 48
        return source_mark(price, None, INDIA_NOW, "yahoo_finance", window, INDIA_NOW)

    async def official_close(client, cache, venue, day):
        assert venue == "BSE" and day == "2026-12-10"
        return {"NSE_EQ|INE000000002": {"price": 80}, "BSE_EQ|INE000000002": {"price": 50}}

    async def upstox(owner, listings, username=None):
        assert owner == 42 and listings == ["BSE:SECOND", "NSE:FIRST"]
        traded_at = INDIA_NOW.replace(second=20).isoformat()
        return [
            dict(instrument="NSE:FIRST", isin="INE000000001", price=112, as_of=traded_at),
            dict(instrument="BSE:SECOND", isin="INE000000003", price=500, as_of=traded_at),
        ]

    async def names(isins):
        return {}

    monkeypatch.setattr(live_performance, "public_quote", quote)
    monkeypatch.setattr(live_performance, "exchange_close", official_close)
    monkeypatch.setattr(live_performance, "read_upstox_quotes", upstox)
    monkeypatch.setattr("app.domains.dashboard.portfolio_performance.read_india_company_names", names)
    async with FakeRedis(decode_responses=True) as cache:
        prior = latest_window("india", captured)
        first_close = source_mark(100, 98, prior.close, "yahoo_finance", prior, captured)
        await cache.set(public_quote_key("NSE:FIRST", window.previous, True), first_close.model_dump_json())
        result = await live_performance.india_public_portfolio(cache, None, 42, window, session_factory=Session)

        async def unavailable_close(*args):
            return {}

        monkeypatch.setattr(live_performance, "exchange_close", unavailable_close)
        partial = await live_performance.india_public_portfolio(cache, None, 42, window, session_factory=Session)

    assert result.holdings_as_of == captured
    assert result.market_value == 432
    assert result.total_pnl == 202
    assert result.day_pnl == 32
    assert result.day_pct == pytest.approx(8)
    assert [row.source for row in result.holdings] == ["upstox", "yahoo_finance"]
    assert result.partial_day_pct is None
    assert partial.market_value == 432
    assert partial.day_pct is None
    assert partial.partial_day_pnl == 36 and partial.partial_day_pct == 12


@pytest.mark.asyncio
async def test_previous_close_cache_keeps_sessions_and_listings_separate():
    window = latest_window("us", US_NOW)
    prior = latest_window("us", window.opening.replace(day=10))
    mark = source_mark(105, None, US_NOW, "alpaca_iex", window, US_NOW)
    close = source_mark(100, None, prior.close, "yahoo_finance", prior, prior.close)
    async with FakeRedis(decode_responses=True) as cache:
        await cache.set(public_quote_key("NYSE:TEST", prior.day, False), close.model_dump_json())
        await cache.set(public_quote_key("NASDAQ:TEST", prior.day, True), close.model_dump_json())
        await add_cached_equity_closes(cache, {"NYSE:TEST": mark}, prior.day)
        assert mark.previous_close is None
        await cache.set(public_quote_key("NYSE:TEST", prior.day, True), close.model_dump_json())
        await add_cached_equity_closes(cache, {"NYSE:TEST": mark}, prior.day)
        assert mark.previous_close == 100


def test_lagging_feed_cannot_replace_fresher_us_pnl_for_the_same_holdings():
    window = latest_window("us", US_NOW)
    good = DashboardLivePortfolio(as_of=US_NOW, holdings_as_of=window.opening, sources=["alpaca_iex"], day_pnl=3)
    older = DashboardLivePortfolio(as_of=window.opening, holdings_as_of=window.opening, sources=["yahoo_finance"], day_pnl=2)
    existing = DashboardLiveData(portfolio=good, portfolio_status="ready")
    assert keep_newest(existing, DashboardLiveData(portfolio=older, portfolio_status="ready")).portfolio == good
    changed = older.model_copy(update={"holdings_as_of": US_NOW})
    assert keep_newest(existing, DashboardLiveData(portfolio=changed, portfolio_status="ready")).portfolio == changed


@pytest.mark.asyncio
async def test_live_reads_coalesce_and_finalize_after_close_delay(monkeypatch):
    server = FakeServer()
    publish = Mock()

    class Clock(datetime):
        current = INDIA_NOW

        @classmethod
        def now(cls, tz=UTC):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(live_performance, "datetime", Clock)
    monkeypatch.setattr(live_performance, "redis_client", lambda: FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(tasks.collect_live_performance, "apply_async", publish)
    async with live_performance.redis_client() as cache:
        data = DashboardLiveData(indices={
            "nifty": DashboardLiveIndex(level=25000, change_pct=0.0, as_of=INDIA_NOW, source="kite"),
        })
        await cache.set(live_key(10, "india", "2026-12-11"), data.model_dump_json())

    first = await live_performance.read_live_performance(10, None, "india")
    repeated = await live_performance.read_live_performance(10, None, "india")
    different_owner = await live_performance.read_live_performance(12, None, "india")
    us_closed = await live_performance.read_live_performance(10, None, "us")
    assert first.market_open and first.indices["nifty"].change_pct == 0
    assert first.indices == repeated.indices and not different_owner.indices
    assert not us_closed.market_open and us_closed.day == date(2026, 12, 10)
    Clock.current = datetime(2026, 12, 11, 10, 1, tzinfo=UTC)
    async with live_performance.redis_client() as cache:
        data.portfolio = DashboardLivePortfolio(as_of=INDIA_NOW, sources=["yahoo_finance"], market_value=100)
        await cache.set(live_key(13, "india", "2026-12-11"), data.model_dump_json())
    closed = await live_performance.read_live_performance(13, None, "india")
    assert not closed.market_open and publish.call_count == 3
    assert closed.portfolio_intraday and not closed.regular_close and closed.portfolio.market_value == 100
    Clock.current = datetime(2026, 12, 11, 10, 16, tzinfo=UTC)
    await live_performance.read_live_performance(13, None, "india")
    await live_performance.read_live_performance(13, None, "india")
    assert publish.call_count == 4
    assert [call.kwargs["args"][0] for call in publish.call_args_list] == [10, 12, 10, 13]
    assert recovery_http_allowed("GET", "/dashboard/performance/india/live")
    assert not recovery_http_allowed("POST", "/dashboard/performance/india/live")


def test_yahoo_fallback_uses_qualified_indian_listing():
    assert yahoo_listing_symbol("NSE:TEST") == "TEST.NS"
    assert yahoo_listing_symbol("BSE:TEST") == "TEST.BO"
    assert yahoo_listing_symbol("NYSE:BRK.B") == "BRK-B"
    window = latest_window("india", INDIA_NOW)
    payload = {
        "meta": {"symbol": "TEST.NS", "currency": "INR", "exchangeName": "NSI",
                 "instrumentType": "EQUITY", "regularMarketPrice": 110,
                 "regularMarketTime": int(INDIA_NOW.timestamp())},
        "timestamp": [int(datetime(2026, 12, 10, 9, tzinfo=UTC).timestamp())],
        "indicators": {"quote": [{"close": [100]}]},
    }
    mark = yahoo_mark(payload, "NSE:TEST", window, INDIA_NOW)
    assert mark and mark.benchmark().change_pct == pytest.approx(10)
    assert yahoo_mark(payload, "BSE:TEST", window, INDIA_NOW) is None


@pytest.mark.parametrize("market, listing, exchange, currency, old, close, extended", [
    ("us", "NYSE:TDY", "NYQ", "USD", 658.51, 665.99, 660.26),
    ("india", "NSE:PERSISTENT", "NSI", "INR", 6195, 6429, 6322.5),
])
def test_final_regular_close_uses_two_completed_daily_bars(market, listing, exchange, currency, old, close, extended):
    now = datetime(2026, 12, 19, 11, tzinfo=UTC)
    window = latest_window(market, now)
    payload = {
        "meta": {"symbol": yahoo_listing_symbol(listing), "exchangeName": exchange, "currency": currency,
                 "instrumentType": "EQUITY", "regularMarketPrice": extended,
                 "regularMarketTime": int(now.timestamp()), "postMarketPrice": extended},
        "timestamp": [
            int(datetime(2026, 12, 17, 15, tzinfo=UTC).timestamp()),
            int(datetime(2026, 12, 18, 15, tzinfo=UTC).timestamp()),
        ],
        "indicators": {"quote": [{"close": [old, close]}]},
    }
    mark = yahoo_mark(payload, listing, window, now, final_close=True)
    assert mark and mark.price == close and mark.previous_close == old
    assert mark.as_of == window.close
    assert mark.benchmark().change_pct == pytest.approx(100 * (close / old - 1))
    assert yahoo_mark(payload, listing, window, window.close, final_close=True) is None
    payload["indicators"]["quote"][0]["close"][1] = None
    assert yahoo_mark(payload, listing, window, now, final_close=True) is None


@pytest.mark.asyncio
async def test_saved_indmoney_moves_are_never_published_as_regular_session_changes():
    from app.domains.dashboard.portfolio_performance import saved_movers
    snapshot = SimpleNamespace(holdings=[{"symbol": "TDY", "quantity": 1,
        "market_change_percent": -0.86}], holdings_count=1, captured_at=US_NOW,
        parse_status="parsed", reported_holdings_count=1)
    movers = await saved_movers(snapshot, "us")
    assert movers.missing_changes == 1
    assert not movers.gainers and not movers.losers


@pytest.mark.asyncio
async def test_bare_indmoney_ticker_keeps_its_verified_exchange_in_both_mover_projections():
    now = datetime(2026, 12, 19, 11, tzinfo=UTC)
    window = latest_window("us", now)
    payload = {
        "meta": {"symbol": "TEST", "exchangeName": "NYQ", "currency": "USD", "instrumentType": "EQUITY"},
        "timestamp": [int(datetime(2026, 12, day, 15, tzinfo=UTC).timestamp()) for day in (17, 18)],
        "indicators": {"quote": [{"close": [100, 110]}]},
    }
    mark = yahoo_mark(payload, "US:TEST", window, now, final_close=True)
    assert mark is not None and mark.listing_exchange == "NYSE"
    assert yahoo_mark(payload, "NASDAQ:TEST", window, now, final_close=True) is None

    snapshot = SimpleNamespace(captured_at=window.close)
    positions = {"US:TEST": 0.75}
    rows = [dict(listing="US:TEST", symbol="TEST", name="Test Company", cost=75)]
    marks = {"US:TEST": mark}
    complete = await us_portfolio(snapshot, positions, rows, marks)
    partial = await live_performance.partial_us_portfolio(snapshot, positions, rows, marks)
    for result in (complete, partial):
        assert result is not None
        assert result.holdings[0].exchange == "NYSE"
        assert result.movers.gainers[0].exchange == "NYSE"

    payload["meta"]["exchangeName"] = "OTC"
    assert yahoo_mark(payload, "US:TEST", window, now, final_close=True) is None


def test_ambiguous_us_snapshot_returns_are_excluded_from_closing_history():
    from app.domains.dashboard.pnl_history import broker_days, broker_market_values
    assert broker_days("us", [None], {}) == {}
    assert broker_market_values("us", [None], {}) == {}


@pytest.mark.parametrize("market,key,previous,closing", [
    ("india", "sensex", 83586.55, 83654.40),
    ("us", "sp500", 7196.60, 7301.33),
    ("us", "dow", 48973.79, 49574.63),
])
def test_closed_index_uses_daily_bars_not_stale_intraday_metadata(market, key, previous, closing):
    now = datetime(2026, 12, 19, 11, tzinfo=UTC)
    window = latest_window(market, now)
    spec = next(index for index in INDICES[market] if index.key == key)
    payload = {"meta": {"symbol": spec.symbol, "exchangeName": spec.exchange,
        "currency": spec.currency, "instrumentType": "INDEX", "exchangeTimezoneName": spec.zone.key,
        "regularMarketPrice": previous * 1.013},
        "timestamp": [int(datetime(2026, 12, d, 15, tzinfo=UTC).timestamp()) for d in (17, 18)],
        "indicators": {"quote": [{"close": [previous, closing]}]}}
    mark = yahoo_mark(payload, spec, window, now, final_close=True)
    assert mark and mark.benchmark().change_pct == pytest.approx(100 * (closing / previous - 1))


@pytest.mark.parametrize("market,now", [("india", INDIA_NOW), ("us", US_NOW)])
@pytest.mark.asyncio
async def test_benchmark_previous_close_exact_date_cache_for_all_selected_indices(market, now):
    from app.domains.dashboard.pnl_benchmarks import CATALOG
    from app.domains.dashboard.live_quotes import PUBLIC_COOLDOWN
    from datetime import timedelta

    window = latest_window(market, now)
    async with FakeRedis(decode_responses=True) as cache:
        marks = {}
        for i, key in enumerate(CATALOG[market]):
            marks[key] = source_mark(110 + i, None, now, "yahoo_finance", window, now)
            await cache.set(index_key(market, key), PRICE_MAP.dump_json({
                window.previous - timedelta(days=1): 50,
                window.previous: 100 + i,
                window.day: 110 + i,
            }))
        # Cached evidence remains available even under provider cooldown.
        await cache.set(PUBLIC_COOLDOWN, "1")
        await live_performance.add_index_closes(cache, None, market, marks, window, now)
        for i, mark in enumerate(marks.values()):
            assert mark.previous_close == 100 + i
            assert mark.benchmark().change_pct == pytest.approx(100 * ((110+i)/(100+i)-1))
            assert mark.as_of == now
        key = next(iter(marks))
        assert marks[key].previous_close == 100
        marks[key].previous_close = None
        await cache.set(index_key(market, key), PRICE_MAP.dump_json({
            window.previous - timedelta(days=1): 50, window.day: 110,
        }))
        await live_performance.add_index_closes(cache, None, market, marks, window, now)
        assert marks[key].previous_close is None


@pytest.mark.asyncio
async def test_missing_previous_close_refreshes_stale_history_once_and_honors_cooldown():
    import httpx
    from datetime import timedelta
    from app.domains.dashboard.live_quotes import PUBLIC_COOLDOWN
    from app.domains.dashboard.pnl_benchmarks import closing_prices

    now = US_NOW
    window = latest_window("us", now)
    spec = INDICES["us"][0]
    earlier = window.previous - timedelta(days=1)
    closes = {earlier: window.opening - timedelta(days=2), window.previous: window.opening - timedelta(days=1)}
    calls = []
    def reply(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "120"})
    async with FakeRedis(decode_responses=True) as cache, httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        await cache.set(index_key("us", spec.key), PRICE_MAP.dump_json({earlier: 100}))
        await cache.set(index_key("us", spec.key) + ":checked", "1")
        prices = await closing_prices(cache, client, "us", spec, closes, required_day=window.previous)
        assert prices == {earlier: 100}
        assert len(calls) == 1
        assert await cache.get(PUBLIC_COOLDOWN)
        await closing_prices(cache, client, "us", spec, closes, required_day=window.previous)
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_yahoo_index_live_missing_previous_bar_recovers_from_dated_history():
    window = latest_window("us", US_NOW)
    spec = INDICES["us"][0]
    payload = {"meta": {"symbol": spec.symbol, "exchangeName": spec.exchange,
        "currency": spec.currency, "instrumentType": "INDEX", "exchangeTimezoneName": spec.zone.key,
        "regularMarketPrice": 101, "regularMarketTime": int(US_NOW.timestamp())},
        "timestamp": [int(window.opening.timestamp())],
        "indicators": {"quote": [{"close": [101]}]}}
    mark = yahoo_mark(payload, spec, window, US_NOW)
    assert mark and mark.previous_close is None
    async with FakeRedis(decode_responses=True) as cache:
        await cache.set(index_key("us", spec.key), PRICE_MAP.dump_json({window.previous: 100}))
        await live_performance.add_index_closes(cache, None, "us", {spec.key: mark}, window, US_NOW)
    assert mark.benchmark().change_pct == pytest.approx(1)


@pytest.mark.parametrize("market", ["india", "us"])
@pytest.mark.asyncio
async def test_final_benchmarks_recover_verified_pair_without_live_quote(market):
    from app.domains.dashboard.live_quotes import PUBLIC_COOLDOWN
    now = datetime(2026, 12, 19, 11, tzinfo=UTC)
    window = latest_window(market, now)
    async with FakeRedis(decode_responses=True) as cache:
        await cache.set(PUBLIC_COOLDOWN, "1")
        key = INDICES[market][0].key
        await cache.set(index_key(market, key), PRICE_MAP.dump_json({
            window.previous: 100, window.day: 103,
        }))
        marks = {}
        await live_performance.add_index_closes(cache, None, market, marks, window, now, final_close=True)
        assert set(marks) == {key}
        assert marks[key].as_of == window.close
        assert marks[key].benchmark().change_pct == pytest.approx(3)
        no_completed = {}
        await live_performance.add_index_closes(cache, None, market, no_completed, window,
                                               window.close, final_close=True)
        assert not no_completed
