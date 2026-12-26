"""Regression fixtures for alternate US market-cap source admission.

Synthetic listing counts reflect CAP1 production-observed upper bounds; these
are not market data, and no provider, broker, database or network is contacted.
"""
from collections import Counter
from datetime import date

import pytest

from app.domains.scorecards import us_rule_directory as directory


def snapshot(*, nyse=250, amex=25, nasdaq=500, cap_day="2026-12-24"):
    match_counts = {"NASDAQ": nasdaq, "NYSE": nyse, "NYSEAMERICAN": amex}
    payload = {"observed_at": "2026-12-24T21:30:00+00:00",
               "nasdaq": {}, "sec": {}, "sources": {}}
    for index, venue in enumerate(directory.VENUES):
        rows = []
        for i in range(directory.MIN_ROWS[venue]):
            symbol = f"Q{index}X{i}"
            rows.append({"venue": venue, "symbol": symbol, "as_of": cap_day,
                         "cap": 100_000_000 + i if i < match_counts[venue] else None,
                         "name": f"{symbol} Common Stock"})
            payload["sec"][f"{venue}:{symbol}"] = 1_000_000 + index * 10_000 + i
        payload["nasdaq"][venue] = rows
        payload["sources"][f"Nasdaq/{venue}"] = [{"status": "ok", "rows": len(rows)}]
    payload["sources"]["SEC"] = [{"status": "ok", "rows": len(payload["sec"])}]
    return payload


@pytest.mark.parametrize(("limits", "error"), [
    ({"nyse": 235}, "Insufficient cross-verified directory coverage for NYSE$"),
    ({"amex": 24}, "Insufficient cross-verified directory coverage for NYSEAMERICAN$"),
    ({"nasdaq": 0}, "Insufficient cross-verified directory coverage for NASDAQ$"),
    ({"cap_day": "2026-12-23"}, "Invalid cached Nasdaq listing"),
])
def test_cap_source_partial_stale_or_shares_only_never_admitted(limits, error):
    with pytest.raises(ValueError, match=error):
        directory.validated(snapshot(**limits), date(2026, 12, 26),
                            date(2026, 12, 24), limit=None)


def test_complete_synthetic_threshold_fixture_preserves_cap_ranking():
    rows, counts = directory.validated(snapshot(), date(2026, 12, 26),
                                       date(2026, 12, 24), limit=None)
    assert dict(Counter(row["venue"] for row in rows)) == {
        "NASDAQ": 500, "NYSE": 250, "NYSEAMERICAN": 25,
    }
    assert rows == sorted(rows, key=lambda row: (-row["cap"], row["venue"], row["symbol"]))
    assert all(counts[venue]["eligible_exact_matches"] == directory.MIN_MATCHED[venue]
               for venue in directory.VENUES)
