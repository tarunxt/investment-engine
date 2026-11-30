from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

import app.models  # register mapped relationship targets for SQL compilation
from app.domains.runs import router
from app.domains.runs.schemas import RunCreate


def request():
    return RunCreate(prompt="India Swing", targets=[{"provider": "openai", "model": "test"}],
                     workflow_swing=True, auto_rebalance_portfolio="india", auto_rebalance_sequence=37,
                     auto_rebalance_label="India Run #37 (Swing Scan)")


@pytest.mark.asyncio
async def test_replayed_swing_returns_the_original_run_before_provider_dispatch(monkeypatch):
    parent = SimpleNamespace(sequence=37, label="India Run #37", status="processing")
    db = AsyncMock()
    db.scalar.side_effect = [parent, 72]
    original = SimpleNamespace(id=72)
    read = AsyncMock(return_value=original)
    monkeypatch.setattr(router.PostgresRunRepository, "get", read)
    assert await router.create_run(request(), db, SimpleNamespace(id=12)) is original
    read.assert_awaited_once_with(72)
    assert "FOR UPDATE" in str(db.scalar.await_args_list[0].args[0])


@pytest.mark.asyncio
async def test_terminal_workflow_cannot_launch_a_missing_swing():
    db = AsyncMock()
    db.scalar.side_effect = [SimpleNamespace(sequence=37, label="India Run #37", status="cancelled"), None]
    with pytest.raises(HTTPException) as exc:
        await router.create_run(request(), db, SimpleNamespace(id=12))
    assert exc.value.status_code == 409
