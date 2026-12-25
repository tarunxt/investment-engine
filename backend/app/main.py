
from app.core.recovery import RecoveryMiddleware
from app.core.deployment_bridge import deployment_bridge, DeploymentBridgeMiddleware
from app.domains.jobs.resource_body import ResourceBodyMiddleware

from app.core.recovery import recovery_mode
import json
import time
from contextlib import asynccontextmanager, suppress
import asyncio
from os import getenv
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.core.request_timing import (
    add_serialization_duration,
    begin_request_timing,
    current_request_timing,
    end_request_timing,
)
from app.core.seed import seed_system_prompts
from app.domains.ai_providers.router import router as providers_router
from app.domains.api_usage.router import router as api_usage_router
from app.domains.auth.router import router as auth_router
from app.domains.auth.sidebar_visibility import router as sidebar_visibility_router
from app.domains.sports_rankings.router import router as sports_rankings_router
from app.domains.bullpen_run_audit.router import router as bullpen_run_audit_router
from app.domains.bullpen008.router import router as bullpen008_router
from app.domains.bullpen_trade_analysis.router import (
    router as bullpen_trade_analysis_router,
)
from app.domains.cost_drivers.router import router as cost_drivers_router
from app.domains.dashboard.router import router as dashboard_router
from app.domains.google_sheets.router import router as google_sheets_router
from app.domains.portfolio_events.risk_router import router as portfolio_risk_router
from app.domains.portfolio_events.native_threat_router import router as native_threat_router
from app.domains.indmoney_us.events_router import router as indmoney_us_events_router
from app.domains.indmoney_us.router import router as indmoney_us_router
from app.domains.indmoney_us.threats_router import router as indmoney_us_threats_router
from app.domains.health.router import router as health_router
from app.domains.jobs.router import router as jobs_router
from app.domains.mails.router import router as mails_router
from app.domains.jobs.ws_router import router as jobs_ws_router
from app.domains.polymarket.router import router as polymarket_router
from app.domains.polymarket.runtime_broker import (
    close_bullpen_runtime_broker,
    get_bullpen_runtime_broker,
)
from app.domains.polymarket.runtime_positions_refresh import (
    install_bullpen_ui_positions_refresh,
)
from app.domains.polymarket.service import polymarket_bot_manager
from app.domains.polymarket_auto_live.router import router as polymarket_auto_live_router
from app.domains.polymarket_auto_live.service import polymarket_auto_live_bot_manager
from app.domains.polymarket_direct.router import router as polymarket_direct_router
from app.domains.polymarket_direct.service import polymarket_direct_bot_manager
from app.domains.prompts.router import router as prompts_router
from app.domains.runs.router import router as runs_router
from app.domains.runs.ws_router import router as runs_ws_router
from app.domains.trading_bots.router import router as trading_bots_router
from app.domains.zerodha.router import router as zerodha_router
from app.domains.zerodha.events_router import router as zerodha_events_router
from app.domains.zerodha.snapshot_updates import router as zerodha_snapshot_updates_router
from app.domains.zerodha.threats_router import router as zerodha_threats_router
from app.infrastructure.database.session import AsyncSessionLocal, async_engine
from app.infrastructure.database.errors import database_is_unavailable
from app.shared.exceptions import AppException

# Ensure all ORM models are registered with the shared metadata.
from app.models import *  # noqa: F401,F403

install_bullpen_ui_positions_refresh()
configure_logging()
logger = get_logger(__name__)


def _build_cors_allowed_origins() -> list[str]:
    """Allow the configured frontend origin plus its apex/www alias."""
    origins = {
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    }

    candidates = (
        settings.frontend_url,
        getenv("NEXT_PUBLIC_FRONTEND_URL"),
        getenv("NEXTAUTH_URL"),
    )

    for candidate in candidates:
        if not candidate:
            continue

        parsed = urlsplit(candidate)
        if not parsed.scheme or not parsed.netloc:
            continue

        host = parsed.hostname
        if not host:
            continue

        port = f":{parsed.port}" if parsed.port else ""
        origins.add(f"{parsed.scheme}://{host}{port}")

        if host in {"localhost", "127.0.0.1"}:
            continue

        if host.startswith("www."):
            alias_host = host.removeprefix("www.")
        else:
            alias_host = f"www.{host}"

        origins.add(f"{parsed.scheme}://{alias_host}{port}")

    return sorted(origins)


