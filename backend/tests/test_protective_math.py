"""Executable shadow-only protective policy checks; no network or orders."""
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from app.domains.portfolio_events.protective_math import (
    Bar, Calibration, Quote, candidate_level, evaluate_quote, monotonic_level, wilder_atr,
)


class ProtectiveMathTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 10, 16, tzinfo=UTC)
        self.bars = tuple(Bar(self.now - timedelta(days=60-i), D("101"), D("99"), D("100")) for i in range(60))
        self.calibration = Calibration("synthetic-test-only", D("1.5"), 1, D(".10"))

    def test_wilder_seed_and_recurrence(self):
        self.assertEqual(wilder_atr(self.bars, cutoff=self.now, adjusted_verified=True), D("2"))
        last = Bar(self.bars[-1].at, D("115"), D("99"), D("110"))
        self.assertEqual(wilder_atr((*self.bars[:-1], last), cutoff=self.now, adjusted_verified=True), D("3"))

    def test_reject_incomplete_unadjusted_unordered_and_invalid_bars(self):
        for history, adjusted in [(self.bars[:-1], True), (self.bars, False),
                                  ((*self.bars[:-1], self.bars[-2]), True),
                                  ((*self.bars[:-1], Bar(self.now, D("99"), D("101"), D("100"))), True),
                                  ((*self.bars[:-1], Bar(self.now+timedelta(seconds=1), D("101"), D("99"), D("100"))), True)]:
            with self.subTest(history=len(history), adjusted=adjusted), self.assertRaises(ValueError):
                wilder_atr(history, cutoff=self.now, adjusted_verified=adjusted)

    def test_tick_buffer_and_no_lowering(self):
        self.assertEqual(candidate_level(support="100", atr="2", tick=".05", calibration=self.calibration), D("97"))
        self.assertEqual(candidate_level(support="100", atr="2.01", tick=".05", calibration=self.calibration), D("96.95"))
        self.assertEqual(monotonic_level("97", "90"), D("97"))
        self.assertEqual(monotonic_level("97", "98"), D("98"))
        for atr in ("20", "NaN", "-2", "0"):
            with self.assertRaises(ValueError):
                candidate_level(support="100", atr=atr, tick=".05", calibration=self.calibration)

    def test_gap_and_equality_breach_without_prior_quote(self):
        for price, distance in [("95", D("-5")), ("100", D("0"))]:
            for listing, currency in [("NASDAQ:TEST", "USD"), ("NSE:TEST", "INR")]:
                quote = Quote(listing, currency, D(price), self.now, self.now, True)
                result = self.evaluate(quote, listing=listing, currency=currency)
                self.assertEqual(result.status, "Breach")
                self.assertEqual(result.distance_percent, distance)

    def evaluate(self, quote, **overrides):
        args = dict(listing="NASDAQ:TEST", currency="USD", level="100", now=self.now,
                    session_open=self.now-timedelta(hours=1), session_close=self.now+timedelta(hours=1),
                    maximum_age=timedelta(seconds=30), near_fraction=D(".02"))
        return evaluate_quote(quote=quote, **(args | overrides))

    def test_wrong_identity_currency_stale_future_unverified_or_closed(self):
        good = Quote("NASDAQ:TEST", "USD", D("95"), self.now, self.now, True)
        from dataclasses import replace
        for quote in (replace(good, listing="NYSE:TEST"), replace(good, currency="INR"),
                      replace(good, observed_at=self.now-timedelta(seconds=31)),
                      replace(good, received_at=self.now+timedelta(seconds=1)),
                      replace(good, verified_trade=False), replace(good, price=D("NaN"))):
            self.assertEqual(self.evaluate(quote).status, "Unverified")
        self.assertEqual(self.evaluate(good, session_close=self.now).status, "Outside session")

    def test_warning_boundary_and_clear(self):
        for price, status in [("102", "Near level"), ("102.01", "Above level")]:
            quote = Quote("NASDAQ:TEST", "USD", D(price), self.now, self.now, True)
            self.assertEqual(self.evaluate(quote).status, status)


if __name__ == "__main__":
    unittest.main()
