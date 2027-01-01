"""Synthetic extracted-instance structures using public reported class values.

These are offline regression fixtures, NOT archived SEC documents or live
market-cap inputs. The dated Alphabet and Berkshire numbers are independently
visible in their official SEC R1 cover reports listed in the audit note.
"""
import hashlib
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from html import escape
import unittest

from app.domains.scorecards.us_class_cap_input_check import (
    ListingClass, InputReceipt, DirectShares, RawClose, check_direct_class_value,
)
from app.domains.scorecards.us_sec_filing_shares import reported_shares


CUTOFF = datetime(2026, 12, 24, 18, tzinfo=timezone.utc)
ACCEPTED = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)  # synthetic receipt


def fixture(cik, rows, *, day="2026-10-21", sec_date="2026-09-30", axis="gaap:StatementClassOfStockAxis"):
    def context(id_, member, instant=None):
        segment = (f'<x:segment><d:explicitMember dimension="{axis}">{member}</d:explicitMember></x:segment>'
                   if member else "")
        period = (f"<x:instant>{instant}</x:instant>" if instant else
                  f"<x:startDate>2026-01-01</x:startDate><x:endDate>{sec_date}</x:endDate>")
        return f'<x:context id="{id_}"><x:entity><x:identifier scheme="http://www.sec.gov/CIK">{cik:010d}</x:identifier>{segment}</x:entity><x:period>{period}</x:period></x:context>'

    def f(name, context, value, attrs=""):
        return f'<dei:{name} contextRef="{context}"{attrs}>{escape(str(value))}</dei:{name}>'

    contexts = context("doc", None)
    facts = f("DocumentType", "doc", "10-Q") + f("DocumentPeriodEndDate", "doc", sec_date)
    for i, (symbol, title, exchange, member, count, decimals) in enumerate(rows):
        trade, shares = f"t{i}", f"s{i}"
        if symbol:
            contexts += context(trade, member)
            facts += f("TradingSymbol", trade, symbol) + f("Security12bTitle", trade, title) + f("SecurityExchangeName", trade, exchange)
        if count is not None:
            contexts += context(shares, member, day)
            facts += f("EntityCommonStockSharesOutstanding", shares, count, f' unitRef="shares" decimals="{decimals}"')
    return (f'<x:xbrl xmlns:x="http://www.xbrl.org/2003/instance" xmlns:d="http://xbrl.org/2006/xbrldi" '
            f'xmlns:dei="http://xbrl.sec.gov/dei/2026" xmlns:gaap="http://fasb.org/us-gaap/2026" '
            f'xmlns:issuer="http://example.test/issuer" xmlns:other="http://example.test/not-a-standard-axis">'
            f'{contexts}<x:unit id="shares"><x:measure>x:shares</x:measure></x:unit>{facts}</x:xbrl>').encode()


ALPHABET = [
    ("GOOGL", "Class A Common Stock", "NASDAQ", "gaap:CommonClassAMember", 5_888_000_000, "-6"),
    ("", "Class B Common Stock", "", "gaap:CommonClassBMember", 827_000_000, "-6"),
    ("GOOG", "Class C Capital Stock", "NASDAQ", "issuer:ClassCMember", 5_579_000_000, "-6"),
    ("GOOGM", "Depositary Shares representing Preferred Stock", "NASDAQ", "issuer:PreferredMember", None, "INF"),
]
BERKSHIRE = [
    ("BRK.A", "Class A Common Stock", "NYSE", "gaap:CommonClassAMember", 480_476, "INF"),
    ("BRK.B", "Class B Common Stock", "NYSE", "gaap:CommonClassBMember", 1_403_805_594, "INF"),
]
FLYX = [
    ("FLYX", "Class A Common Stock", "NYSEAMER", "gaap:CommonClassAMember", 54_228_914, "INF"),
    ("", "Class B Common Stock", "", "gaap:CommonClassBMember", 49_930_000, "INF"),
]
SINGLE = [("AAA", "Common Stock", "NYSEAMER", None, 2000, "INF")]


