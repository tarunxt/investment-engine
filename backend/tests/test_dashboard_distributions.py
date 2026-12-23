from datetime import date, timedelta
from types import SimpleNamespace
from app.domains.dashboard.distribution_reference import relative, us_classification
from app.domains.dashboard.distribution_sources import setup
from app.domains.dashboard.distributions import holdings


def test_india_distributions_include_t1_and_preserve_unknown_cost():
    rows = [
        {
            "tradingsymbol": f"S{i}",
            "exchange": "NSE",
            "quantity": 2,
            "t1_quantity": 3,
            "average_price": 10,
            "market_value": 25,
            "last_price": 12.5,
        }
        for i in range(8)
    ]
    rows[0]["average_price"] = None
    rows[1]["invested_value"] = 0
    result = holdings(SimpleNamespace(holdings=rows), "india", 1)
    assert len(result) == 8
    assert [r["cost"] for r in result][:3] == [None, 50, 50]
    assert all(r["value"] == 62.5 for r in result)


def test_peer_bands_are_inclusive_and_require_five_positive_peers():
    assert relative(8, [10] * 5, "P/E")["valuation"] == "In line"
    assert relative(12, [10] * 5, "P/E")["valuation"] == "In line"
    assert relative(12.01, [10] * 5, "P/E")["valuation"] == "Premium"
    assert not relative(8, [10] * 4 + [None, -2], "P/E")
    assert not relative(-2, [10] * 5, "P/E")
    assert us_classification({"cap": 2e9}, date.today())["cap"] == "Mid cap"


def test_200_distinct_sessions_and_dma_equality():
    days = {(date(2025, 1, 1) + timedelta(days=i)).isoformat(): 20 for i in range(199)}
    assert setup(days, "test") == {}
    days["2026-01-01"] = 20
    result = setup(days, "test")
    assert (
        result["technical"] == "Above both" and result["technical_asof"] == "2026-01-01"
    )


def test_distribution_recovery_reads_and_worker(monkeypatch):
    from app.core.recovery import DISTRIBUTION_TASK, RecoveryBlocked, recovery_http_allowed, require_task_allowed
    from app.domains.dashboard.tasks import collect_distribution_evidence, capture_daily_dashboard_portfolios
    import pytest

    monkeypatch.setenv("CREDX_RECOVERY_MODE", "1")
    assert collect_distribution_evidence.name == DISTRIBUTION_TASK
    require_task_allowed(collect_distribution_evidence.name)
    with pytest.raises(RecoveryBlocked):
        require_task_allowed(capture_daily_dashboard_portfolios.name)
    for market in ("india", "us"):
        path = f"/dashboard/distributions/{market}"
        assert recovery_http_allowed("GET", path)
        assert not recovery_http_allowed("POST", path)
    assert not recovery_http_allowed("GET", "/dashboard/distributions/all")


def test_newer_untagged_score_retains_dated_published_action():
    from app.domains.dashboard.distributions import merge_signal
    signals = {}
    def record(day, action):
        return dict(action=action, as_of=f"2026-11-{day}T12:00:00+00:00", revision=day, source="OGS Final")
    for day, action in ((29, None), (27, "Trim"), (28, "Hold")):
        merge_signal(signals, "NSE:ABC", record(day, action))
    assert signals["NSE:ABC"]["previous_tag"]["action"] == "Hold"
    assert signals["NSE:ABC"]["revision"] == 29
    assert signals["NSE:ABC"]["action"] is None


def test_daily_prices_require_matching_exchange_and_completed_session():
    from datetime import datetime, timezone
    from app.domains.dashboard.distribution_prices import chart_prices
    now = datetime(2026, 11, 27, 16, tzinfo=timezone.utc)
    last = now - timedelta(days=2)
    sample = {"meta": {"symbol":"ABC", "currency":"USD", "exchangeName":"NMS", "instrumentType":"EQUITY"},
              "timestamp":[last.timestamp(),now.timestamp()], "indicators":{"quote":[{"close":[49,50]}]}}
    assert chart_prices(sample, "ABC", "NASDAQ", now) == {"2026-11-25":49}
    assert not chart_prices(sample, "ABC", "NYSE", now)
    assert not chart_prices(sample, "ABC", "NASDAQ", now + timedelta(days=14))


