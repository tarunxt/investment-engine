"""Recovery-only, temporary dashboard serving process during host promotion.

Never enable this in a normal backend or a worker. It admits authenticated
reads through the existing recovery middleware, and only the auth/preview
POSTs needed to preserve a signed-in read session. Scheduler factories are
not started in this process, and new writes are explicitly retryable.
"""
import os
import re

from starlette.responses import JSONResponse
from app.core.recovery import recovery_mode


def deployment_bridge() -> bool:
    value = os.environ.get("CREDX_DEPLOYMENT_BRIDGE", "0")
    if value not in ("0", "1"):
        raise RuntimeError("Invalid deployment bridge setting")
    if value == "1" and not recovery_mode():
        raise RuntimeError("Deployment bridge requires recovery containment")
    return value == "1"


def bridge_http_allowed(method: str, path: str) -> bool:
    if method in {"GET", "HEAD", "OPTIONS"}:
        return True
    if method != "POST":
        return False
    return path in {
        "/auth/login", "/auth/google", "/auth/refresh", "/auth/refresh-intent",
        "/auth/logout", "/auth/logout-refresh",
    } or bool(re.fullmatch(
        r"/runs/scorecards/(?:india|indmoney_us)/(?:finals/[1-9][0-9]*/profile-preview|buy-history/read)",
        path,
    ))


class DeploymentBridgeMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and deployment_bridge()
                and not bridge_http_allowed(scope["method"], scope["path"])):
            await JSONResponse(
                {"detail": "Production promotion in progress; retry this action after the handoff.",
                 "code": "DEPLOYMENT_HANDOFF"},
                status_code=503, headers={"Retry-After": "5", "Cache-Control": "no-store"},
            )(scope, receive, send)
            return
        await self.app(scope, receive, send)
