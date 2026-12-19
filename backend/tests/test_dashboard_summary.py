from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from time import monotonic
from types import SimpleNamespace

import pytest
from fastapi import Response

from app.domains.dashboard import service
from app.domains.dashboard import router as dashboard_router
from app.domains.dashboard.models import DashboardPortfolioDailySnapshot
from app.domains.dashboard.schemas import (
    DashboardBullpenSection,
    DashboardFxRate,
    DashboardHistoryPoint,
    DashboardHolding,
    DashboardIndMoneySection,
    DashboardIndMoneySnapshot,
    DashboardPortfolioHistory,
    DashboardSectionMeta,
    DashboardSummaryResponse,
    DashboardZerodhaSection,
    DashboardZerodhaSnapshot,
)
from app.domains.dashboard.tasks import _is_carried_forward, _portfolio_values
from app.domains.auth.models import UserRole
from app.domains.zerodha.tasks import is_weekend_snapshot_date
from app.shared.portfolio_summary import signed_holding_return_percent


@pytest.mark.parametrize(
    "percent,pnl,invested,expected",
    [(10, -10, 100, -10), (-10, 10, 100, 10), (-10, -10, 100, -10),
     (None, -10, 100, None), (10, None, 100, 10), (10, -10, 0, 10),
     (10, -10, -100, 10), (10, 0, 100, 10)],
)
def test_pasted_holding_percentage_has_same_sign_as_long_position_pnl(percent, pnl, invested, expected):
    assert signed_holding_return_percent(percent, pnl=pnl, invested_value=invested) == expected


def test_dashboard_normalizes_legacy_pasted_loss_percentage_without_writing_snapshot():
    rows = [{"symbol": "LOSS", "current_value": 90, "invested_value": 100,
             "pnl": -10, "pnl_percent": 10}]
    assert service._top_holdings(rows, total_value=90)[0].pnl_percent == -10
    assert rows[0]["pnl_percent"] == 10


def _summary_fixture() -> DashboardSummaryResponse:
    now = datetime.now(UTC)
    holdings = [
        DashboardHolding(
            symbol=f"HOLDING-{index}",
            company_name=f"Company {index}",
            current_value=10_000 - index,
            invested_value=9_000 - index,
            pnl=1_000,
            pnl_percent=11.1,
            weight_percent=25,
        )
        for index in range(4)
    ]
    history = [
        DashboardHistoryPoint(captured_at=now, value=100_000 + index)
        for index in range(12)
    ]
    return DashboardSummaryResponse(
        generated_at=now,
        usd_inr_rate=86.125,
        usd_inr_source="verified-fixture",
        usd_inr_as_of=now,
        usd_inr_age_seconds=0,
        usd_inr_status="valid",
        fx=DashboardFxRate(
            value=86.125,
            source="verified-fixture",
            as_of=now,
            age_seconds=0,
            stale_after_seconds=36 * 60 * 60,
            status="valid",
        ),
        zerodha=DashboardZerodhaSection(
            connected=True,
            snapshot=DashboardZerodhaSnapshot(
                snapshot_date=date.today(),
                captured_at=now,
                source="scheduled",
                holdings_count=300,
                holdings_market_value=100_000,
                holdings_invested_value=90_000,
                holdings_pnl=10_000,
                holdings_day_change_value=500,
                available_margin=1_000,
                top_holdings=holdings,
                history=history,
            ),
        ),
        indmoney_us=DashboardIndMoneySection(),
        bullpen=DashboardBullpenSection(
            active_count=3,
            total_value=45,
            fetched_at=now,
        ),
        sections={
            "zerodha": DashboardSectionMeta(
                status="ok",
                duration_ms=10,
                fresh_at=now,
            ),
            "indmoney_us": DashboardSectionMeta(
                status="ok",
                duration_ms=11,
            ),
            "bullpen": DashboardSectionMeta(
                status="ok",
                duration_ms=12,
                fresh_at=now,
            ),
            "fx": DashboardSectionMeta(
                status="ok",
                duration_ms=1,
                fresh_at=now,
            ),
        },
    )


@pytest.mark.anyio
async def test_dashboard_summary_loads_sections_concurrently_and_degrades_one(
    monkeypatch,
):
    async def load_zerodha(_user_id: int):
        await asyncio.sleep(0.05)
        return DashboardZerodhaSection(connected=True)

    async def load_indmoney(_user_id: int):
        await asyncio.sleep(0.05)
        raise RuntimeError("database detail must not escape")

    async def load_bullpen(_user_id: int):
        await asyncio.sleep(0.05)
        return DashboardBullpenSection()

    async def load_portfolio_history(_user_id: int):
        await asyncio.sleep(0.05)
        return DashboardPortfolioHistory()

    async def load_fx(_user_id: int):
        await asyncio.sleep(0.05)
        return DashboardFxRate(
            value=84.25,
            source="verified-fixture",
            as_of=datetime.now(UTC),
            age_seconds=0,
            stale_after_seconds=36 * 60 * 60,
            status="valid",
        )

    monkeypatch.setattr(service, "_load_zerodha", load_zerodha)
    monkeypatch.setattr(service, "_load_indmoney", load_indmoney)
    monkeypatch.setattr(service, "_load_bullpen", load_bullpen)
    monkeypatch.setattr(
        service,
        "_load_portfolio_history",
        load_portfolio_history,
    )
    monkeypatch.setattr(service, "_load_fx", load_fx)

    started = monotonic()
    summary = await service.build_dashboard_summary(user_id=17)
    elapsed = monotonic() - started

    assert elapsed < 0.12
    assert summary.zerodha is not None
    assert summary.indmoney_us is None
    assert summary.bullpen is not None
    assert summary.sections["indmoney_us"].status == "unavailable"
    assert summary.sections["indmoney_us"].error == (
        "Section is temporarily unavailable."
    )


