import unittest
from unittest.mock import patch
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from app.core.deployment_bridge import deployment_bridge, bridge_http_allowed, DeploymentBridgeMiddleware


class DeploymentBridgeTests(unittest.TestCase):
    def test_bridge_requires_explicit_recovery(self):
        with patch.dict("os.environ", {"CREDX_DEPLOYMENT_BRIDGE": "1", "CREDX_RECOVERY_MODE": "0"}):
            with self.assertRaises(RuntimeError):
                deployment_bridge()
        with patch.dict("os.environ", {"CREDX_DEPLOYMENT_BRIDGE": "1", "CREDX_RECOVERY_MODE": "1"}):
            self.assertTrue(deployment_bridge())
        with patch.dict("os.environ", {"CREDX_DEPLOYMENT_BRIDGE": "typo", "CREDX_RECOVERY_MODE": "1"}):
            with self.assertRaises(RuntimeError):
                deployment_bridge()

    def test_basket_reads_allowed_but_new_runs_and_writes_blocked(self):
        for market in ("india", "indmoney_us"):
            with self.subTest(market=market):
                base = f"/runs/scorecards/{market}"
                self.assertTrue(bridge_http_allowed("GET", f"{base}/board"))
                self.assertTrue(bridge_http_allowed("POST", f"{base}/finals/42/profile-preview"))
                self.assertTrue(bridge_http_allowed("POST", f"{base}/buy-history/read"))
                self.assertFalse(bridge_http_allowed("POST", f"{base}/revisions"))
                self.assertFalse(bridge_http_allowed("POST", f"{base}/workflows/42/degraded-merge"))
                self.assertFalse(bridge_http_allowed("POST", f"{base}/buy-history/import"))
                self.assertFalse(bridge_http_allowed("PUT", f"{base}/anti-churning/risk"))
                self.assertFalse(bridge_http_allowed("POST", "/zerodha/orders"))

    def test_retry_without_mutation(self):
        calls = []
        async def handler(request):
            calls.append(request.method)
            return PlainTextResponse("ok")
        app = Starlette(routes=[Route("/{path:path}", handler, methods=["GET", "POST"])])
        app.add_middleware(DeploymentBridgeMiddleware)
        client = TestClient(app)
        with patch.dict("os.environ", {"CREDX_DEPLOYMENT_BRIDGE": "1", "CREDX_RECOVERY_MODE": "1"}):
            self.assertEqual(client.get("/health/ready").status_code, 200)
            self.assertEqual(client.post("/auth/refresh").status_code, 200)
            rejected = client.post("/zerodha/orders")
            self.assertEqual(rejected.status_code, 503)
            self.assertEqual(rejected.headers["Retry-After"], "5")
            self.assertEqual(rejected.json()["code"], "DEPLOYMENT_HANDOFF")
            self.assertEqual(calls, ["GET", "POST"])
        with patch.dict("os.environ", {"CREDX_DEPLOYMENT_BRIDGE": "0"}):
            self.assertEqual(client.post("/zerodha/orders").status_code, 200)


if __name__ == "__main__":
    unittest.main()
