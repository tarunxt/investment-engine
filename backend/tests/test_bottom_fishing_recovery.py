from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from celery.exceptions import TimeoutError as ResultTimeout

from app.domains.bottom_fishing import cloud_screen, store, sync_request
from app.domains.scorecards.bottom import assessment, score_rows


@pytest.mark.asyncio
@pytest.mark.parametrize("historical", [False, True])
async def test_closing_edition_fills_cold_issuers_without_backdating(monkeypatch, historical):
    from fakeredis.aioredis import FakeRedis
    stamp = datetime(2026, 11, 30, 15, 30, tzinfo=cloud_screen.INDIA)
    observed = stamp.replace(hour=18)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return observed + timedelta(days=int(historical))
    monkeypatch.setattr(cloud_screen, "datetime", Clock)
    master = {"NSE:A": dict(isin="INE179A01014", series="EQ", name="A")}
    monkeypatch.setattr(cloud_screen, "technical_instruments", AsyncMock(return_value=master))
    monkeypatch.setattr(cloud_screen, "exchange_close", AsyncMock(return_value={"NSE_EQ|INE179A01014": {"price": 120}}))
    fetch = AsyncMock(return_value=({"roce": 25}, {}))
    monkeypatch.setattr(cloud_screen, "issuer", fetch)
    cache = FakeRedis(decode_responses=True)
    report, *_ = await cloud_screen.query_matches(None, cache, 1,
        store.Settings(screen_query="Current price > 100 AND Return on capital employed > 20").model_dump(),
        stamp, {"2026-11-27": "", "2026-11-30": stamp.isoformat()})
    assert fetch.await_count == (0 if historical else 1)
    assert report["complete"] is (not historical)
    assert len(report["rows"]) == (0 if historical else 1)
    assert report["issuer_evidence_as_of"] == (stamp if historical else observed).isoformat()
    await cache.aclose()


@pytest.mark.asyncio
async def test_quote_timeout_keeps_completed_batches(monkeypatch):
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test")
    stamp = datetime.now(cloud_screen.INDIA)
    q = {"instrument_token": "NSE_EQ|0", "last_trade_time": stamp.timestamp()*1000,
         "last_price": 120, "ohlc": {"close": 100}}
    client = SimpleNamespace(send=AsyncMock(side_effect=[
        httpx.Response(200, request=httpx.Request("GET", "https://example.test"), json={"data": {"A": q}}), httpx.ReadTimeout("stalled")]))
    monkeypatch.setattr(cloud_screen, "build_quote_request", lambda *args: None)
    guard = SimpleNamespace(admit=AsyncMock(return_value=True))
    result = await cloud_screen.quotes(client, guard, [f"NSE_EQ|{i}" for i in range(201)], stamp)
    assert result["NSE_EQ|0"]["price"] == 120


@pytest.mark.asyncio
async def test_queued_sync_resumes_same_task_and_expires(monkeypatch):
    from app.domains.zerodha import tasks
    task = SimpleNamespace(id="sync-test", get=Mock(side_effect=ResultTimeout()))
    submit = Mock(return_value=task)
    monkeypatch.setattr(tasks.sync_portfolio_snapshot_task, "delay", submit)
    lookup = Mock(return_value=task)
    monkeypatch.setattr(tasks.sync_portfolio_snapshot_task, "AsyncResult", lookup)
    job, persist = {}, AsyncMock()
    now = datetime.now(cloud_screen.INDIA)
    for minute in (0, 1):
        with pytest.raises(sync_request.SyncPending):
            await sync_request.resume(7, job, persist, now + timedelta(minutes=minute))
    assert submit.call_count == persist.await_count == 1
    lookup.assert_called_once_with("sync-test")
    with pytest.raises(ValueError, match="15 minutes"):
        await sync_request.resume(7, job, persist, now + timedelta(minutes=16))
    task.get.side_effect = None
    task.get.return_value = {"status": "completed", "holdings_count": 8}
    assert await sync_request.resume(7, job, persist, now) == {"holdings_count": 8}


def test_verified_no_setup_is_assessed_but_missing_evidence_stays_unassessed():
    rejected = dict(exchange="NSE", symbol="A", identity_matches=True, low=100,
                    qualified=False, liquidity=False, touches=False, rebound=False)
    rows = score_rows([{"listing": "NSE:A"}], {"rows": [], "original_results": {"minimum": 5, "rows": [rejected]}})
    counts = assessment(rows)
    assert counts == dict(scored=0, no_setup=1, assessed=1, missing=0, status="completed", error="")
    assert rows[0]["score"] is None
    rows.append({"listing": "NSE:B", "score": None, "setup_state": "missing"})
    assert assessment(rows)["status"] == "partial"
    assert assessment(rows)["missing"] == 1
