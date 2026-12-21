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

if __name__ == "__main__":
    unittest.main()
