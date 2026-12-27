"""Offline regression: preserve genuine checkpoint evidence, never promote gaps."""
import asyncio
import unittest
from datetime import UTC, datetime

import httpx

from app.domains.portfolio_events.native_threat_collection import (
    collect_row, index_result, read_index_with_retry,
)


class CollectionResilience(unittest.IsolatedAsyncioTestCase):
    async def test_both_market_deadlines_preserve_partial_receipts(self):
        for market, channels in (("india", ["NSE", "BSE"]), ("us", ["SEC EDGAR"])):
            with self.subTest(market=market):
                now = datetime.now(UTC)
                row = {"listing": "NSE:ABC" if market == "india" else "NASDAQ:ABC",
                       "identity": "fixture", "row_id": "1"}

                async def partial(_, progress):
                    first = index_result(row, channels[0], "https://example.com/index", now, now,
                                         [{"document_sha256": "a" * 64}, {}],
                                         complete=True, reason="fixture", fingerprint="b" * 64)
                    progress["indices"].append(first)
                    if len(channels) > 1:
                        progress["indices"].append(index_result(row, channels[1],
                            "https://example.com/other", now, now, [], complete=False,
                            reason="not retrieved"))
                    progress["context_checks"].append({"reason": "fixture completed"})
                    await asyncio.Event().wait()

                result = await collect_row(row, partial, timeout=0.01)
                self.assertEqual(len(result["indices"]), len(channels))
                self.assertTrue(result["indices"][0]["complete"])
                self.assertFalse(result["indices"][0]["documents_complete"])
                self.assertEqual(result["indices"][0]["records"][0]["document_sha256"], "a" * 64)
                self.assertIn("deadline", result["indices"][0]["records"][1]["document_error"])
                self.assertEqual(result["context_checks"], [{"reason": "fixture completed"}])
                self.assertIn("timed out", result["gap"])

    async def test_completed_row_unchanged(self):
        async def completed(row, progress):
            return {"indices": [{"complete": True, "documents_complete": True}], "gap": None}
        self.assertEqual(await collect_row({}, completed),
                         {"indices": [{"complete": True, "documents_complete": True}], "gap": None})

    async def test_transient_retry_success_and_non_retryable_denials(self):
        for status in (502, 503, 504, 403, 429):
            with self.subTest(status=status):
                seen = []
                def handler(request):
                    seen.append(request.url)
                    if len(seen) == 1:
                        return httpx.Response(status, request=request)
                    return httpx.Response(200, json={"valid": True}, request=request)
                errors = []
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    if status in (502, 503, 504):
                        payload, fingerprint = await read_index_with_retry(client, "https://www.sec.gov/test", errors)
                        self.assertEqual(payload, {"valid": True})
                        self.assertEqual(len(fingerprint), 64)
                        self.assertEqual(len(seen), 2)
                    else:
                        with self.assertRaises(httpx.HTTPStatusError):
                            await read_index_with_retry(client, "https://www.sec.gov/test", errors)
                        self.assertEqual(len(seen), 1)
                self.assertEqual(errors, [f"HTTP {status}"])

    async def test_timeout_retries_once_and_preserves_failures(self):
        seen = []
        def handler(request):
            seen.append(request.url)
            raise httpx.ReadTimeout("fixture", request=request)
        errors = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(httpx.ReadTimeout):
                await read_index_with_retry(client, "https://www.nseindia.com/test", errors)
        self.assertEqual(len(seen), 2)
        self.assertEqual(errors, ["Request timed out", "Request timed out"])
