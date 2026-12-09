from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.core.recovery import RecoveryMiddleware
from app.domains.auth.dependencies import get_current_user
from app.domains.scorecards import board, bottom, bottom_us, custom, router, storage, tasks
from app.domains.scorecards.basket_preview import us_basket_preview
from app.infrastructure.database.session import get_async_db
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

LISTING = "NASDAQ:TEST"
OTHER = "NYSE:OTHER"


def sessions_and_prices():
    start = date(2026, 11, 2)
    sessions = [start + timedelta(days=offset) for offset in range(30) if (start + timedelta(days=offset)).weekday() < 5][:21]
    candles = {
        day: dict(as_of=day.isoformat(), open=115, low=100 if i in (0, 10, 19) else 115,
                  high=120, close=100.5 if i == 19 else 118 if i == 20 else 115,
                  volume=40_000, url="https://example.test/candles")
        for i, day in enumerate(sessions)
    }
    benchmark = {day: dict(candle, close=620) for day, candle in candles.items()}
    return sessions, candles, benchmark


def test_us_reversal_distinguishes_signal_no_setup_and_missing():
    sessions, candles, benchmark = sessions_and_prices()
    row = bottom_us.score_listing(LISTING, sessions, candles, benchmark)
    assert row["setup_state"] == "scored" and row["score"] > 80
    assert set(row["points"]) == set(bottom_us.WEIGHTS)
    assert row["evidence"]["session"] == sessions[-1].isoformat()
    no_setup = bottom_us.score_listing(OTHER, sessions, benchmark, benchmark)
    assert no_setup["setup_state"] == "no_setup"
    missing = bottom_us.score_listing(OTHER, sessions, {**candles, sessions[0]: None}, benchmark)
    assert missing["setup_state"] == "missing"
    assert bottom.assessment([row, no_setup, missing])["status"] == "partial"


def test_us_bars_reject_wrong_venue_and_unclosed_or_invalid_ohlcv():
    day = date(2026, 11, 3)
    cutoff = datetime.combine(day, time(15), bottom_us.NEW_YORK)
    previous = day - timedelta(days=1)
    records = {
        "meta": {"symbol": "TEST", "currency": "USD", "exchangeName": "NMS", "instrumentType": "EQUITY"},
        "timestamp": [datetime.combine(d, time(9, 30), bottom_us.NEW_YORK).timestamp() for d in [previous, day]],
        "indicators": {"quote": [{"open": [10, 11], "high": [12, 12], "low": [9, 10], "close": [11, 11], "volume": [0, 5]}]},
    }
    bars = bottom_us.chart_bars(records, "TEST", "NASDAQ", cutoff, "https://example.test")
    assert list(bars) == [previous] and bars[previous]["volume"] == 0
    assert bottom_us.chart_bars(records, "TEST", "NYSE", cutoff, "https://example.test") == {}
    records["indicators"]["quote"][0]["volume"][0] = None
    assert bottom_us.chart_bars(records, "TEST", "NASDAQ", cutoff, "https://example.test") == {previous: None}