def test_sec_uses_latest_filing_and_comparable_year_to_date():
    from app.domains.dashboard.distribution_us import financials

    def fact(start, end, amount, filed):
        return {"start": start, "end": end, "filed": filed, "val": amount, "form": "10-Q"}

    net_income = [
        fact("2025-01-01", "2025-12-31", 200, "2026-01-30"),
        fact("2025-01-01", "2025-06-30", 90, "2025-07-30"),
        fact("2025-01-01", "2025-06-30", 100, "2026-07-30"),
        fact("2026-01-01", "2026-06-30", 150, "2026-07-30"),
        fact("2026-01-01", "2026-06-30", 999, "2026-12-01"),
    ]
    equity = {"end": "2026-06-30", "filed": "2026-07-30", "val": 330, "form": "10-Q"}
    data = {"facts": {"us-gaap": {
        "NetIncomeLoss": {"units": {"USD": net_income}},
        "StockholdersEquity": {"units": {"USD": [equity]}},
        "Revenues": {"units": {"EUR": net_income}},
    }}}
    assert financials(data, date(2026, 11, 30)) == {
        "P/E": ["2026-06-30", 250], "P/B": ["2026-06-30", 330],
    }


def test_sec_compares_distinct_issuers_and_uses_sales_for_a_loss_maker(monkeypatch):
    import asyncio
    from app.domains.dashboard import distribution_us as mod

    def listing(symbol, cap, industry="Semiconductors"):
        return dict(symbol=symbol, venue="NASDAQ", cap=cap, name=symbol + " Common Stock",
                    industry=industry, sector="Technology", as_of="2026-11-30")

    items = [listing("OWN", 100), listing("OWN-A", 98), listing("ONE", 90), listing("TWO", 80),
             listing("THREE", 70), listing("FOUR", 60), listing("FIVE", 50), listing("OTHER", 95, "Software")]
    ciks = {"NASDAQ:" + row["symbol"]: i for i, row in enumerate(items, 1)}
    ciks["NASDAQ:OWN-A"] = ciks["NASDAQ:OWN"]

    async def directory(*_):
        return ciks

    async def financials(_, cik):
        return {"P/E": ["2026-09-30", -1 if cik == 1 else 20], "P/S": ["2026-09-30", 20]}

    monkeypatch.setattr(mod, "sec_directory", directory)
    monkeypatch.setattr(mod.SecPeers, "_load", financials)

    async def assess():
        async with mod.SecPeers(None, None, date(2026, 11, 30), {row["symbol"]: [row] for row in items}) as peers:
            return await peers.valuation(items[0])

    result = asyncio.run(assess())
    assert (result["valuation"], result["metric"], result["peers"], result["median"]) == ("Premium", "P/S", 5, 3.5)
    assert "industry peers" in result["valuation_source"]


def test_sec_reporting_currency_uses_a_dated_reference_rate():
    from app.domains.dashboard.distribution_us import normalize_financials, reporting_currencies, usd_reference_rates

    filing = dict(start="2025-01-01", end="2025-12-31", filed="2026-04-01", val=140, form="40-F")
    payload = {"facts": {"ifrs-full": {"ProfitLoss": {"units": {"CAD": [filing], "shares": []}}}}}
    xml = b'<Cube time="2026-11-27"><Cube currency="USD" rate="1.125"/><Cube currency="CAD" rate="1.50"/></Cube>'
    today = date(2026, 11, 30)
    quotes = usd_reference_rates(xml, today)
    values = normalize_financials(payload, today, {}, reporting_currencies(payload), quotes)

    assert values == {"P/E": ["2025-12-31", 105.0, "CAD", "2026-11-27"]}
    assert usd_reference_rates(xml, today + timedelta(days=8)) == {}
    assert usd_reference_rates(xml, today - timedelta(days=5)) == {}


