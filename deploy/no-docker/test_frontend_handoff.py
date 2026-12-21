import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

spec = importlib.util.spec_from_file_location("frontend_handoff", Path(__file__).with_name("frontend-handoff.py"))
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)
CONFIG = "upstream investor_frontend {\n    server 127.0.0.1:3000;\n    keepalive 16;\n}\nupstream investor_backend { server 127.0.0.1:8000; }\n"


class FrontendHandoffTest(unittest.TestCase):
    def test_failed_idle_transient_is_reset_and_collected_before_reuse(self):
        stale = dict(LoadState="loaded", ActiveState="failed", Transient="yes",
                     MainPID="0", ControlPID="0", Job="0")
        with patch.object(handoff, "idle") as idle, patch.object(
            handoff, "bridge_unit_state", side_effect=[stale, None]
        ), patch.object(handoff, "run") as execute:
            handoff.collect_stale_bridge()
        execute.assert_called_once_with("systemctl", "reset-failed", handoff.UNIT)
        self.assertEqual(idle.call_count, 2)

    def test_no_prior_unit_does_not_mutate_systemd(self):
        with patch.object(handoff, "idle"), patch.object(
            handoff, "bridge_unit_state", return_value=None
        ), patch.object(handoff, "run") as execute:
            handoff.collect_stale_bridge()
        execute.assert_not_called()

    def test_collection_refuses_unknown_running_or_pending_units(self):
        base = dict(LoadState="loaded", ActiveState="failed", Transient="yes",
                    MainPID="0", ControlPID="0", Job="0")
        for unsafe in (
            {"LoadState": "error"}, {"Transient": "no"}, {"ActiveState": "active"},
            {"ActiveState": "activating"}, {"MainPID": "42"}, {"ControlPID": "42"},
            {"Job": "123"},
        ):
            with self.subTest(unsafe=unsafe), patch.object(handoff, "idle"), patch.object(
                handoff, "bridge_unit_state", return_value={**base, **unsafe}
            ), patch.object(handoff, "run") as execute:
                with self.assertRaisesRegex(RuntimeError, "not verified idle"):
                    handoff.collect_stale_bridge()
                execute.assert_not_called()

    def test_outstanding_receipt_or_listener_blocks_before_unit_reset(self):
        with patch.object(handoff, "idle", side_effect=RuntimeError("bridge outstanding")), patch.object(
            handoff, "bridge_unit_state"
        ) as identity, patch.object(handoff, "run") as execute:
            with self.assertRaisesRegex(RuntimeError, "bridge outstanding"):
                handoff.collect_stale_bridge()
            identity.assert_not_called()
            execute.assert_not_called()

    def test_inactive_transient_waits_without_reset_and_fails_closed(self):
        stale = dict(LoadState="loaded", ActiveState="inactive", Transient="yes",
                     MainPID="0", ControlPID="0", Job="")
        with patch.object(handoff, "idle"), patch.object(
            handoff, "bridge_unit_state", return_value=stale
        ), patch.object(handoff, "run") as execute, patch.object(
            handoff, "wait_until", side_effect=RuntimeError("not collected")
        ):
            with self.assertRaisesRegex(RuntimeError, "not collected"):
                handoff.collect_stale_bridge()
            execute.assert_not_called()

    def test_unit_state_parser_requires_complete_verified_properties(self):
        for result, expected in (
            (subprocess.CompletedProcess([], 1, "LoadState=not-found\n", ""), None),
            (subprocess.CompletedProcess([], 0, "LoadState=loaded\nActiveState=failed\n", ""), RuntimeError),
            (subprocess.CompletedProcess([], 1, "", "bus unavailable"), RuntimeError),
        ):
            with patch.object(handoff.subprocess, "run", return_value=result):
                if expected is None:
                    self.assertIsNone(handoff.bridge_unit_state())
                else:
                    with self.assertRaises(expected):
                        handoff.bridge_unit_state()

    def test_new_bridge_requests_systemd_gc(self):
        script = Path(handoff.__file__).read_text()
        self.assertIn('run("systemd-run", "--collect", "--unit", UNIT', script)
        self.assertLess(script.index("    collect_stale_bridge()"), script.index("    STATE.mkdir"))

    def test_only_exact_frontend_upstream_is_changed(self):
        revised = handoff.replace_upstream(CONFIG, 3000, 3001)
        self.assertIn("127.0.0.1:8000", revised)
        self.assertEqual(handoff.replace_upstream(revised, 3001, 3000), CONFIG)
        for invalid in (CONFIG + CONFIG, CONFIG.replace("3000", "9000"), CONFIG.replace("keepalive 16", "keepalive 32")):
            with self.assertRaises(RuntimeError):
                handoff.replace_upstream(invalid, 3000, 3001)

    def test_failed_validation_restores_config_before_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nginx.conf"
            path.write_text(CONFIG)
            with patch.object(handoff, "workers", return_value={123}), patch.object(handoff, "run", side_effect=RuntimeError("bad config")) as execute:
                with self.assertRaises(RuntimeError):
                    handoff.route(path, 3000, 3001)
                self.assertEqual(path.read_text(), CONFIG)
                execute.assert_called_once_with("nginx", "-t")

    def test_graceful_reload_drains_prior_workers_before_return(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nginx.conf"
            path.write_text(CONFIG)
            with patch.object(handoff, "workers", return_value={123}), patch.object(handoff, "run") as execute, patch.object(handoff, "drain") as drain:
                handoff.route(path, 3000, 3001)
                self.assertEqual(path.read_text(), handoff.replace_upstream(CONFIG, 3000, 3001))
                self.assertEqual([c.args for c in execute.call_args_list], [("nginx", "-t"), ("systemctl", "reload", "nginx")])
                drain.assert_called_once_with({123})

    def test_canonical_switch_requires_exact_healthy_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            with patch.object(handoff, "STATE", state), patch.object(handoff, "load_state", return_value={"config": "/etc/nginx/test", "sha": "a" * 40}), patch.object(handoff, "healthy", return_value=False), patch.object(handoff, "route") as route:
                with self.assertRaises(RuntimeError):
                    handoff.canonical("b" * 40)
                route.assert_not_called()

    def test_failed_drain_does_not_restore_file_or_stop_bridge(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nginx.conf"
            path.write_text(CONFIG)
            with patch.object(handoff, "workers", return_value={123}), patch.object(handoff, "run") as execute, patch.object(handoff, "drain", side_effect=RuntimeError("still serving")):
                with self.assertRaises(RuntimeError):
                    handoff.route(path, 3000, 3001)
                self.assertIn("127.0.0.1:3001", path.read_text())
                self.assertEqual([c.args for c in execute.call_args_list], [("nginx", "-t"), ("systemctl", "reload", "nginx")])


if __name__ == "__main__":
    unittest.main()
