"""Regression and walk-forward fixtures for the shared India/US admission gate."""
import unittest

from app.domains.scorecards.india_chart_recovery import ChartRecovery
from app.domains.scorecards.og_setup_gate import chart_gate, verified_reclaim_rejection, verified_trend_rejection, SCANS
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

    def test_verified_short_reclaim_rejection_matches_full_gate(self):
        full = dated(reclaim()[:-1] + [candle(93, 95, 92)])
        trailing = full[-60:]
        expected = chart_gate("base-reclaim", full)
        self.assertEqual(expected["status"], "Does not fit")
        self.assertEqual(chart_gate("base-reclaim", trailing)["status"], "Unverified")
        self.assertEqual(verified_reclaim_rejection(trailing), {
            "short_rejection": True, "reasons": expected["reasons"],
            "rejection_session_start": trailing[0][0], "rejection_session_end": trailing[-1][0],
        })

        recovery = ChartRecovery()
        recovery.record_windows({"NSE:TEST": {"bars": trailing}}, "base-reclaim")
        charts, coverage, unresolved = recovery.coverage({"NSE:TEST": "test"}, 0, "base-reclaim")
        self.assertEqual(charts, {})
        self.assertEqual(unresolved, set())
        self.assertEqual(coverage["verified_short_window_rejections"], 1)

    def test_short_reclaim_cannot_qualify_or_reject_an_invalid_window(self):
        good = dated(reclaim())[-60:]
        self.assertIsNone(verified_reclaim_rejection(good))
        self.assertIsNone(verified_reclaim_rejection(good[1:]))
        invalid = [*good[:-1], (good[-1][0], (100, 99, 98, 100, 100))]
        self.assertIsNone(verified_reclaim_rejection(invalid))
        recovery = ChartRecovery()
        recovery.record_windows({"NSE:TEST": {"bars": good}}, "base-reclaim")
        self.assertEqual(recovery.coverage({"NSE:TEST": "test"}, 0, "base-reclaim")[2], {"NSE:TEST"})

    def test_short_trend_rejection_requires_complete_lookback_and_matches_full_gate(self):
        bars = trend()
        failed = bars[:-1] + [candle(87)]
        full = self.check("trend-pullback", failed, "Does not fit")
        self.check("trend-pullback", bars[-50:], "Unverified")
        self.assertIsNone(verified_trend_rejection(dated(bars)[-50:]))
        self.assertIsNone(verified_trend_rejection(dated(failed)[-49:]))
        rejection = verified_trend_rejection(dated(failed)[-50:])
        self.assertEqual(rejection["reasons"], full["reasons"])
        self.assertEqual(rejection["rejection_session_start"], "077")
        self.assertEqual(rejection["rejection_session_end"], "126")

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
