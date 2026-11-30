import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.core.recovery import recovery_http_allowed
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.runs.models import AutoRebalanceWorkflow
from app.domains.scorecards import router, screener_library, screener_runs, us_bottom_screener, workflow_screeners
from app.domains.scorecards.basket_screeners import row_labels
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

OWNER = SimpleNamespace(id=7)
OTHER = SimpleNamespace(id=8)
STAMP = datetime(2026, 11, 30, 21, tzinfo=timezone.utc)
DAY = STAMP.date()


def test_recovery_permits_only_the_us_screener_settings_and_scan_writes():
    base = "/runs/scorecards/indmoney_us/screeners"
    for path in (base, base + "/bottom/run", base + "/workflow/42"):
        assert recovery_http_allowed("POST", path)
        assert not recovery_http_allowed("PUT", path)
        assert not recovery_http_allowed("DELETE", path)
    for path in (base + "/bottom/result", base + "/swing/run", base + "/workflow/0",
                 base + "/workflow/42/orders", "/indmoney-us/orders"):
        assert not recovery_http_allowed("POST", path)


def test_yahoo_history_recovers_shortened_session_and_excludes_incomplete_session():
    url = "https://finance.yahoo.com/quote/QQQ/history/"
    data = f"""
    <link rel="canonical" href="{url}"><p>Currency in USD</p>
    <table><thead><tr>{"".join(f"<th>{h}</th>" for h in ("Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"))}</tr></thead>
    <tbody>
    <tr><td>Nov 30, 2026</td><td>4</td><td>5</td><td>4</td><td>5</td><td>5</td><td>10</td></tr>
    <tr><td>Nov 27, 2026</td><td>4</td><td>5</td><td>4</td><td>5</td><td>4.95</td><td>10</td></tr>
    <tr><td>Nov 26, 2026</td><td colspan="6">Some dividend</td></tr>
    </tbody></table>""".encode()
    early_close = date(2026, 11, 27)
    assert us_bottom_screener.yahoo_history(data, url, early_close) == {early_close: (5, 4.95)}
    assert us_bottom_screener.yahoo_history(data, url.replace("QQQ", "SPY"), early_close) == {}


@pytest.mark.anyio
async def test_us_screen_uses_verified_venues_and_exact_completed_sessions(monkeypatch):
    days = [DAY - timedelta(days=n) for n in range(30, -1, -1) if (DAY - timedelta(days=n)).weekday() < 5][-21:]
    closes = dict(zip(days, [(p, p) for p in [100] * 15 + [78, 77, 76, 75, 74, 80]], strict=True))
    monotone = dict(zip(days, [(p, p) for p in range(95, 116)], strict=True))
    candidates = {
        key: [dict(symbol=key, venue=venue, name=key, cap=10e9, as_of=DAY.isoformat())]
        for key, venue in (("REV", "NASDAQ"), ("TREND", "NYSE"), ("GAP", "NYSEAMERICAN"), ("UNVERIFIED", "NASDAQ"))
    }
    issuers = {"NASDAQ:REV": 1, "NYSE:TREND": 2, "NYSEAMERICAN:GAP": 3}
    monkeypatch.setattr(us_bottom_screener, "us_directory", AsyncMock(return_value=candidates))
    monkeypatch.setattr(us_bottom_screener, "sec_directory", AsyncMock(return_value=issuers))
    fetch = AsyncMock(side_effect=lambda _, venue, ticker, end, **kwargs: {
        "QQQ": closes, "REV": closes, "TREND": monotone, "GAP": dict(list(closes.items())[:-1]),
    }[ticker])
    monkeypatch.setattr(us_bottom_screener, "fetch_closes", fetch)
    report = await us_bottom_screener.scan(object(), object(), DAY, DAY)
    assert report["status"] == "partial" and report["report"]["unknown"] == 1
    assert report["report"]["universe_size"] == 3 and report["report"]["total"] == 1
    match = report["report"]["rows"][0]
    assert (match["symbol"], match["close"], match["drawdown_percent"]) == ("REV", 80, 20)
    assert match["identity"]["instrument"] == "NASDAQ:REV"
    assert all(call.args[3] == DAY for call in fetch.await_args_list)