@pytest.mark.anyio
async def test_us_board_add_worker_output_and_final(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_US_SHARED_SCORECARDS", "")
    user = SimpleNamespace(id=7)
    sessions, candles, benchmark = sessions_and_prices()
    result_row = bottom_us.score_listing(LISTING, sessions, candles, benchmark)
    dispatch = Mock()
    monkeypatch.setattr(tasks.run_us_bottom_scorecard, "apply_async", dispatch)
    monkeypatch.setattr("app.infrastructure.database.session.AsyncSessionLocal", audit_db.sessions)
    scorer = AsyncMock(return_value=([result_row], "2026-11-30T16:00:00-05:00"))
    monkeypatch.setattr(bottom_us, "evaluate", scorer)
    async with audit_db.sessions() as db:
        db.add(storage.Workflow(id=7002, user_id=7, portfolio="indmoney_us", sequence=42, label="US Run #42"))
        await db.commit()
        manifest = {"stocks": [{"listing": LISTING, "units": 0, "settled": 0}], "market": "us",
                    "as_of": "2026-11-30T21:01:00+00:00", "snapshot_id": 4, "snapshot_at": "2026-11-30T20:55:00+00:00"}
        rev = await storage.append(db, 7002, "revision", "source", {"manifest": manifest, "digest": "hash"})
        await db.commit()
        current = await router.scorecard_board("indmoney_us", db, user)
        assert "bottom" not in current["enabled"]
        assert any(card["id"] == "bottom" and "SPY" in card["summary"] for card in current["catalog"])
        assert "SPY" in (await router.card_methodology("indmoney_us", "bottom", user))["prompt"]
        with pytest.raises(HTTPException, match="unavailable"):
            await bottom.start(db, user, rev.id, custom.Launch(sequence=42, board_version=1), BackgroundTasks(), "indmoney_us")
        added = await board.read_board(db, user.id, "indmoney_us", legacy_us=True)
        assert added["weights"] == {"rebalance": 45, "technical": 20, "threats": 20, "pairwise": 5, "bottom": 10}
        assert "bottom" in (await board.read_board(db, user.id, "india"))["enabled"]
        launch = custom.Launch(sequence=42, board_version=added["version"])
        started = await router.start_custom(BackgroundTasks(), rev.id, "bottom", launch, db, user, "indmoney_us")
        assert (await router.start_custom(BackgroundTasks(), rev.id, "bottom", launch, db, user, "indmoney_us")) == started
        dispatch.assert_called_once()
        args = dispatch.call_args.args[0]
        await bottom.execute(*args, "indmoney_us")
        scorer.assert_awaited_once()
        saved = await router.attempt_result("indmoney_us", started["id"], db, user)
        assert saved["status"] == "completed" and len(saved["rows"]) == 1
        assert all(saved["rows"][0][key] == result_row[key] for key in ("listing", "score", "coverage", "points"))
        assert saved["rows"][0]["entry_state"] == "ineligible"
        preview = await us_basket_preview(db, user.id, 42)
        assert preview["attempts"] == {"bottom": started["id"]}
        final = await router.finalize("indmoney_us", rev.id, router.Finalize(
            sequence=42, weights=added["weights"], attempts={"bottom": started["id"]},
            investor_profile=added["investor_profile"],
        ), db, user)
        assert final["rows"][0]["scores"]["bottom"] == result_row["score"]
        assert final["rows"][0]["available_weight"] == 10
        removed = await router.update_board("indmoney_us", board.BoardChange(
            version=added["version"], remove="bottom", weights={}
        ), db, user)
        assert removed["weights"] == board.remaining_weights(added["weights"], {"bottom"})


@pytest.mark.anyio
async def test_recovery_saves_the_us_scorecard_from_the_library(audit_db, monkeypatch):
    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    monkeypatch.setattr("app.domains.auth.dependencies.is_auth_disabled", lambda: False)
    app = FastAPI()
    app.add_middleware(RecoveryMiddleware)
    app.include_router(router.router)

    async def session():
        async with audit_db.sessions() as db:
            yield db

    app.dependency_overrides[get_async_db] = session
    url = "/runs/scorecards/indmoney_us/board"
    change = {"version": 0, "remove": "bottom", "weights": {}, "settings_only": True}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(url + "/refresh", json=change)).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=7)
        response = await client.post(url + "/refresh", json=change)
        assert response.status_code == 200, response.text
        assert response.json()["final"] is None
        assert "bottom" not in (await client.get(url)).json()["enabled"]
        change.update(version=response.json()["board"]["version"], add="bottom")
        del change["remove"]
        restored = await client.post(url + "/refresh", json=change)
        assert restored.status_code == 200 and restored.json()["board"]["weights"]["bottom"] == 10
        assert "bottom" not in (await client.get(url)).json()["enabled"]
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=8)
        assert (await client.get(url)).json()["version"] == 0