def test_india_prices_recover_a_sparse_bse_chart_through_the_same_isin(monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from app.domains.dashboard import distribution_india as mod

    isin = "INE090A01021"
    master = {"BSE:ICICIBANK": {"isin": isin}, "NSE:ICICIBANK": {"isin": isin, "series": "EQ"},
              "NSE:OTHER": {"isin": "INE012A01025", "series": "EQ"}}
    days = {(date(2026, 1, 1) + timedelta(days=i)).isoformat(): 10 for i in range(200)}
    newest = max(days)
    seen = []

    async def instruments(_):
        return master

    async def prices(_client, listing, _stamp, _completed_day):
        seen.append(listing)
        return {newest: 10} if listing.startswith("BSE:") else days

    async def holidays(*_):
        return []

    monkeypatch.setattr(mod.upstox_quotes, "technical_instruments", instruments)
    monkeypatch.setattr(mod.upstox_quotes, "configured_for", lambda *_: False)
    monkeypatch.setattr(mod, "session_calendar", lambda *_: dict.fromkeys(days))
    monkeypatch.setattr(mod, "calendar", holidays)
    monkeypatch.setattr(mod, "public_prices", prices)
    rows = [{"listing": "BSE:ICICIBANK", "isin": isin}]
    stamp = datetime.fromisoformat(newest).replace(hour=14, tzinfo=timezone.utc)

    result = asyncio.run(mod.indian_technicals(None, None, 1, None, rows, stamp))
    assert seen == ["BSE:ICICIBANK", "NSE:ICICIBANK"]
    assert result["BSE:ICICIBANK"]["technical"] == "Above both"
    assert "NSE:ICICIBANK (same ISIN)" in result["BSE:ICICIBANK"]["technical_source"]


def test_missing_session_is_recovered_without_counting_older_bars_twice():
    from datetime import datetime, timezone
    from app.domains.dashboard.distribution_india import completed_window

    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(202)]
    gap = days[-25]
    observed = {day: 10 for day in days if day != gap}
    cutoff = datetime.fromisoformat(days[-1]).replace(hour=14, tzinfo=timezone.utc)
    assert completed_window(observed, days, cutoff) == (days[-200:], [gap])


def test_alternate_close_requires_a_matching_price_basis_on_both_sides():
    from app.domains.dashboard.distribution_india import comparable_closes

    gap = "2026-11-08"
    primary = {"2026-11-06": 100, "2026-11-09": 104}
    alternate = {"2026-11-06": 100.01, gap: 102, "2026-11-09": 104}
    assert comparable_closes(primary, alternate, [gap]) == {gap: 102}
    alternate["2026-11-06"] = 200
    assert comparable_closes(primary, alternate, [gap]) == {}


def test_nasdaq_uses_screener_headers_and_retains_an_older_exchange_on_timeout(monkeypatch):
    import asyncio
    import json
    import httpx
    from app.domains.dashboard import distribution_reference as mod

    today = date(2026, 11, 30)
    store = {"distribution:nasdaq:1:2026-11-29": json.dumps({"PREV": [{
        "venue": "NYSE", "name": "Previous Inc", "cap": 50, "industry": "Chemicals",
    }]})}

    class Cache:
        async def get(self, key):
            return store.get(key)

        async def set(self, key, value, ex):
            store[key] = value

    async def download(_, url, _limit, *, headers, timeout):
        assert headers["Origin"] == "https://www.nasdaq.com" and timeout >= 10
        if "exchange=nasdaq" not in url:
            raise httpx.ReadTimeout("Directory timed out")
        return json.dumps({"data": {"rows": [{"symbol": "NEW", "marketCap": "100"}], "totalrecords": 1}})

    monkeypatch.setattr(mod, "download", download)
    records = asyncio.run(mod.us_directory(None, Cache(), today))
    assert records["NEW"][0]["as_of"] == "2026-11-30"
    assert records["PREV"][0]["as_of"] == "2026-11-29"