@pytest.mark.anyio
async def test_load_bullpen_prefers_display_snapshot_without_mutating_cache(
    monkeypatch,
):
    fetched_at = datetime.now(UTC)
    display_snapshot = SimpleNamespace(
        payload={
            "summary": {
                "active_count": 13,
                "claimable_count": 0,
                "claimable_value": 0,
                "cash_balance": 4.44,
                "total_value": 68.64,
                "unrealized_pnl": -0.81,
                "wallet_value": 68.64,
            },
            "positions": [{"id": index} for index in range(13)],
        },
        fetched_at=fetched_at.isoformat(),
    )

    class Broker:
        async def read_display_positions_snapshot(self, *, delete_invalid: bool):
            assert delete_invalid is False
            return display_snapshot

        async def read_cached_positions_snapshot(self, *, delete_invalid: bool):
            raise AssertionError("display snapshot should be preferred")

    monkeypatch.setattr(service, "get_bullpen_runtime_broker", lambda: Broker())

    result = await service._load_bullpen(17)

    assert result.active_count == 13
    assert result.claimable_count == 0
    assert result.cash_balance == 4.44
    assert result.total_value == 68.64
    assert result.fetched_at == fetched_at


@pytest.mark.anyio
async def test_load_bullpen_falls_back_when_display_snapshot_read_fails(
    monkeypatch,
):
    fetched_at = datetime.now(UTC)
    execution_snapshot = SimpleNamespace(
        payload={
            "summary": {
                "active_count": 13,
                "claimable_count": 0,
            },
            "positions": [{"id": index} for index in range(13)],
        },
        fetched_at=fetched_at.isoformat(),
    )

    class Broker:
        async def read_display_positions_snapshot(self, *, delete_invalid: bool):
            assert delete_invalid is False
            raise RuntimeError("display cache validation failed")

        async def read_cached_positions_snapshot(self, *, delete_invalid: bool):
            assert delete_invalid is False
            return execution_snapshot

    monkeypatch.setattr(service, "get_bullpen_runtime_broker", lambda: Broker())

    result = await service._load_bullpen(17)

    assert result.active_count == 13
    assert result.claimable_count == 0
    assert result.fetched_at == fetched_at


@pytest.mark.anyio
async def test_load_bullpen_refreshes_presentation_data_when_caches_are_empty(
    monkeypatch,
):
    fetched_at = datetime.now(UTC)
    refreshed_snapshot = SimpleNamespace(
        payload={
            "summary": {
                "active_count": 13,
                "claimable_count": 0,
                "cash_balance": 4.44,
                "total_value": 68.74,
            },
            "positions": [{"id": index} for index in range(13)],
        },
        fetched_at=fetched_at.isoformat(),
    )

    class Broker:
        async def read_display_positions_snapshot(self, *, delete_invalid: bool):
            assert delete_invalid is False
            return None

        async def read_cached_positions_snapshot(self, *, delete_invalid: bool):
            assert delete_invalid is False
            return None

        async def get_positions_snapshot(
            self,
            *,
            force_fresh: bool,
            allow_refresh: bool,
            caller_source: str,
            max_age_seconds: int,
            timeout_seconds: int,
        ):
            assert force_fresh is False
            assert allow_refresh is False
            assert caller_source == "ui-passive-refresh"
            assert max_age_seconds == 20
            assert timeout_seconds == 10
            return refreshed_snapshot

    monkeypatch.setattr(service, "get_bullpen_runtime_broker", lambda: Broker())

    result = await service._load_bullpen(17)

    assert result.active_count == 13
    assert result.claimable_count == 0
    assert result.cash_balance == 4.44
    assert result.total_value == 68.74
    assert result.fetched_at == fetched_at


def test_dashboard_summary_response_stays_below_150kb_and_excludes_raw_data():
    payload = _summary_fixture().model_dump_json().encode()

    assert len(payload) < 150_000
    assert b"raw_text" not in payload
    assert b"raw_markdown" not in payload
    assert b"audit" not in payload
    assert b"prompt" not in payload
    assert b"order_history" not in payload


def test_full_daily_portfolio_history_stays_below_150kb():
    summary = _summary_fixture()
    history = [
        DashboardHistoryPoint(
            captured_at=summary.generated_at,
            value=100_000 + index,
        )
        for index in range(400)
    ]
    summary.portfolio_history = DashboardPortfolioHistory(
        india=history,
        indmoney=history,
        bullpen=history,
        combined=history,
    )

    assert len(summary.model_dump_json().encode()) < 150_000


def test_top_holdings_and_history_have_hard_schema_budgets():
    summary = _summary_fixture()

    assert len(summary.zerodha.snapshot.top_holdings) == 4
    assert len(summary.zerodha.snapshot.history) == 12
    with pytest.raises(ValueError):
        DashboardZerodhaSnapshot(
            **{
                **summary.zerodha.snapshot.model_dump(),
                "top_holdings": summary.zerodha.snapshot.top_holdings * 2,
            }
        )


