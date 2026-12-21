import copy
import datetime
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PARSER_PATH = ROOT / "scripts" / "ssm-host-diagnostics.py"
spec = importlib.util.spec_from_file_location("ssm_host_diagnostics", PARSER_PATH)
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)
TEMPLATE = (ROOT / "deploy/no-docker/credx-ssm-deploy.yml").read_text()
DOC = TEMPLATE.split("  ReadHostDiagnostics:\n", 1)[1].split("\n  DeployRelease:", 1)[0]
COLLECTOR_CODE = textwrap.dedent(DOC.split("# BEGIN CREDX_FIXED_DIAGNOSTIC\n", 1)[1]
                                 .split("                  # END CREDX_FIXED_DIAGNOSTIC", 1)[0])
COLLECTOR_CODE = COLLECTOR_CODE.rsplit('print("CREDX_HOST_DIAGNOSTICS "', 1)[0]
collector = {}
exec(compile(COLLECTOR_CODE, "<fixed diagnostic collector>", "exec"), collector)
NOW = datetime.datetime(2026, 12, 21, 18, 0, 0, tzinfo=datetime.timezone.utc)


def receipt():
    units = {
        unit: dict(LoadState="loaded", ActiveState="active", SubState="running", Result="success",
                   ExecMainCode=0, ExecMainStatus=0, MainPID=123, observed=True)
        for unit in parser.UNITS
    }
    data = {"schema": 1, "observed_at": NOW.isoformat(timespec="seconds"),
            "units": units, "checkout_sha": "a" * 40, "journal": {"observed": True, "categories": []}}
    for key in parser.PROBES:
        data[key] = dict(http_status=200, gateway_slot=None, build_sha=None)
    data["gateway"]["gateway_slot"] = "canonical"
    data["frontend"]["build_sha"] = "b" * 40
    return data


def encode(data):
    return parser.PREFIX + json.dumps(data, sort_keys=True) + "\n"


