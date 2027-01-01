"""Versioned, bounded run-event projection. No arbitrary payloads or secrets.

Event details are diagnostics, not canonical results. The immutable revision,
source and attempt IDs are retained; the original artefact remains authoritative.
All callers share this projection for write and legacy read/export.
"""
from datetime import datetime, timezone
import json
import math
import os
import re
import logging
import traceback
from urllib.parse import parse_qs, urlencode, urlsplit

VERSION = 2
def _event_limit():
    value = os.environ.get("CREDX_RUN_LOG_MAX_EVENT_BYTES", "49152")
    try:
        limit = int(value)
        if not 8192 <= limit <= 65536:
            raise ValueError
        return limit
    except ValueError:
        logging.getLogger(__name__).warning("Invalid CREDX_RUN_LOG_MAX_EVENT_BYTES; using 49152")
        return 48 * 1024


MAX_DETAIL_BYTES = _event_limit()
MAX_LIST_ITEMS = 180
MAX_DEPTH = 7
MAX_FIELDS = 160

# Receipts may contain dates, listing identity, structured codes and counters;
# arbitrary strings, full request/response payloads, prompts and holdings do not
# belong in this ledger. Never use user-derived keys as a general log field.
_NUMERIC = frozenset("""workflow_id sequence record_id capture_id revision_id snapshot_id request_id upload_id retry_of_request_id
base_revision_id final_id csv_id csv_valid_rows job_id run_id job_attempt attempt listings holdings rows
qualified unverified excluded candidates universe coverage_count coverage_truncated latency_ms http_status
duration_ms archive_rows_inserted session_files_needed session_files_used session_files_attempted
session_files_deferred private_requests private_cache_hits private_action_windows private_candle_windows
required_sessions calendar_sessions contiguous_sessions normalized_sessions retry_seconds matched session_rows
delay_ms drafts pending eligible ineligible unscored holds delivery_id scored input_tokens output_tokens cache_read_input_tokens missing resolved
latest_close_missing archive_read_seconds archive_write_seconds size batches remaining_in_sweep
verified_short_window_rejections history_ineligible metrics total_llms completed_llms passed_llms partial_llms
failed_llms portfolio_stock_count recommended_stocks common_stocks cancelled_jobs unresolved
search_result_count tariff_estimated_cost_usd token_cost cost_paise row_count source_rows source_count source_record_id successful_sources failed_sources admitted_listings
batch_index batch_count total_rows assessed schema_version details_omitted fields_omitted
session_files_checked session_files_waiting session_files_no_match cached_session_files
missing_bars completed required multiplier price_factor volume_factor sizing_version line valid_rows rejected_rows duplicate_rows identity_conflicts duration_seconds source_row private_cached_action_windows
pullback_depth_floor_pct tight_base_width_floor_pct""".split())
_CODES = frozenset("""status previous_status reason error_type error_code phase source stage screener_id
requested_provider actual_provider requested_model actual_model provider venue cache session market_as_of
started_at finished_at checked_at capture_at received_at retry_at next_retry_at requested_at uploaded_at known_by
chart_checked_at csv_as_of session_start session_end rejection_session_start rejection_session_end snapshot_at snapshot_date market strategy policy_mode
listing reported_listing isin previous_isin identity listing_date provider_issue action analysis_action sizing_reason allocation_state currency price_as_of cash_as_of basis feed series action_kind attempt_id parent_attempt_id retry_of_attempt_id duplicate_of_attempt_id trace_id task_id
first_trade parent_id threat_request_id trigger result_digest file function transaction_status instrumentation_scope finish_reason prompt_hash schema_hash evidence_hash
content_sha256 manifest_sha256 formula_version tariff_version operation previous_stage""".split())
_BOOLEANS = frozenset("""directory_failed iex_volume has_diagnostic provisional retry
available_margin_present cache_hit persisted_with_parent_transaction details_limited
fallback_used short_rejection too_new trade_eligible analysis_only""".split())
_LISTS = frozenset("""missing_sessions missing_volume_sessions normalization_missing_sessions
backfilled_sessions missing_fields restored_fields selected scans pending_cards swing_job_ids
screener_run_ids warnings reason_codes reported_listings fields""".split())
_NESTED = frozenset("""archive_check session_file_receipts attempts listings unverified_listings
listing_coverage history_wait batch gaps coverage actions effective_weights source_runs provider_stats
recovery_batch stack_frames session_file_failures normalization_faults action_receipts action_sources
listing_date_receipts listing_sources""".split())
# Dynamic keys only for code-keyed numeric summary maps, not arbitrary data.
_COUNTERS = frozenset({"gaps", "coverage", "actions", "effective_weights", "source_runs", "provider_stats", "attempts", "session_file_failures", "normalization_faults"})
_CODE = re.compile(r"[A-Za-z0-9_.:/+ &()\-]{1,160}\Z")
_KEY = re.compile(r"[A-Za-z0-9_.:\- ]{1,80}\Z")
_SECRET = re.compile(r"(?i)bearer|password|token|secret|cookie|api[-_ ]?key|authorization|credential|private[-_ ]?key")
_PUBLIC_HOSTS = {"archives.nseindia.com", "nsearchives.nseindia.com", "nsearchives.nseindia.in", "www.bseindia.com"}