cors_allowed_origins = _build_cors_allowed_origins()


@asynccontextmanager
async def lifespan(app: FastAPI):
    recovery_mode()  # Refuse malformed recovery configuration before startup work.
    bridge = deployment_bridge()
    from app.domains.auth.session_startup import require_session_schema
    async with AsyncSessionLocal() as session_schema_db:
        await require_session_schema(session_schema_db)
    logger.info("Starting AI Investment Platform Backend")
    logger.info("Database configured: %s", bool(settings.database_url))
    logger.info("Redis configured: %s", bool(settings.redis_url))
    logger.info("CORS allowed origins: %s", cors_allowed_origins)
    get_bullpen_runtime_broker().validate_startup()
    # Do not terminalize persisted Auto-Live runs during FastAPI startup.
    # Late-acknowledged Celery work may still be queued/reserved while systemd
    # restarts services. The dedicated Auto-Live worker schedules lifecycle-
    # aware recovery after a redelivery/heartbeat grace period instead.
    logger.info(
        "Auto-Live restart recovery is deferred to the dedicated worker grace period."
    )

    if bridge:
        # Route handlers may require these events, but the bridge owns no polling
        # loop, bot manager, scheduler or consumer. Queue-backed writes are gated.
        for wake in ("bottom_review_wake", "screener_wake", "private_bfs_wake",
                     "upstox_screen_wake", "us_bfs_wake"):
            setattr(app.state, wake, asyncio.Event())
        logger.info("Recovery deployment bridge ready; background tasks disabled")
        try:
            yield
        finally:
            await close_bullpen_runtime_broker()
            await async_engine.dispose()
        return

    # Seed default prompts (idempotent — only inserts if missing)
    async with AsyncSessionLocal() as db:
        await seed_system_prompts(db)

    from app.domains.scorecards.technical_queue import serve as serve_technical_evidence
    from app.domains.bottom_fishing.tasks import serve as serve_bottom_fishing
    from app.domains.bottom_fishing.review import serve_reviews
    app.state.bottom_review_wake = asyncio.Event()
    review_worker = asyncio.create_task(serve_reviews(AsyncSessionLocal, app.state.bottom_review_wake))
    from app.domains.bottom_fishing.cloud_screen import serve as serve_cloud_screen
    cloud_scheduler = asyncio.create_task(serve_cloud_screen(AsyncSessionLocal))
    from app.domains.scorecards.screener_runs import serve as serve_screeners
    app.state.screener_wake = asyncio.Event()
    screener_worker = asyncio.create_task(serve_screeners(AsyncSessionLocal, app.state.screener_wake))
    from app.domains.scorecards.us_bottom_screener import serve as serve_us_closing
    us_closing_scheduler = asyncio.create_task(serve_us_closing(AsyncSessionLocal))
    from app.domains.bottom_fishing.bulk_screen import serve as serve_bulk_closing
    bulk_closing_scheduler = asyncio.create_task(serve_bulk_closing(AsyncSessionLocal))
    from app.domains.bottom_fishing.private_screen import serve as serve_private_bfs
    app.state.private_bfs_wake = asyncio.Event()
    private_bfs_scheduler = asyncio.create_task(serve_private_bfs(AsyncSessionLocal, app.state.private_bfs_wake))
    from app.domains.bottom_fishing.upstox_runs import serve as serve_upstox_screen
    app.state.upstox_screen_wake = asyncio.Event()
    upstox_screen_worker = asyncio.create_task(serve_upstox_screen(AsyncSessionLocal, app.state.upstox_screen_wake))
    from app.domains.scorecards.us_bfs import serve as serve_us_bfs
    app.state.us_bfs_wake = asyncio.Event()
    us_bfs_worker = asyncio.create_task(serve_us_bfs(AsyncSessionLocal, app.state.us_bfs_wake))
    paper_scheduler = asyncio.create_task(serve_bottom_fishing(AsyncSessionLocal))
    technical_worker=asyncio.create_task(serve_technical_evidence(AsyncSessionLocal))
    from app.domains.scorecards.bottom_work import serve as serve_bottom_scorecards
    bottom_worker = asyncio.create_task(serve_bottom_scorecards(AsyncSessionLocal))
    try:
        yield
    finally:
        upstox_screen_worker.cancel()
        with suppress(asyncio.CancelledError):
            await upstox_screen_worker
        us_bfs_worker.cancel()
        with suppress(asyncio.CancelledError):
            await us_bfs_worker
        screener_worker.cancel()
        with suppress(asyncio.CancelledError):
            await screener_worker
        us_closing_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await us_closing_scheduler
        bulk_closing_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await bulk_closing_scheduler
        private_bfs_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await private_bfs_scheduler
        review_worker.cancel()
        with suppress(asyncio.CancelledError):
            await review_worker
        cloud_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await cloud_scheduler
        paper_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await paper_scheduler
        bottom_worker.cancel()
        with suppress(asyncio.CancelledError):
            await bottom_worker
        technical_worker.cancel()
        with suppress(asyncio.CancelledError):
            await technical_worker

    await polymarket_bot_manager.shutdown()
    await polymarket_auto_live_bot_manager.shutdown()
    await polymarket_direct_bot_manager.shutdown()
    await close_bullpen_runtime_broker()
    await async_engine.dispose()
    logger.info("Shutdown complete")


