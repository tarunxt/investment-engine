"""Official listing identities are not cap data or licensed quotes."""
import unittest
from datetime import datetime, timezone
from unittest.mock import patch, AsyncMock
from contextlib import asynccontextmanager

from app.domains.scorecards import us_official_identity as mod
from app.domains.scorecards import us_sec_cover_identity as cover
from app.domains.scorecards.us_merge_identity import admit_verified_inputs

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
DAY = datetime(2026, 12, 24).date()

def file(fields, rows, stamp="1224202618:01"):
    return ("|".join(fields) + "\n" + "\n".join("|".join(row) for row in rows)
            + "\nFile Creation Time: " + stamp + "|" * (len(fields) - 1) + "\n").encode()

def fixtures():
    nasdaq = [
        ["AAA", "Alpha Common Stock", "Q", "N", "N", "100", "N", "N"],
        ["ETF", "ETF Common Stock", "Q", "N", "N", "100", "Y", "N"],
        ["DUP", "Duplicate Common Stock", "Q", "N", "N", "100", "N", "N"],
        ["BAD", "Beta Preferred Stock", "Q", "N", "N", "100", "N", "N"],
        ["TEST", "Test Common Stock", "Q", "Y", "N", "100", "N", "N"],
        ["CON", "Conflict Common Stock", "Q", "N", "N", "100", "N", "N"],
    ]
    other = [
        ["BBB", "Beta Common Stock", "N", "BBB", "N", "100", "N", "BBB"],
        ["V", "Visa Inc.", "N", "V", "N", "40", "N", "V"],
        ["CCC", "Gamma Ordinary Shares", "A", "CCC", "N", "100", "N", "CCC"],
        ["DUP", "Duplicate ETF", "P", "DUP", "Y", "100", "N", "DUP"],
        ["DR", "Depositary Shares Common Stock", "N", "DR", "N", "100", "N", "DR"],
    ]
    sec = {"fields": ["cik", "ticker", "exchange"], "data": [
        [1, "AAA", "Nasdaq"], [2, "BBB", "NYSE"], [3, "CCC", "NYSE"],
        [4, "ETF", "Nasdaq"], [5, "DUP", "Nasdaq"], [6, "BAD", "Nasdaq"],
        [7, "TEST", "Nasdaq"], [8, "CON", "Nasdaq"], [9, "CON", "Nasdaq"],
        [10, "DR", "NYSE"], [1403161, "V", "NYSE"],
    ]}
    return file(mod.NASDAQ_FIELDS, nasdaq), file(mod.OTHERLISTED_FIELDS, other), sec

class OfficialIdentityTests(unittest.TestCase):
    def setUp(self):
        small = {"NASDAQ": 1, "NYSE": 1, "NYSEAMERICAN": 1}
        for target in (mod.MIN_ROWS, mod.MIN_MATCHED):
            # Shared dictionaries include the original parser's thresholds.
            self.addCleanup(patch.stopall)
            patch.dict(target, small).start()

    def build(self):
        return mod.build_snapshot(*fixtures(), NOW, DAY)

    def test_valid_independent_identity_not_cap_and_american_reconciled(self):
        snapshot = self.build()
        self.assertEqual(snapshot["counts"], {"NASDAQ": 1, "NYSE": 1, "NYSEAMERICAN": 1})
        self.assertEqual({r["identity"]["instrument"] for r in snapshot["rows"]},
                         {"NASDAQ:AAA", "NYSE:BBB", "NYSEAMERICAN:CCC"})
        self.assertEqual(snapshot["rows"][2]["identity"]["security_id"], "SEC:3:CCC")
        # Cached file raw minimum is intentionally stricter than these tiny fixtures.
        for receipt in snapshot["files"]:
            receipt["raw_rows"] = 100
        rows = mod.validated(snapshot, NOW, DAY)
        self.assertTrue(all("cap" not in r and "price" not in r for r in rows))
        self.assertTrue(all(r["identity_proof"]["snapshot_sha256"] == mod.digest(snapshot) for r in rows))
    def test_receipt_is_pinned_to_admitted_identity(self):
        payload = self.build()
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        rows = mod.validated(payload, NOW, DAY)
        registry = []
        sources = admit_verified_inputs(registry, {("US", "AAA")}, rows, mod.SOURCE)
        self.assertEqual(registry[0]["security_id"], "SEC:1:AAA")
        self.assertIn(mod.digest(payload), sources["NASDAQ:AAA"])
        self.assertNotIn("cap", registry[0])

    def test_stale_or_future_file_and_missing_trailer_fail(self):
        nasdaq, other, sec = fixtures()
        for defective in (nasdaq.replace(b"1224202618:01", b"1223202618:01"),
                          nasdaq.replace(b"1224202618:01", b"1228202618:01"),
                          b"\n".join(nasdaq.splitlines()[:-1])):
            with self.assertRaises(ValueError):
                mod.build_snapshot(defective, other, sec, NOW, DAY)
    def test_duplicate_eligible_symbol_fails_venue_coverage(self):
        nasdaq, other, sec = fixtures()
        line = b"AAA|Alpha Common Stock|Q|N|N|100|N|N\n"
        with self.assertRaises(ValueError):
            mod.build_snapshot(nasdaq.replace(line, line + line), other, sec, NOW, DAY)
    def test_venue_disagreement_blocks_identity(self):
        nasdaq, other, sec = fixtures()
        sec["data"][1][2] = "Nasdaq"
        with self.assertRaises(ValueError):
            mod.build_snapshot(nasdaq, other, sec, NOW, DAY)
    def test_bad_receipt_and_future_cache_fail(self):
        payload = self.build()
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        self.assertEqual(len(mod.validated(payload, NOW, DAY)), 3)
        payload["observed_at"] = "2026-12-28T12:00:00+00:00"
        with self.assertRaises(ValueError):
            mod.validated(payload, NOW, DAY)

