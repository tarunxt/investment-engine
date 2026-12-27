"""Official listing identities are not cap data or licensed quotes."""
import unittest
from datetime import datetime, timezone
from unittest.mock import patch, AsyncMock
from contextlib import asynccontextmanager

from app.domains.scorecards import us_official_identity as mod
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
        ["CCC", "Gamma Ordinary Shares", "A", "CCC", "N", "100", "N", "CCC"],
        ["DUP", "Duplicate ETF", "P", "DUP", "Y", "100", "N", "DUP"],
        ["DR", "Depositary Shares Common Stock", "N", "DR", "N", "100", "N", "DR"],
    ]
    sec = {"fields": ["cik", "ticker", "exchange"], "data": [
        [1, "AAA", "Nasdaq"], [2, "BBB", "NYSE"], [3, "CCC", "NYSE"],
        [4, "ETF", "Nasdaq"], [5, "DUP", "Nasdaq"], [6, "BAD", "Nasdaq"],
        [7, "TEST", "Nasdaq"], [8, "CON", "Nasdaq"], [9, "CON", "Nasdaq"],
        [10, "DR", "NYSE"],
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
