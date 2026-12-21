from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, Response

from app.domains.scorecards import og_advice_routes, og_advice_sources
from app.domains.scorecards.og_chart_advice import base_reclaim, chart_summary, tight_base


def bar(close=100, high=104, low=96, volume=100):
    return close, high, low, close, volume


def days(prices):
    return [(f"session-{number}", value) for number, value in enumerate(prices)]


def test_tight_base_uses_only_pre_decision_compression_and_volume():
    prior = [bar(high=106, low=94)] * 20
    recent = [bar(high=102, low=98, volume=91)] * 7
    fit = tight_base(days([*prior, *recent, bar(close=125, high=128, low=123, volume=800)]))
    assert fit["status"] == "Fits"
    assert fit["metrics"]["width_pct"] == pytest.approx(4)
    assert fit["metrics"]["range_ratio"] == pytest.approx(1 / 3)
    assert fit["metrics"]["volume_ratio"] == pytest.approx(.91)
    no_volume = bar(high=102, low=98, volume=None)
    assert tight_base(days([*prior, *recent[:-1], no_volume, bar()]))["status"] == "Unverified"
    too_wide = [bar(high=108, low=92)] * 7
    assert tight_base(days([*prior, *too_wide, bar()]))["status"] == "Does not fit"


def test_tight_base_policy_thresholds_are_inclusive_and_flat_baselines_unverified():
    earlier = [bar(high=105, low=95)] * 20
    recent = [bar(high=104, low=96, volume=95)] * 7
    assert tight_base(days([*earlier, *recent, bar()]))["status"] == "Fits"
    flat = [bar(high=100, low=100)] * 27
    assert tight_base(days([*flat, bar()]))["status"] == "Unverified"


def test_reclaim_needs_completed_retest_or_higher_low_and_reports_failed_cross():
    prices = [bar(close=95, low=90)] * 59
    prices.extend([bar(close=110, high=113, low=108), bar(close=112, high=114, low=96),
                   bar(close=113, high=115, low=105)])
    assert base_reclaim(days(prices[:60]))["status"] == "Reclaim in progress"
    held = base_reclaim(days(prices))
    assert held["status"] == "Reclaim held"
    assert held["metrics"]["cross_basis"] == "50 DMA"
    assert held["metrics"]["cross_date"] == "session-59"
    assert held["metrics"]["retest_date"] == "session-60"
    prices.append(bar(close=92, high=101, low=90))
    assert base_reclaim(days(prices))["status"] == "Rebound only"
    assert base_reclaim(days([bar()] * 59))["status"] == "Unverified"


def test_exit_status_uses_buffered_volume_break_and_same_older_support():
    flat = [bar()] * 30
    below_support = bar(close=90, high=95, low=89, volume=129)
    assert chart_summary(days([*flat, below_support]))["exit_status"] == "Confirm downside"
    high_volume = bar(close=90, high=95, low=89, volume=130)
    assert chart_summary(days([*flat, high_volume]))["exit_status"] == "Chart exit supported"
    detached = chart_summary(days([*flat, below_support, below_support]))
    assert detached["exit_status"] == "Chart exit supported"
    assert detached["exit_level"] == 96


def test_archive_window_refuses_feed_switch_and_gap():
    dates = {name: "close" for name in ("a", "b", "c", "d")}
    old = {"basis": "old", "feed": "n"}
    current = {"basis": "current", "feed": "y"}
    data = {"a": current, "b": old, "c": current, "d": current}
    assert og_advice_sources._contiguous_same_feed(data, dates) == [("c", current), ("d", current)]
    data.pop("d")
    assert not og_advice_sources._contiguous_same_feed(data, dates)


@pytest.mark.asyncio
async def test_basket_final_has_same_owned_revision_before_its_cutoff_is_used(monkeypatch):
    cutoff = datetime(2026, 12, 11, 21, 20, tzinfo=timezone.utc)
    manifest = {"as_of": "2026-12-11T21:10:00+00:00", "strategy": "og"}
    revision = type("Revision", (), {"id": 17, "manifest": manifest})()
    final = type("Final", (), {"data": {"revision_id": 18}, "row": type("Stage", (), {"created_at": cutoff})()})()

    async def lookup(db, uid, portfolio, kind, record, *, sequence):
        assert (uid, portfolio, sequence) == (9, "indmoney_us", 41)
        return revision if kind == "revision" else final

    async def chart(db, portfolio, inputs, final_at, *, calendar_events=None):
        assert inputs is manifest
        assert final_at == cutoff
        return {"rows": {}}

    monkeypatch.setattr(og_advice_routes.storage, "lookup", lookup)
    monkeypatch.setattr(og_advice_routes, "basket_chart_reviews", chart)
    owner = type("Owner", (), {"id": 9})()
    with pytest.raises(HTTPException) as rejected:
        await og_advice_routes.basket_chart_review("indmoney_us", 41, 17, Response(), 99, object(), owner)
    assert rejected.value.status_code == 404
    final.data["revision_id"] = 17
    response = Response()
    assert await og_advice_routes.basket_chart_review("indmoney_us", 41, 17, response, 99, object(), owner) == {"rows": {}}
    assert response.headers["Cache-Control"] == "private, no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("with_final", [False, True])
async def test_india_basket_calendar_query_uses_naive_utc_bind(monkeypatch, with_final):
    """The saved Stage timestamp column is UTC without timezone."""
    from datetime import timedelta
    from types import SimpleNamespace
    from sqlalchemy.dialects import postgresql

    final_at = datetime(2026, 12, 21, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    manifest_at = datetime(2026, 12, 21, 8, 42, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    manifest = {"as_of": manifest_at.isoformat(), "strategy": "og"}
    revision = SimpleNamespace(id=17, manifest=manifest, row=SimpleNamespace(workflow_id=3))
    final = SimpleNamespace(data={"revision_id": 17}, row=SimpleNamespace(created_at=final_at))
    calendar = [{"date": "2026-12-18"}]
    cutoff = (final_at if with_final else manifest_at).astimezone(timezone.utc)

    class DB:
        async def scalar(self, stmt):
            params = stmt.compile(dialect=postgresql.dialect()).params
            dates = [v for v in params.values() if isinstance(v, datetime)]
            assert dates == [cutoff.replace(tzinfo=None)]
            return calendar

    async def lookup(db, uid, portfolio, kind, record, *, sequence):
        assert (uid, portfolio, sequence) == (9, "india", 41)
        return revision if kind == "revision" else final

    async def chart(db, portfolio, inputs, cutoff_at, *, calendar_events=None):
        assert inputs is manifest and calendar_events is calendar
        assert cutoff_at == (cutoff if with_final else None)
        return {"rows": {}}

    monkeypatch.setattr(og_advice_routes.storage, "lookup", lookup)
    monkeypatch.setattr(og_advice_routes, "basket_chart_reviews", chart)
    result = await og_advice_routes.basket_chart_review(
        "india", 41, 17, Response(), 99 if with_final else None, DB(), SimpleNamespace(id=9)
    )
    assert result == {"rows": {}}