class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is not None else NOW.replace(tzinfo=None)


class Cache:
    def __init__(self, values=None):
        self.values = values or {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, **kwargs):
        if kwargs.get("nx") and key in self.values:
            return False
        self.values[key] = value
        return True

    @asynccontextmanager
    async def lock(self, *args, **kwargs):
        yield


class OfficialIdentityAcquisitionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        small = {"NASDAQ": 1, "NYSE": 1, "NYSEAMERICAN": 1}
        for target in (mod.MIN_ROWS, mod.MIN_MATCHED):
            self.addCleanup(patch.stopall)
            patch.dict(target, small).start()

    async def test_cache_fast_path_is_authenticated_by_digest_no_network(self):
        payload = mod.build_snapshot(*fixtures(), NOW, DAY)
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        cache = Cache({mod.CACHE: mod.canonical({"payload": payload, "sha256": mod.digest(payload)})})
        with patch.object(mod, "datetime", Clock), patch.object(mod, "download", new_callable=AsyncMock) as download:
            rows = await mod.official_identity_rows(None, cache, NOW)
        self.assertEqual(len(rows), 3)
        download.assert_not_awaited()

    async def test_corrupt_cache_and_failed_source_do_not_admit_rows(self):
        cache = Cache({mod.CACHE: mod.canonical({"payload": {}, "sha256": "0" * 64})})
        with patch.object(mod, "datetime", Clock), patch.object(mod, "download", new_callable=AsyncMock) as download, patch.object(mod, "sec_download", new_callable=AsyncMock) as sec:
            download.side_effect = ValueError("source unavailable")
            sec.return_value = {}
            rows = await mod.official_identity_rows(None, cache, NOW)
            self.assertEqual(rows, [])
            calls = download.await_count
            self.assertEqual(await mod.official_identity_rows(None, cache, NOW), [])
            self.assertEqual(download.await_count, calls)
        self.assertEqual(cache.values[mod.CACHE], mod.canonical({"payload": {}, "sha256": "0" * 64}))

def cover_html(symbol="V", title="Class A Common Stock", exchange="New York Stock Exchange", context="c-2"):
    return (f'<html><body><ix:nonNumeric name="dei:Security12bTitle" contextRef="{context}">{title}</ix:nonNumeric>'
            f'<ix:nonNumeric name="dei:TradingSymbol" contextRef="{context}">{symbol}</ix:nonNumeric>'
            f'<ix:nonNumeric name="dei:SecurityExchangeName" contextRef="{context}">{exchange}</ix:nonNumeric>'
            '<ix:nonNumeric name="dei:Security12bTitle" contextRef="c-3">2.250% Senior Notes due 2028</ix:nonNumeric>'
            '<ix:nonNumeric name="dei:TradingSymbol" contextRef="c-3">V28</ix:nonNumeric>'
            '<ix:nonNumeric name="dei:SecurityExchangeName" contextRef="c-3">New York Stock Exchange</ix:nonNumeric>'
            '</body></html>').encode()

def filing():
    return {"cik": "0001403161", "tickers": ["V"], "filings": {"recent": {
        "form": ["10-K"], "filingDate": ["2026-11-05"],
        "accessionNumber": ["0001403161-26-000134"], "primaryDocument": ["v-20260930.htm"]}}}

