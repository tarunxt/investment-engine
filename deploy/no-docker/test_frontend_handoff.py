import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("frontend_handoff", Path(__file__).with_name("frontend-handoff.py"))
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)
CONFIG = "upstream investor_frontend {\n    server 127.0.0.1:3000;\n    keepalive 16;\n}\nupstream investor_backend { server 127.0.0.1:8000; }\n"


class FrontendHandoffTest(unittest.TestCase):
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