class TimedJSONResponse(JSONResponse):
    def render(self, content) -> bytes:
        started_at = time.monotonic()
        try:
            return super().render(content)
        finally:
            add_serialization_duration((time.monotonic() - started_at) * 1000)


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    lifespan=lifespan,
    default_response_class=TimedJSONResponse,
)


# ── Exception handlers ────────────────────────────────────────────────────────

@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    logger.error("Application error [%s]: %s", exc.code, exc.message)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.code, "message": exc.message, "details": exc.details},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    if database_is_unavailable(exc):
        logger.error("Database unavailable", exc_info=exc)
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "3", "Cache-Control": "no-store"},
            content={"error": "DATABASE_UNAVAILABLE", "message": "The service is temporarily unavailable. Please retry shortly."},
        )
    logger.error("Unhandled exception", exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"error": "INTERNAL_SERVER_ERROR", "message": "An unexpected error occurred"},
    )


# ── Middleware ────────────────────────────────────────────────────────────────

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}
PRODUCTION_ENVIRONMENTS = {"production", "prod"}


def _request_is_https(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    return request.url.scheme == "https" or forwarded_proto.split(",", 1)[0].strip() == "https"


def _add_security_headers(request: Request, response):
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)

    if settings.environment.lower() in PRODUCTION_ENVIRONMENTS and _request_is_https(request):
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=63072000; includeSubDomains; preload",
        )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    _add_security_headers(request, response)
    return response


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    corr_id = request.headers.get("X-Correlation-ID", str(uuid4()))
    request.state.correlation_id = corr_id
    start = time.monotonic()
    timing_token = begin_request_timing()
    try:
        response = await call_next(request)
        duration_ms = (time.monotonic() - start) * 1000
        timing = current_request_timing()
        if timing is not None:
            response.headers["Server-Timing"] = ", ".join(
                (
                    f'app;dur={duration_ms:.2f}',
                    f'auth;dur={timing.auth_ms:.2f}',
                    f'db;dur={timing.db_ms:.2f};desc="{timing.db_queries} queries"',
                    f'redis;dur={timing.redis_ms:.2f}',
                    f'external;dur={timing.external_ms:.2f}',
                    f'serialize;dur={timing.serialization_ms:.2f}',
                )
            )
        response.headers["X-Correlation-ID"] = corr_id
        response_bytes = response.headers.get("content-length")
        logger.info(
            "request_performance %s",
            json.dumps(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "correlation_id": corr_id,
                    "total_ms": round(duration_ms, 2),
                    "auth_ms": round(timing.auth_ms, 2) if timing else 0,
                    "db_query_count": timing.db_queries if timing else 0,
                    "db_ms": round(timing.db_ms, 2) if timing else 0,
                    "redis_ms": round(timing.redis_ms, 2) if timing else 0,
                    "external_ms": round(timing.external_ms, 2) if timing else 0,
                    "serialization_ms": (
                        round(timing.serialization_ms, 2) if timing else 0
                    ),
                    "response_bytes": (
                        int(response_bytes)
                        if response_bytes and response_bytes.isdigit()
                        else None
                    ),
                },
                separators=(",", ":"),
            ),
        )
        return response
    finally:
        end_request_timing(timing_token)