class CoverEvidenceTests(unittest.TestCase):
    def test_exact_filing_context_separates_common_from_debt(self):
        proof = cover.cover_security(cover_html(), "V", "NYSE")
        self.assertEqual(proof["security_title"], "Class A Common Stock")
        self.assertEqual(proof["context"], "c-2")
        for raw, symbol, venue in [(cover_html(), "V28", "NYSE"), (cover_html(), "V", "NASDAQ"),
                                  (cover_html(title="Senior Notes due 2028"), "V", "NYSE"),
                                  (cover_html().replace(b'contextRef="c-2">New York', b'contextRef="c-4">New York'), "V", "NYSE"),
                                  (cover_html().replace(b'V28</', b'V</'), "V", "NYSE")]:
            with self.assertRaises(ValueError):
                cover.cover_security(raw, symbol, venue)

    def test_filing_ref_rejects_path_or_mismatched_issuer_and_stale_filing(self):
        ref = cover.filing_ref(filing(), 1403161, "V", NOW)
        self.assertTrue(ref["document_url"].endswith("/000140316126000134/v-20260930.htm"))
        for changes in [{"primaryDocument": ["../another.htm"]}, {"filingDate": ["2026-01-01"]},
                        {"filingDate": ["2026-12-28"]}]:
            data = filing()
            data["filings"]["recent"].update(changes)
            with self.assertRaises(ValueError):
                cover.filing_ref(data, 1403161, "V", NOW)
        with self.assertRaises(ValueError):
            cover.filing_ref(filing(), 999, "V", NOW)

class RequestedCoverTests(unittest.IsolatedAsyncioTestCase):
    setUp = OfficialIdentityAcquisitionTests.setUp
    async def test_generic_symbol_only_admits_after_requested_filing_proof_and_caches(self):
        payload = mod.build_snapshot(*fixtures(), NOW, DAY)
        self.assertEqual([r["symbol"] for r in payload["pending"]], ["V"])
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        cache = Cache({mod.CACHE: mod.canonical({"payload": payload, "sha256": mod.digest(payload)})})
        proof = {**cover.filing_ref(filing(), 1403161, "V", NOW),
                 **cover.cover_security(cover_html(), "V", "NYSE"),
                 "document_sha256": "a"*64, "verified_at": NOW.isoformat()}
        with patch.object(mod, "datetime", Clock), patch.object(mod, "fetch_cover", new_callable=AsyncMock) as fetch:
            fetch.return_value = proof
            ordinary = await mod.official_identity_rows(None, cache, NOW)
            self.assertNotIn("V", {r["symbol"] for r in ordinary})
            fetch.assert_not_awaited()
            enriched = await mod.official_identity_rows(None, cache, NOW, {"V", "UNOBSERVED"})
            self.assertIn("V", {r["symbol"] for r in enriched})
            self.assertNotIn("UNOBSERVED", {r["symbol"] for r in enriched})
            registry = []
            sources = admit_verified_inputs(registry, {("US", "V")}, enriched, mod.SOURCE)
            self.assertEqual(registry[0]["security_id"], "SEC:1403161:V")
            self.assertIn(proof["document_url"], sources["NYSE:V"])
            self.assertIn(proof["document_sha256"], sources["NYSE:V"])
            self.assertNotIn("cap", next(r for r in enriched if r["symbol"] == "V"))
            self.assertEqual(enriched, await mod.official_identity_rows(None, cache, NOW, {"V"}))
            fetch.assert_awaited_once()

    async def test_unknown_or_conflicting_class_preserves_other_rows(self):
        payload = mod.build_snapshot(*fixtures(), NOW, DAY)
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        cache = Cache({mod.CACHE: mod.canonical({"payload": payload, "sha256": mod.digest(payload)})})
        with patch.object(mod, "datetime", Clock), patch.object(mod, "fetch_cover", new_callable=AsyncMock) as fetch:
            fetch.side_effect = ValueError("unverified share class")
            rows = await mod.official_identity_rows(None, cache, NOW, {"V"})
            self.assertEqual({r["symbol"] for r in rows}, {"AAA", "BBB", "CCC"})
            self.assertEqual(rows, await mod.official_identity_rows(None, cache, NOW, {"V"}))
            fetch.assert_awaited_once()

    async def test_requested_priority_and_cached_rows_do_not_starve_later_candidates(self):
        payload = mod.build_snapshot(*fixtures(), NOW, DAY)
        generic = payload["pending"][0]
        payload["pending"] = [{**generic, "symbol": sym, "identity": {
            **generic["identity"], "symbol": sym, "instrument": "NYSE:" + sym,
            "security_id": "SEC:1403161:" + sym, "share_class": sym}}
            for sym in ["A1", "A2", "A3", "A4", "V"]]
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        cache = Cache()
        rows = mod.validated(payload, NOW, DAY)
        async def proof(client, cache, row, now):
            return {**cover.filing_ref(filing(), 1403161, "V", NOW),
                    **cover.cover_security(cover_html(symbol=row["symbol"]), row["symbol"], "NYSE"),
                    "document_sha256": "a"*64, "verified_at": NOW.isoformat()}
        with patch.object(mod, "fetch_cover", side_effect=proof) as fetch:
            order = ["V", "A1", "A2", "A3", "A4"]
            first = await mod.supplement_requested(None, cache, payload, rows, NOW, order)
            self.assertIn("V", {r["symbol"] for r in first})
            self.assertNotIn("A4", {r["symbol"] for r in first})
            self.assertEqual(fetch.await_count, 4)
            second = await mod.supplement_requested(None, cache, payload, rows, NOW, order)
            self.assertIn("A4", {r["symbol"] for r in second})
            self.assertEqual(fetch.await_count, 5)


