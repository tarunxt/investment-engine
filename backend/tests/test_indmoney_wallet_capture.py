"""Regression tests for the actual portfolio-header clipboard variants."""
from types import SimpleNamespace
from datetime import datetime, timezone

import pytest

from app.domains.indmoney_us.service import IndMoneyUsPortfolioService, WALLET_UNVERIFIED


@pytest.mark.parametrize(("header", "expected"), [
    ("My Portfolio\n$123.45\nAdd money", 123.45),
    ("My Portfolio\nWallet Balance\n$123.45\nAdd money", 123.45),
    ("Wallet Balance: $1,234.56\nGo to wallet $1,234.56", 1234.56),
    ("Go to wallet $0.00", 0.0),
    ("Wallet\n$25.50", 25.50),
    ("Wallet Balance: $12.00\nGo to wallet $13.00", None),
    ("Wallet Balance\nAdd money", None),
    ("Wallet History\n$50.00", None),
    ("Wallet Balance: Current Value $12.00", None),
])
def test_wallet_header_variants(header, expected):
    service = IndMoneyUsPortfolioService()
    lines = service._normalized_lines(header + "\nCurrent Value\n$900.00\nCurrent Holdings (1)\nWallet\n$400.00")
    assert service._parse_wallet_balance(lines) == expected


def test_saved_raw_capture_recovers_missing_wallet_without_changing_row():
    service = IndMoneyUsPortfolioService()
    now = datetime(2026, 12, 1, 17, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=1, snapshot_date=now.date(), market_session_date=now.date(),
        captured_at=now, source="manual_paste", parse_status="parsed",
        raw_text="My Portfolio\nWallet Balance\n$12.34\nCurrent Value\n$100.00",
        parse_warnings=[WALLET_UNVERIFIED], holdings_count=1, reported_holdings_count=1,
        indices_count=0, wallet_balance=None, current_value=100, invested_value=90,
        day_return_value=0, day_return_percent=0, total_return_value=10, total_return_percent=11.1,
    )
    serialized = service.serialize_summary(row)
    assert serialized["wallet_balance"] == 12.34
    assert WALLET_UNVERIFIED not in serialized["parse_warnings"]
    assert row.wallet_balance is None
    row.raw_text = "Wallet Balance\nAdd money\nCurrent Value\n$100.00"
    assert WALLET_UNVERIFIED in service.serialize_summary(row)["parse_warnings"]


@pytest.mark.asyncio
async def test_session_attestation_appends_exact_owner_snapshot_and_is_idempotent():
    from datetime import date
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import app.models  # noqa: F401
    from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
    from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    timestamp = datetime(2026, 12, 21, 3, 11, 47, 891234, tzinfo=timezone.utc)
    verified_day = date(2026, 12, 18)
    raw = "Synthetic source text\nWallet Balance\n$9.00"
    async with factory() as db:
        repo = IndMoneyUsPortfolioSnapshotRepository(db)
        original = await repo.create_snapshot(dict(
            user_id=11, snapshot_date=timestamp.date(), captured_at=timestamp,
            raw_text=raw, source="manual_paste", market_session_date=None,
            parse_warnings=["Original warning"], wallet_balance=9, holdings_count=1,
            holdings=[{"symbol": "SYNTH", "quantity": 1}], current_value=21,
            dashboard_top_holdings=[], market_indices=[]))
        original_id = original.id
        await db.commit()
        assert await repo.confirm_session(12, original_id, verified_day, raw) is None
        with pytest.raises(ValueError, match="contents"):
            await repo.confirm_session(11, original_id, verified_day, "Different raw")
        with pytest.raises(ValueError, match="real US session"):
            await repo.confirm_session(11, original_id, date(2026, 12, 19), raw)
        corrected = await repo.confirm_session(11, original_id, verified_day, raw)
        await db.commit()
        assert corrected.id != original_id
        assert corrected.captured_at == original.captured_at
        assert corrected.holdings == original.holdings and corrected.raw_text == original.raw_text
        assert corrected.current_value == original.current_value == 21
        assert original.market_session_date is None and original.parse_warnings == ["Original warning"]
        assert corrected.market_session_date == verified_day
        assert f"source snapshot #{original_id}." in corrected.parse_warnings[-1]
        assert (await repo.confirm_session(11, original_id, verified_day, raw)).id == corrected.id
        assert (await repo.get_latest_by_user(11)).id == corrected.id
        assert len(await repo.list_by_user(11)) == 2
        with pytest.raises(ValueError, match="unverified session"):
            await repo.confirm_session(11, corrected.id, verified_day, raw)
    await engine.dispose()


