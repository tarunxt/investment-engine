"""Synthetic private-work checkpoint and review tests. No live requests."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from uuid import UUID

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/native-threat-relay.py"
SPEC = importlib.util.spec_from_file_location("native_threat_cli_resume", SCRIPT)
cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cli)
REQUEST = UUID("ef42ab60-be4e-4115-92dc-0af49b3c780a")


class ResearchResumeTest(unittest.TestCase):
    def setUp(self):
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.dir = Path(self.work.name)
        self.evidence = self.dir / "evidence.json"
        self.research = self.dir / "research.json"
        self.review = self.dir / "review.json"

    def state(self, market, count=3):
        prefix = "NSE" if market == "india" else "NASDAQ"
        rows = [{"row_id": str(i), "listing": f"{prefix}:FIX{i}", "identity": f"fixture-{i}",
                 "held": i != 0} for i in range(count)]
        return {"token": "synthetic-only", "claim": {"market": market, "revision_id": 1, "lease": "fixture",
                "roster_digest": "fixture", "rows": rows}}

    def packet(self, market, key):
        channels = ["NSE", "BSE"] if market == "india" else ["SEC EDGAR"]
        value = {"indices": [{"channel": channel, "complete": True, "documents_complete": True,
                "response_sha256": "a"*64, "records": [{"source_url": "https://example.test/" + key,
                "published_at": "2026-12-25T00:00:00Z"}]} for channel in channels]}
        value["digest"] = cli.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False).encode()).hexdigest()
        return value

    def test_collect_held_first_and_resume_remaining(self):
        for market in ("india", "us"):
            with self.subTest(market=market):
                self.evidence.unlink(missing_ok=True)
                state = self.state(market)
                def relay(*args, body, **kwargs):
                    return {"request_id": str(REQUEST), "evidence": {key: self.packet(market, key)
                                                                    for key in body["collect_rows"]}}
                with patch.object(cli, "relay_call", side_effect=relay) as calls:
                    first = cli.collect(REQUEST, 1, state, self.evidence, held_only=True)
                    self.assertEqual(first["held_evidence_rows"], 2)
                    self.assertEqual(calls.call_args.kwargs["body"]["collect_rows"], ["1", "2"])
                    stored = json.loads(self.evidence.read_text())
                    result = cli.collect(REQUEST, 1, state, self.evidence)
                    self.assertEqual(calls.call_args.kwargs["body"]["collect_rows"], ["0"])
                    self.assertEqual(result["evidence_rows"], 3)
                    self.assertEqual({k: json.loads(self.evidence.read_text())[k] for k in stored}, stored)
                    self.assertEqual(calls.call_count, 2)
                    cli.collect(REQUEST, 1, state, self.evidence)
                    self.assertEqual(calls.call_count, 2)
                self.assertEqual(self.evidence.stat().st_mode & 0o077, 0)

    def test_completed_batch_survives_later_failure_and_resumes(self):
        for market in ("india", "us"):
            with self.subTest(market=market):
                self.evidence.unlink(missing_ok=True)
                state = self.state(market, 10)
                calls = []
                def relay(*args, body, **kwargs):
                    keys = body["collect_rows"]
                    calls.append(keys)
                    if len(calls) == 2:
                        raise OSError("synthetic interrupted transport")
                    return {"request_id": str(REQUEST), "evidence": {key: self.packet(market, key) for key in keys}}
                with patch.object(cli, "relay_call", side_effect=relay):
                    with self.assertRaises(OSError):
                        cli.collect(REQUEST, 1, state, self.evidence)
                    self.assertEqual(len(json.loads(self.evidence.read_text())), 8)
                    result = cli.collect(REQUEST, 1, state, self.evidence)
                    self.assertEqual(calls[1], calls[2])
                    self.assertEqual(result["evidence_rows"], 10)

    def test_incremental_research_digests_preserve_previous_batches(self):
        for market in ("india", "us"):
            with self.subTest(market=market):
                self.research.unlink(missing_ok=True)
                state = self.state(market)
                rows = [{k: row[k] for k in ("row_id", "listing", "identity")} | {"sources": []}
                        for row in state["claim"]["rows"]]
                def relay(*args, body, **kwargs):
                    return {"request_id": str(REQUEST), "research_digests": {
                        row["row_id"]: row["row_id"]*64 for row in body["research_rows"]}}
                with patch.object(cli, "relay_call", side_effect=relay) as calls:
                    cli.checkpoint(REQUEST, 1, state, rows[1:], self.research)
                    result = cli.checkpoint(REQUEST, 1, state, rows[:1], self.research)
                    self.assertEqual(result["research_rows"], 3)
                    self.assertEqual(result["held_research_rows"], 2)
                    self.assertEqual(json.loads(self.research.read_text()), {str(i): str(i)*64 for i in range(3)})
                    for invalid in ([rows[0], rows[0]], [rows[0] | {"listing": "WRONG"}]):
                        with self.assertRaises(ValueError):
                            cli.checkpoint(REQUEST, 1, state, invalid, self.research)
                    self.assertEqual(calls.call_count, 2)
                saved = self.research.read_bytes()
                with patch.object(cli, "relay_call", return_value={"request_id": str(REQUEST),
                        "research_digests": {"0": "f"*64}}):
                    with self.assertRaises(ValueError):
                        cli.checkpoint(REQUEST, 1, state, rows[:1], self.research)
                self.assertEqual(self.research.read_bytes(), saved)

    def test_invalid_local_checkpoint_never_makes_network_call(self):
        state = self.state("india")
        for data in ({"unknown": self.packet("india", "0")}, {"0": {"digest": "0"*64, "indices": []}}):
            cli.save(self.evidence, data)
            with patch.object(cli, "relay_call") as call:
                with self.assertRaises(ValueError):
                    cli.collect(REQUEST, 1, state, self.evidence)
                call.assert_not_called()

    def test_local_review_detects_gaps_and_preserves_explicit_zero_impact(self):
        for market in ("india", "us"):
            with self.subTest(market=market):
                state = self.state(market)
                packets = {key: self.packet(market, key) for key in ("0", "1", "2")}
                digests = {key: key*64 for key in packets}
                cli.save(self.evidence, packets)
                cli.save(self.research, digests)
                submitted = [{**row, "coverage_digest": packets[row["row_id"]]["digest"],
                              "research_digest": digests[row["row_id"]], "likelihood": 1, "impact": 0,
                              "confidence": "medium", "reviewed_channels": ["issuer_ir", "regulators", "independent_news"],
                              "sources": [{"url": "https://example.test/" + row["row_id"],
                                           "published_at": "2026-12-25T00:00:00+00:00"}]}
                             for row in state["claim"]["rows"]]
                submitted[1]["reviewed_channels"] = ["issuer_ir"]
                submitted[1]["sources"][0]["published_at"] = "2026-12-25T01:00:00Z"
                with patch.object(cli, "relay_call") as call:
                    result = cli.review_plan(state, {"rows": submitted[:-1]}, self.evidence, self.research, self.review)
                    call.assert_not_called()
                checks = json.loads(self.review.read_text())
                self.assertEqual(checks["0"]["gaps"], [])
                self.assertTrue(any("timestamp" in gap for gap in checks["1"]["gaps"]))
                self.assertTrue(any("independent_news" in gap for gap in checks["1"]["gaps"]))
                self.assertTrue(checks["2"]["gaps"])
                self.assertEqual(result["held_with_diagnostic_gaps"], 2)
                self.assertNotIn("fixture", json.dumps(result))


    def test_recover_requires_exact_parent_digest_and_is_resumable(self):
        for market in ("india", "us"):
            self.evidence.unlink(missing_ok=True)
            state = self.state(market, 2)
            value = {"indices": [{"channel": "NSE" if market == "india" else "SEC EDGAR", "complete": False, "reason": "Request timed out"}]}
            value["digest"] = cli.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
            cli.save(self.evidence, {"1": value})
            improved = {"indices": [{"channel": value["indices"][0]["channel"], "complete": True, "documents_complete": True}],
                        "recovered_from_digest": value["digest"]}
            improved["digest"] = cli.sha256(json.dumps(improved, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
            with patch.object(cli, "relay_call", return_value={"request_id": str(REQUEST), "evidence": {"1": improved}}) as calls:
                self.assertEqual(cli.recover(REQUEST, 1, state, self.evidence, held_only=True)["recovery_receipts"], 1)
                self.assertEqual(calls.call_args.kwargs["body"]["recover_rows"], ["1"])
                self.assertEqual(cli.recover(REQUEST, 1, state, self.evidence)["checked_rows"], 0)
                self.assertEqual(calls.call_count, 1)
            self.assertEqual(json.loads(self.evidence.read_text())["1"], improved)

    def test_actual_review_receipt_gaps_distinct_from_declaration(self):
        state = self.state("us", 1)
        row = state["claim"]["rows"][0]
        packet = self.packet("us", "0")
        cli.save(self.evidence, {"0": packet})
        review_file = self.dir / "review-receipts.json"
        with patch.object(cli, "relay_call", return_value={"request_id": str(REQUEST), "research_digests": {"0": "a"*64}, "review_channels": {"0": ["issuer_ir"]}}):
            cli.checkpoint(REQUEST, 1, state, [{**row, "sources": []}], self.research, review_file)
        submitted = {**row, "coverage_digest": packet["digest"], "research_digest": "a"*64,
                     "reviewed_channels": ["issuer_ir", "regulators", "independent_news"], "likelihood": 1, "impact": 0,
                     "confidence": "medium", "sources": [{"url": "https://example.test/0", "published_at": "2026-12-25T00:00:00Z"}]}
        cli.review_plan(state, {"rows": [submitted]}, self.evidence, self.research, self.review, review_file)
        gaps = json.loads(self.review.read_text())["0"]["gaps"]
        self.assertTrue(any("Native review receipt incomplete" in gap and "independent_news" in gap for gap in gaps))


    def test_resume_private_exact_server_packets_on_new_attempt(self):
        state = self.state("us", 2)
        state["claim"]["checkpointed_rows"] = ["1"]
        row = state["claim"]["rows"][1]
        evidence = self.packet("us", "1")
        native = {"listing": row["listing"], "identity": row["identity"], "sources": [], "reviews": [{"channel": "issuer_ir", "coverage_recorded": True}]}
        native["digest"] = cli.sha256(json.dumps(native, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        review_file, source_file = self.dir / "receipts.json", self.dir / "sources.json"
        with patch.object(cli, "relay_call", return_value={"request_id": str(REQUEST), "evidence_packet": {"1": evidence}, "research_packet": {"1": native}}) as calls:
            summary=cli.resume(REQUEST, 2, state, self.evidence, self.research, review_file, source_file, held_only=True)
            self.assertEqual(summary["resumed_rows"], 1)
            self.assertEqual(calls.call_args.kwargs["body"]["resume_rows"], ["1"])
        self.assertEqual(json.loads(self.evidence.read_text())["1"], evidence)
        self.assertEqual(json.loads(self.research.read_text())["1"], native["digest"])
        self.assertEqual(json.loads(source_file.read_text())["1"], native)
        self.assertEqual(json.loads(review_file.read_text())["1"]["channels"], ["issuer_ir"])


class IdentityDiagnosticsTest(unittest.IsolatedAsyncioTestCase):
    async def test_saved_partial_identity_and_distinct_unqualified_reasons(self):
        from app.domains.portfolio_events import native_threat_collection as collector
        directory = {"fields": ["cik", "ticker", "exchange"], "data": [
            [123, "ABC", "Nasdaq"], [456, "BAD", "NYSE"], [789, "NET", "Nasdaq"],
            [111, "AMB", "Nasdaq"], [112, "AMB", "NYSE"]]}
        async def fake(_client, url):
            if url == collector.SEC_DIRECTORY:
                return directory, "a"*64
            if url.endswith("0000000123.json"):
                return {"cik":123, "tickers":["ABC"], "exchanges":["Nasdaq"]}, "b"*64
            if url.endswith("0000000456.json"):
                return {"cik":456, "tickers":["BAD"], "exchanges":["Nasdaq"]}, "c"*64
            raise httpx.HTTPStatusError("synthetic denied", request=httpx.Request("GET",url),
                                       response=httpx.Response(403))
        diagnostics = {}
        with patch.object(collector.httpx, "AsyncClient", return_value=AsyncMock()), patch.object(collector, "get_index", side_effect=fake) as calls:
            rows = await collector.sec_identity_rows([("US","ABC"),("NYSE","BAD"),("US","AMB"),
                                                       ("US","NET"),("US","MISSING")], diagnostics=diagnostics)
        self.assertEqual([row["identity"]["instrument"] for row in rows], ["NASDAQ:ABC"])
        self.assertIn("verified", diagnostics[("US","ABC")])
        self.assertIn("did not match", diagnostics[("NYSE","BAD")])
        self.assertIn("HTTP 403", diagnostics[("US","NET")])
        self.assertIn("no unique exact", diagnostics[("US","AMB")])
        self.assertIn("no unique exact", diagnostics[("US","MISSING")])
        self.assertEqual(calls.call_count, 4)


if __name__ == "__main__":
    unittest.main()
