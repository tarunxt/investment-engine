"""Regression and walk-forward fixtures for the shared India/US admission gate."""
import unittest

from app.domains.scorecards.india_chart_recovery import ChartRecovery
from app.domains.scorecards.og_setup_gate import (
    SCANS, TREND_DEPTH_REASON, TREND_PRICE_SESSIONS, TREND_PULLBACK, chart_gate, sparse_trend_rejection,
)
from app.domains.scorecards.og_chart_advice import tight_base_channel
from app.domains.scorecards.og_setup_replay import replay


def candle(close, high=None, low=None, volume=100):
    return (close, high if high is not None else close + 1,
            low if low is not None else close - 1, close, volume)


def dated(bars):
    return [(f"{i:03}", bar) for i, bar in enumerate(bars)]


def trend():
    return [candle(100)] * 120 + [
        candle(107, 108, 106), candle(105, volume=70), candle(103, volume=70),
        candle(101, volume=70), candle(100, volume=60), candle(101, volume=65), candle(102, volume=70),
    ]


def base():
    return [candle(110, 120, 100)] * 99 + [candle(104, 108, 100)] * 20 + [
        candle(102, 104, 101, 70)] * 7 + [candle(103, 104, 102, 75)]


def reclaim():
    return [candle(95, 100, 90)] * 124 + [
        candle(97, 99, 96), candle(97.5, 99, 95), candle(98, 99, 97)]


class SetupGateTests(unittest.TestCase):
    def check(self, scan, bars, expected):
        chart = chart_gate(scan, dated(bars))
        self.assertEqual(chart["status"], expected, chart)
        return chart

    def test_controlled_pullback_and_no_chase(self):
        bars = trend()
        self.check("trend-pullback", bars, "Fits")
        self.check("trend-pullback", bars[:-1] + [candle(110)], "Does not fit")
        self.check("trend-pullback", bars[:-1] + [candle(89)], "Does not fit")
        self.check("trend-pullback", bars[:-4] + [candle(101, volume=200)] * 4, "Does not fit")
        self.check("trend-pullback", bars[:-1] + [candle(102, volume=None)], "Fits")

    def test_short_verified_trend_tail_proves_rejection_but_cannot_qualify(self):
        fitting = dated(trend())
        rejected = dated(trend()[:-1] + [candle(89)])
        full_result = chart_gate(TREND_PULLBACK, rejected)
        state = ChartRecovery()
        state.record_windows({"fits": {"bars": fitting[-TREND_PRICE_SESSIONS:]},
                              "rejected": {"bars": rejected[-TREND_PRICE_SESSIONS:]},
                              "too_short": {"bars": rejected[-(TREND_PRICE_SESSIONS - 1):]}}, TREND_PULLBACK)
        self.assertEqual(set(state.decisions), {"rejected"})
        proof = state.decisions["rejected"]
        self.assertTrue(proof["short_rejection"])
        self.assertIn("Pullback is not a contained 3–10% correction.", proof["reasons"])
        self.assertTrue(set(proof["reasons"]) <= set(full_result["reasons"]))

    def test_sparse_trend_prices_can_prove_a_lower_bound_but_never_a_fit(self):
        tail = dated(trend()[:-1] + [candle(89)])[-TREND_PRICE_SESSIONS:]
        sessions = [day for day, _ in tail]
        prices = dict(tail)
        prices.pop(sessions[-3])
        proof = sparse_trend_rejection(sessions, prices)
        self.assertEqual(proof, [TREND_DEPTH_REASON])
        state = ChartRecovery()
        state.record_windows({"rejected": {"trend_price_rejection": proof}}, TREND_PULLBACK)
        self.assertTrue(state.decisions["rejected"]["short_rejection"])

        prices.pop(sessions[-1])
        self.assertFalse(sparse_trend_rejection(sessions, prices))
        complete_fit = dated(trend())[-TREND_PRICE_SESSIONS:]
        self.assertFalse(sparse_trend_rejection([day for day, _ in complete_fit], dict(complete_fit)))

    def test_lower_channel_stable_and_breakdown(self):
        bars = base()
        self.check("tight-base", bars, "Fits")
        self.assertEqual(tight_base_channel(dated(bars))["status"], "Fits")
        self.check("tight-base", bars[:-1] + [candle(116)], "Does not fit")
        self.check("tight-base", bars[:-1] + [candle(101, 103, 98)], "Does not fit")
        self.check("tight-base", bars[:-4] + [candle(100.5, 102, 99, 70)] * 4, "Does not fit")
        self.check("tight-base", bars[:-2] + [candle(102, 104, 101, None), bars[-1]], "Unverified")

    def test_reclaim_requires_followthrough_and_no_extension(self):
        bars = reclaim()
        self.check("base-reclaim", bars, "Fits")
        self.check("base-reclaim", [candle(95, 100, 90)] * 126 + [bars[-3]], "Does not fit")
        self.check("base-reclaim", bars[:-1] + [candle(93, 95, 92)], "Does not fit")
        self.check("base-reclaim", bars[:-1] + [candle(110, 112, 108)], "Does not fit")

    def test_replay_uses_next_open_and_only_completed_forward_horizons(self):
        bars = dated(trend() + [candle(110)] * 10)
        result = replay({"SAMPLE": bars}, ("trend-pullback",))
        self.assertGreaterEqual(result["decisions"]["trend-pullback"]["Fits"], 1)
        self.assertEqual(result["returns"]["trend-pullback"]["10"]["observations"], 1)
        self.assertEqual(result["returns"]["trend-pullback"]["10"]["mean_pct"], 0)
        self.assertEqual(result["returns"]["trend-pullback"]["20"]["observations"], 0)
        self.assertIsNone(result["returns"]["trend-pullback"]["60"]["mean_pct"])

    def test_missing_invalid_and_no_future_leakage(self):
        for scan, fixture in zip(SCANS, (trend, base, reclaim), strict=True):
            bars = fixture()
            self.check(scan, bars[:-1], "Unverified")
            self.check(scan, bars[:-1] + [(100, 99, 98, 100, 100)], "Unverified")
            series = dated(bars + [candle(500)] * 60)
            original = chart_gate(scan, series[:127])
            self.assertEqual(original, chart_gate(scan, dated(bars)))
            self.assertEqual(original["status"], "Fits")


if __name__ == "__main__":
    unittest.main()
