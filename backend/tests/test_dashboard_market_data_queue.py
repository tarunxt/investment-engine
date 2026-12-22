"""Read-only quote lane: offline recovery, cadence, visibility and owner safety."""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fakeredis.aioredis import FakeRedis
import pytest

from app.domains.dashboard import live_performance as lp, market_data_queue as queue, tasks
from app.domains.dashboard.live_quotes import FINAL_CLOSE_DELAY, source_mark
from app.domains.dashboard.schemas import DashboardLiveData, DashboardLivePortfolio
from app.core.recovery import ANALYSIS_QUEUE

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)


class SessionFactory:
    def __init__(self, user):
        self.db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(one_or_none=lambda: user)))

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *exc):
        pass


@pytest.mark.asyncio
async def test_market_queue_first_read_and_background_ticks_without_browser(monkeypatch):
    user = SimpleNamespace(id=7, username="fixture")
    collect = AsyncMock()
    monkeypatch.setattr(lp, "refresh_live_performance", collect)
    async with FakeRedis(decode_responses=True) as cache:
        await queue.register_market(cache, 7, "us", NOW)
        await queue.register_market(cache, 7, "us", NOW + timedelta(seconds=1))
        assert await cache.zscore(queue.due_key("us"), "7") == NOW.timestamp()
        assert await queue.refresh_pass(cache, SessionFactory(user), NOW)
        assert collect.await_count == 1
        await queue.refresh_pass(cache, SessionFactory(user), NOW + timedelta(seconds=14))
        assert collect.await_count == 1
        # No additional dashboard read is necessary for the next server tick.
        await queue.refresh_pass(cache, SessionFactory(user), NOW + timedelta(seconds=15))
        assert collect.await_count == 2
        assert collect.await_args.args[:3] == (7, "fixture", "us")
        # A different owner cannot be supplied by browser query arguments.
        assert await cache.zscore(queue.due_key("us"), "7") == NOW.timestamp() + 30


@pytest.mark.asyncio
async def test_inactive_owner_not_refreshed_and_sweep_coalesces(monkeypatch):
    collect = AsyncMock()
    monkeypatch.setattr(lp, "refresh_live_performance", collect)
    async with FakeRedis(decode_responses=True) as cache:
        await queue.register_market(cache, 7, "us", NOW)
        await cache.set(queue.LEASE, "other-worker", ex=45)
        assert not await queue.refresh_pass(cache, SessionFactory(None), NOW)
        assert collect.await_count == 0
        await cache.delete(queue.LEASE)
        await queue.refresh_pass(cache, SessionFactory(None), NOW)
        assert await cache.zscore(queue.due_key("us"), "7") is None
        assert collect.await_count == 0


@pytest.mark.parametrize("market,now", [
    ("india", datetime(2026, 12, 22, 4, 0, tzinfo=UTC)),
    ("us", NOW),
])
def test_regular_session_and_close_windows_for_both_markets(market, now):
    window = lp.latest_window(market, now)
    assert queue.refresh_due(window, now, FINAL_CLOSE_DELAY)
    assert not queue.refresh_due(window, window.close + timedelta(minutes=1), FINAL_CLOSE_DELAY)
    assert queue.refresh_due(window, window.close + FINAL_CLOSE_DELAY, FINAL_CLOSE_DELAY)
    assert not queue.refresh_due(window, window.close + timedelta(hours=2), FINAL_CLOSE_DELAY)
    assert lp.REFRESH_SECONDS[market] == queue.REFRESH_SECONDS == 15


def test_recovery_selection_does_not_expand_celery_transport(monkeypatch):
    def app(*names):
        return SimpleNamespace(amqp=SimpleNamespace(queues=SimpleNamespace(consume_from=dict.fromkeys(names))))
    monkeypatch.setattr(queue, "recovery_mode", lambda: True)
    assert queue.eligible_consumer(app(ANALYSIS_QUEUE))
    assert not queue.eligible_consumer(app("ai", "beat"))
    monkeypatch.setattr(queue, "recovery_mode", lambda: False)
    assert queue.eligible_consumer(app("ai"))
    assert not queue.eligible_consumer(app("email", "beat"))


