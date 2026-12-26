"""Offline pure-contract tests for bounded event details, usable without DB setup."""
import json
import unittest

from app.domains.runs.log_safety import MAX_DETAIL_BYTES, partial_source_receipts, safe_details, severity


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


    def test_archive_round_trip_and_sensitive_legacy_rejected(self):
        from app.domains.runs.log_archive import pack, unpack, matches_search
        rows = [{"listing": f"NSE:FIXTURE{i}", "missing_sessions": ["2026-12-24"] * 100}
                for i in range(12)]
        safe = safe_details({"listing_coverage": rows, "provider": "fixture", "status": "partial",
                             "error_code": "missing_bars", "attempt": 2}, workflow_id=360, write=True)
        packed = pack(safe)
        self.assertIsNotNone(packed)
        self.assertEqual(unpack(packed), safe)
        self.assertEqual(packed["provider"], "fixture")
        self.assertTrue(matches_search(packed, "chart.coverage", "screeners", "nse:fixture11"))
        self.assertFalse(matches_search(packed, "chart.coverage", "screeners", "unrelated"))
        self.assertIsNone(pack({**safe, "access_token": "must-not-archive"}))
        with self.assertRaises(ValueError):
            unpack({**packed, "archive_sha256": "0" * 64})

    def test_identity_receipts_preserve_policy_and_conflict(self):
        from app.domains.scorecards.chart_receipts import identity_receipts
        rows = [(1, ["TRUST"]), (2, ["CONFLICT"]), (3, ["MISSING"])]
        resolutions = [(None, None, "A supplied stock identifier could not be verified in this market."),
                       (None, None, "Stock identifiers disagree or match multiple securities."),
                       (None, None, "A supplied stock identifier could not be verified in this market.")]
        receipts = list(identity_receipts(rows, resolutions, {"nse": 0}, {
            "NSE:TRUST": {"series": "IV", "isin": "INE000000001"},
            "NSE:CONFLICT": {"series": "RR", "isin": "INE000000002"},
        }))
        self.assertEqual([row["reason"] for row in receipts],
                         ["outside_equity_series", "identity_conflict", "identifier_unverified"])
        self.assertEqual(receipts[0]["series"], "IV")
        self.assertNotIn("isin", receipts[1])


    def test_normalization_fault_and_public_corporate_action_source(self):
        url = ("https://www.nseindia.in/api/corporates-corporateActions?"
               "index=equities&from_date=11-12-2026&to_date=24-12-2026&token=private-marker")
        detail = safe_details({"listing_coverage": [{"listing": "NSE:FIXTURE",
            "normalization_faults": {"corporate_action_basis_unresolved": 122},
            "action_receipts": [{"session": "2026-12-18", "action_kind": "rights",
                                 "reason": "corporate_action_basis_unresolved"}],
            "action_sources": [{"url": url}]}]})
        row = detail["listing_coverage"][0]
        self.assertEqual(row["normalization_faults"]["corporate_action_basis_unresolved"], 122)
        self.assertEqual(row["action_receipts"][0]["action_kind"], "rights")
        self.assertNotIn("private-marker", str(detail))
        self.assertIn("from_date=11-12-2026", row["action_sources"][0]["url"])

    def test_verified_split_receipt_source_and_rule_rejection(self):
        projected = safe_details({"listing_coverage": [{"listing": "NSE:KAPSTON",
            "status": "rule_rejected", "normalized_sessions": 127,
            "action_receipts": [{"session": "2026-12-10", "action_kind": "split",
                "previous_isin": "INE542Z01028", "isin": "INE542Z01036", "multiplier": 5}],
            "action_sources": [{"url": "https://nsearchives.nseindia.com/content/circulars/CMPT77842.pdf?token=private"}]}]})
        row = projected["listing_coverage"][0]
        self.assertEqual(row["normalized_sessions"], 127)
        self.assertEqual(row["action_receipts"][0]["multiplier"], 5)
        self.assertEqual(row["action_sources"][0]["url"], "https://nsearchives.nseindia.com/content/circulars/CMPT77842.pdf")
        self.assertNotIn("private", repr(projected))

    def test_partial_source_receipts_both_markets(self):
        for market in ("india", "us"):
            for successful in (0, 4):
                manifest = {"market": market, "analysis_only": True, "stage2_coverage": {
                    "sources": {"trend": {"id": 12, "status": "failed", "count": 0,
                                           "error": "Authorization: private-marker"},
                                "tight": {"id": 13, "status": "completed", "count": successful},
                                "swing": {"id": 14, "status": "partial", "count": 2,
                                           "admitted_listings": 1}}}}
                failed, complete, swing = partial_source_receipts(manifest)
                self.assertEqual(failed["source_record_id"], 12)
                self.assertEqual(failed["error_code"], "stage2_source_failed")
                self.assertNotIn("row_count", failed)
                self.assertEqual(severity("merge.source_outcome", failed), "error")
                self.assertEqual(complete["row_count"], successful)
                self.assertEqual(swing["admitted_listings"], 1)
                self.assertTrue(swing["analysis_only"])
                self.assertNotIn("private-marker", str((failed, complete, swing)))
                manifest["analysis_only"] = False
                self.assertEqual(partial_source_receipts(manifest), [])


if __name__ == "__main__":
    unittest.main()
