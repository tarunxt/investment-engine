import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("capacity", Path(__file__).with_name("host-capacity-report.py"))
capacity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capacity)


def receipt():
    return {"version": 1, **dict.fromkeys(capacity.KEYS, 10),
            "units": {u: {"state": "active", **dict.fromkeys(capacity.UNIT_KEYS, 1)} for u in capacity.UNITS}}


class HostCapacityReportTests(unittest.TestCase):
    def test_extract_fixed_numeric_and_enum_fields(self):
        report = receipt()
        self.assertEqual(capacity.extract(["secret env data must not appear", capacity.PREFIX + json.dumps(report)]), report)
        self.assertIsNone(capacity.extract([capacity.PREFIX + json.dumps(report)] * 2))
        report["units"]["investor-backend"]["credential"] = "private"
        self.assertIsNone(capacity.extract([capacity.PREFIX + json.dumps(report)]))

    def test_unknown_and_bad_values_not_guessed(self):
        report = receipt()
        report["memory_available_kib"] = None
        self.assertEqual(capacity.validated(report), report)
        report["cpu_count"] = "12"
        self.assertIsNone(capacity.validated(report))
        self.assertIsNone(capacity.extract([capacity.PREFIX + '{"version":1}']))

    def test_topology_does_not_disclose_config_or_other_upstreams(self):
        text = """
        # upstream investor_backend { server 127.0.0.1:1234; }
        upstream investor_backend { server 127.0.0.1:8000; server internal.example:8001 backup; }
        upstream other { server private-host:4000; }
        location / { proxy_pass http://127.0.0.1:8000; proxy_set_header Token confidential; }
        """
        self.assertEqual(capacity.topology(text), (2, 1, 1))
        self.assertEqual(capacity.topology(None), (None, None, None))

    def test_unit_query_redacts_hook_contents_and_unknown_counters(self):
        with patch.object(capacity, "command", return_value="ActiveState=active\nMemoryCurrent=123\nMemoryPeak=[not set]\nTasksCurrent=5\nExecStartPre=private data") as run:
            result = capacity.unit("investor-backend")
        self.assertEqual(result, {"state": "active", "memory_current_bytes": 123,
                                 "memory_peak_bytes": None, "tasks_current": 5, "prestart_present": 1})
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("Environment", run.call_args.args[-1])

    def test_preflight_and_runner_contract(self):
        root = Path(__file__).resolve().parents[2]
        deploy = (root / "deploy/no-docker/production-deploy.sh").read_text()
        self.assertLess(deploy.index("host-capacity-report.py"), deploy.index("sudo systemctl stop investor-backend"))
        self.assertIn('git -C "$APP_ROOT" show "$DEPLOY_COMMIT_SHA:deploy/no-docker/host-capacity-report.py"', deploy)
        workflow = (root / ".github/workflows/deploy.yml").read_text()
        self.assertIn("host-capacity-report.py extract", workflow)
        self.assertIn("runner.temp }}/host-capacity.json", workflow)


if __name__ == "__main__":
    unittest.main()
