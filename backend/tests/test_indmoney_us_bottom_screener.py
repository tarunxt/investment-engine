import asyncio
import json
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
from app.domains.scorecards.us_market_sessions import completed_sessions, session_schedule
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


def test_completed_sessions_respect_thanksgiving_and_the_early_close():
    early = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)
    previous = date(2026, 11, 25)
    friday = date(2026, 11, 27)
    assert completed_sessions(early - timedelta(minutes=1), 21)[0][-1] == previous
    days, close = completed_sessions(early, 21)
    assert len(days) == 21 and days[-1] == friday and close == early
    assert date(2026, 11, 26) not in days
    assert completed_sessions(STAMP - timedelta(minutes=1), 21)[0][-1] == friday
    assert completed_sessions(STAMP, 21)[0][-1] == DAY


@pytest.mark.parametrize(("now", "actual_day", "close_hour"), [
    (datetime(2027, 12, 24, 22, tzinfo=timezone.utc), date(2027, 12, 23), 16),
    (datetime(2027, 12, 31, 22, tzinfo=timezone.utc), date(2027, 12, 31), 16),
    (datetime(2028, 7, 3, 18, tzinfo=timezone.utc), date(2028, 7, 3), 13),
    (datetime(2028, 4, 14, 21, tzinfo=timezone.utc), date(2028, 4, 13), 16),
])
def test_session_rules_follow_cash_equity_holidays(now, actual_day, close_hour):
    days, close = completed_sessions(now, 21)
    assert days[-1] == actual_day and close.hour == close_hour


@pytest.mark.anyio
async def test_price_fallback_checks_every_required_session(monkeypatch):
    sessions, _ = completed_sessions(STAMP, 21)
    opens = [int(datetime.combine(day, datetime.min.time(), us_bottom_screener.NEW_YORK).timestamp()) for day in sessions]
    chart = {"chart": {"result": [{
        "meta": {"symbol": "TEST", "currency": "USD", "exchangeName": "NYQ", "instrumentType": "EQUITY"},
        # Plenty of observations, but the latest completed session is missing.
        "timestamp": [opens[0] - 3 * 86400, *opens[:-1]],
        "indicators": {"quote": [{"close": [10] * 21}], "adjclose": [{"adjclose": [10] * 21}]},
    }]}}
    nasdaq = {"data": {"symbol": "TEST", "tradesTable": {"rows": [
        {"date": day.strftime("%m/%d/%Y"), "close": "$10.00"} for day in sessions
    ]}}}
    download = AsyncMock(side_effect=lambda _, url, *args, **kwargs: json.dumps(
        chart if "finance.yahoo.com" in url else nasdaq).encode())
    monkeypatch.setattr(us_bottom_screener, "download", download)
    prices, source, errors = await us_bottom_screener.fetch_closes(object(), "NYSE", "TEST", sessions)
    assert tuple(prices) == sessions and source == "Nasdaq" and errors == {}
    assert [call.args[1].split("/")[2] for call in download.await_args_list] == [
        "query1.finance.yahoo.com", "query2.finance.yahoo.com", "api.nasdaq.com",
    ]