app.add_middleware(DeploymentBridgeMiddleware)
app.add_middleware(RecoveryMiddleware)
app.add_middleware(ResourceBodyMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Server-Timing", "X-Correlation-ID", "ETag"],
)


# ── Routers ───────────────────────────────────────────────────────────────────

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(sidebar_visibility_router)
app.include_router(sports_rankings_router)
app.include_router(bullpen_run_audit_router)
app.include_router(bullpen008_router)
app.include_router(bullpen_trade_analysis_router)
app.include_router(cost_drivers_router)
from app.domains.dashboard.preferences import router as dashboard_preferences_router
app.include_router(dashboard_preferences_router)
app.include_router(dashboard_router)
app.include_router(google_sheets_router)
app.include_router(portfolio_risk_router)
app.include_router(native_threat_router)
app.include_router(indmoney_us_events_router)
app.include_router(indmoney_us_router)
app.include_router(indmoney_us_threats_router)
app.include_router(jobs_router)
app.include_router(jobs_ws_router)
app.include_router(mails_router)
app.include_router(polymarket_router)
app.include_router(polymarket_auto_live_router)
app.include_router(polymarket_direct_router)
app.include_router(prompts_router)
app.include_router(providers_router)
app.include_router(api_usage_router)
from app.domains.recommendation_audit.router import router as recommendation_audit_router
app.include_router(recommendation_audit_router)
from app.domains.scorecards.router import router as scorecards_router
from app.domains.scorecards.screener_inputs import router as screener_library_router
from app.domains.scorecards.screener_library import us_router as us_screener_router
from app.domains.scorecards.csv_imports import router as csv_screener_router
from app.domains.scorecards import workflow_screeners  # registers workflow execution routes
from app.domains.bottom_fishing.bulk_screen_routes import router as bulk_screener_router
app.include_router(bulk_screener_router)
app.include_router(screener_library_router)
app.include_router(csv_screener_router)
app.include_router(us_screener_router)
app.include_router(scorecards_router)
from app.domains.swing_playbooks.router import router as swing_playbooks_router
app.include_router(swing_playbooks_router)
from app.domains.scorecards.screener_parameters_routes import router as screener_parameters_router
app.include_router(screener_parameters_router)
from app.domains.bottom_fishing.store import router as bottom_fishing_router
app.include_router(bottom_fishing_router)
from app.domains.bottom_fishing.upstox_routes import router as upstox_screener_router
app.include_router(upstox_screener_router)
from app.domains.bottom_fishing.gpt_output import router as gpt_screener_output_router
app.include_router(gpt_screener_output_router)
from app.domains.bottom_fishing.us_gpt_output import router as us_gpt_screener_output_router
app.include_router(us_gpt_screener_output_router)
from app.domains.scorecards.gpt_csv_output import router as gpt_csv_output_router
app.include_router(gpt_csv_output_router)
from app.domains.scorecards.us_bfs import router as us_bfs_router
app.include_router(us_bfs_router)
app.include_router(runs_router)
app.include_router(runs_ws_router)
app.include_router(trading_bots_router)
app.include_router(zerodha_events_router)
app.include_router(zerodha_router)
app.include_router(zerodha_snapshot_updates_router)
app.include_router(zerodha_threats_router)


@app.get("/")
async def root():
    return {"status": "ok", "app": settings.app_name, "version": settings.version}