@pytest.mark.anyio
async def test_dashboard_summary_etag_is_private_and_revalidates(monkeypatch):
    summary = _summary_fixture()

    async def build_summary(
        _user_id: int,
        *,
        include_singleton_bullpen: bool,
    ):
        assert include_singleton_bullpen is True
        return summary

    monkeypatch.setattr(dashboard_router, "build_dashboard_summary", build_summary)
    first_response = Response()
    result = await dashboard_router.get_dashboard_summary(
        response=first_response,
        current_user=SimpleNamespace(id=19, role=UserRole.ADMIN),
        if_none_match=None,
    )

    assert result is summary
    assert first_response.headers["cache-control"].startswith("private, no-cache")
    assert first_response.headers["vary"] == "Authorization, Cookie"
    etag = first_response.headers["etag"]

    not_modified = await dashboard_router.get_dashboard_summary(
        response=Response(),
        current_user=SimpleNamespace(id=19, role=UserRole.ADMIN),
        if_none_match=etag,
    )
    assert not_modified.status_code == 304
    assert not_modified.headers["etag"] == etag


def test_daily_portfolio_values_include_cash_once_and_convert_to_inr():
    summary = _summary_fixture()
    now = summary.generated_at
    summary.usd_inr_rate = 100
    summary.fx.value = 100
    summary.zerodha.snapshot.holdings_market_value = 100
    summary.zerodha.snapshot.available_margin = 20
    summary.indmoney_us = DashboardIndMoneySection(
        snapshot=DashboardIndMoneySnapshot(
            snapshot_date=date(2026, 8, 21),
            captured_at=now,
            source="manual",
            parse_status="parsed",
            holdings_count=1,
            wallet_balance=2,
            current_value=10,
            top_holdings=[],
            history=[],
        )
    )
    summary.bullpen = DashboardBullpenSection(
        cash_balance=5,
        total_value=49,
        wallet_value=50,
        fetched_at=now,
    )

    values = _portfolio_values(summary)

    assert values["zerodha_total_inr"] == 120
    assert values["indmoney_total_usd"] == 12
    assert values["indmoney_total_inr"] == 1200
    assert values["bullpen_total_usd"] == 50
    assert values["bullpen_total_inr"] == 5000
    assert values["combined_total_inr"] == 6320


def test_weekend_market_values_are_carried_forward_and_sync_is_skipped():
    friday = date(2026, 8, 21)
    saturday = date(2026, 8, 22)
    sunday = date(2026, 8, 23)

    assert _is_carried_forward(friday, saturday) is True
    assert _is_carried_forward(friday, sunday) is True
    assert _is_carried_forward(friday, friday) is False
    assert is_weekend_snapshot_date(friday) is False
    assert is_weekend_snapshot_date(saturday) is True
    assert is_weekend_snapshot_date(sunday) is True


def test_daily_portfolio_snapshot_is_idempotent_per_user_and_date():
    constraint_names = {
        constraint.name
        for constraint in DashboardPortfolioDailySnapshot.__table__.constraints
    }

    assert "uq_dashboard_portfolio_daily_snapshots_user_date" in constraint_names


@pytest.mark.parametrize("market", ["india", "us"])
def test_movers_limit_each_sign_and_deduplicate_the_same_holding(market):
    from app.domains.dashboard.portfolio_performance import rank_movers

    india = market == "india"
    symbol = "tradingsymbol" if india else "symbol"
    change = "day_change_percentage" if india else "market_change_percent"
    value = "market_value" if india else "current_value"
    rows = [
        {symbol: f"S{i}", "quantity": 1, "exchange": "NSE", "isin": f"INE0000{i + 6:05d}",
         change: i, value: 100}
        for i in range(-6, 7)
    ]
    rows.extend([
        {**rows[-1], "exchange": "BSE", value: 10, change: -21},
        {symbol: "MISSING", "quantity": 1, change: None},
        {symbol: "SOLD", "quantity": 0, change: 99},
    ])
    gainers, losers, missing = rank_movers(rows, market)
    assert [row.change for row in gainers] == [6, 5, 4, 3, 2]
    assert [row.change for row in losers] == [-6, -5, -4, -3, -2]
    assert missing == 1


def test_index_changes_use_adjacent_closes_and_ignore_incomplete_intraday_bars():
    from app.domains.dashboard.benchmarks import NEW_YORK, index_returns, intraday_returns, session_closes

    now = datetime(2026, 11, 27, 12, 32, tzinfo=NEW_YORK)
    closes = session_closes("us", now, include_open=True)
    tuesday, wednesday, friday = sorted(closes)[-3:]
    assert (tuesday.day, wednesday.day, friday.day, closes[friday].hour) == (24, 25, 27, 13)
    assert not index_returns({tuesday: 100, friday: 106}, [tuesday, wednesday, friday])
    prices = {tuesday: 100, wednesday: 105, friday: 110}
    assert index_returns(prices, [tuesday, wednesday, friday])[friday] == pytest.approx(100 * (110 / 105 - 1))
    bars = [(now.replace(minute=15), 107.1), (now.replace(minute=30), 108)]
    result = intraday_returns(bars, closes, prices, now)
    assert len(result[friday]) == 1
    assert result[friday][0] == (int(now.replace(minute=30).timestamp()), pytest.approx(2))