@pytest.mark.anyio
async def test_us_screen_uses_verified_venues_and_exact_completed_sessions(monkeypatch):
    days, close = completed_sessions(STAMP, 21)
    closes = dict(zip(days, [(p, p) for p in [100] * 15 + [78, 77, 76, 75, 74, 80]], strict=True))
    monotone = dict(zip(days, [(p, p) for p in range(95, 116)], strict=True))
    candidates = {
        key: [dict(symbol=key, venue=venue, name=key, cap=10e9, as_of=DAY.isoformat())]
        for key, venue in (("REV", "NASDAQ"), ("TREND", "NYSE"), ("GAP", "NYSEAMERICAN"), ("UNVERIFIED", "NASDAQ"))
    }
    issuers = {"NASDAQ:REV": 1, "NYSE:TREND": 2, "NYSEAMERICAN:GAP": 3}
    monkeypatch.setattr(us_bottom_screener, "us_directory", AsyncMock(return_value=candidates))
    monkeypatch.setattr(us_bottom_screener, "sec_directory", AsyncMock(return_value=issuers))
    fetch = AsyncMock(side_effect=lambda _, venue, ticker, sessions, **options: {
        "REV": (closes, "Yahoo", {}), "TREND": (monotone, "Nasdaq", {}),
        "GAP": ({}, None, {"Yahoo": "20/21 verified closes"}),
    }[ticker])
    monkeypatch.setattr(us_bottom_screener, "fetch_closes", fetch)
    report = await us_bottom_screener.scan(object(), object(), DAY, days, close)
    assert report["status"] == "partial" and report["report"]["unknown"] == 1
    assert report["market_as_of"] == close.isoformat()
    assert report["report"]["universe_size"] == 3 and report["report"]["total"] == 1
    match = report["report"]["rows"][0]
    assert (match["symbol"], match["close"], match["drawdown_percent"]) == ("REV", 80, 20)
    assert match["identity"]["instrument"] == "NASDAQ:REV"
    assert all(call.args[3] == days for call in fetch.await_args_list)
    assert [call.args[2] for call in fetch.await_args_list].count("GAP") == 2
    unassessed = next(row for row in report["report"]["assessments"] if row["symbol"] == "GAP")
    assert unassessed["provider_errors"] == {"Yahoo": "20/21 verified closes"}

    fetch.reset_mock()
    fetch.side_effect = None
    fetch.return_value = (monotone, "Nasdaq", {})
    recovered = await us_bottom_screener.scan(object(), object(), DAY, days, close, previous=report)
    assert recovered["status"] == "completed" and recovered["report"]["unknown"] == 0
    assert [call.args[2] for call in fetch.await_args_list] == ["GAP"]