class ReceiptTests(unittest.TestCase):
    def test_ssm_transport_preserves_exact_stdout_including_existing_newline(self):
        # Exercise the actual transport and CLI, not a reimplementation of jq.
        # AWS SSM's StandardOutputContent already contains a terminal newline.
        data = receipt()
        data["observed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        stdout = encode(data)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            aws = root / "aws"
            aws.write_text("#!/usr/bin/env python3\n"
                           "import json, os, sys\n"
                           "if sys.argv[2] == 'send-command':\n"
                           " print('01234567-89ab-cdef-0123-456789abcdef')\n"
                           "elif sys.argv[2] == 'get-command-invocation':\n"
                           " print(json.dumps({'Status':'Success','StandardOutputContent':os.environ['FIXTURE_STDOUT']}))\n"
                           "else: raise SystemExit(2)\n")
            aws.chmod(0o700)
            env = {**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                   'RUNNER_TEMP': str(root), 'FIXTURE_STDOUT': stdout}
            invocation = subprocess.run(
                ['bash', str(ROOT / 'scripts/wait-for-ssm-command.sh'),
                 'CredXReadHostDiagnostics', 'i-' + '1' * 17, '{}', '90'],
                env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(invocation.returncode, 0, invocation.stderr)
            saved = (root / 'ssm-output').read_bytes()
            self.assertEqual(saved, stdout.encode())
            validated = subprocess.run([sys.executable, str(PARSER_PATH)], input=saved,
                                       capture_output=True, timeout=5)
            self.assertEqual(validated.returncode, 0, validated.stdout.decode())
            self.assertIn(b'CREDX_CANONICAL_PATH_OBSERVED yes', validated.stdout)

    def test_canonical_and_bridge_distinction(self):
        data = receipt()
        self.assertTrue(parser.canonical_path_observed(parser.read_receipt(encode(data), NOW)))
        data["gateway"]["gateway_slot"] = "bridge"
        data["canonical"]["http_status"] = None
        self.assertFalse(parser.canonical_path_observed(parser.read_receipt(encode(data), NOW)))

    def test_healthy_gateway_alone_not_canonical(self):
        data = receipt()
        data["units"][parser.UNITS[0]]["observed"] = False
        self.assertFalse(parser.canonical_path_observed(parser.read_receipt(encode(data), NOW)))
        data["units"][parser.UNITS[0]]["observed"] = True
        data["units"][parser.UNITS[1]]["MainPID"] = 0
        self.assertFalse(parser.canonical_path_observed(parser.read_receipt(encode(data), NOW)))

    def test_transport_and_expected_fields_are_not_fabricated(self):
        data = receipt()
        data["checkout_sha"] = None
        data["frontend"]["http_status"] = None
        data["frontend"]["build_sha"] = None
        data["journal"] = {"observed": False, "categories": []}
        self.assertEqual(parser.read_receipt(encode(data), NOW), data)
        self.assertFalse(parser.canonical_path_observed(data))

    def test_rejects_arbitrary_text_missing_fields_wrong_type_and_future_receipts(self):
        for modify in (
            lambda x: x.update(secret="fixture-secret"),
            lambda x: x["units"][parser.UNITS[0]].update(Result="fixture-secret"),
            lambda x: x["units"][parser.UNITS[0]].update(MainPID=True),
            lambda x: x["units"][parser.UNITS[0]].pop("observed"),
            lambda x: x["canonical"].update(gateway_slot="bridge"),
            lambda x: x["frontend"].update(http_status=503),
            lambda x: x["journal"].update(categories=["fixture-secret"]),
            lambda x: x["journal"].update(observed=False, categories=["import_failure"]),
            lambda x: x.update(observed_at="2026-12-21T18:05:00+00:00"),
            lambda x: x.update(observed_at="2026-12-21T17:00:00+00:00"),
        ):
            with self.subTest(modify=modify):
                data = receipt()
                modify(data)
                with self.assertRaises(ValueError):
                    parser.read_receipt(encode(data), NOW)
        with self.assertRaises(ValueError):
            parser.read_receipt(encode(receipt()) + "extra raw host output", NOW)

    def test_cli_never_prints_arbitrary_host_text(self):
        data = receipt()
        data["journal"]["categories"] = ["fixture-secret-must-not-leak"]
        r = subprocess.run([sys.executable, str(PARSER_PATH)], input=encode(data),
                           text=True, capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("fixture-secret", r.stdout + r.stderr)
        self.assertIn("unavailable", r.stdout)


class FixedDocumentTests(unittest.TestCase):
    def test_document_has_no_input_commands_and_iam_is_target_scoped(self):
        self.assertIn("Name: CredXReadHostDiagnostics", DOC)
        self.assertNotIn("parameters:", DOC)
        self.assertNotIn("{{", DOC)
        self.assertIn("timeoutSeconds: '60'", DOC)
        self.assertIn("document/${ReadHostDiagnostics}", TEMPLATE)
        self.assertIn("instance/${ProductionInstance}", TEMPLATE)
        self.assertNotIn("AWS-RunShellScript", TEMPLATE)
        for prohibited in ("systemctl start", "systemctl stop", "systemctl restart", "git fetch", "shell=True", "/etc/investor/backend.env", "os.environ", "sudo "):
            self.assertNotIn(prohibited, DOC)

    def test_collector_and_parser_schema_agree(self):
        self.assertEqual(collector["UNITS"], parser.UNITS)
        self.assertEqual(collector["ENUMS"], parser.ENUMS)
        self.assertEqual(collector["INTEGER_FIELDS"], parser.INTEGER_FIELDS)
        self.assertEqual(set(collector["JOURNAL_PATTERNS"]), parser.CATEGORIES)

    def test_journal_only_returns_fixed_categories(self):
        result = subprocess.CompletedProcess([], 0, "ModuleNotFoundError fixture-secret\nTraceback (most recent call last)\n", "")
        with patch.dict(collector, {"command": lambda *args, **kwargs: result}):
            data = collector["journal_categories"]()
        self.assertEqual(data, {"observed": True, "categories": ["import_failure", "traceback_present"]})
        self.assertNotIn("fixture-secret", json.dumps(data))

    def test_service_only_returns_allowlisted_properties(self):
        raw = "LoadState=loaded\nActiveState=failed\nSubState=failed\nResult=fixture-secret\nMainPID=0\nExecMainStatus=1\nExecMainCode=1\nEnvironment=fixture-secret\n"
        result = subprocess.CompletedProcess([], 0, raw, "")
        with patch.dict(collector, {"command": lambda *args, **kwargs: result}):
            data = collector["unit_status"](parser.UNITS[0])
        self.assertEqual(data["ActiveState"], "failed")
        self.assertEqual(data["ExecMainStatus"], 1)
        self.assertIsNone(data["Result"])
        self.assertNotIn("fixture-secret", json.dumps(data))

    def test_loopback_probe_does_not_follow_redirect_or_return_response_body(self):
        class Response:
            status = 302
            def getheader(self, name):
                return "fixture-secret"
            def read(self, count):
                raise AssertionError("must not read redirect body")
        class Connection:
            def __init__(self, host, port, timeout):
                self.host, self.port, self.timeout = host, port, timeout
                self.assertions = (host, port, timeout)
                if self.assertions != ("127.0.0.1", 8010, 3):
                    raise AssertionError(self.assertions)
            def request(self, method, path, headers):
                if method != "GET" or path != "/health/ready":
                    raise AssertionError("unexpected request")
            def getresponse(self):
                return Response()
            def close(self):
                pass
        with patch.object(collector["http"].client, "HTTPConnection", Connection):
            data = collector["probe"](8010, "/health/ready")
        self.assertEqual(data, {"http_status": 302, "gateway_slot": None, "build_sha": None})


if __name__ == "__main__":
    unittest.main()