def test_comparison_uses_the_broker_market_date_and_a_quote_before_capture():
    from app.domains.dashboard.benchmarks import INDIA, NEW_YORK, IndexHistory
    from app.domains.dashboard.portfolio_performance import PortfolioObservation, build_sessions, portfolio_returns

    day = date(2026, 12, 1)
    us_close = datetime(2026, 12, 1, 16, tzinfo=NEW_YORK)
    stamp = us_close - timedelta(minutes=53)
    assert stamp.astimezone(INDIA).date() != day
    us_sessions = {day: us_close}
    saved = [PortfolioObservation(stamp, 5, None, 103, 3, -3)]
    performance = portfolio_returns(saved, "us", us_sessions)
    history = IndexHistory(
        sessions=us_sessions, returns={"nasdaq": {day: 9.0}}, intraday={"nasdaq": {day: [
            (int((stamp - timedelta(minutes=7)).timestamp()), 1.2),
            (int((stamp + timedelta(minutes=8)).timestamp()), 4),
        ]}},
    )
    result = build_sessions("us", us_sessions, performance, history)[0]
    assert result.day == day and result.portfolio_pct == 3 and result.portfolio_day_pnl == 3
    assert result.basis == "intraday" and result.benchmarks == {"nasdaq": 1.2}
    history.intraday.clear()
    assert build_sessions("us", us_sessions, performance, history)[0].benchmarks == {}

    india_close = datetime(2026, 12, 1, 15, 30, tzinfo=INDIA)
    india_sessions = {day: india_close}
    after_close = india_close + timedelta(minutes=40)
    assert portfolio_returns(
        [PortfolioObservation(after_close, 8, None, 108, 8, None)], "india", india_sessions
    ) == {day: (after_close, 8, 8)}


def test_new_kite_capture_and_confirmed_us_weekend_paste_update_fridays_returns():
    from app.domains.dashboard.benchmarks import INDIA, NEW_YORK, IndexHistory
    from app.domains.dashboard.market_sessions import kite_capture_session, latest_started_session
    from app.domains.dashboard.portfolio_performance import PortfolioObservation, build_sessions, portfolio_returns

    friday, monday = date(2026, 12, 4), date(2026, 12, 7)
    india_closes = {
        day: datetime(day.year, day.month, day.day, 15, 30, tzinfo=INDIA) for day in (friday, monday)
    }
    weekend = datetime(2026, 12, 6, 11, 30, tzinfo=INDIA)
    assert kite_capture_session(weekend) == friday
    assert latest_started_session("india", weekend, india_closes) == friday
    before_open = datetime(2026, 12, 7, 9, 14, tzinfo=INDIA)
    assert kite_capture_session(before_open) == friday
    assert latest_started_session("india", before_open, india_closes) == friday
    india = portfolio_returns([
        PortfolioObservation(weekend, 2, None, 395, -5, None),
        PortfolioObservation(india_closes[friday], 2, friday, 390, -10, None),
    ], "india", india_closes)
    assert india == {friday: (weekend, -1.25, -5)}

    us_closes = {friday: datetime(2026, 12, 4, 16, tzinfo=NEW_YORK)}
    assert portfolio_returns([PortfolioObservation(weekend, 2, None, 490, -10, 2)], "us", us_closes) == {}
    us = portfolio_returns([PortfolioObservation(weekend, 2, friday, 490, -10, 2)], "us", us_closes)
    result = build_sessions(
        "us", us_closes, us, IndexHistory(returns={"nasdaq": {friday: -1.1}}),
    )[0]
    assert result.basis == "close" and result.benchmarks == {"nasdaq": -1.1}
    assert result.portfolio_pct == -2 and result.portfolio_day_pnl == -10


@pytest.mark.anyio
async def test_saved_india_performance_includes_t1_shares_and_filters_the_owner():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.domains.dashboard.portfolio_performance import load_saved_data
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    from app.infrastructure.database import all_models  # noqa: F401

    model = ZerodhaPortfolioSnapshot
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    captured = now - timedelta(minutes=10)
    holdings = [
        {"tradingsymbol": "ONE", "quantity": 1, "t1_quantity": 0, "last_price": 110, "day_change": 10},
        {"tradingsymbol": "TWO", "quantity": 0, "t1_quantity": 2, "last_price": 90, "day_change": -10},
    ]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(model.__table__.create)
        async with async_sessionmaker(engine)() as db:
            db.add_all([
                model(
                    user_id=owner, captured_at=stamp, snapshot_date=stamp.date(),
                    holdings_count=2, holdings=holdings, holdings_market_value=110,
                    holdings_day_change_value=10,
                )
                for owner, stamp in [(12, captured), (34, now)]
            ])
            await db.commit()
            snapshot, history = await load_saved_data(db, 12, "india", now)
        assert snapshot.captured_at.replace(tzinfo=UTC) == captured
        assert len(history) == 1 and history[0][2:] == (None, 290, -10, None)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_dashboard_performance_has_an_owner_and_does_not_bypass_policy(monkeypatch):
    from fastapi import HTTPException
    from app.core.recovery import BENCHMARK_TASK, recovery_http_allowed
    from app.domains.dashboard.tasks import collect_benchmark_history

    async def policy(db, owner):
        assert owner == 42
        return ["india-portfolio"]

    async def load(db, owner, market, *, saved_only):
        assert owner == 42 and market == "india" and saved_only
        return {"market": market, "movers": None}

    monkeypatch.setattr(dashboard_router, "editor_settings", policy)
    monkeypatch.setattr(dashboard_router, "effective_ids", lambda settings: settings)
    monkeypatch.setattr(dashboard_router, "load_performance", load)
    owner = SimpleNamespace(id=42)
    response = Response()
    assert (await dashboard_router.portfolio_performance(
        "india", response, None, owner, saved_only=True,
    ))["market"] == "india"
    assert response.headers["cache-control"] == "private, no-store"
    with pytest.raises(HTTPException) as error:
        await dashboard_router.portfolio_performance("us", Response(), None, owner)
    assert error.value.status_code == 403
    assert collect_benchmark_history.name == BENCHMARK_TASK
    assert recovery_http_allowed("GET", "/dashboard/performance/india")
    assert recovery_http_allowed("GET", "/dashboard/performance/us")
    assert not recovery_http_allowed("POST", "/dashboard/performance/us")


