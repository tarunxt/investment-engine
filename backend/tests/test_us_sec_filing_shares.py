"""Synthetic extracted-instance structures using public reported class values.

These are offline regression fixtures, NOT archived SEC documents or live
market-cap inputs. The dated Alphabet and Berkshire numbers are independently
visible in their official SEC R1 cover reports listed in the audit note.
"""
import hashlib
from datetime import date, datetime, timezone
from html import escape
import unittest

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


if __name__ == "__main__":
    unittest.main()
