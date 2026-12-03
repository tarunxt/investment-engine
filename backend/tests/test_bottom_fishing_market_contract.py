from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.domains.bottom_fishing import closing_edition, store
from app.domains.bottom_fishing.actionables import screen_review_only
from app.domains.scorecards import screener_runs, us_bfs, us_bottom_screener
from test_auto_rebalance_audit_durability import anyio_backend, audit_db
from test_us_bottom_fishing_strategy import OWNER, match, request, screen_record


@pytest.mark.anyio
async def test_verified_india_close_stays_eligible_after_workflow_projection(audit_db, monkeypatch):
    source = {
        "closing_edition": True,
        "complete": True,
        "edition": {"ready": True},
        "source": "Cred-X cloud",
        "rows": [],
        "total": 0,
    }
    monkeypatch.setattr(screener_runs, "equity_analysis_configured_for", lambda *_: True)
    monkeypatch.setattr(closing_edition, "shared_state", AsyncMock(return_value=({
        "screen_status": "completed", "market_as_of": "2026-12-02T15:30:00+05:30", "original_results": source,
    }, None)))
    result = await screener_runs.execute_india(audit_db.sessions, 7, {
        "bottom_settings": store.Settings(screen_query="Current price > 10").model_dump(),
    })
    assert result["report"] == source
    assert not screen_review_only(result["report"])


@pytest.mark.anyio
async def test_new_incomplete_us_close_is_review_only_in_standalone_paper(audit_db):
    async with audit_db.sessions() as db:
        source = screen_record(match("A", 1), closing_edition=True, complete=False, edition={"ready": False})
        db.add(source)
        await db.commit()
        saved = await us_bfs.screen_output(source.id, db, OWNER)
        assert saved["screen"]["review_only"] is True
        assert saved["report"]["edition"]["ready"] is False and len(saved["report"]["rows"]) == 1
        with pytest.raises(HTTPException) as exc:
            await us_bfs.launch(us_bfs.Launch(screen_record=source.id), request(), db, OWNER)
        assert exc.value.status_code == 409


@pytest.mark.anyio
async def test_verified_us_close_saves_an_owned_receipt_once_without_a_worker(audit_db, monkeypatch):
    monkeypatch.setattr(us_bottom_screener, "read_current", AsyncMock(return_value={
        "status": "completed",
        "market_as_of": "2026-12-02T16:00:00-05:00",
        "report": {"closing_edition": True, "complete": True,
                   "edition": {"id": "us-2026-12-02", "revision": 2, "ready": True}, "rows": []},
    }))
    req = request()
    async with audit_db.sessions() as db:
        first = await us_bfs.start_screen(req, db, OWNER)
        second = await us_bfs.start_screen(req, db, OWNER)
    assert first == second and first["status"] == "completed"
    assert first["matches"] == 0 and not first["review_only"] and not req.app.state.screener_wake.is_set()
