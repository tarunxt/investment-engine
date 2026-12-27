from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

import app.models  # register mapped relationship targets for SQL compilation
from app.domains.runs import router
from app.domains.runs.schemas import RunCreate


def request(portfolio="india", **fields):
    label = "India Run #37" if portfolio == "india" else "IndMoney US Run #37"
    return RunCreate(prompt=label + " Swing", targets=[{"provider": "openai", "model": "test"}],
                     workflow_swing=True, auto_rebalance_portfolio=portfolio, auto_rebalance_sequence=37,
                     auto_rebalance_label=label + " (Swing Scan)", **fields)


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_replayed_swing_returns_the_original_run_before_provider_dispatch(monkeypatch, portfolio):
    body = request(portfolio, workflow_screen_ids=["tight-base"])
    parent = SimpleNamespace(sequence=37, label=body.auto_rebalance_label.removesuffix(" (Swing Scan)"), status="processing")
    db = AsyncMock()
    db.scalar.side_effect = [parent, 72]
    original = SimpleNamespace(id=72)
    read = AsyncMock(return_value=original)
    monkeypatch.setattr(router.PostgresRunRepository, "get", read)
    assert await router.create_run(body, db, SimpleNamespace(id=12)) is original
    read.assert_awaited_once_with(72)
    assert "FOR UPDATE" in str(db.scalar.await_args_list[0].args[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_terminal_workflow_cannot_launch_a_missing_swing(portfolio):
    body = request(portfolio)
    db = AsyncMock()
    db.scalar.side_effect = [SimpleNamespace(sequence=37, label=body.auto_rebalance_label.removesuffix(" (Swing Scan)"), status="cancelled"), None]
    with pytest.raises(HTTPException) as exc:
        await router.create_run(body, db, SimpleNamespace(id=12))
    assert exc.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_new_swing_admission_rejects_before_any_provider_dispatch(monkeypatch, portfolio):
    from app.domains.scorecards import workflow_screeners

    body = request(portfolio, workflow_screen_ids=["tight-base"])
    db = AsyncMock()
    db.scalar.side_effect = [SimpleNamespace(id=7001, sequence=37,
        label=body.auto_rebalance_label.removesuffix(" (Swing Scan)"), status="processing"), None, 7001]
    admit = AsyncMock(side_effect=HTTPException(409, "different frozen selection"))
    supports = Mock(side_effect=AssertionError("Provider must not be reached"))
    monkeypatch.setattr(workflow_screeners, "validate_swing_screener_selection", admit)
    monkeypatch.setattr(router.ProviderFactory, "supports", supports)
    with pytest.raises(HTTPException, match="different frozen selection"):
        await router.create_run(body, db, SimpleNamespace(id=12))
    admit.assert_awaited_once_with(db, 12, 7001, portfolio, ["tight-base"])
    supports.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_superseded_swing_rejected_before_provider_dispatch(monkeypatch, portfolio):
    body = request(portfolio, workflow_screen_ids=["tight-base"])
    db = AsyncMock()
    db.scalar.side_effect = [SimpleNamespace(id=7001, sequence=37,
        label=body.auto_rebalance_label.removesuffix(" (Swing Scan)"), status="processing"), None, 7002]
    supports = Mock(side_effect=AssertionError("Provider must not be reached"))
    monkeypatch.setattr(router.ProviderFactory, "supports", supports)
    with pytest.raises(HTTPException, match="superseded"):
        await router.create_run(body, db, SimpleNamespace(id=12))
    supports.assert_not_called()