def _scalar(value):
    return (type(value) is int or (type(value) is float and math.isfinite(value)))


def _code(value):
    return (isinstance(value, str) and _CODE.fullmatch(value) and not _SECRET.search(value)
            and "://" not in value)


def _url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if (parts.scheme == "https" and parts.hostname in _PUBLIC_HOSTS
            and not parts.username and not parts.password
            and (parts.path.startswith(("/content/cm/", "/download/BhavCopy/Equity/"))
                 or parts.path == "/content/equities/EQUITY_L.csv")
            and not _SECRET.search(parts.path)):
        return f"https://{parts.hostname}{parts.path}"[:300]
    if (parts.scheme == "https" and not parts.username and not parts.password
            and (parts.hostname, parts.path) in {
                ("millworksindia.com", "/wp-content/uploads/2026/11/Financial-Result_30.09.2026.pdf"),
                ("www.bseindia.com", "/downloads/UploadDocs/Notices/20260720-24/20260720-24.pdf"),
                ("www.nseindia.in", "/static/products-services/equity-market-special-pre-open-session"),
            }):
        return f"https://{parts.hostname}{parts.path}"
    if (parts.scheme == "https" and parts.netloc == "nsearchives.nseindia.com"
            and (re.fullmatch(r"/content/circulars/(?:CML|CMPT)\d{4,6}\.pdf", parts.path)
                or parts.path in {
                    "/corporate/KAPSTON_08122026115209_KSLISINACTIVATION_FINAL.pdf",
                    "/corporate/BANSALWIRE_27082025195159_Annual_Report_2025.pdf",
                    "/corporate/JUPITER2023_25032026143446_Intimation_of_closure_of_trading_window_revised.pdf",
                    "/corporate/TRIVENI_03082026144221_COST_OF_ACQUISITION_TPTL.pdf",
                    "/corporate/ixbrl/INTEGRATED_FILING_INDAS_174003_13072026123528_iXBRL_WEB.html",
                })):
        return f"https://{parts.hostname}{parts.path}"
    if (parts.scheme == "https" and parts.netloc == "www.msei.in"
            and parts.path == "/markets/equity/get-quotes/default"
            and parse_qs(parts.query).get("symbol") == ["GNRL"]):
        return f"https://{parts.hostname}{parts.path}?symbol=GNRL"
    if (parts.scheme == "https" and parts.hostname in {"www.nseindia.in", "www.nseindia.com"}
            and not parts.username and not parts.password and parts.path == "/api/corporates-corporateActions"):
        query = parse_qs(parts.query, keep_blank_values=True)
        params = {key: values[0] for key, values in query.items()
                  if key in {"index", "from_date", "to_date"} and len(values) == 1}
        if (params.get("index") == "equities"
                and all(re.fullmatch(r"\d{2}-\d{2}-\d{4}", params.get(key, ""))
                        for key in ("from_date", "to_date"))):
            return f"https://{parts.hostname}{parts.path}?{urlencode(params)}"
    return None


def _projection(value, omitted, depth=0):
    if not isinstance(value, dict) or depth > MAX_DEPTH:
        omitted[0] += 1
        return {}
    result = {}
    for index, (key, item) in enumerate(value.items()):
        if index >= MAX_FIELDS:
            omitted[0] += len(value) - index
            break
        if item is None:
            continue
        if key in _NUMERIC and _scalar(item):
            result[key] = item
        elif key in _BOOLEANS and type(item) is bool:
            result[key] = item
        elif key in _CODES and (_code(item) or (key in {"identity", "parent_id"} and type(item) is int)):
            result[key] = item
        elif key == "url" and (url := _url(item)):
            result[key] = url
        elif key in _LISTS and isinstance(item, list):
            values = [entry for entry in item[:MAX_LIST_ITEMS] if _code(entry) or type(entry) is int]
            omitted[0] += len(item) - len(values)
            result[key] = values
        elif key in _COUNTERS and isinstance(item, dict):
            values = {k: v for k, v in list(item.items())[:MAX_FIELDS]
                      if isinstance(k, str) and _KEY.fullmatch(k) and not _SECRET.search(k)
                      and (_scalar(v) or type(v) is bool)}
            omitted[0] += len(item) - len(values)
            result[key] = values
        elif key in _NESTED and isinstance(item, dict):
            result[key] = _projection(item, omitted, depth + 1)
        elif key in _NESTED and isinstance(item, list):
            values = [_projection(entry, omitted, depth + 1) for entry in item[:MAX_LIST_ITEMS]
                      if isinstance(entry, dict)]
            omitted[0] += len(item) - len(values)
            result[key] = values
        else:
            omitted[0] += 1
    return result


