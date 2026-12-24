"""US merge identity recovery is exact, preserves configured listings and blocks missing holdings."""
import unittest

from app.domains.scorecards.us_merge_identity import (
    admit_verified_inputs, corrected_manifest, holding_blocked, missing_symbols, reconciliation,
)


def row(venue, symbol, cik="123"):
    return {"identity": {"instrument": f"{venue}:{symbol}", "symbol": symbol,
                         "listing_mic": {"NYSE": "XNYS", "NASDAQ": "XNAS"}[venue],
                         "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol}}


class MergeIdentityTests(unittest.TestCase):
    def test_saved_roster_recovers_both_holdings_and_swing_even_with_no_matches(self):
        requested = {("US", "HELD"), ("NYSE", "SWING"), ("NASDAQ", "MISSING")}
        configured = [{"instrument": "NASDAQ:OLD", "symbol": "OLD",
                       "listing_mic": "XNAS", "security_id": "CUSIP:123456789",
                       "share_class": "Class A"}]
        original = configured[0].copy()
        sources = admit_verified_inputs(configured, requested, [
            row("NASDAQ", "HELD"), row("NYSE", "SWING"), row("NASDAQ", "UNREQUESTED"),
        ], "Frozen directory")
        self.assertEqual(set(sources), {"NASDAQ:HELD", "NYSE:SWING"})
        self.assertEqual(configured[0], original)
        self.assertEqual(missing_symbols(configured, requested), {"MISSING"})

    def test_no_guessing_conflicts_or_malformed_ids(self):
        registry = []
        requested = {("US", "DUAL"), ("NYSE", "CONFLICT"), ("NYSE", "BAD")}
        bad = row("NYSE", "BAD")
        bad["identity"]["security_id"] = "model-guessed"
        sources = admit_verified_inputs(registry, requested, [
            row("NYSE", "DUAL"), row("NASDAQ", "DUAL"),
            row("NYSE", "CONFLICT", "123"), row("NYSE", "CONFLICT", "456"), bad
        ], "Directory")
        self.assertEqual(set(sources), {"NYSE:DUAL", "NASDAQ:DUAL"})
        self.assertEqual(missing_symbols(registry, requested), {"CONFLICT", "BAD"})

    def test_missing_holding_blocks_final_and_india_is_unchanged(self):
        stocks = [{"origin": "holding"}, {"origin": "both"}, {"origin": "contender"}]
        unresolved = [{"origin": "holding", "symbol": "MISSING"},
                      {"origin": "swing", "exchange": "NYSE", "symbol": "NEW"},
                      {"origin": "swing", "exchange": "NYSE", "symbol": "NEW"}]
        result = reconciliation(3, stocks, unresolved)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["holdings_resolved"], 2)
        self.assertEqual(result["unresolved_candidate_listings"], 1)
        self.assertTrue(holding_blocked({"market": "us", "identity_coverage": result}))
        self.assertTrue(holding_blocked({"market": "us", "unresolved": unresolved}))
        self.assertFalse(holding_blocked({"market": "india", "unresolved": unresolved}))
        self.assertEqual(reconciliation(2, stocks, unresolved[1:])["status"], "partial")
        self.assertEqual(reconciliation(2, stocks, [])["status"], "complete")


    def test_corrected_replay_preserves_original_cutoff_and_rejects_unverified_inputs(self):
        previous = {"market": "us", "us_og_rule_capture": True, "snapshot_id": 7,
                    "snapshot_at": "2026-12-23T16:00:00+00:00", "swing_job_ids": [1, 2],
                    "sequence": 1, "strategy": "og", "as_of": "2026-12-23T16:03:00+00:00",
                    "screener_runs": {"trend:7": {"native_capture": True, "total": 0}},
                    "run_parameters": {"sources": {"swing": "Swing"}, "csv": {"filename": "saved.csv"},
                                       "rows": {"NYSE:OLD": {"values": [1]}}},
                    "stocks": [{"listing": "NYSE:OLD", "identity": "old", "origin": "holding"}],
                    "unresolved": [{"origin": "holding", "symbol": "NEW"}]}
        source = {**previous, "as_of": "2026-12-24T10:00:00+00:00",
                  "verified_listings": [{"symbol": "NEW"}], "run_parameters": {},
                  "unresolved": [], "stocks": [*previous["stocks"],
                  {"listing": "NASDAQ:NEW", "identity": "new", "origin": "holding"}]}
        result = corrected_manifest(previous, source)
        self.assertEqual(result["as_of"], previous["as_of"])
        self.assertEqual(result["identity_coverage"]["holdings_resolved"], 2)
        self.assertEqual(result["run_parameters"]["rows"], previous["run_parameters"]["rows"])
        self.assertEqual(result["run_parameters"]["eligible"], 2)
        self.assertIsNone(corrected_manifest(previous, {**source, "snapshot_id": 8}))
        self.assertIsNone(corrected_manifest(previous, {**source, "stocks": previous["stocks"]}))
        self.assertIsNone(corrected_manifest({**previous, "screener_runs": {
            "trend:7": {"native_capture": True, "total": 1}}}, source))