@pytest.mark.anyio
async def test_us_screener_assignment_queue_and_frozen_merge_are_broker_scoped(audit_db, monkeypatch):
    wake = asyncio.Event()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=wake)))
    monkeypatch.setattr(screener_runs, "configured_for", lambda *_: pytest.fail("US job called the India provider"))
    monkeypatch.setattr(screener_runs, "execute_us", AsyncMock(return_value={
        "status": "completed", "market_as_of": STAMP.isoformat(),
        "report": {"universe_size": 2, "total": 2, "unknown": 0, "source": "fixture",
                   "rows": [{"exchange": "NASDAQ", "symbol": symbol, "name": symbol,
                             "identity": {"instrument": f"NASDAQ:{symbol}", "symbol": symbol, "security_id": symbol,
                                          "listing_mic": "XNAS", "share_class": symbol}} for symbol in ("REV", "NEW")]},
    }))
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7031, user_id=7, portfolio="indmoney_us", sequence=42, label="US #42"))
        snapshot = IndMoneyUsPortfolioSnapshot(user_id=7, captured_at=STAMP, snapshot_date=DAY, raw_text="test",
            holdings_count=1, holdings=[{"symbol": "REV", "quantity": 0.75, "market_price": 20, "current_value": 15}])
        db.add(snapshot)
        await db.commit()
        body = router.Publication(sequence=42, request_key="bottom-screen", captured_at=STAMP, snapshot_id=snapshot.id,
                                  swing_job_ids=[], workflow_screen_batch=True)
        assert (await screener_library.us_library(db, OWNER))["assigned"]["og"] == ["swing"]
        selected = workflow_screeners.ScreenSelection(screen_ids=["bottom"])
        with pytest.raises(HTTPException, match="selection changed"):
            await workflow_screeners.start_us_runs(42, request, db, OWNER, selected)
        await screener_library.add_us(screener_library.AddUsScreener(strategy="og", version=0, existing="bottom"), db, OWNER)
        assert (await screener_library.us_library(db, OTHER))["assigned"]["og"] == ["swing"]
        assert "bottom" not in (await screener_library.library(db, OWNER))["assigned"]["og"]
        assert await workflow_screeners.read_runs(42, db, OWNER) == {}
        batch = await workflow_screeners.start_us_runs(42, request, db, OWNER, selected)
        assert wake.is_set() and batch["bottom"]["status"] == "queued"
        assert await workflow_screeners.start_us_runs(42, request, db, OWNER, selected) == batch
        with pytest.raises(HTTPException, match="waiting for Bottom Fishing"):
            await router.publish("indmoney_us", body, db, OWNER)
        with pytest.raises(HTTPException, match="Unknown OGS workflow"):
            await screener_runs.us_result(42, db, OTHER)

    job = await screener_runs.claim(audit_db.sessions)
    await screener_runs.execute(audit_db.sessions, *job)
    async with audit_db.sessions() as db:
        assert await screener_runs.us_result(None, db, OWNER) is None
        assert (await screener_runs.us_result(42, db, OWNER))["report"]["total"] == 2
        published = await router.publish("indmoney_us", body, db, OWNER)
        assert await router.publish("indmoney_us", body, db, OWNER) == published
        manifest = published["manifest"]
        fresh, held = manifest["stocks"]
        assert (held["origin"], held["units"], fresh["origin"], fresh["units"]) == ("both", 0.75, "contender", 0)
        assert held["screener_runs"] == fresh["screener_runs"] == [f"bottom:{job[0]}"]
        assert row_labels(held, set(), {}) == ["Bottom Fishing"]
