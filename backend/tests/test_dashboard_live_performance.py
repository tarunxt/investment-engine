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
from app.domains.dashboard.live_quotes import broker_indices, source_mark, yahoo_mark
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
    assert model.total_pnl == 150
    assert model.total_pct == 37.5
    assert model.movers.gainers[0].symbol == "TEST"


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
    assert model.as_of == window.opening
    assert model.sources == ["alpaca_iex", "yahoo_finance"]
    assert len(model.movers.gainers) == 2


def test_lagging_feed_cannot_replace_fresher_us_pnl_for_the_same_holdings():
    window = latest_window("us", US_NOW)
    good = DashboardLivePortfolio(as_of=US_NOW, holdings_as_of=window.opening, sources=["alpaca_iex"], day_pnl=3)
    older = DashboardLivePortfolio(as_of=window.opening, holdings_as_of=window.opening, sources=["yahoo_finance"], day_pnl=2)
    existing = DashboardLiveData(portfolio=good, portfolio_status="ready")
    assert keep_newest(existing, DashboardLiveData(portfolio=older, portfolio_status="ready")).portfolio == good
    changed = older.model_copy(update={"holdings_as_of": US_NOW})
    assert keep_newest(existing, DashboardLiveData(portfolio=changed, portfolio_status="ready")).portfolio == changed


@pytest.mark.asyncio
async def test_live_reads_coalesce_by_market_and_owner_and_stop_after_close(monkeypatch):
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
    closed = await live_performance.read_live_performance(13, None, "india")
    assert not closed.market_open and publish.call_count == 2
    assert [call.kwargs["args"][0] for call in publish.call_args_list] == [10, 12]
    assert recovery_http_allowed("GET", "/dashboard/performance/india/live")
    assert not recovery_http_allowed("POST", "/dashboard/performance/india/live")
