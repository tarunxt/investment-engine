from datetime import date, datetime, timedelta

import pytest

from app.domains.bottom_fishing.bulk_screen_india import evaluate


SESSION = date(2026, 12, 3)
CLOSE = datetime.fromisoformat("2026-12-03T15:35:00+05:30")
PRIOR = ["2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"]
SETTINGS = {
    "screen_query": "Current price > 5",
    "discovery": {"lookback": 5, "touch_gap": 2},
}


def delivery():
    def listing(exchange, symbol, isin):
        return dict(exchange=exchange, symbol=symbol, isin=isin, name=symbol, series="EQ")

    nse = listing("NSE", "TEST", "INE010A01011")
    bse_duplicate = listing("BSE", "501234", nse["isin"])
    bse = listing("BSE", "505678", "INE020B01022")

    def observation(identity, **fields):
        return {
            key: identity[key] for key in ("exchange", "symbol", "isin")
        } | {"session": SESSION.isoformat(), **fields}

    history = [
        dict(session=day, open=15, high=20, low=low, close=15, volume=2_000_000, raw_close=15)
        for day, low in zip(PRIOR, (10, 14, 10, 14, 14), strict=True)
    ]
    return dict(
        schema_version=1, market="india", source="india-test-entitled",
        session=SESSION.isoformat(), market_as_of=CLOSE.isoformat(),
        available_at="2026-12-03T16:00:00+05:30",
        universe=[nse, bse_duplicate, bse], venue_counts={"NSE": 1, "BSE": 2},
        prior_sessions=PRIOR,
        rows=[
            observation(nse, price=11, previous_close=15, discovery_close=11,
                        history_basis="split_adjusted_to_session", history=history,
                        tick_size=0.05, index_membership={"500": True}),
            observation(bse_duplicate, price=12),
            observation(bse, price=7),
        ],
    )


def test_india_bulk_uses_canonical_isin_and_separates_discovery():
    report = evaluate(delivery(), SETTINGS, SESSION, close=CLOSE)
    assert report["complete"] is True
    assert report["query_coverage"] == {
        "universe": 2, "matched": 2, "rejected": 0, "unresolved": 0, "accounted": 2,
    }
    assert report["discovery_coverage"] == {"qualified": 1, "rejected": 1, "unresolved": 0}
    assert [(row["symbol"], row["qualified"]) for row in report["rows"]] == [
        ("TEST", True), ("505678", False),
    ]
    assert report["rows"][0]["close"] == 11


def test_india_bulk_distinguishes_verified_zero_from_missing_or_stale_evidence():
    document = delivery()
    report = evaluate(document, {**SETTINGS, "screen_query": "Current price > 20"}, SESSION)
    assert report["complete"] is True
    assert report["total"] == 0

    document["rows"].pop()
    report = evaluate(document, SETTINGS, SESSION)
    assert report["complete"] is False
    assert report["query_coverage"]["unresolved"] == 1
    assert report["missing_counts"] == {"Current price": 1}

    document = delivery()
    document["rows"][0].pop("discovery_close")
    report = evaluate(document, SETTINGS, SESSION)
    assert report["complete"] is False
    assert report["query_coverage"]["unresolved"] == 0
    assert report["discovery_coverage"]["unresolved"] == 1


def test_india_bulk_does_not_backdate_a_filing():
    document = delivery()
    document["rows"][0]["issuer"] = dict(
        basis="consolidated", published_at="2026-12-03T15:36:00+05:30",
        observed_at="2026-12-03T15:40:00+05:30", values={"roce": 14, "quarter": "Sep 2026"},
    )
    settings = {**SETTINGS, "screen_query": "Current price > 8 AND Return on capital employed > 12"}
    report = evaluate(document, settings, SESSION)
    assert report["complete"] is False
    assert report["missing_counts"] == {"Return on capital employed": 1}
    assert report["query_coverage"]["rejected"] == 1
    document["rows"][0]["issuer"]["published_at"] = "2026-12-01T16:00:00+05:30"
    report = evaluate(document, settings, SESSION)
    assert report["complete"] is True
    assert report["qualified"] == 1


def test_india_bulk_rejects_wrong_identity_and_truncated_venue():
    document = delivery()
    document["rows"][0]["isin"] = document["rows"][-1]["isin"]
    with pytest.raises(ValueError, match="manifest listing"):
        evaluate(document, SETTINGS, SESSION)

    document = delivery()
    document["venue_counts"]["BSE"] += 1
    with pytest.raises(ValueError, match="both venue totals"):
        evaluate(document, SETTINGS, SESSION)


def test_india_bulk_macd_requires_explicit_raw_closes_for_the_whole_window():
    document = delivery()
    earlier = [SESSION - timedelta(days=index) for index in range(95, 9, -1)]
    schedule = [day.isoformat() for day in earlier if day.weekday() < 5] + PRIOR
    nse = document["rows"][0]
    previous = [
        dict(session=day, open=15, high=20, low=14, close=15, volume=2_000_000, raw_close=15)
        for day in schedule[:-5]
    ]
    document["prior_sessions"] = schedule
    nse["history"] = previous + nse["history"]
    screen = {
        **SETTINGS,
        "screen_query": "Current price > 10 AND MACD < MACD Previous Day",
    }
    assert evaluate(document, screen, SESSION)["qualified"] == 1
    nse["history"][0].pop("raw_close")
    report = evaluate(document, screen, SESSION)
    assert report["complete"] is False
    assert report["missing_counts"] == {"MACD": 1, "MACD Previous Day": 1}