def test_recent_verified_evidence_survives_a_failed_refresh_and_expires():
    from app.domains.dashboard.distribution_cache import holding_key, merge_recent

    today = date(2026, 11, 30)
    previous = dict(technical="Recovery", technical_asof="2026-11-27", technical_source="Daily closes",
                    valuation="Premium", valuation_asof="2026-11-20")
    fresh = dict(technical_reason="No feed", valuation_reason="No peer directory")
    result = merge_recent(previous, fresh, today)
    assert result == dict(technical="Recovery", technical_asof="2026-11-27", technical_source="Daily closes",
                          valuation_reason="No peer directory")
    first = {"listing": "NSE:SAME", "isin": "INE000A01001"}
    assert holding_key(1, "india", first) != holding_key(2, "india", first)
    assert holding_key(1, "india", first) != holding_key(1, "india", {**first, "isin": "INE000A01002"})


def test_dashboard_preferences_are_typed_and_available_in_recovery():
    from app.domains.dashboard.preferences import valid
    from app.core.recovery import recovery_http_allowed
    assert valid("positions", 20) and valid("edition","2026-11-27")
    assert not valid("positions", True) and not valid("cash","true")
    assert not valid("edition","2026-11-31")
    for field in ("indiaMaximumStocks", "usMaximumStocks"):
        assert valid(field, 25) and valid(field, 32)
        assert all(not valid(field, value) for value in (True, "25", 1.5, 0, -1, 2**53))
    assert recovery_http_allowed("PUT","/dashboard/preferences")
    assert not recovery_http_allowed("DELETE","/dashboard/preferences")


def test_action_query_reuses_asyncpg_parameters_for_distinct_ordering():
    import asyncio
    import re
    import app.models  # Register all ORM relationships before compiling the query.
    from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
    from app.domains.dashboard.distributions import published_actions

    class Capture:
        def __init__(self):
            self.statements = []

        async def execute(self, query):
            self.statements.append(str(query.compile(dialect=PGDialect_asyncpg())))
            return self

        def all(self):
            return []

    capture = Capture()
    asyncio.run(published_actions(capture, 1, "india", ["NSE:TEST"]))
    sql = capture.statements[0]
    # Separate expressions with the same JSON key compile to different bind
    # positions. A literalized query cannot reproduce this production error.
    distinct, ordering = sql.split(" ORDER BY ")
    pattern = r"\(items\.value ->> (\$\d+::TEXT)\) IS NOT NULL"
    assert re.search(pattern, distinct)[1] == re.search(pattern, ordering)[1]


