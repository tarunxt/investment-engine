from collections import Counter
from datetime import date, timedelta

import pytest

from app.domains.bottom_fishing.bulk_screen_us import PRICE_BASIS, evaluate
from app.domains.scorecards.us_market_sessions import session_schedule


SESSION = date(2026, 11, 27)
CLOSE = session_schedule(SESSION)[-1][1]
SESSIONS = [day.isoformat() for day, _ in session_schedule(SESSION)[-21:]]
VENUES = ("NASDAQ", "NYSE", "NYSEAMERICAN")
REVERSAL = [100] * 15 + [78, 77, 76, 75, 74, 79]


def history(adjusted):
    return [
        {"session": day, "close": value, "adjusted_close": value}
        for day, value in zip(SESSIONS, adjusted, strict=True)
    ]


@pytest.fixture
def document():
    rows = []
    for index in range(101):
        symbol, cik = f"S{index:03}", index + 1
        rows.append({
            "symbol": symbol, "name": f"Test Company {index}", "venue": VENUES[index % 3],
            "cap": 10_000_000_000 - index, "cik": cik,
            "price_identity": f"SEC:{cik}:{symbol}",
            "prices": history(range(95, 116)) if index < 100 else [],
        })
    return {
        "schema_version": 1, "market": "us", "session": SESSION.isoformat(), "market_as_of": CLOSE.isoformat(),
        "available_at": (CLOSE + timedelta(minutes=10)).isoformat(), "source": "fixture",
        "price_basis": PRICE_BASIS, "actions_as_of": SESSION.isoformat(),
        "venue_counts": dict(Counter(row["venue"] for row in rows)), "rows": list(reversed(rows)),
    }


def test_ranked_bulk_screen_reuses_legacy_identity_and_adjusted_rule_on_early_close(document):
    row = document["rows"][-1]
    row["prices"] = history(REVERSAL)
    row["prices"][-1]["close"] = 80
    result = evaluate(document, {}, SESSION)

    assert CLOSE.hour == 13
    assert result["query_coverage"] == {"universe": 100, "matched": 1, "rejected": 99, "unresolved": 0, "accounted": 100}
    assert result["complete"] and result["total"] == 1
    winner, = result["rows"]
    assert (winner["symbol"], winner["close"], winner["drawdown_percent"]) == ("S000", 80, 21)
    assert winner["identity"] == {
        "instrument": "NASDAQ:S000", "symbol": "S000", "listing_mic": "XNAS",
        "security_id": "SEC:1:S000", "share_class": "S000",
    }
    assert {row["symbol"] for row in result["assessments"]} == {f"S{i:03}" for i in range(100)}


def test_zero_matches_is_complete_and_partial_never_exposes_actionable_matches(document):
    verified = evaluate(document, {}, SESSION.isoformat())
    assert verified["complete"] and verified["rows"] == []
    assert verified["query_coverage"]["rejected"] == verified["universe_size"] == 100

    document["rows"][-1]["prices"] = history(REVERSAL)
    document["rows"][-2]["prices"][-1].pop("adjusted_close")
    partial = evaluate(document, {}, SESSION)
    assert not partial["complete"] and partial["rows"] == []
    assert partial["query_coverage"]["matched"] == 1 and partial["unknown"] == 1
    assert partial["reason_counts"] == {"verified_price_window_missing": 1}


@pytest.mark.parametrize("duplicate", [False, True])
def test_wrong_or_duplicate_exchange_session_keeps_listing_unresolved(document, duplicate):
    bars = document["rows"][-1]["prices"]
    bars[-1]["session"] = bars[-2]["session"] if duplicate else "2026-11-26"
    result = evaluate(document, {}, SESSION)
    assert not result["complete"] and result["query_coverage"]["unresolved"] == 1


def test_identity_mismatch_cannot_supply_verified_prices(document):
    document["rows"][-1]["price_identity"] = document["rows"][-2]["price_identity"]
    result = evaluate(document, {}, SESSION)
    assert not result["complete"] and result["reason_counts"] == {"price_identity_unverified": 1}


@pytest.mark.parametrize("correction", [
    {"price_basis": "split_only"},
    {"actions_as_of": "2026-11-30"},
    {"market_as_of": CLOSE.replace(hour=16).isoformat()},
    {"available_at": CLOSE.replace(hour=12).isoformat()},
])
def test_invalid_cutoff_or_adjustment_cannot_qualify(document, correction):
    with pytest.raises(ValueError):
        evaluate({**document, **correction}, {}, SESSION)


def test_missing_venue_and_truncated_listing_directory_cannot_qualify(document):
    missing_venue = {**document, "venue_counts": {"NASDAQ": 100}}
    with pytest.raises(ValueError, match="listing counts"):
        evaluate(missing_venue, {}, SESSION)
    with pytest.raises(ValueError, match="do not reconcile"):
        evaluate({**document, "rows": document["rows"][1:]}, {}, SESSION)


def test_ambiguous_normalized_tickers_cannot_qualify(document):
    document["rows"][-1]["symbol"] = "TEST.A"
    document["rows"][-2]["symbol"] = "TEST-A"
    with pytest.raises(ValueError, match="ambiguous listing"):
        evaluate(document, {}, SESSION)
