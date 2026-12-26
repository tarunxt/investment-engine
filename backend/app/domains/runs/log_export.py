"""Explicit minimized export projection for existing workflow and provider events.

Unknown fields and free-form messages are deliberately omitted. This is not a
general raw-payload sanitizer. The original immutable receipts remain in place.
"""
import re

from urllib.parse import urlsplit

# Only typed counters, correlation IDs, known states, public listing/date facts.
NUMBERS = frozenset("""workflow_id sequence record_id capture_id revision_id snapshot_id
job_id run_id job_attempt attempt listings holdings rows qualified unverified excluded
universe coverage_count coverage_truncated latency_ms http_status duration_ms
archive_rows_inserted session_files_needed session_files_used session_files_attempted
session_files_deferred private_requests private_cache_hits private_action_windows
private_candle_windows required_sessions calendar_sessions contiguous_sessions
normalized_sessions retry_seconds matched session_rows delay_ms drafts pending
eligible scored input_tokens output_tokens cache_read_input_tokens""".split())
CODES = frozenset("""status reason error_type phase source stage screener_id
requested_provider actual_provider provider venue cache session market_as_of
started_at finished_at checked_at capture_at received_at retry_at session_start session_end
listing isin identity attempt_id parent_attempt_id retry_of_attempt_id duplicate_of_attempt_id""".split())
BOOLEAN = frozenset({"directory_failed", "iex_volume", "has_diagnostic", "provisional"})
LISTS = frozenset({"missing_sessions", "missing_volume_sessions", "normalization_missing_sessions",
                   "backfilled_sessions", "missing_fields", "restored_fields"})
NESTED = frozenset({"archive_check", "session_file_receipts", "attempts", "listings",
                    "unverified_listings", "listing_coverage", "history_wait", "batch"})
SAFE_CODE = re.compile(r"[A-Za-z0-9_.:/+ &()\-]{1,160}\Z")
SECRET_WORD = re.compile(r"(?i)bearer|password|token|secret|cookie|api[-_ ]?key|authorization")


def safe_export_details(value, depth=0):
    if not isinstance(value, dict) or depth > 5:
        return {}
    result = {}
    for key, item in value.items():
        if key in NUMBERS and type(item) in (int, float):
            result[key] = item
        elif key in BOOLEAN and type(item) is bool:
            result[key] = item
        elif key in CODES and isinstance(item, str) and SAFE_CODE.fullmatch(item) and not SECRET_WORD.search(item):
            result[key] = item
        elif key == "url" and isinstance(item, str):
            try:
                parts = urlsplit(item)
            except ValueError:
                continue
            if parts.scheme == "https" and parts.hostname in {"archives.nseindia.com", "nsearchives.nseindia.com", "www.bseindia.com"}:
                # Public fixed exchange paths only; discard userinfo/query/fragment.
                if not parts.username and not parts.password and parts.path.startswith(("/content/cm/", "/download/BhavCopy/Equity/")):
                    result[key] = f"https://{parts.hostname}{parts.path}"[:300]
        elif key in LISTS and isinstance(item, list):
            result[key] = [v for v in item[:180] if isinstance(v, str) and SAFE_CODE.fullmatch(v)
                           and not SECRET_WORD.search(v)]
        elif key in NESTED and isinstance(item, dict):
            result[key] = safe_export_details(item, depth + 1)
        elif key in NESTED and isinstance(item, list):
            result[key] = [safe_export_details(v, depth + 1) for v in item[:100] if isinstance(v, dict)]
    return result
