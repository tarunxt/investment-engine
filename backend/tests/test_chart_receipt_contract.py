from datetime import datetime, timezone

from app.domains.runs.log_export import safe_export_details
from app.domains.scorecards.chart_receipts import (
    archive_attempt_key, archive_url, batch_retry_key, end_attempt, fair_ready_dates, listing_receipt, start_attempt,
)


def test_empty_archive_retry_is_scoped_to_exact_market_listing_and_identity():
    first = {"NSE:AAA": "INE000A01010", "NSE:BBB": "INE000B01010"}
    assert batch_retry_key("NSE", "2026-12-24", first) == batch_retry_key(
        "NSE", "2026-12-24", dict(reversed(list(first.items()))))
    assert batch_retry_key("NSE", "2026-12-24", first) != batch_retry_key(
        "NSE", "2026-12-24", {"NSE:AAA": "INE000A01010"})
    assert batch_retry_key("NSE", "2026-12-24", first) != batch_retry_key("BSE", "2026-12-24", first)


def test_listing_diagnostics_distinguish_invalid_basis_and_duplicate_without_candles():
    wanted = {"NSE:AAA": "INE000A01010", "NSE:BBB": "INE000B01010", "NSE:CCC": "INE000C01010",
              "NSE:DDD": "INE000D01010", "NSE:EEE": "INE000E01010"}
    rows = listing_receipt(wanted, {"NSE:AAA": "isin_mismatch", "NSE:BBB": "unsupported_series"},
                           {"NSE:CCC": [{"volume": None}], "NSE:DDD": [{"volume": 123}, {"volume": 456}]})
    assert [item["reason"] for item in rows] == ["isin_mismatch", "unsupported_series",
        "matched_missing_volume", "duplicate_matching_rows", "no_exact_listing_row"]
    assert all(set(item) == {"listing", "isin", "reason"} for item in rows)


def test_receipt_contains_no_query_header_or_exception_text():
    url = "https://archives.nseindia.com/content/cm/test.zip?token=private"
    record, start = start_attempt(url)
    end_attempt(record, start, error=TimeoutError("private credential"))
    assert record["url"] == url.split("?")[0]
    assert record["error_type"] == "TimeoutError"
    assert "private" not in str(record)
    assert datetime.fromisoformat(record["started_at"]).tzinfo == timezone.utc
    assert record["duration_ms"] >= 0
    assert archive_url("https://user:secret@archives.nseindia.com/content/cm/test.zip") is None


def test_sanitized_export_omits_unknown_data_and_unstructured_secrets():
    raw = {"status": "failed", "error": "secret=private", "request_headers": {"Authorization": "private"},
           "archive_check": {"session_file_receipts": [
               {"url": "https://archives.nseindia.com/content/cm/test.zip?token=private",
                "attempts": [{"http_status": 429, "error_type": "TimeoutError", "body": "private"}],
                "listings": [{"listing": "NSE:AAA", "isin": "INE000A01010", "reason": "no_exact_listing_row"}]}]},
           "api_key": "private"}
    output = safe_export_details(raw)
    assert output["status"] == "failed"
    assert output["archive_check"]["session_file_receipts"][0]["attempts"][0]["http_status"] == 429
    assert "private" not in str(output)
    assert "api_key" not in output


def test_archive_retry_visits_all_237_dates_despite_repeated_empty_results():
    planned = [("NSE", f"session-{index}") for index in range(237)]
    attempted, seen = {}, []
    for sweep in range(30):
        now_ms = (sweep + 1) * 301_000
        ready = fair_ready_dates(planned, [None] * 237, [None] * 237,
                                 [attempted.get(item) for item in planned], now_ms)
        for item in ready[:8]:
            attempted[item] = str(now_ms)
            seen.append(item)
    assert len(set(seen[:237])) == 237
    assert seen[237:] == planned[:3]


def test_archive_retry_preserves_cooldowns_close_priority_and_safe_markers():
    planned = [("NSE", "A"), ("BSE", "A"), ("NSE", "B"), ("BSE", "B"), ("NSE", "C")]
    assert fair_ready_dates(planned, [None, None, "1", None, None],
                            [None, "1", None, None, None], [b"500", None, None, "bad", "900"],
                            600, preferred=[planned[0], planned[2]]) == [planned[0], planned[3], planned[4]]
    assert archive_attempt_key(*planned[0]) != archive_attempt_key(*planned[1])
