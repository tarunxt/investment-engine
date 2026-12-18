import unittest
from unittest.mock import patch

from app.domains.scorecards import strategy_performance_metrics as metrics
from app.domains.scorecards.strategy_performance_metrics import actual_report, outcome, recommendation_report, spearman

DAYS = ["2026-12-11", "2026-12-14", "2026-12-15"]
P = {"NSE:X": {DAYS[0]: {"open": 50, "close": 100}, DAYS[1]: {"open": 100, "close": 105}, DAYS[2]: {"open": 105, "close": 110}},
     "NSE:B": {d: {"open": 100, "close": 100} for d in DAYS}}

class TestStrategyPerformance(unittest.TestCase):
    def test_no_same_day_and_no_shortened_horizon(self):
        self.assertEqual(outcome("NSE:X", DAYS[0], DAYS, P, "NSE:B", 2, DAYS[-1])["sessions"], 2)
        self.assertAlmostEqual(outcome("NSE:X", DAYS[0], DAYS, P, "NSE:B", 2, DAYS[-1])["return"], 10)
        self.assertIsNone(outcome("NSE:X", DAYS[0], DAYS, P, "NSE:B", 3, DAYS[-1]))
        self.assertIsNone(outcome("NSE:X", DAYS[0], DAYS, {**P, "NSE:X": {DAYS[1]: P["NSE:X"][DAYS[1]]}}, "NSE:B", 2, DAYS[-1]))

    def test_overlap_does_not_duplicate_stage(self):
        cohort = {"screen_day": DAYS[0], "manifest": {"stocks": [{"listing": "NSE:X", "screener_runs": ["swing:1", "tight-base:2"]}]}}
        result = recommendation_report([cohort], P, "NSE:B", DAYS, 2, DAYS[-1], set())
        self.assertEqual([r["signals"] for r in result["screeners"]], [1, 1])
        self.assertEqual(result["stages"][0]["signals"], 1)

    def test_repeated_listing_reuses_only_the_same_signal_session(self):
        revision = {"stocks": [{"listing": "NSE:X", "screener_runs": ["swing:1"]}]}
        cohorts = [{"screen_day": day, "manifest": revision} for day in [DAYS[0], DAYS[0], DAYS[1]]]
        with patch.object(metrics, "_outcome_for_sessions", wraps=metrics._outcome_for_sessions) as evaluate:
            result = recommendation_report(cohorts, P, "NSE:B", DAYS, 1, DAYS[-1], set())
        self.assertEqual(evaluate.call_count, 2)
        swing, = result["screeners"]
        self.assertEqual((swing["signals"], swing["measured"]), (3, 3))
        self.assertAlmostEqual(swing["mean_return_pct"], 4.9206)

    def test_spearman_and_ties(self):
        self.assertAlmostEqual(spearman([(1, 1), (2, 2), (3, 3)]), 1)
        self.assertIsNone(spearman([(1, 1), (1, 2), (1, 3)]))

    def test_actual_fifo_with_overlapping_screener_attribution(self):
        buy = {"id": "b", "listing": "NSE:X", "day": DAYS[0], "at": "01", "side": "BUY", "qty": 4, "price": 100}
        sell = {"id": "s", "listing": "NSE:X", "day": DAYS[1], "at": "02", "side": "SELL", "qty": 5, "price": 110}
        report = actual_report([buy, sell], {"b": {"buy_screeners": ["swing", "tight-base"]}}, DAYS[0], DAYS[-1])
        groups = {r["name"]: r for r in report["groups"]}
        self.assertEqual(groups["ALL"]["realised_pnl"], 40)
        self.assertEqual(groups["swing"]["realised_pnl"], 40)
        self.assertEqual(groups["tight-base"]["realised_pnl"], 40)
        self.assertEqual(report["unmatched_or_ambiguous_sell_fills"], 1)

if __name__ == "__main__":
    unittest.main()