def _encoded(value):
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode())


def safe_details(value, *, workflow_id=None, stage=None, write=False):
    omitted = [0]
    result = _projection(value, omitted)
    if write:
        result["schema_version"] = VERSION
        result["workflow_id"] = workflow_id
        result["trace_id"] = f"workflow:{workflow_id}"
        if stage and _code(stage):
            result["task_id"] = f"workflow:{workflow_id}:{stage}"
        # This record is inserted in the parent transaction, so a visible
        # committed record is a durable receipt rather than a guessed commit.
        result["persisted_with_parent_transaction"] = True
    if result.get("started_at") and result.get("finished_at") and "duration_ms" not in result:
        try:
            start, finish = (datetime.fromisoformat(result[key]) for key in ("started_at", "finished_at"))
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            if finish.tzinfo is None:
                finish = finish.replace(tzinfo=timezone.utc)
            if finish >= start:
                result["duration_ms"] = round((finish - start).total_seconds() * 1000)
        except (TypeError, ValueError, OverflowError):
            pass
    # Large immutable artifacts should be linked, not duplicated in events.
    # Drop bounded nested blocks first and make omissions explicit; producers
    # use per-batch events for important listing/receipt details.
    if _encoded(result) > MAX_DETAIL_BYTES - 256:
        for key in sorted((_NESTED | _LISTS) & result.keys(), key=lambda k: _encoded(result[k]), reverse=True):
            if _encoded(result) <= MAX_DETAIL_BYTES - 256:
                break
            value = result.pop(key)
            omitted[0] += max(1, len(value))
    # Scalar fields alone can exceed a small configured limit. Preserve
    # correlation/identity fields, then omit the largest non-essential values.
    protected = {"schema_version", "workflow_id", "trace_id", "task_id",
                 "stage", "status", "capture_id", "revision_id", "listing",
                 "attempt_id", "error_code", "error_type",
                 "persisted_with_parent_transaction"}
    if _encoded(result) > MAX_DETAIL_BYTES - 256:
        for key in sorted(result.keys() - protected, key=lambda k: _encoded(result[k]), reverse=True):
            if _encoded(result) <= MAX_DETAIL_BYTES - 256:
                break
            result.pop(key)
            omitted[0] += 1
    if omitted[0]:
        result["details_limited"] = True
        result["details_omitted"] = int(result.get("details_omitted", 0)) + omitted[0]
    return result


def exception_frames(exc):
    """Traceback coordinates only: no error payload, locals or source text."""
    return [{"file": os.path.basename(frame.filename), "line": frame.lineno, "function": frame.name}
            for frame in traceback.extract_tb(exc.__traceback__)[-12:]]


def partial_source_receipts(manifest):
    """Project exact partial-mode sources without copying provider error bodies."""
    coverage = manifest.get("stage2_coverage")
    if manifest.get("analysis_only") is not True or not isinstance(coverage, dict):
        return []
    sources = coverage.get("sources")
    if not isinstance(sources, dict):
        return []
    receipts = []
    for source, state in sources.items():
        if not isinstance(state, dict) or state.get("status") not in ("completed", "partial", "failed", "cancelled", "missing"):
            continue
        status = state["status"]
        receipt = {"source": source, "source_record_id": state.get("id"),
                   "status": status, "analysis_only": True}
        if status in ("completed", "partial"):
            receipt.update(row_count=state.get("count"), source_rows=state.get("source_rows"),
                           admitted_listings=state.get("admitted_listings"))
        elif status == "failed":
            receipt["error_code"] = "stage2_source_failed"
        elif status == "missing":
            receipt["error_code"] = "stage2_source_missing"
        else:
            receipt["reason"] = "stage2_source_cancelled"
        for field in ("started_at", "finished_at", "market_as_of"):
            if state.get(field) is not None:
                receipt[field] = state[field]
        receipts.append(safe_details(receipt))
    return receipts


def severity(event_type, details):
    state = details.get("status")
    if state in {"failed", "error"} or details.get("error_type") or details.get("error_code"):
        return "error"
    if state in {"partial", "waiting", "provisional", "identity_mismatch", "queued", "unverified", "superseded", "blocked", "interrupted", "cancelled"} or "retry" in event_type:
        return "warning"
    return "info"
