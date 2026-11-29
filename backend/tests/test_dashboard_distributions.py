from datetime import date, timedelta
from types import SimpleNamespace
from app.domains.dashboard.distribution_reference import relative, us_classification
from app.domains.dashboard.distribution_sources import setup
from app.domains.dashboard.distributions import holdings


def test_uses_all_settled_rows_and_preserves_unknown_cost():
    rows = [
        {
            "tradingsymbol": f"S{i}",
            "exchange": "NSE",
            "quantity": 2,
            "t1_quantity": 3,
            "average_price": 10,
            "market_value": 25,
        }
        for i in range(8)
    ]
    rows[0]["average_price"] = None
    rows[1]["invested_value"] = 0
    result = holdings(SimpleNamespace(holdings=rows), "india", 1)
    assert len(result) == 8
    assert [r["cost"] for r in result][:3] == [None, 0, 20]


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


def test_dashboard_preferences_are_typed_and_available_in_recovery():
    from app.domains.dashboard.preferences import valid
    from app.core.recovery import recovery_http_allowed
    assert valid("positions", 20) and valid("edition","2026-11-27")
    assert not valid("positions", True) and not valid("cash","true")
    assert not valid("edition","2026-11-31")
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