@pytest.mark.anyio
async def test_revisions_track_backdated_imports_and_are_private(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.core.recovery import recovery_http_allowed
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

    allowed = None

    async def policy(_db, owner):
        assert owner == 42
        return allowed

    monkeypatch.setattr(dashboard_router, "editor_settings", policy)
    monkeypatch.setattr(dashboard_router, "effective_ids", lambda settings: settings)
    owner = SimpleNamespace(id=42)
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    earlier = now - timedelta(days=1)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(ZerodhaPortfolioSnapshot.__table__.create)
            await connection.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
        async with async_sessionmaker(engine)() as db:
            db.add_all([
                ZerodhaPortfolioSnapshot(user_id=42, snapshot_date=earlier.date(), captured_at=earlier),
                ZerodhaPortfolioSnapshot(user_id=43, snapshot_date=now.date(), captured_at=now),
                IndMoneyUsPortfolioSnapshot(id=1, user_id=42, snapshot_date=now.date(), captured_at=now, raw_text="fixture"),
                IndMoneyUsPortfolioSnapshot(id=2, user_id=42, snapshot_date=earlier.date(), captured_at=earlier, raw_text="fixture"),
                IndMoneyUsPortfolioSnapshot(id=3, user_id=43, snapshot_date=now.date(), captured_at=now, raw_text="fixture"),
            ])
            await db.commit()
            response = Response()
            revisions = await dashboard_router.portfolio_revisions(response, db, owner)
            assert revisions.kite_captured_at.replace(tzinfo=UTC) == earlier
            assert revisions.indmoney_snapshot_id == 2
            assert response.headers["cache-control"] == "private, no-store"

            allowed = ["india-portfolio"]
            assert (await dashboard_router.portfolio_revisions(Response(), db, owner)).indmoney_snapshot_id is None
    finally:
        await engine.dispose()
    assert recovery_http_allowed("GET", "/dashboard/portfolio-revisions")
    assert not recovery_http_allowed("POST", "/dashboard/portfolio-revisions")


@pytest.mark.anyio
async def test_saved_dashboard_reads_use_cached_data_without_queueing_provider_work(monkeypatch):
    from contextlib import asynccontextmanager
    from fakeredis.aioredis import FakeRedis
    from app.domains.dashboard import benchmarks, distributions, tasks

    queued = []

    def queue(*args, **kwargs):
        queued.append((args, kwargs))

    monkeypatch.setattr(tasks.collect_benchmark_history, "apply_async", queue)
    monkeypatch.setattr(tasks.collect_distribution_evidence, "apply_async", queue)
    async with FakeRedis(decode_responses=True) as redis:
        @asynccontextmanager
        async def cache():
            yield redis

        monkeypatch.setattr(benchmarks, "redis_client", cache)
        monkeypatch.setattr(distributions, "redis_client", cache)
        day = date(2026, 12, 9)
        history = benchmarks.IndexHistory(returns={"nasdaq": {day: 1.24}})
        await redis.set(benchmarks.cache_key("us"), history.model_dump_json())
        cached, status = await benchmarks.read_index_history("us", saved_only=True)
        assert status == "ready" and cached.returns["nasdaq"][day] == 1.24
        assert (await benchmarks.read_index_history("india", saved_only=True))[1] == "unavailable"
        assert (await distributions.evidence(42, "us", 7, "fixture", [], saved_only=True))[1] == "unavailable"
        assert await redis.keys("*:queued") == []
        assert queued == []


@pytest.mark.anyio
async def test_existing_us_chart_fetch_also_captures_regular_trade_and_exact_previous_close(monkeypatch):
    import httpx
    from app.domains.dashboard import distribution_prices

    now = datetime(2026, 12, 7, 16, tzinfo=UTC)
    traded = now + timedelta(seconds=15)

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return (traded + timedelta(seconds=1)).astimezone(tz)

    monkeypatch.setattr(distribution_prices, "datetime", ReceiptClock)
    # Include a live Monday bar and enough earlier closes to use a single chart request.
    friday = datetime(2026, 12, 4, 15, tzinfo=UTC)
    closes = [100] * 200 + [110]
    times = [int((friday - timedelta(days=days)).timestamp()) for days in range(199, -1, -1)]
    times.append(int(traded.timestamp()))
    result = {
        "meta": {"symbol": "ABC", "currency": "USD", "exchangeName": "NMS", "instrumentType": "EQUITY",
                 "regularMarketPrice": 110, "regularMarketTime": int(traded.timestamp())},
        "timestamp": times,
        "indicators": {"quote": [{"close": closes}]},
    }
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"chart": {"result": [result]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        prices, mark = await distribution_prices.public_chart(client, "NASDAQ:ABC", now, include_us_price=True)
    assert len(requests) == 1
    assert mark == {"listing": "NASDAQ:ABC", "traded_at": traded.isoformat(), "session": "2026-12-07",
                    "last_price": 110, "previous_session": "2026-12-04", "previous_close": 100}
    assert "2026-12-07" not in prices
    assert not distribution_prices.us_price_observation(result, "NYSE:ABC", "ABC", "NYSE", prices, now)
    after_early_close = datetime(2026, 11, 27, 18, 1, tzinfo=UTC)
    result["meta"]["regularMarketTime"] = int(after_early_close.timestamp())
    assert not distribution_prices.us_price_observation(result, "NASDAQ:ABC", "ABC", "NASDAQ", prices, now)


@pytest.mark.anyio
async def test_us_performance_values_fixed_fractional_positions_with_latest_owner_prices(monkeypatch):
    from contextlib import asynccontextmanager
    from fakeredis.aioredis import FakeRedis
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from fastapi import HTTPException
    from app.core.recovery import recovery_http_allowed
    from app.domains.dashboard import benchmarks, distributions, portfolio_performance, us_portfolio_estimate
    from app.domains.dashboard.distribution_cache import save_us_prices
    from app.domains.dashboard.schemas import DashboardUsPriceBatch
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.shared.exceptions import ValidationException

    now = datetime(2026, 12, 7, 16, tzinfo=UTC)
    prior_day = date(2026, 12, 4)
    captured = datetime(2026, 12, 4, 21, tzinfo=UTC)
    trade_at = now - timedelta(minutes=1)
    session = now.date()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return now.astimezone(tz)

    async def benchmark_history(market, *, saved_only):
        assert market == "us" and saved_only
        return benchmarks.IndexHistory(returns={"nasdaq": {prior_day: 0.4}}), "ready"

    async def permitted_market(_db, owner, market):
        assert owner in {42, 43} and market == "us"

    monkeypatch.setattr(portfolio_performance, "datetime", Clock)
    monkeypatch.setattr(portfolio_performance, "read_index_history", benchmark_history)
    monkeypatch.setattr(distributions, "read_verified_listings", lambda _: {"listings": []})
    monkeypatch.setattr(dashboard_router, "datetime", Clock)
    monkeypatch.setattr(dashboard_router, "require_market_enabled", permitted_market)
    result_model = IndMoneyUsPortfolioSnapshot
    rows = [{"listing": "US:ABC"}, {"listing": "US:DEF"}]

    def mark(listing, price, stamp=trade_at, previous_close=100):
        return dict(listing=listing, traded_at=stamp.isoformat(), session=session.isoformat(),
                    previous_session=prior_day.isoformat(), last_price=price, previous_close=previous_close)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(result_model.__table__.create)
        async with FakeRedis(decode_responses=True) as redis, async_sessionmaker(engine)() as db:
            @asynccontextmanager
            async def cache():
                yield redis

            monkeypatch.setattr(us_portfolio_estimate, "redis_client", cache)
            db.add(result_model(
                id=71, user_id=42, captured_at=captured, snapshot_date=prior_day, market_session_date=prior_day,
                holdings_count=2, reported_holdings_count=2, raw_text="fixture",
                current_value=175, day_return_value=-5,
                holdings=[{"symbol": "ABC", "quantity": 1.5}, {"symbol": "DEF", "quantity": 0.25}],
            ))
            await db.commit()
            await save_us_prices(redis, 42, rows, {"US:ABC": mark("NASDAQ:ABC", 110)})
            await save_us_prices(redis, 43, rows, {"US:DEF": mark("NYSE:DEF", 900)})
            partial = await portfolio_performance.load_performance(db, 42, "us", saved_only=True)
            assert partial.sessions[0].us_estimate.priced_count == 1
            assert partial.sessions[0].us_estimate.market_value is None
            assert partial.sessions[0].portfolio_pct is None

            await save_us_prices(redis, 42, rows, {
                "US:ABC": mark("NASDAQ:ABC", 95, trade_at - timedelta(minutes=5)),
                "US:DEF": mark("NYSE:DEF", 80, previous_close=None),
            })
            valuation = (await portfolio_performance.load_performance(db, 42, "us", saved_only=True)).sessions[0]
            assert valuation.us_estimate.market_value == 185
            assert valuation.portfolio_pct is None

            prices = DashboardUsPriceBatch(
                snapshot_id=71,
                prices=[dict(symbol="DEF", traded_at=trade_at + timedelta(seconds=1),
                             last_price=80, previous_close=100)],
            )
            with pytest.raises(HTTPException) as wrong_owner:
                await dashboard_router.save_portfolio_prices(prices, Response(), db, SimpleNamespace(id=43))
            assert wrong_owner.value.status_code == 409
            with pytest.raises(ValidationException, match="latest regular US session"):
                too_early = prices.model_copy(update={"prices": [
                    prices.prices[0].model_copy(update={"traded_at": captured})
                ]})
                await dashboard_router.save_portfolio_prices(too_early, Response(), db, SimpleNamespace(id=42))
            assert await dashboard_router.save_portfolio_prices(
                prices, Response(), db, SimpleNamespace(id=42),
            ) == {"saved": 1}
            assert recovery_http_allowed("POST", "/dashboard/performance/us/prices")
            estimate = await portfolio_performance.load_performance(db, 42, "us", saved_only=True)
            today, friday = estimate.sessions[:2]
            assert today.us_estimate.market_value == 185
            assert today.us_estimate.snapshot_id == 71
            assert today.us_estimate.price_sources == ["imported", "yahoo_finance"]
            assert today.us_estimate.quantities_captured_at == captured
            assert today.us_estimate.first_price_at == trade_at
            assert today.portfolio_day_pnl == 10
            assert today.portfolio_pct == pytest.approx(100 * 10 / 175)
            assert today.portfolio_captured_at is None
            assert friday.us_estimate is None and friday.portfolio_day_pnl is None
            assert friday.portfolio_pct is None  # Pasted broker return has no verified cash-close basis.

            # The next ordinary quote capture supersedes the supplied quote.
            await save_us_prices(redis, 42, rows, {
                "US:DEF": mark("NYSE:DEF", 84, trade_at + timedelta(seconds=2)),
            })
            automatic = (await portfolio_performance.load_performance(db, 42, "us", saved_only=True)).sessions[0]
            assert automatic.us_estimate.market_value == 186
            assert automatic.us_estimate.price_sources == ["yahoo_finance"]
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_portfolio_pnl_uses_one_closing_mark_per_session_and_owner(monkeypatch):
    from contextlib import asynccontextmanager
    from fakeredis.aioredis import FakeRedis
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.recovery import recovery_http_allowed
    from app.domains.dashboard import distributions, pnl_history
    from app.domains.dashboard.models import DashboardPnlBackfill, DashboardUsSessionEstimate
    from app.domains.dashboard.pnl_benchmarks import PRICE_MAP, index_key
    from app.domains.dashboard.pnl_estimates import save_closing_estimates
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot as Snapshot

    monday, tuesday, wednesday = (date(2026, 12, day) for day in (7, 8, 9))
    cutoff = datetime(2026, 12, 9, 22, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return cutoff.astimezone(tz)

    def snapshot(user, day, hour, pnl):
        return Snapshot(user_id=user, captured_at=datetime.combine(day, datetime.min.time(), UTC).replace(hour=hour),
                        snapshot_date=day, market_session_date=day, raw_text="fixture", day_return_value=pnl,
                        current_value=200, holdings_count=2, reported_holdings_count=2,
                        holdings=[{"symbol": "ABC", "quantity": 1.5}, {"symbol": "DEF", "quantity": 0.25}])

    monkeypatch.setattr(pnl_history, "datetime", Clock)
    monkeypatch.setattr(distributions, "read_verified_listings", lambda _owner: {"listings": []})
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Snapshot.__table__.create)
            await connection.run_sync(DashboardUsSessionEstimate.__table__.create)
            await connection.run_sync(DashboardPnlBackfill.__table__.create)
        async with FakeRedis(decode_responses=True) as redis, async_sessionmaker(engine, expire_on_commit=False)() as db:
            @asynccontextmanager
            async def cache():
                yield redis

            monkeypatch.setattr(pnl_history, "redis_client", cache)
            intraday = snapshot(42, monday, 19, 10)
            earlier = snapshot(42, monday, 21, 12)
            marked = snapshot(42, monday, 22, 15)
            other = snapshot(43, tuesday, 22, 70)
            db.add_all([intraday, earlier, marked, other])
            await db.commit()
            prices = {"US:ABC": ({str(monday): 100, str(tuesday): 110}, None),
                      "US:DEF": ({str(monday): 100, str(tuesday): 80}, None)}
            await save_closing_estimates(db, 42, marked, prices, cutoff)
            await save_closing_estimates(db, 42, marked, prices, cutoff)
            await db.commit()
            start = date(2026, 12, 2)
            for key in ("nasdaq", "sp500"):
                await redis.set(index_key("us", key), PRICE_MAP.dump_json({start: 100, tuesday: 105, wednesday: 102}))

            history = await pnl_history.load_history(db, 42, "us", "7d", None)
            points = {row.day: row for row in history.days}
            assert history.start == start + timedelta(days=1)
            assert history.total == 10
            assert (history.broker_sessions, history.estimated_sessions) == (0, 1)
            assert points[monday].pnl is None and points[monday].source is None
            assert points[tuesday].pnl == 10 and points[tuesday].source == "estimate"
            assert points[tuesday].cumulative == 10
            assert points[wednesday].cumulative is None
            assert history.return_sessions == 1
            assert history.total_return_pct == pytest.approx(100 * 10 / 175)
            assert set(history.benchmarks[0].points) == {tuesday, wednesday}
            assert history.benchmarks[1].points[tuesday] == pytest.approx(5)
            isolated = await pnl_history.load_history(db, 43, "us", "7d", [])
            assert isolated.total is None and not isolated.benchmarks
            assert recovery_http_allowed("GET", "/dashboard/pnl-history/us")
            assert not recovery_http_allowed("POST", "/dashboard/pnl-history/us")
    finally:
        await engine.dispose()


def test_us_closing_estimate_needs_previous_close_for_every_holding_and_a_valid_position_date():
    from app.domains.dashboard.pnl_estimates import closing_estimates

    previous, day = date(2026, 12, 8), date(2026, 12, 9)
    observed = datetime(2026, 12, 9, 21, 20, tzinfo=UTC)
    held = datetime(2026, 12, 8, 22, tzinfo=UTC)
    values = {str(previous): 100, str(day): 104}
    assert closing_estimates({"US:X": 0.5}, {"US:X": (values, None)}, held, observed) == {day: 2}
    assert not closing_estimates({"US:X": 0.5, "US:Y": 1}, {"US:X": (values, None)}, held, observed)
    assert not closing_estimates({"US:X": 0.5}, {"US:X": (values, day)}, held, observed)
    assert not closing_estimates({"US:X": 0.5}, {"US:X": (values, None)}, observed, observed)
    assert not closing_estimates({"US:X": 0.5}, {"US:X": (values, None)}, held, observed - timedelta(minutes=6))


def test_portfolio_replay_reverses_trades_and_rejects_a_divergent_holdings_interval():
    from decimal import Decimal
    from app.domains.dashboard.pnl_replay import Equity, price_portfolio, replay_positions

    days = [date(2026, 12, day) for day in (1, 2, 3, 4)]
    stock = Equity("TEST", "NSE", "INE123A01010")
    holdings = {days[0]: [(stock, Decimal(2))], days[3]: [(stock, Decimal(3))]}
    trade = SimpleNamespace(symbol="TEST", exchange="NSE", isin=stock.isin, trade_date=days[2],
                            side="BUY", quantity=Decimal(1))
    positions, securities = replay_positions("india", days, holdings, [trade])
    assert securities[stock.isin] == stock
    assert positions[days[1]][stock.isin] == 2
    assert positions[days[2]][stock.isin] == 3
    closes = {stock.isin: ({str(days[1]): 100, str(days[2]): 108}, None)}
    assert price_portfolio(positions[days[2]], closes, days[1], days[2]) == {"pnl": 24, "return_pct": 8}
    assert price_portfolio(positions[days[2]], closes, days[1], days[2], include_value=True) == {
        "pnl": 24, "return_pct": 8, "market_value": 324,
    }
    assert price_portfolio(positions[days[2]], {}, days[1], days[2]) is None
    mismatched, _ = replay_positions("india", days, holdings, [])
    assert set(mismatched) == set(holdings)


def test_kite_replay_reconciles_pending_delivery_fills_against_next_capture():
    from decimal import Decimal
    from app.domains.dashboard.pnl_replay import Equity, replay_positions

    days = [date(2026, 12, day) for day in (1, 2, 3, 4)]
    bought = Equity("BUY", "NSE", "INE123A01010")
    sold = Equity("SELL", "NSE", "INE123A01028")
    unsettled = [(bought, Decimal(3)), (sold, Decimal(1))]
    settled = [(bought, Decimal(5)), (sold, Decimal(1))]
    trades = [SimpleNamespace(symbol=stock.symbol, exchange="NSE", isin=stock.isin, trade_date=days[0],
                              side=side, quantity=Decimal(qty))
              for stock, side, qty in [(bought, "BUY", 2), (sold, "SELL", 3)]]
    anchors = {days[0]: unsettled, days[3]: settled}
    sales = {days[0]: [(sold, Decimal(3))]}
    positions, _ = replay_positions("india", days, anchors, trades, unsettled=sales)
    assert set(positions) == set(days)
    assert positions[days[0]] == {bought.isin: 5, sold.isin: 1}
    unsupported, _ = replay_positions("india", days, {days[0]: unsettled}, trades, unsettled=sales)
    assert unsupported[days[0]] == {bought.isin: 3, sold.isin: 1}


def test_india_backfill_values_both_sides_of_a_missing_close_from_one_exchange():
    from decimal import Decimal
    from app.domains.dashboard.pnl_backfill_prices import quote_pair
    from app.domains.dashboard.pnl_replay import price_portfolio

    isin = "INE123A01010"
    report = {f"NSE_EQ|{isin}": {"price": 125, "day_return": 25}}
    pair = quote_pair(report, "NSE", isin)
    assert pair == (100, 125)
    assert quote_pair(report, "BSE", isin) is None
    mark = price_portfolio({isin: Decimal(2)}, {}, date(2026, 12, 8), date(2026, 12, 9), official={isin: pair})
    assert mark == {"pnl": 50, "return_pct": 25}
    assert price_portfolio({isin: Decimal(2)}, {}, date(2026, 12, 8), date(2026, 12, 9),
                           official={isin: pair}, include_value=True)["market_value"] == 250

 
def test_dashboard_value_mode_excludes_unverified_us_broker_value_and_preserves_verified_value_without_pnl():
    from app.domains.dashboard.pnl_history import broker_market_values, pnl_days

    day = date(2026, 12, 11)
    close = datetime(2026, 12, 11, 21, tzinfo=UTC)
    capture = SimpleNamespace(captured_at=close + timedelta(minutes=20), market_session_date=day,
                              parse_status="parsed", reported_holdings_count=2, holdings_count=2, current_value=250)
    values = broker_market_values("us", [capture], {day: close})
    assert values == {}
    points, *_ = pnl_days([day], {}, {}, {}, {day: (250, "reconstructed")})
    assert points[0].market_value == 250 and points[0].value_source == "reconstructed"
    assert points[0].pnl is None


def test_dashboard_live_price_fallback_is_exchange_qualified():
    from app.domains.dashboard.live_quotes import yahoo_listing_symbol

    assert yahoo_listing_symbol("NSE:TEST") == "TEST.NS"
    assert yahoo_listing_symbol("BSE:TEST") == "TEST.BO"
    assert yahoo_listing_symbol("NYSE:BRK.B") == "BRK-B"