@pytest.mark.anyio
@pytest.mark.parametrize("missing_count", [1, 2, 5])
async def test_latest_complete_prior_session_is_available_for_review_during_outage(monkeypatch, missing_count):
    days, close = completed_sessions(STAMP, 26)
    latest, prior = days[-21:], days[:-1]
    last_available = days[-1 - missing_count]
    end = len(days) - missing_count
    window = days[end - 21:end]
    prices = dict(zip(window, [(p, p) for p in [100] * 13 + [95, 89, 84, 79, 76, 75, 74, 80]], strict=True))
    prior_close = dict(session_schedule(DAY))[last_available]
    directory = {"REV": [dict(symbol="REV", venue="NASDAQ", name="REV", cap=10e9, as_of=DAY.isoformat())]}
    monkeypatch.setattr(us_bottom_screener, "us_directory", AsyncMock(return_value=directory))
    monkeypatch.setattr(us_bottom_screener, "sec_directory", AsyncMock(return_value={"NASDAQ:REV": 1}))

    async def provider(_, url, *args, **kwargs):
        if "api.nasdaq.com" not in url:
            raise ValueError("Unavailable provider")
        assert kwargs["params"]["fromdate"] == days[0].isoformat()
        return json.dumps({"data": {"symbol": "REV", "tradesTable": {"rows": [
            {"date": day.strftime("%m/%d/%Y"), "close": f"${raw:.2f}"} for day, (raw, _) in prices.items()
        ]}}}).encode()

    download = AsyncMock(side_effect=provider)
    monkeypatch.setattr(us_bottom_screener, "download", download)
    result = await us_bottom_screener.scan(object(), object(), DAY, latest, close, prior_sessions=prior)
    assert result["status"] == "partial" and result["market_as_of"] == prior_close.isoformat()
    assert result["report"]["stale"] and result["report"]["expected_session"] == DAY.isoformat()
    assert last_available.isoformat() in result["error"]
    assert result["report"]["rows"][0]["symbol"] == "REV"
    nasdaq_error = result["report"]["rows"][0]["provider_errors"]["Nasdaq"]
    assert nasdaq_error.startswith(f"{21 - missing_count}/21 verified closes")
    assert days[end].isoformat() in nasdaq_error
    assert sum("api.nasdaq.com" in call.args[1] for call in download.await_args_list) == 2

    fresh_prices = dict(zip(latest, prices.values(), strict=True))
    fetch = AsyncMock(return_value=(fresh_prices, "Yahoo Finance chart", {}))
    monkeypatch.setattr(us_bottom_screener, "fetch_closes", fetch)
    result = await us_bottom_screener.scan(object(), object(), DAY, latest, close, previous=result, prior_sessions=prior)
    assert result["market_as_of"] == close.isoformat() and not result["report"].get("stale")
    assert result["report"]["rows"][0]["price_source"] == "Yahoo Finance chart"


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["verified", "stale", "incomplete_closing_edition"])
async def test_us_screener_assignment_queue_and_frozen_merge_are_broker_scoped(audit_db, monkeypatch, case):
    stale = case == "stale"
    incomplete = case == "incomplete_closing_edition"
    wake = asyncio.Event()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=wake)))
    monkeypatch.setattr(screener_runs, "configured_for", lambda *_: pytest.fail("US job called the India provider"))
    execute_us = AsyncMock(return_value={
        "status": "partial" if stale or incomplete else "completed", "market_as_of": STAMP.isoformat(),
        "report": {"stale": stale, "universe_size": 2, "total": 2, "unknown": 0, "source": "fixture",
                   **({"closing_edition": True, "complete": False, "edition": {"ready": False}} if incomplete else {}),
                   "rows": [{"exchange": "NASDAQ", "symbol": symbol, "name": symbol,
                             "identity": {"instrument": f"NASDAQ:{symbol}", "symbol": symbol, "security_id": symbol,
                                          "listing_mic": "XNAS", "share_class": symbol}} for symbol in ("REV", "NEW")]},
    })
    monkeypatch.setattr(screener_runs, "execute_us", execute_us)
    async with audit_db.engine.begin() as conn:
        await conn.run_sync(IndMoneyUsPortfolioSnapshot.__table__.create)
    async with audit_db.sessions() as db:
        db.add(AutoRebalanceWorkflow(id=7031, user_id=7, portfolio="indmoney_us", sequence=42, label="US #42"))
        snapshot = IndMoneyUsPortfolioSnapshot(user_id=7, captured_at=STAMP, snapshot_date=DAY, raw_text="test",
            holdings_count=1, holdings=[{"symbol": "REV", "quantity": 0.75, "market_price": 20, "current_value": 15}])
        db.add(snapshot)
        await db.commit()
        body = router.Publication(sequence=42, request_key="bottom-screen", captured_at=STAMP, snapshot_id=snapshot.id,
                                  swing_job_ids=[], workflow_screen_batch=True,
                                  verified_listings=[router.VerifiedListing(symbol="REV", venue="NASDAQ",
                                      security_id="REV", share_class="REV", source_url="https://www.nasdaq.com/market-activity/stocks/rev")])
        default = ["swing", "csv", "trend-pullback", "tight-base", "base-reclaim"]
        assert (await screener_library.us_library(db, OWNER))["assigned"]["og"] == default
        assigned = await screener_library.add_us(
            screener_library.AddUsScreener(strategy="og", version=0, existing="bottom"), db, OWNER,
        )
        assert assigned["assigned"]["og"] == [*default, "bottom"]
        selected = workflow_screeners.ScreenSelection(screen_ids=["bottom"])
        assert (await screener_library.us_library(db, OTHER))["assigned"]["og"] == default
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
    execute_us.assert_awaited_once_with(audit_db.sessions, read_only=True)
    async with audit_db.sessions() as db:
        assert await screener_runs.us_result(None, db, OWNER) is None
        assert (await screener_runs.us_result(42, db, OWNER))["report"]["total"] == 2
        history = await screener_runs.us_history(None, db, OWNER)
        assert [(item["sequence"], item["total"]) for item in history["items"]] == [(42, 2)]
        assert (await screener_runs.us_history(None, db, OTHER))["items"] == []
        with pytest.raises(HTTPException, match="Unknown standalone"):
            await screener_runs.us_result(None, db, OWNER, record=job[0])
        published = await router.publish("indmoney_us", body, db, OWNER)
        assert await router.publish("indmoney_us", body, db, OWNER) == published
        manifest = published["manifest"]
        if stale or incomplete:
            assert (await workflow_screeners.read_us_runs(42, db, OWNER))["bottom"]["count"] == 0
            assert [(row["listing"], row["origin"]) for row in manifest["stocks"]] == [("NASDAQ:REV", "holding")]
            assert manifest["screener_runs"][f"bottom:{job[0]}"]["review_only"] is True
            return
        fresh, held = manifest["stocks"]
        assert (held["origin"], held["units"], fresh["origin"], fresh["units"]) == ("both", 0.75, "contender", 0)
        assert held["screener_runs"] == fresh["screener_runs"] == [f"bottom:{job[0]}"]
        assert row_labels(held, set(), {}) == ["Bottom Fishing"]
