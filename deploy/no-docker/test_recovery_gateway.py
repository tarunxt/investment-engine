"""Transaction tests with fake Nginx/systemd and temporary managed files."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("gateway", Path(__file__).with_name("recovery-gateway.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for k, path in {
            "GATEWAY": self.root / "nginx.conf",
            "ENV": self.root / "env",
            "DROPIN": self.root / "dropin",
            "DROPIN_CONTENT": "[Service]\nEnvironmentFile=fixture\n",
        }.items():
            patcher = patch.object(g, k, path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_private_gateway_no_nonidempotent_retry(self):
        for target, port in g.PORTS.items():
            config = g.render(target)
            self.assertIn("listen 127.0.0.1:8010;", config)
            self.assertNotIn("listen 8010;", config)
            self.assertIn(f"proxy_pass http://127.0.0.1:{port};", config)
            self.assertIn("proxy_next_upstream off;", config)
            self.assertIn(f"X-CredX-Gateway-Slot {target}", config)

    def test_bootstrap_preserves_unmanaged_config(self):
        g.GATEWAY.write_text("unrelated")
        with patch.object(g, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "Unexpected existing configuration"):
                g.bootstrap()
        command.assert_not_called()
        self.assertEqual(g.GATEWAY.read_text(), "unrelated")

    def test_bootstrap_failed_nginx_reload_restores_original(self):
        call_count = 0
        def cmd(*args, **kwargs):
            nonlocal call_count
            if args == ("systemctl", "reload", "nginx"):
                call_count += 1
                if call_count == 1:
                    raise RuntimeError("injected reload failure")
        with patch.object(g, "command", side_effect=cmd), patch.object(g, "wait_for"):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                g.bootstrap()
        self.assertFalse(g.GATEWAY.exists())
        self.assertFalse(g.ENV.exists())
        self.assertFalse(g.DROPIN.exists())
        self.assertEqual(call_count, 2)

    def test_bootstrap_success_and_idempotency(self):
        with patch.object(g, "command") as command, patch.object(g, "wait_for"):
            g.bootstrap()
            self.assertEqual(g.GATEWAY.read_text(), g.render("canonical"))
            self.assertEqual(g.ENV.read_text(), g.ENV_CONTENT)
            self.assertEqual(g.DROPIN.read_text(), g.DROPIN_CONTENT)
            count = command.call_count
            g.bootstrap()
            self.assertEqual(count, command.call_count)

    def test_candidate_readiness_precedes_config_switch(self):
        g.GATEWAY.write_text(g.render("canonical"))
        stages = []
        def ready(url, slot=None, **kwargs):
            stages.append((url, g.GATEWAY.read_text()))
        with patch.object(g, "wait_for", side_effect=ready), patch.object(g, "command"):
            g.switch("bridge")
        self.assertIn(":8001/health/ready", stages[0][0])
        self.assertEqual(stages[0][1], g.render("canonical"))
        self.assertEqual(stages[1][1], g.render("bridge"))

    def test_failed_candidate_leaves_primary(self):
        g.GATEWAY.write_text(g.render("canonical"))
        with patch.object(g, "wait_for", side_effect=RuntimeError("not ready")), patch.object(g, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                g.switch("bridge")
        command.assert_not_called()
        self.assertEqual(g.GATEWAY.read_text(), g.render("canonical"))

    def test_failed_route_probe_restores_primary(self):
        g.GATEWAY.write_text(g.render("canonical"))
        with patch.object(g, "wait_for", side_effect=[None, RuntimeError("probe failed")]), patch.object(g, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                g.switch("bridge")
        self.assertEqual(g.GATEWAY.read_text(), g.render("canonical"))
        self.assertEqual(command.call_count, 4)

    def test_cannot_delete_serving_bridge(self):
        g.GATEWAY.write_text(g.render("bridge"))
        with patch.object(g, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "Unexpected existing configuration"):
                g.stop(self.root)
        command.assert_not_called()

    def retained_bridge_fixture(self):
        g.GATEWAY.write_text(g.render("bridge"))
        g.bridge_root(self.root).mkdir()

    def test_retained_bridge_recovery_checks_auth_before_switch_and_stop(self):
        self.retained_bridge_fixture()
        events = []
        from types import SimpleNamespace
        with patch.object(g, "command", return_value=SimpleNamespace(returncode=0)), \
             patch.object(g, "wait_for", side_effect=lambda *a, **k: events.append("ready")), \
             patch.object(g, "probe", side_effect=lambda *a, **k: events.append("probe") or True), \
             patch.object(g, "switch", side_effect=lambda slot: events.append("switch-" + slot)), \
             patch.object(g, "verify_topology", side_effect=lambda: events.append("topology")), \
             patch.object(g, "stop", side_effect=lambda root: events.append("stop")):
            g.recover_retained(self.root)
        self.assertLess(events.index("probe"), events.index("switch-canonical"))
        self.assertLess(events.index("switch-canonical"), events.index("topology"))
        self.assertEqual(events[-1], "stop")

    def test_retained_bridge_bad_canonical_auth_never_switches_or_stops(self):
        self.retained_bridge_fixture()
        from types import SimpleNamespace
        with patch.object(g, "command", return_value=SimpleNamespace(returncode=0)), \
             patch.object(g, "wait_for"), patch.object(g, "probe", return_value=False), \
             patch.object(g, "switch") as switch, patch.object(g, "stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "did not reach authentication"):
                g.recover_retained(self.root)
        switch.assert_not_called()
        stop.assert_not_called()

    def test_retained_bridge_failed_topology_reverts_to_serving_bridge(self):
        self.retained_bridge_fixture()
        from types import SimpleNamespace
        with patch.object(g, "command", return_value=SimpleNamespace(returncode=0)), \
             patch.object(g, "wait_for"), patch.object(g, "probe", return_value=True), \
             patch.object(g, "switch") as switch, patch.object(g, "stop") as stop, \
             patch.object(g, "verify_topology", side_effect=RuntimeError("bad topology")):
            with self.assertRaisesRegex(RuntimeError, "bad topology"):
                g.recover_retained(self.root)
        self.assertEqual([item.args for item in switch.call_args_list], [("canonical",), ("bridge",)])
        stop.assert_not_called()

    def test_retained_bridge_drain_failure_is_not_ignored(self):
        self.retained_bridge_fixture()
        from types import SimpleNamespace
        with patch.object(g, "command", return_value=SimpleNamespace(returncode=0)), \
             patch.object(g, "wait_for"), patch.object(g, "probe", return_value=True), \
             patch.object(g, "switch"), patch.object(g, "verify_topology"), \
             patch.object(g, "stop", side_effect=RuntimeError("connections did not drain")):
            with self.assertRaisesRegex(RuntimeError, "connections did not drain"):
                g.recover_retained(self.root)
        self.assertTrue(g.bridge_root(self.root).is_dir())

if __name__ == "__main__":
    unittest.main()