@pytest.mark.asyncio
async def test_api_reads_cached_quote_and_do_not_enqueue_ai_when_relay_available(monkeypatch):
    cache = FakeRedis(decode_responses=True)
    from fakeredis import FakeServer
    server = FakeServer()
    factory = lambda: FakeRedis(server=server, decode_responses=True)
    monkeypatch.setattr(lp, "redis_client", factory)
    monkeypatch.setattr(tasks.collect_live_performance, "apply_async", Mock(side_effect=AssertionError("AI queued")))
    class Clock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return NOW.astimezone(tz)
    monkeypatch.setattr(lp, "datetime", Clock)
    async with factory() as r:
        await r.set(queue.HEARTBEAT, "1")
    result = await lp.read_live_performance(7, None, "us")
    assert result.market_open and result.portfolio is None
    async with factory() as r:
        assert await r.zscore(queue.due_key("us"), "7") == NOW.timestamp()
    await cache.aclose()


@pytest.mark.asyncio
async def test_benchmarks_checkpoint_before_us_holdings_complete(monkeypatch):
    event = asyncio.Event()
    window = lp.latest_window("us", NOW)
    snapshot = SimpleNamespace(captured_at=window.opening)
    mark = source_mark(101, 100, NOW, "yahoo_finance", window, NOW)
    positions, rows = {"NYSE:TEST": 1}, [{"listing":"NYSE:TEST","symbol":"TEST","name":"Test","cost":90}]
    monkeypatch.setattr(lp, "IndMoneyUsPortfolioSnapshotRepository",
                        lambda db: SimpleNamespace(get_latest_by_user=AsyncMock(return_value=snapshot)))
    monkeypatch.setattr(lp, "us_positions", lambda owner, snapshot: (positions, rows))
    monkeypatch.setattr(lp, "public_indices", AsyncMock(return_value={"sp500": mark}))
    async def prices(*args, **kwargs):
        await asyncio.wait_for(event.wait(), timeout=1)
        return {"NYSE:TEST": mark}
    monkeypatch.setattr(lp, "us_prices", prices)
    async def checkpoint(marks):
        assert marks["sp500"].benchmark().change_pct == pytest.approx(1)
        event.set()
    data = await lp.collect_us(None, None, 7, window, session_factory=SessionFactory(None), on_indices=checkpoint)
    assert data.portfolio.day_pnl == 1
    assert data.indices["sp500"].change_pct == pytest.approx(1)


@pytest.mark.asyncio
async def test_yahoo_does_not_wait_for_iex(monkeypatch):
    window = lp.latest_window("us", NOW)
    event = asyncio.Event()
    mark = source_mark(101, 100, NOW, "yahoo_finance", window, NOW)
    async def public(*args, **kwargs):
        event.set()
        return mark
    async def iex(*args, **kwargs):
        await asyncio.wait_for(event.wait(), timeout=1)
        return {}
    monkeypatch.setattr(lp, "public_quote", public)
    monkeypatch.setattr(lp, "us_iex_quotes", iex)
    monkeypatch.setattr(lp, "read_us_prices", AsyncMock(return_value={}))
    result = await lp.us_prices(None, None, 7, {"NYSE:TEST":1}, [], window)
    assert result == {"NYSE:TEST": mark}


def test_complete_portfolio_wins_over_partial_and_does_not_regress():
    common = {"holdings_as_of":NOW, "sources":["yahoo_finance"]}
    partial = DashboardLivePortfolio(as_of=NOW, **common)
    complete = DashboardLivePortfolio(as_of=NOW-timedelta(seconds=10), day_pct=1, **common)
    assert lp.keep_newest(DashboardLiveData(portfolio=partial), DashboardLiveData(portfolio=complete)).portfolio == complete
    assert lp.keep_newest(DashboardLiveData(portfolio=complete), DashboardLiveData(portfolio=partial)).portfolio == complete


@pytest.mark.asyncio
async def test_independent_branch_failure_keeps_other_verified_observations():
    async def fail():
        raise RuntimeError("synthetic provider error")
    async def indices():
        return {"sp500": "verified"}
    portfolio, marks = await lp.independent_parts(fail(), indices(), (None, "waiting"))
    assert portfolio == (None, "waiting")
    assert marks == {"sp500": "verified"}