@pytest.mark.asyncio
async def test_session_attestation_route_rejects_mixed_capture_and_cross_owner(monkeypatch):
    from datetime import date
    from unittest.mock import AsyncMock
    from fastapi import BackgroundTasks, HTTPException
    from app.domains.indmoney_us import router as routes
    from app.domains.indmoney_us.schemas import IndMoneyUsPortfolioSnapshotCreateRequest

    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(routes, "IndMoneyUsPortfolioSnapshotRepository", lambda db: SimpleNamespace(confirm_session=lookup))
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    owner = SimpleNamespace(id=11)
    args = dict(raw_text="Synthetic", source_snapshot_id=42, market_session_date=date(2026, 12, 18))
    with pytest.raises(HTTPException) as exc:
        await routes.create_portfolio_snapshot(BackgroundTasks(),
            IndMoneyUsPortfolioSnapshotCreateRequest(**args, captured_at=datetime(2026, 12, 21, tzinfo=timezone.utc)), db, owner)
    assert exc.value.status_code == 422
    lookup.assert_not_awaited()
    with pytest.raises(HTTPException) as exc:
        await routes.create_portfolio_snapshot(BackgroundTasks(),
            IndMoneyUsPortfolioSnapshotCreateRequest(**args), db, owner)
    assert exc.value.status_code == 404
    lookup.assert_awaited_once_with(11, 42, date(2026, 12, 18), "Synthetic")
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_session_attestation_enqueues_read_only_reconciliation_for_new_identity(monkeypatch):
    from datetime import date
    from unittest.mock import AsyncMock, MagicMock
    from fastapi import BackgroundTasks
    from app.domains.indmoney_us import router as routes
    from app.domains.indmoney_us.schemas import IndMoneyUsPortfolioSnapshotCreateRequest

    source = IndMoneyUsPortfolioService().parse_snapshot(
        "My Portfolio\nWallet Balance\n$9.00\nCurrent Value\n$21.00",
        captured_at=datetime(2026, 12, 21, 3, 11, 47, tzinfo=timezone.utc),
        market_session_date=date(2026, 12, 18))
    snap = SimpleNamespace(id=43, **source)
    confirm = AsyncMock(return_value=snap)
    monkeypatch.setattr(routes, "IndMoneyUsPortfolioSnapshotRepository", lambda db: SimpleNamespace(confirm_session=confirm))
    publish = MagicMock()
    monkeypatch.setattr(routes, "publish_indmoney_snapshot", publish)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    background = BackgroundTasks()
    response = await routes.create_portfolio_snapshot(background,
        IndMoneyUsPortfolioSnapshotCreateRequest(raw_text="Synthetic", source_snapshot_id=42,
            market_session_date=date(2026, 12, 18)), db, SimpleNamespace(id=11))
    assert response.id == 43
    db.commit.assert_awaited_once()
    publish.assert_called_once_with(11, 43)
    assert len(background.tasks) == 2
    assert background.tasks[1].func is routes.warm_saved_distribution
    assert background.tasks[1].args == (11, "us", 43, snap.captured_at.isoformat())
    assert background.tasks[0].func is routes.enqueue_reconciliation
    assert background.tasks[0].args == (11, "us")