def test_fast_distribution_reads_never_expand_historical_rows_and_coalesce(monkeypatch):
    import asyncio
    import json
    from datetime import UTC, datetime
    from contextlib import asynccontextmanager
    from fakeredis.aioredis import FakeRedis
    from fastapi import BackgroundTasks
    from app.domains.dashboard import distributions as mod
    from app.domains.dashboard.distribution_details import details_key

    now = datetime.now(UTC)
    india = SimpleNamespace(id=17, captured_at=now, snapshot_date=now.date(),
        holdings_count=1, available_margin=100, holdings=[
            dict(tradingsymbol="ABC", exchange="NSE", quantity=2, t1_quantity=1,
                 average_price=10, last_price=20, market_value=40)])
    us = SimpleNamespace(id=17, captured_at=now, snapshot_date=now.date(),
        holdings_count=1, reported_holdings_count=1, parse_status="parsed",
        wallet_balance=10, current_value=100, invested_value=80,
        holdings=[dict(symbol="NASDAQ:XYZ", quantity=2, average_price=40, current_value=100)])
    class FastDB:
        def __init__(self, snapshot):
            self.snapshot = snapshot
            self.calls = 0
        async def scalar(self, query):
            self.calls += 1
            return self.snapshot
        async def execute(self, query):
            raise AssertionError("fast read attempted historical/JSON query")

    async def obsolete(*args):
        raise AssertionError("heavy query in GET")
    monkeypatch.setattr(mod, "market_history", obsolete)
    monkeypatch.setattr(mod, "published_actions", obsolete)
    monkeypatch.setattr(mod, "bottom_fishing_actions", obsolete)

    async def exercise():
        async with FakeRedis(decode_responses=True) as redis:
            @asynccontextmanager
            async def cache():
                yield redis
            monkeypatch.setattr(mod, "redis_client", cache)
            for market, snap, expected_cost, expected_value in (("india", india, 30, 60), ("us", us, 80, 100)):
                db = FastDB(snap)
                background = BackgroundTasks()
                first = await mod.load_distribution(db, 42, market, background=background)
                assert first["complete"] and first["rows"][0]["cost"] == expected_cost
                assert first["rows"][0]["value"] == expected_value and first["details_state"] == "pending"
                assert first["history"] == [] and first["action_state"] == "pending"
                assert db.calls == 1 and len(background.tasks) == 1
                # A second tab and a saved-only poll cannot enqueue a second task.
                duplicate = BackgroundTasks()
                await mod.load_distribution(db, 42, market, background=duplicate)
                await mod.load_distribution(db, 42, market, saved_only=True, background=duplicate)
                assert not duplicate.tasks
                key = mod.cache_key(42, market, snap.id, now.isoformat())
                listing = first["rows"][0]["listing"]
                await redis.set(key, json.dumps(dict(facts={listing: {"cap": "Large cap"}}, state="ready",
                                                     updated_at=now.isoformat())))
                await redis.set(details_key(key), json.dumps(dict(
                    updated_at=now.isoformat(), history_state="ready", action_state="ready", bfs_state="ready",
                    history=[dict(day=now.date().isoformat(), cost=expected_cost, value=expected_value)],
                    fx_history={}, actions={listing: {"action": "Hold"}}, bfs={})))
                warm = await mod.load_distribution(db, 42, market, background=duplicate)
                assert warm["details_state"] == "ready" and warm["evidence_state"] == "ready"
                assert warm["rows"][0]["facts"]["cap"] == "Large cap"
                assert warm["rows"][0]["signal"]["action"] == "Hold"
                assert warm["history"][0]["value"] == expected_value and not duplicate.tasks
                # Same snapshot ID for another owner cannot read the cached facts or actions.
                other = await mod.load_distribution(db, 43, market, saved_only=True)
                assert other["rows"][0]["facts"] == {} and other["rows"][0]["signal"] is None
                assert other["details_state"] == "unavailable"
                # A changed capture under the same India daily row ID / US correction is isolated.
                snap.captured_at = now + timedelta(seconds=1)
                changed = await mod.load_distribution(db, 42, market, saved_only=True)
                assert changed["rows"][0]["signal"] is None and changed["history"] == []
    asyncio.run(exercise())


def test_materialization_keeps_previous_section_on_failure(monkeypatch):
    import asyncio
    import json
    from datetime import UTC, datetime
    from contextlib import asynccontextmanager
    from fakeredis.aioredis import FakeRedis
    from app.domains.dashboard import distributions as mod
    from app.domains.dashboard.distribution_details import materialize_details, details_key, details_fresh
    from app.infrastructure.database import session

    @asynccontextmanager
    async def db():
        yield object()
    async def history(*args):
        return [{"day": "2026-12-22", "value": 100}]
    async def fx(*args):
        return {}
    async def actions(*args):
        raise TimeoutError("historical query timeout")
    async def bfs(*args):
        return {}
    monkeypatch.setattr(session, "AsyncSessionLocal", db)
    monkeypatch.setattr(mod, "market_history", history)
    monkeypatch.setattr(mod, "fx_history_for", fx)
    monkeypatch.setattr(mod, "published_actions", actions)
    monkeypatch.setattr(mod, "bottom_fishing_actions", bfs)
    async def exercise():
        async with FakeRedis(decode_responses=True) as redis:
            now = datetime.now(UTC)
            key = "test:details:42:india"
            previous = {"actions": {"NSE:ABC": {"action": "Hold"}}, "action_updated_at": "2026-12-20T00:00:00Z"}
            await redis.set(details_key(key), json.dumps(previous))
            result = await materialize_details(redis, key, 42, "india", SimpleNamespace(snapshot_date=now.date()),
                                               [{"listing":"NSE:ABC"}], {})
            assert result["history_state"] == "ready"
            assert result["action_state"] == "unavailable" and not details_fresh(result)
            assert result["actions"] == previous["actions"]
            assert result["action_updated_at"] == previous["action_updated_at"]
            assert result["history"][0]["value"] == 100
    asyncio.run(exercise())


