"""Offline pure-contract tests for bounded event details, usable without DB setup."""
import json
import unittest

from app.domains.runs.log_safety import MAX_DETAIL_BYTES, safe_details, severity


class LogContract(unittest.TestCase):
    def test_two_market_correlations_and_duration(self):
        for workflow_id, market, listing in ((360, "india", "NSE:AAA"), (191, "us", "NASDAQ:BBB")):
            detail = safe_details({
                "market": market, "listing": listing, "record_id": 41,
                "attempt": 2, "status": "partial",
                "started_at": "2026-12-26T07:00:00+00:00",
                "finished_at": "2026-12-26T07:00:01+00:00",
            }, workflow_id=workflow_id, stage="screeners", write=True)
            self.assertEqual(detail["trace_id"], f"workflow:{workflow_id}")
            self.assertEqual(detail["task_id"], f"workflow:{workflow_id}:screeners")
            self.assertEqual(detail["duration_ms"], 1000)
            self.assertEqual(detail["listing"], listing)
            self.assertEqual(severity("chart.listing_coverage", detail), "warning")

    def test_legacy_and_new_details_omit_sensitive_payload(self):
        raw = {"status": "failed", "error_type": "TimeoutError", "http_status": 504,
               "request_headers": {"Authorization": "opaque-secret"}, "response_body": "opaque-secret",
               "api_key": "opaque-secret", "prompt": "opaque-secret", "lease": "opaque-secret",
               "archive_check": {"url": "https://archives.nseindia.com/content/cm/X.csv?token=opaque-secret",
                                 "reason": "no_match", "cookie": "opaque-secret"},
               "listing_coverage": [{"listing": "NSE:AAA", "missing_sessions": ["2026-12-24"],
                                     "headers": {"x": "opaque-secret"}}]}
        for write in (False, True):
            projected = safe_details(raw, workflow_id=15, stage="screeners", write=write)
            self.assertNotIn("opaque-secret", repr(projected))
            self.assertEqual(projected["archive_check"]["url"], "https://archives.nseindia.com/content/cm/X.csv")
            self.assertEqual(projected["listing_coverage"][0]["missing_sessions"], ["2026-12-24"])
            self.assertEqual(severity("provider.finished", projected), "error")
            self.assertTrue(projected["details_limited"])
            self.assertEqual(safe_details(projected), projected)

    def test_large_receipt_drops_only_bounded_details_and_keeps_references(self):
        dates = ["2026-12-{:02d}".format(i % 25 + 1) for i in range(180)]
        raw = {"revision_id": 6524, "capture_id": 6515, "status": "partial", "coverage_count": 500,
               "listing_coverage": [{"listing": "NSE:ABC", "missing_sessions": dates}] * 500}
        projected = safe_details(raw, workflow_id=360, write=True)
        self.assertLessEqual(len(json.dumps(projected, ensure_ascii=True).encode()), MAX_DETAIL_BYTES)
        self.assertEqual(projected["revision_id"], 6524)
        self.assertEqual(projected["capture_id"], 6515)
        self.assertEqual(projected["coverage_count"], 500)
        self.assertTrue(projected["details_limited"])

    def test_native_request_never_exports_lease_or_research_payload(self):
        projected = safe_details({"threat_request_id": "c56853c6-65b3-4a88-989e-fe517c259afd",
            "trigger": "stage2", "status": "completed", "revision_id": 52, "assessed": 99,
            "research_packet": {"private": "unsafe"}, "lease": "opaque"}, workflow_id=360, write=True)
        self.assertIn("threat_request_id", projected)
        self.assertNotIn("research_packet", projected)
        self.assertNotIn("lease", projected)
        self.assertEqual(severity("threat.published", projected), "info")


if __name__ == "__main__":
    unittest.main()
