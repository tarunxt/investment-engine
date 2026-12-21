import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("ssm_failure", Path(__file__).with_name("ssm-deploy-failure.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class FailureEvidenceTest(unittest.TestCase):
    def test_only_allowlisted_labels(self):
        secret = "PRIVATE_REDACT_ME"
        report = module.report({
            "DocumentName": "CredXDeployRelease", "Status": "Failed", "ResponseCode": 1,
            "StandardOutputContent": "==> Production app root: /" + secret + "\nCREDX_HOST_CAPACITY null\n",
            "StandardErrorContent": "fatal: unable to access https://" + secret + ": Failed to connect to host"
        })
        self.assertEqual(report["last_observed_phase"], "capacity")
        self.assertEqual(report["failure_categories"], ["git_unreachable"])
        self.assertNotIn(secret, json.dumps(report))

    def test_other_document_and_nonfailure_rejected(self):
        for data in (
            {"DocumentName": "AWS-RunShellScript", "Status": "Failed"},
            {"DocumentName": "CredXDeployRelease", "Status": "Success"},
            {"DocumentName": "CredXDeployRelease", "Status": "InProgress"},
        ):
            with self.assertRaises(ValueError):
                module.report(data)

    def test_missing_and_malformed_fields_remain_unknown(self):
        report = module.report({"DocumentName": "CredXDeployRelease", "Status": "Failed",
                                "ResponseCode": "secret", "StandardOutputContent": []})
        self.assertEqual(report["failure_categories"], ["unclassified"])
        self.assertEqual(report["last_observed_phase"], "unavailable")
        self.assertIsNone(report["response_code"])

    def test_frontend_pre_promotion_failure_is_not_fingerprint_failure(self):
        report = module.report({
            "DocumentName": "CredXDeployRelease", "Status": "Failed", "ResponseCode": 1,
            "StandardOutputContent": "CREDX_RECOVERY_GATEWAY canonical ok\n"
            "INVESTOR_DEPLOY_TIMING\tfrontend-service-restart\t3\n"
            "INVESTOR_DEPLOY_TIMING\tPRIVATE_REDACT_ME\t9\n"
            "INVESTOR_DEPLOY_TIMING\tec2-deploy-total\t19\n",
            "StandardErrorContent": "RuntimeError: Insufficient spare memory for verified frontend handoff\n"
        })
        self.assertEqual(report["failure_categories"], ["frontend_handoff_memory"])
        self.assertEqual(report["attempted_timing_phases"], ["frontend-service-restart", "ec2-deploy-total"])
        self.assertEqual(report["frontend_receipts"], [])
        self.assertNotIn("PRIVATE_REDACT_ME", json.dumps(report))

    def test_fingerprint_mismatch_and_receipts_are_redacted(self):
        report = module.report({
            "DocumentName": "CredXDeployRelease", "Status": "Failed",
            "StandardOutputContent": "CREDX_FRONTEND_HANDOFF bridge_ready " + "a" * 40 + "\n"
            "INVESTOR_DEPLOY_TIMING\tfrontend-fingerprint\t42\n",
            "StandardErrorContent": "The active frontend is not serving the expected build: expected=" + "b" * 40 + " actual=" + "a" * 40,
        })
        self.assertEqual(report["failure_categories"], ["frontend_fingerprint_mismatch"])
        self.assertEqual(report["frontend_receipts"], ["bridge_ready"])
        self.assertNotIn("a" * 40, json.dumps(report))
        self.assertNotIn("b" * 40, json.dumps(report))

if __name__ == "__main__":
    unittest.main()