def test_cap_and_industry_reuse_respects_source_age_and_preserves_provenance():
    from app.domains.dashboard.distribution_cache import merge_recent
    today = date(2026, 12, 23)
    previous = dict(cap="Large cap", cap_asof="2026-06-30", cap_source="AMFI half-year classification",
                    industry="Banks", industry_asof="2026-12-21", industry_source="Screener")
    assert merge_recent(previous, {}, today) == previous
    assert merge_recent({**previous, "cap_source": "Nasdaq USD market cap"}, {}, today) == {
        "industry": "Banks", "industry_asof": "2026-12-21", "industry_source": "Screener"}
    assert not merge_recent(previous, {}, date(2027, 3, 1))


def test_warm_saved_distribution_is_registered_coalesced_and_provider_free(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from fakeredis.aioredis import FakeRedis
    from app.domains.dashboard import distributions as mod
    from app.domains.dashboard.distribution_details import registration_key

    async def exercise():
        async with FakeRedis(decode_responses=True) as redis:
            @asynccontextmanager
            async def cache():
                yield redis
            monkeypatch.setattr(mod, "redis_client", cache)
            dispatch = AsyncMock()
            monkeypatch.setattr(mod, "dispatch_distribution", dispatch)
            for market in ("india", "us"):
                await mod.warm_saved_distribution(42, market, 17, "2026-12-23T12:00:00+00:00")
                dispatch.assert_not_awaited()
                await redis.set(registration_key(42, market), "1")
                await mod.warm_saved_distribution(42, market, 17, "2026-12-23T12:00:00+00:00")
                await mod.warm_saved_distribution(42, market, 17, "2026-12-23T12:00:00+00:00")
                dispatch.assert_awaited_once()
                assert dispatch.await_args.kwargs == {"details_only": True}
                dispatch.reset_mock()
    asyncio.run(exercise())


def test_distribution_history_uses_only_exact_date_verified_fx_fallback():
    import asyncio
    from decimal import Decimal
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock, Mock
    from zoneinfo import ZoneInfo
    from app.domains.dashboard.distributions import fx_history_for

    current = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    day = current - timedelta(days=4)
    # A persisted daily portfolio rate wins over an independently verified quote.
    # A missing earlier date stays missing. Midnight IST is prior-day UTC.
    def observed(d, hour):
        return datetime.combine(d, datetime.min.time(), ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc) + timedelta(hours=hour)

    snapshots = Mock()
    snapshots.all.return_value = [(day, 91.0), (day + timedelta(days=1), None)]
    quotes = Mock()
    quotes.all.return_value = [
        (observed(day + timedelta(days=2), 1), Decimal("NaN")),
        (observed(day + timedelta(days=1), 6), Decimal("92.25")),
        (observed(day + timedelta(days=1), 1), Decimal("90.75")),
        (observed(day, 1), Decimal("92.00")),
    ]
    db = AsyncMock()
    db.execute.side_effect = [snapshots, quotes]
    assert asyncio.run(fx_history_for(db, 17, current, "india")) == {}
    assert db.execute.await_count == 0
    assert asyncio.run(fx_history_for(db, 17, current, "us")) == {
        day.isoformat(): 91.0, (day + timedelta(days=1)).isoformat(): 92.25,
    }
    queries = [str(call.args[0]) for call in db.execute.await_args_list]
    assert "dashboard_portfolio_daily_snapshots.user_id" in queries[0]
    assert "fx_rates.verified IS true" in queries[1]
    assert "fx_rates.source_as_of <=" in queries[1]