class ReportedSharesTests(unittest.TestCase):
    def parse(self, raw, **overrides):
        params = dict(cik=1652044, accession="0001652044-26-000084", form="10-Q", accepted_at=ACCEPTED,
                      cutoff=CUTOFF, symbol="GOOGL", mic="XNAS", expected_sha256=hashlib.sha256(raw).hexdigest())
        params.update(overrides)
        return reported_shares(raw, **params)

    def test_distinct_alphabet_classes_and_precision(self):
        raw = fixture(1652044, ALPHABET)
        a, c = self.parse(raw), self.parse(raw, symbol="GOOG")
        self.assertEqual((a.shares_as_reported, c.shares_as_reported), (5_888_000_000, 5_579_000_000))
        self.assertEqual(a.decimals, "-6")
        self.assertEqual(a.reported_on, date(2026, 10, 21))
        self.assertNotEqual(a.class_member, c.class_member)
        self.assertEqual(a.evidence_type, "dated-sec-reported-shares-only")
        self.assertFalse(hasattr(a, "market_cap"))
        self.assertFalse(hasattr(a, "current_shares"))
        self.assertEqual(a.document_sha256, hashlib.sha256(raw).hexdigest())

    def test_berkshire_share_classes_and_no_alias_guessing(self):
        raw = fixture(1067983, BERKSHIRE, day="2026-10-28")
        params = dict(cik=1067983, accession="0001193125-26-452412", mic="XNYS")
        a = self.parse(raw, symbol="BRK.A", **params)
        b = self.parse(raw, symbol="BRK.B", **params)
        self.assertEqual((a.shares_as_reported, b.shares_as_reported), (480_476, 1_403_805_594))
        with self.assertRaises(ValueError):
            self.parse(raw, symbol="BRK-B", **params)

    def test_single_class_and_exact_nyse_american(self):
        raw = fixture(1652044, SINGLE)
        self.assertEqual(self.parse(raw, symbol="AAA", mic="XASE").shares_as_reported, 2000)
        with self.assertRaises(ValueError):
            self.parse(raw, symbol="AAA", mic="XNYS")

    def test_observed_sec_share_context_shapes_default_namespace_measure(self):
        # Minimal reconstructions of the public facts printed by the raw
        # 27-Dec probe, not full original instances. The probe did not
        # print measure lexical values or namespace declarations.
        cases = [
            (1652044, ALPHABET, "2026-10-21", "0001652044-26-000084",
             "2026-10-28T20:29:06-04:00", "XNAS", {"GOOGL": 5_888_000_000, "GOOG": 5_579_000_000}),
            (1067983, BERKSHIRE, "2026-10-28", "0001193125-26-452412",
             "2026-11-09T06:01:15-05:00", "XNYS", {"BRK.A": 480_476, "BRK.B": 1_403_805_594}),
            (1843973, FLYX, "2026-10-31", "0001193125-26-456915",
             "2026-11-12T07:15:06-05:00", "XASE", {"FLYX": 54_228_914}),
        ]
        for cik, rows, day, acc, accepted, mic, expected in cases:
            raw = fixture(cik, rows, day=day).replace(
                b'<x:xbrl ', b'<x:xbrl xmlns="http://www.xbrl.org/2003/instance" ', 1
            ).replace(b'x:shares</x:measure>', b'shares</x:measure>')
            for symbol, count in expected.items():
                with self.subTest(symbol=symbol):
                    p = self.parse(raw, cik=cik, accession=acc, symbol=symbol, mic=mic,
                                   accepted_at=datetime.fromisoformat(accepted))
                    self.assertEqual(p.shares_as_reported, count)
                    self.assertEqual(p.reported_on, date.fromisoformat(day))
            if cik == 1652044:
                with self.assertRaisesRegex(ValueError, "Not the exact common equity"):
                    self.parse(raw, symbol="GOOGM")

    def test_unprefixed_qname_must_resolve_to_correct_namespace(self):
        raw = fixture(1652044, ALPHABET).replace(b'x:shares</x:measure>', b'shares</x:measure>')
        for default in (None, "http://example.test/not-xbrli"):
            candidate = raw if not default else raw.replace(b'<x:xbrl ', f'<x:xbrl xmlns="{default}" '.encode())
            with self.subTest(default=default), self.assertRaises(ValueError):
                self.parse(candidate)
        # Local namespace declaration overrides the inherited namespace.
        scoped = raw.replace(b'<x:measure>', b'<x:measure xmlns="http://www.xbrl.org/2003/instance">')
        self.assertEqual(self.parse(scoped).shares_as_reported, 5_888_000_000)
        bad = scoped.replace(b'>shares</x:measure>', b'>:shares</x:measure>')
        with self.assertRaises(ValueError):
            self.parse(bad)

    def test_issuer_total_not_used_for_multiclass(self):
        rows = [(s, t, e, m, None, d) for s, t, e, m, _, d in ALPHABET]
        rows.append(("", "", "", None, 12_294_000_000, "-6"))
        with self.assertRaises(ValueError):
            self.parse(fixture(1652044, rows))

    def test_missing_class_and_depositary_refused(self):
        raw = fixture(1652044, ALPHABET)
        for symbol in ("GOOGM", "GOOGN", "UNKNOWN"):
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                self.parse(raw, symbol=symbol)
        no_a = [(s, t, e, m, None if s == "GOOGL" else n, d) for s, t, e, m, n, d in ALPHABET]
        with self.assertRaises(ValueError):
            self.parse(fixture(1652044, no_a))

    def test_wrong_issuer_exchange_form_or_receipt(self):
        raw = fixture(1652044, ALPHABET)
        for extra in ({"cik": 1067983}, {"mic": "XNYS"}, {"form": "10-K"}, {"expected_sha256": "0" * 64},
                      {"cutoff": datetime(2026, 10, 1, tzinfo=timezone.utc)}, {"accepted_at": ACCEPTED.replace(tzinfo=None)}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.parse(raw, **extra)

    def test_share_date_or_duration_invalid(self):
        for day in ("2026-09-29", "2026-12-24", "2027-01-01"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.parse(fixture(1652044, ALPHABET, day=day))
        raw = fixture(1652044, ALPHABET).replace(b"<x:instant>2026-10-21</x:instant>",
                 b"<x:startDate>2026-09-30</x:startDate><x:endDate>2026-10-21</x:endDate>")
        with self.assertRaises(ValueError):
            self.parse(raw)

    def test_wrong_unit_precision_and_values(self):
        raw = fixture(1652044, ALPHABET)
        for a, b in ((b"x:shares</x:measure>", b"x:pure</x:measure>"), (b'decimals="-6"', b'decimals="unknown"'),
                     (b"5888000000</", b"0</"), (b"5888000000</", b"1.5</"), (b"5888000000</", b"1e9</")):
            with self.subTest(value=b), self.assertRaises(ValueError):
                self.parse(raw.replace(a, b, 1))

    def test_duplicate_fact_context_and_ticker_refused(self):
        raw = fixture(1652044, ALPHABET)
        duplicate = b'<dei:EntityCommonStockSharesOutstanding contextRef="s0" unitRef="shares" decimals="-6">1</dei:EntityCommonStockSharesOutstanding>'
        with self.assertRaises(ValueError):
            self.parse(raw.replace(b"</x:xbrl>", duplicate + b"</x:xbrl>"))
        with self.assertRaises(ValueError):
            self.parse(raw.replace(b'id="s1"', b'id="s0"'))
        with self.assertRaises(ValueError):
            self.parse(raw.replace(b">GOOG</dei:TradingSymbol>", b">GOOGL</dei:TradingSymbol>"))

    def test_two_tickers_cannot_share_class_member(self):
        rows = ALPHABET + [("OTHER", "Class A Common Stock", "NASDAQ", "gaap:CommonClassAMember", None, "INF")]
        with self.assertRaises(ValueError):
            self.parse(fixture(1652044, rows))

    def test_security_and_doc_period_must_agree(self):
        raw = fixture(1652044, ALPHABET)
        start = raw.index(b'<x:context id="t0">')
        end = raw.index(b'</x:context>', start)
        wrong = raw[:start] + raw[start:end].replace(b"2026-09-30", b"2026-06-30") + raw[end:]
        with self.assertRaises(ValueError):
            self.parse(wrong)

    def test_namespace_spoof_and_unsupported_axis(self):
        raw = fixture(1652044, ALPHABET)
        with self.assertRaises(ValueError):
            self.parse(raw.replace(b"http://xbrl.sec.gov/dei/2026", b"http://example.test/dei/2026"))
        with self.assertRaises(ValueError):
            self.parse(fixture(1652044, ALPHABET, axis="other:StatementClassOfStockAxis"))
        mixed = raw.replace(b"xmlns:dei=", b'xmlns:old="http://xbrl.sec.gov/dei/2025" xmlns:dei=')
        mixed = mixed.replace(b"dei:DocumentType", b"old:DocumentType")
        with self.assertRaises(ValueError):
            self.parse(mixed)

    def test_xml_dtd_and_malformed_refused(self):
        raw = fixture(1652044, ALPHABET)
        for broken in (b'<!DOCTYPE x:xbrl [<!ENTITY e SYSTEM "file:///not-read">]>' + raw, raw[:-10]):
            with self.subTest(broken=broken[:50]), self.assertRaises(ValueError):
                self.parse(broken)


# Synthetic direct-source receipt shapes only, never real market data.
class DirectClassInputTests(unittest.TestCase):
    def setUp(self):
        self.session = date(2026, 12, 24)
        self.end = datetime(2026, 12, 24, 18, tzinfo=timezone.utc)
        self.cutoff = self.end + timedelta(hours=12)
        self.key = ListingClass(100, "TEST.A", "XNYS",
                                ("urn:fictional:axis", "ClassAxis"),
                                ("urn:fictional:member", "AMember"))
        self.share_raw = b"synthetic share evidence"
        self.price_raw = b"synthetic close evidence"
        share_receipt = InputReceipt(self.key, self.session, self.end + timedelta(minutes=1),
                                     self.end + timedelta(minutes=2), "fixture/share",
                                     hashlib.sha256(self.share_raw).hexdigest())
        price_receipt = replace(share_receipt, source_ref="fixture/close",
                                raw_sha256=hashlib.sha256(self.price_raw).hexdigest())
        self.shares = DirectShares(share_receipt, 100, "exact-common-class-at-close", "exact")
        self.close = RawClose(price_receipt, Decimal("12.345"), "USD", "unadjusted-official-close")

    def check(self, **changes):
        args = dict(listing=self.key, session=self.session, session_close=self.end,
                    cutoff=self.cutoff, shares=self.shares, close=self.close,
                    share_raw=self.share_raw, close_raw=self.price_raw)
        args.update(changes)
        return check_direct_class_value(**args)

    def test_arithmetic_only_never_roster(self):
        result = self.check()
        self.assertEqual(result.candidate_value_usd, Decimal("1234.500"))
        self.assertEqual(result.evidence_type, "offline-arithmetic-only-not-admitted")
        self.assertEqual(result.session, self.session)
        self.assertEqual(result.share_sha256, hashlib.sha256(self.share_raw).hexdigest())
        self.assertFalse(hasattr(result, "cap"))
        self.assertFalse(hasattr(result, "eligible"))

    def test_precise_arithmetic_even_under_ambient_decimal_rounding(self):
        with localcontext() as ctx:
            ctx.prec = 4
            ctx.Emax = 9
            result = self.check(shares=replace(self.shares, shares=12345678901234567890),
                                close=replace(self.close, usd=Decimal("1.123456789012345678")))
        with localcontext() as ctx:
            ctx.prec = 60
            expect = Decimal("1.123456789012345678") * 12345678901234567890
        self.assertEqual(result.candidate_value_usd, expect)

    def test_previous_tso_effective_date_not_fresh_file_date(self):
        # The source was received after today's close, but its TSO was
        # effective last month. A recent file can't refresh the fact.
        old = replace(self.shares.receipt, effective_session=date(2026, 11, 30))
        with self.assertRaisesRegex(ValueError, "effective session mismatch"):
            self.check(shares=replace(self.shares, receipt=old))

    def test_wrong_trade_date_even_if_file_observed_today(self):
        wrong = replace(self.close.receipt, effective_session=date(2026, 12, 23))
        with self.assertRaisesRegex(ValueError, "effective session mismatch"):
            self.check(close=replace(self.close, receipt=wrong))

    def test_exact_class_issuer_symbol_and_venue_not_aliases(self):
        for other in (replace(self.key, class_member=("urn:fictional:member", "BMember")),
                      replace(self.key, class_dimension=("urn:fictional:other", "ClassAxis")),
                      replace(self.key, symbol="TEST.B"), replace(self.key, mic="XASE"),
                      replace(self.key, cik=101)):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "listing class mismatch"):
                self.check(shares=replace(self.shares, receipt=replace(self.shares.receipt, listing=other)))
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "listing class mismatch"):
                self.check(close=replace(self.close, receipt=replace(self.close.receipt, listing=other)))

    def test_invalid_receipt_identity_cannot_compare_equal_by_bool_coercion(self):
        listing = replace(self.key, cik=1)
        good = replace(self.close, receipt=replace(self.close.receipt, listing=listing))
        bad = replace(self.shares, receipt=replace(self.shares.receipt, listing=replace(listing, cik=True)))
        with self.assertRaisesRegex(ValueError, "Invalid frozen listing class"):
            self.check(listing=listing, shares=bad, close=good)

    def test_historical_rounded_or_issuer_aggregates_not_direct_inputs(self):
        for basis in ("dated-sec-reported-shares-only", "issuer-wide", "public-float",
                      "adr-ratio-inferred", "weighted-average", "action-estimate"):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                self.check(shares=replace(self.shares, basis=basis))
        for precision in ("rounded", "-6", "unknown"):
            with self.subTest(precision=precision), self.assertRaises(ValueError):
                self.check(shares=replace(self.shares, precision=precision))
        for n in (True, 0, -1, 1.0, 10**30):
            with self.subTest(n=n), self.assertRaises(ValueError):
                self.check(shares=replace(self.shares, shares=n))

    def test_wrong_quote_basis_currency_and_nonexact_price(self):
        for basis in ("split-adjusted", "intraday", "IEX-display-only", "estimated"):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                self.check(close=replace(self.close, basis=basis))
        with self.assertRaises(ValueError):
            self.check(close=replace(self.close, currency="INR"))
        for price in (1.0, Decimal("NaN"), Decimal("Infinity"), Decimal("-1"),
                      Decimal("0"), Decimal("1e-19"), Decimal("1e19")):
            with self.subTest(price=price), self.assertRaises(ValueError):
                self.check(close=replace(self.close, usd=price))

    def test_public_availability_and_observation_before_cutoff(self):
        for bad in (replace(self.shares.receipt, available_at=self.end-timedelta(seconds=1)),
                    replace(self.shares.receipt, observed_at=self.cutoff+timedelta(seconds=1)),
                    replace(self.shares.receipt, observed_at=self.end),
                    replace(self.shares.receipt, available_at=self.end.replace(tzinfo=None)),
                    replace(self.shares.receipt, available_at=self.cutoff+timedelta(seconds=1))):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "outside frozen cutoff"):
                self.check(shares=replace(self.shares, receipt=bad))

    def test_raw_receipt_hashes_and_source_reference_required(self):
        for changes in (dict(share_raw=b"other"), dict(close_raw=b"other"),
                        dict(share_raw=b""), dict(close_raw=None),
                        dict(shares=replace(self.shares, receipt=replace(self.shares.receipt, source_ref="")))):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "raw receipt"):
                self.check(**changes)

    def test_unfinished_session_or_inconsistent_identity_rejected(self):
        for changes in (dict(cutoff=self.end-timedelta(seconds=1)),
                        dict(session_close=self.end.replace(tzinfo=None)),
                        dict(session=date(2026, 12, 25)),
                        dict(listing=replace(self.key, class_member=None)),
                        dict(listing=replace(self.key, mic="ARCX"))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(**changes)


if __name__ == "__main__":
    unittest.main()