class RetrospectiveIdentityTests(unittest.IsolatedAsyncioTestCase):
    setUp = OfficialIdentityAcquisitionTests.setUp

    def cache_fixture(self):
        payload = mod.build_snapshot(*fixtures(), NOW, DAY)
        for receipt in payload["files"]:
            receipt["raw_rows"] = 100
        proof = {**cover.filing_ref(filing(), 1403161, "V", NOW),
                 **cover.cover_security(cover_html(), "V", "NYSE"),
                 "document_sha256": "a"*64, "verified_at": NOW.isoformat()}
        key = mod.CACHE + ":cover:" + mod.digest(payload["pending"][0]["identity"])
        cache = Cache({mod.CACHE: mod.canonical({"payload": payload, "sha256": mod.digest(payload)}),
                       key: mod.canonical({"payload": proof, "sha256": mod.digest(proof)})})
        return cache, key

    async def test_exact_recent_held_cache_and_cover_read_only(self):
        from datetime import timedelta
        cache, _ = self.cache_fixture()
        original = dict(cache.values)
        with patch.object(mod, "download", new_callable=AsyncMock) as download, patch.object(mod, "fetch_cover", new_callable=AsyncMock) as fetch:
            rows = await mod.read_retrospective_identity_rows(cache, NOW, NOW-timedelta(hours=2), {"AAA", "V", "UNKNOWN"})
        self.assertEqual({r["symbol"] for r in rows}, {"AAA", "V"})
        self.assertTrue(all(r["identity_proof"]["observed_at"] == NOW.isoformat() for r in rows))
        self.assertTrue(all("price" not in r and "cap" not in r for r in rows))
        self.assertEqual(cache.values, original)
        download.assert_not_awaited()
        fetch.assert_not_awaited()

    async def test_refuses_old_future_corrupt_and_missing_cache_or_cover(self):
        from datetime import timedelta
        cache, key = self.cache_fixture()
        self.assertEqual(await mod.read_retrospective_identity_rows(cache, NOW, NOW-timedelta(days=2), {"AAA"}), [])
        self.assertEqual(await mod.read_retrospective_identity_rows(cache, NOW, NOW+timedelta(seconds=1), {"AAA"}), [])
        cache.values.pop(key)
        self.assertEqual(await mod.read_retrospective_identity_rows(cache, NOW, NOW, {"V"}), [])
        cache.values[mod.CACHE] = mod.canonical({"payload": {}, "sha256": "0"*64})
        self.assertEqual(await mod.read_retrospective_identity_rows(cache, NOW, NOW, {"AAA"}), [])
        self.assertEqual(await mod.read_retrospective_identity_rows(Cache(), NOW, NOW, {"AAA"}), [])

    async def test_pre_run_evidence_uses_only_information_available_at_capture(self):
        from datetime import timedelta

        cache, _ = self.cache_fixture()
        original = dict(cache.values)

        @asynccontextmanager
        async def read_cache():
            yield cache

        with patch("app.domains.zerodha.upstox_quote_guard.redis_client", read_cache):
            completed = NOW + timedelta(minutes=2)
            current = completed + timedelta(minutes=1)
            rows = await mod.pre_run_identity_rows(current, NOW, completed, {"AAA", "V", "UNKNOWN"})
            earlier = await mod.pre_run_identity_rows(current, NOW - timedelta(seconds=1), completed, {"AAA", "V"})
        self.assertEqual({row["symbol"] for row in rows}, {"AAA", "V"})
        self.assertEqual(earlier, [])
        self.assertEqual(cache.values, original)
