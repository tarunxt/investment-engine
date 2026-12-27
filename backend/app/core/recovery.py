"""Explicit, fail-closed application containment for an analysis-only recovery.

This is application policy, not a credential or operating-system permission change.
Only CREDX_RECOVERY_MODE=1 enables it; malformed values refuse startup/execution.
"""
import os
from contextlib import contextmanager
from contextvars import ContextVar
import re
from decimal import Decimal, InvalidOperation

from app.shared.exceptions import AppException
from app.core.protective_mail_approval import mail_test_authorized

ANALYSIS_TASK = "app.domains.jobs.tasks.execute_ai_job"
ZERODHA_SYNC_TASK = "app.domains.zerodha.tasks.sync_portfolio_snapshot_task"
KITE_TRADE_CAPTURE_TASK = "app.domains.zerodha.tasks.capture_kite_trade_history"
TRADE_RECONCILIATION_TASK = "app.domains.portfolio_trades.tasks.reconcile_trade_history"
PAIRWISE_TASK = "app.domains.scorecards.pair_task.advance_pairwise"
THREATS_TASK = "app.domains.scorecards.tasks.process_threat_work"
ANTI_CHURN_RISK_TASK = "app.domains.scorecards.tasks.admit_anti_churning_risk"
TECHNICAL_OUTCOMES_TASK = "app.domains.scorecards.tasks.backfill_technical_outcomes"
PORTFOLIO_RISK_TASK = "app.domains.portfolio_events.risk_tasks.refresh_portfolio_risk"
INDIA_BOTTOM_SCORECARD_TASK = "app.domains.scorecards.tasks.run_india_bottom_scorecard"
US_BOTTOM_SCORECARD_TASK = "app.domains.scorecards.tasks.run_us_bottom_scorecard"
SWING_PLAYBOOKS_TASK = "app.domains.swing_playbooks.tasks.execute_run"
PAPER_TASK = "app.domains.bottom_fishing.tasks.advance_paper"
DISTRIBUTION_TASK = "app.domains.dashboard.tasks.collect_distribution_evidence"
BENCHMARK_TASK = "app.domains.dashboard.tasks.collect_benchmark_history"
LIVE_PERFORMANCE_TASK = "app.domains.dashboard.tasks.collect_live_performance"
PNL_BACKFILL_TASK = "app.domains.dashboard.tasks.backfill_portfolio_pnl"
SCORECARD_WAKEUP_TASK = "app.domains.mails.tasks.deliver_scorecard_wakeup"
NATIVE_THREAT_TASK = "app.domains.portfolio_events.native_threat_tasks.dispatch"
RECOVERY_TASKS = frozenset({
    ANALYSIS_TASK, ZERODHA_SYNC_TASK, PAIRWISE_TASK, THREATS_TASK, ANTI_CHURN_RISK_TASK, INDIA_BOTTOM_SCORECARD_TASK,
    US_BOTTOM_SCORECARD_TASK, PAPER_TASK, DISTRIBUTION_TASK, TECHNICAL_OUTCOMES_TASK, BENCHMARK_TASK,
    SCORECARD_WAKEUP_TASK, SWING_PLAYBOOKS_TASK, PNL_BACKFILL_TASK, LIVE_PERFORMANCE_TASK, PORTFOLIO_RISK_TASK,
    KITE_TRADE_CAPTURE_TASK, TRADE_RECONCILIATION_TASK,
})
AUDIT_TASK = "app.domains.recommendation_audit.tasks.verify_reversal"

ANALYSIS_QUEUE = "credx_recovery_analysis"
TRANSPORT_PREFIX = "credx:recovery:analysis:v1:"


class RecoveryBlocked(AppException):
    def __init__(self, operation="operation"):
        super().__init__(
            message=f"{operation} is unavailable during analysis-only recovery.",
            code="RECOVERY_CONTAINMENT", status_code=503,
        )


def recovery_mode():
    value = os.getenv("CREDX_RECOVERY_MODE", "0")
    if value not in {"0", "1"}:
        raise RecoveryBlocked("Invalid CREDX_RECOVERY_MODE (expected 0 or 1)")
    return value == "1"


# Only authenticated protected-market HTTP handlers enter this scope. It is not
# propagated through the queue, and ordinary financial writes never consult it.
_manual_zerodha_order = ContextVar("manual_zerodha_order", default=False)
MANUAL_ZERODHA_ORDER_PATHS = frozenset({
    "/zerodha/orders/place-protected-market",
    "/zerodha/orders/place-protected-market-sequenced",
})


def manual_zerodha_orders_enabled():
    from app.core.config import settings
    return settings.zerodha_recovery_manual_orders_enabled is True


@contextmanager
def manual_zerodha_order_scope():
    token = _manual_zerodha_order.set(True)
    try:
        yield
    finally:
        _manual_zerodha_order.reset(token)


def require_zerodha_write_allowed(method, path, data=None):
    if not recovery_mode():
        return
    # An explicit route scope is necessary but not sufficient: only protected
    # regular cash-equity orders may cross this exception, never token changes,
    # modifications/cancellations, derivatives, leverage or unprotected orders.
    order = data or {}
    try:
        protection = Decimal(str(order.get("market_protection", "0")))
        protected = protection.is_finite() and (protection == -1 or 0 < protection <= 100)
    except InvalidOperation:
        protected = False
    if (manual_zerodha_orders_enabled() and _manual_zerodha_order.get()
            and method == "POST" and path == "/orders/regular"
            and order.get("order_type") == "MARKET" and protected
            and order.get("product") == "CNC"
            and order.get("exchange") in {"NSE", "BSE"}
            and order.get("transaction_type") in {"BUY", "SELL"}):
        return
    require_financial_writes_allowed()


def require_financial_writes_allowed():
    if recovery_mode():
        raise RecoveryBlocked("Financial submission")


def require_bullpen_command_allowed(args):
    # No authenticated CLI is needed for INDmoney analysis. Block ALL commands,
    # including unknown verbs and implicit auth refresh, before any subprocess.
    if recovery_mode():
        raise RecoveryBlocked("Bullpen runtime command")


def require_equity_analysis(portfolio, context=None, *, auto_export=False):
    if not recovery_mode():
        return
    market = {"indmoney_us": "us", "india": "india"}.get(portfolio)
    if market is None or auto_export:
        raise RecoveryBlocked("Non-equity or externally exported job")
    if context is not None and (
        not isinstance(context, dict)
        or context.get("kind") != "equity_output_sources_v1"
        or context.get("market") != market
    ):
        raise RecoveryBlocked("Non-equity analysis context")


# Keep the old import name compatible with existing recovery callers.
require_indmoney_analysis = require_equity_analysis

def require_task_allowed(name):
    if recovery_mode() and name not in recovery_tasks():
        raise RecoveryBlocked("Task outside the analysis allowlist")


def stored_audit_recovery_enabled(configuration=None):
    """A separate default-off exception; every cost-bearing capability stays off."""
    if configuration is None:
        from app.core.config import settings
        configuration = settings
    try:
        return (
            getattr(configuration, "recommendation_audit_enabled", False) is True
            and getattr(configuration, "recommendation_audit_recovery_stored_only_enabled", False) is True
            and getattr(configuration, "recommendation_audit_external_enabled", None) is False
            and getattr(configuration, "recommendation_audit_fundamentals_enabled", None) is False
            and Decimal(str(configuration.recommendation_audit_daily_cap_usd)) == 0
        )
    except (AttributeError, InvalidOperation, ValueError):
        return False


def audit_recovery_blocked(configuration=None):
    return recovery_mode() and not stored_audit_recovery_enabled(configuration)


def native_threat_recovery_allowed(configuration=None):
    if configuration is None:
        from app.core.config import settings
        configuration = settings
    return (
        getattr(configuration, "native_threat_enabled", False) is True
        and getattr(configuration, "native_threat_recovery_enabled", False) is True
    )


def recovery_tasks():
    tasks = RECOVERY_TASKS | {AUDIT_TASK} if stored_audit_recovery_enabled() else RECOVERY_TASKS
    return tasks | {NATIVE_THREAT_TASK} if native_threat_recovery_allowed() else tasks


def require_audit_request_allowed(request, configuration=None, *, record=None):
    """Validate persisted requests too, before dispatch, a lease, or external I/O."""
    if not isinstance(request, dict) or not isinstance(request.get("mode"), str) or request["mode"] not in {"stored_only", "external_data"}:
        raise RecoveryBlocked("Unknown audit verification mode")
    if not recovery_mode():
        return
    if not stored_audit_recovery_enabled(configuration) or request["mode"] != "stored_only":
        raise RecoveryBlocked("Audit verification outside stored-only recovery")
    try:
        values = [request["budget_usd"]]
        if record is not None:
            values.extend((record.budget_usd, record.spent_usd, record.reserved_usd))
        if any(Decimal(str(value)) != 0 for value in values):
            raise ValueError("Nonzero audit budget")
    except (KeyError, AttributeError, InvalidOperation, ValueError):
        raise RecoveryBlocked("Stored-only recovery requires zero audit budget")


def recovery_http_allowed(method, path):
    """Minimal API surface for login, existing data, and INDmoney fanout/results."""
    if method == "OPTIONS":
        return True
    if path.startswith("/portfolio-threat-relay/"):
        if not native_threat_recovery_allowed():
            return False
        if path == "/portfolio-threat-relay/claim":
            return method == "POST"
        receipt_route = re.fullmatch(
            r"/portfolio-threat-relay/requests/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/(ready|publish|receipt)",
            path,
        )
        return bool(receipt_route and method == ("GET" if receipt_route[1] == "receipt" else "POST"))
    # Explicit owner-scoped exit coverage and archive-only, idempotent shadow receipt.
    # Do not broaden this to a prefix: all other methods/markets stay denied.
    if method in {"GET", "HEAD"} and path in {
        "/portfolio-exit-scans/india", "/portfolio-exit-scans/us",
    }:
        return True
    if method == "POST" and path in {
        "/portfolio-exit-scans/india/shadow", "/portfolio-exit-scans/us/shadow",
    }:
        return True
    # One approved non-incident test receipt. The route enforces exact
    # configured verified owner, fixed content, one-shot idempotency and expiry.
    # No protective worker, incident, order, provider or broader SMTP admission.
    if path == "/portfolio-exit-scans/mail-test/receipt":
        return method in {"GET", "HEAD"} or method == "POST" and mail_test_authorized()
    # Explicitly approved owner-scoped review ledger actions. Neither action
    # dispatches a provider request, submits an order or changes a stop.
    if method == "POST" and re.fullmatch(
        r"/portfolio-exit-scans/(?:india|us)/events/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/(?:acknowledge|resolve)", path,
    ):
        return True
    if method in {"GET", "HEAD"} and path in {
        "/auth/google/config", "/dashboard/fx", "/dashboard/portfolio-revisions",
        "/dashboard/distributions/india", "/dashboard/distributions/us",
        "/dashboard/performance/india", "/dashboard/performance/us",
        "/dashboard/performance/india/live", "/dashboard/performance/us/live",
        "/dashboard/pnl-history/india", "/dashboard/pnl-history/us",
    }:
        return True
    if method in {"GET", "HEAD"} and (
        path in {"/dashboard/market-reviews", "/dashboard/market-reviews/archive"} or re.fullmatch(
            r"/dashboard/market-reviews/context/[0-9]{4}-[0-9]{2}-[0-9]{2}/(?:morning|evening)", path
        ) or re.fullmatch(
            r"/dashboard/market-reviews/(?:receipts/)?[0-9]{4}-[0-9]{2}-[0-9]{2}", path
        )
    ):
        return True
    if method == "POST" and (path == "/dashboard/market-reviews/publish" or re.fullmatch(
            r"/dashboard/market-reviews/(?:publish|preflight)/[0-9]{4}-[0-9]{2}-[0-9]{2}/(?:morning|evening)", path)):
        # Digest-authorized editorial archive. No execution, portfolio or broker side effects.
        return True
    if method == "POST" and path == "/dashboard/performance/us/prices":
        # Authenticated owner's display cache only.
        return True
    if method == "POST" and path in {"/dashboard/pnl-history/india/backfill", "/dashboard/pnl-history/us/backfill"}:
        return True
    if method == "POST" and re.fullmatch(
        r"/runs/scorecards/india/bottom-fishing/gpt-output/publish/(scheduled|manual)/[0-9]{12}", path
    ):
        # Repository-authorized projection of a saved read-only screen.
        return True
    if (method in {"GET", "HEAD"} and re.fullmatch(
        r"/swing-playbooks(?:/runs(?:/[0-9a-f]{32})?)?", path,
    )) or (method, path) in {
        ("POST", "/swing-playbooks/runs"), ("PUT", "/swing-playbooks/settings"),
    }:
        # The isolated Swing task reads market/broker evidence and saves analysis only.
        return True
    if path == "/dashboard/preferences" and method in {"GET", "HEAD", "PUT"}:
        return True
    if (method == "PUT" and re.fullmatch(
        r"/runs/scorecards/(?:india|indmoney_us)/anti-churning/settings", path,
    )) or (method == "POST" and re.fullmatch(
        r"/runs/scorecards/(?:india|indmoney_us)/anti-churning/preview", path,
    )):
        # Owner-scoped analytical policy preferences and read-only hypothetical
        # review; no provider calls, broker operations or order authorizations.
        return True
    if method == "PUT" and re.fullmatch(
        r"/runs/scorecards/(?:india|indmoney_us)/anti-churning/risk", path,
    ):
        return True  # Owner opt-in for capped, analysis-only risk work.
    if method == "PUT" and re.fullmatch(
        r"/runs/scorecards/(?:india|indmoney_us)/screener-parameters/gpt-trigger", path,
    ):
        # Verified owner opt-in for a subject-only analysis wake-up.
        return True
    if manual_zerodha_orders_enabled():
        if method == "POST" and path in MANUAL_ZERODHA_ORDER_PATHS:
            return True
        if method in {"GET", "HEAD"} and path == "/zerodha/orders":
            return True
    if method in {"GET", "HEAD"} and (
        path in {"/zerodha/status", "/zerodha/connection", "/zerodha/login-url", "/zerodha/portfolio"}
        or any(path == prefix or path.startswith(prefix + "/") for prefix in (
            "/zerodha/portfolio", "/zerodha/events", "/zerodha/threats",
        ))
    ):
        return True
    if method == "DELETE" and path == "/zerodha/disconnect":
        return True
    # Explicitly approved, authenticated owner theme only. General profile PUT
    # and every adjacent mutation remain denied during recovery.
    if (method, path) == ("PUT", "/auth/profile/theme"):
        return True
    # Presentation and model preferences cannot execute a run.
    if method == "PUT" and path in {
        "/auth/profile/workflow-models", "/auth/profile/sidebar-visibility/settings", "/auth/profile/strategy-preferences",
    }:
        return True
    if method == "PUT" and path in {"/runs/scorecards/india/screeners/bottom-bulk/watchlist",
                                        "/runs/scorecards/indmoney_us/screeners/bottom-bulk/watchlist"}:
        # An analysis-only watchlist scoped to the authenticated equity data owner.
        return True
    if method == "POST" and path in {"/zerodha/callback", "/zerodha/portfolio/sync"}:
        return True
    if method in {"GET", "HEAD"}:
        return any(path == p or path.startswith(p + "/") for p in (
            "/health", "/auth/me", "/auth/profile", "/indmoney-us", "/runs",
            "/jobs", "/prompts", "/providers", "/api-usage",
        ))
    if method == "POST":
        if re.fullmatch(
            r"/runs/scorecards/(?:india|indmoney_us)/(?:workflows/[1-9][0-9]*/chart-risk-replay/entry-observation"
            r"|basket-selection-pilot/[1-9][0-9]*/[1-9][0-9]*/override)", path,
        ):
            # Owner-scoped preview observations. The optional override has separate replay and account gates.
            return True
        if re.fullmatch(
            r"/runs/scorecards/(?:india|indmoney_us)/buy-history/"
            r"(?:read|import|charges|reconciliation|approvals(?:/[1-9][0-9]*/link)?)", path,
        ):
            # Owner-scoped trade evidence and approved-basket receipts. The
            # isolated worker can reconcile evidence or read today's trades.
            return True
        if re.fullmatch(
            r"/runs/scorecards/(?:india|indmoney_us)/(?:csv-screeners/(?:og|bfs)/(?:upload|mapping|run|clear|reuse)"
            r"|screeners/assignment/remove(?:-csv)?|gpt-output-2|screener-parameters(?:/request)?|workflow-selection)",
            path,
        ):
            # Account-owned imports, saved parameter revisions and screener membership.
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/anti-churning/(?:paired-basket|calibration)", path):
            # Append owner-scoped analytical evidence without broker or provider operations.
            return True
        if re.fullmatch(r"/runs/auto-rebalance-history/(?:india|indmoney_us)/[1-9][0-9]*/cancel", path):
            # Stop the authenticated owner's analysis workflow and its jobs.
            return True
        if re.fullmatch(r"/runs/auto-rebalance-history/(?:india|indmoney_us)/[1-9][0-9]*/events", path):
            # Authenticated, owner-scoped, typed, append-only browser observations.
            # No workflow state changes, worker dispatch, or broker operations.
            return True
        # Recalculate a preview from the owner's saved scorecards without persisting it.
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/finals/[1-9][0-9]*/profile-preview", path):
            return True
        if re.fullmatch(r"/runs/scorecards/india/gpt-output-2/[1-9][0-9]*/recheck-(?:tight-base|charts)", path):
            # Recheck an owned capture with bounded shared public archive repair.
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/workflows/[1-9][0-9]*/degraded-merge", path):
            # Exact owner-scoped, terminal-workflow partial analysis. The handler
            # freezes saved inputs only and cannot authorize orders or paid jobs.
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/screener-parameters/recover-saved", path):
            # Rebuild owned rule-only score and basket evidence without order submission.
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/screeners/query/(?:csv|trend-pullback|tight-base|base-reclaim)", path):
            # Save the authenticated owner's query for a later analysis run.
            return True
        if re.fullmatch(r"/runs/scorecards/india/screeners/(?:workflow/[1-9][0-9]*|bfs/(?:custom-[a-f0-9]{32}|bottom-upstox)/run)", path):
            # Queue the authenticated workflow’s assigned market-data scans alongside Swing.
            return True
        if re.fullmatch(r"/runs/scorecards/indmoney_us/screeners(?:/bottom/run|/capture-refresh|/workflow/[1-9][0-9]*)?", path):
            # Account-owned screener settings and market-data analysis.
            return True
        if path in {"/runs/scorecards/india/screeners/bottom-bulk/run",
                    "/runs/scorecards/indmoney_us/screeners/bottom-bulk/run"}:
            # Save or request an account-owned, analysis-only close.
            return True
        # These authenticated routes save scorecard settings and analysis results only.
        if path == "/runs/scorecards/india/board/profiles" or re.fullmatch(
            r"/runs/scorecards/(?:india|indmoney_us)/(?:board(?:/refresh)?"
            r"|(?:csv|trend-pullback|tight-base|base-reclaim)-scorecard/weights"
            r"|revisions/[1-9][0-9]*/custom/(?:bottom|(?:csv|trend-pullback|tight-base|base-reclaim)-scorecard)/start)", path
        ):
            return True
        if path == "/runs/scorecards/india/screeners" or re.fullmatch(
            r"/runs/scorecards/india/screeners/inputs/(?:bfs/bottom|og/(?:bottom|rebalance|technical|threats|pairwise|custom-[a-f0-9]{32}))",
            path,
        ):
            return True
        if re.fullmatch(r"/runs/scorecards/india/revisions/[1-9][0-9]*/refresh-screeners", path):
            return True
        if path == "/runs/scorecards/india/bottom-fishing/screen/upstox":
            # Owner-scoped market data analysis using the read-only Upstox connection.
            return True
        if path in {
            "/runs/scorecards/india/bottom-fishing/inputs", "/runs/scorecards/india/bottom-fishing/run",
            "/runs/scorecards/india/bottom-fishing/screen/closing-export",
            "/runs/scorecards/india/bottom-fishing/columns", "/runs/scorecards/india/bottom-fishing/columns/import",
            "/runs/scorecards/indmoney_us/bottom-fishing/screens", "/runs/scorecards/indmoney_us/bottom-fishing/runs",
        }:
            return True
        if re.fullmatch(r"/runs/scorecards/india/workflows/[1-9][0-9]*/prepare-swing-source", path):
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/workflows/[1-9][0-9]*/publish-saved-actionables", path):
            return True
        if re.fullmatch(r"/runs/scorecards/india/attempts/[1-9][0-9]*/repair-(?:pair|threat)-evidence", path):
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/attempts/[1-9][0-9]*/recover", path):
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/attempts/[1-9][0-9]*/rebalance-observation", path):
            # The owner-explicit observation has its own bounded analysis budget.
            return True
        if re.fullmatch(r"/runs/scorecards/(?:india|indmoney_us)/revisions(?:/[1-9][0-9]*/(?:final|(?:technical|threats|rebalance|pairwise)/start))?", path):
            return True
        # Recompute from the authenticated owner's saved sources and append only
        # the versioned result. This handler never submits jobs, orders or mail.
        if re.fullmatch(r"/runs/auto-rebalance-history/(?:india|indmoney_us)/[1-9][0-9]*/replay-score-v2", path):
            return True
        if stored_audit_recovery_enabled() and (
            path in {"/runs/recommendation-audit/materialize", "/runs/recommendation-audit/calculations", "/runs/recommendation-audit/verifications"}
            or re.fullmatch(r"/runs/recommendation-audit/verifications/[0-9a-fA-F-]{36}/cancel", path)
        ):
            return True
        return path in {
            "/auth/login", "/auth/google", "/auth/refresh", "/auth/refresh-intent", "/auth/browser-refresh",
            "/auth/logout", "/auth/logout-refresh", "/auth/websocket-ticket",
            "/indmoney-us/portfolio", "/indmoney-us/prices/current",
            "/indmoney-us/events/run", "/indmoney-us/threats/run",
            "/zerodha/events/run", "/zerodha/threats/run", "/runs", "/jobs",
            "/runs/auto-rebalance-label", "/runs/final-actionables/history",
        }
    # Workflow audit updates persist stage results only; no queue/bot invocation.
    return method == "PATCH" and path.startswith("/runs/auto-rebalance-history/")


class RecoveryMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and recovery_mode() and not recovery_http_allowed(
            scope["method"], scope["path"],
        ):
            from starlette.responses import JSONResponse
            await JSONResponse(
                {"detail": "Endpoint unavailable during analysis-only recovery.",
                 "code": "RECOVERY_CONTAINMENT"}, status_code=503,
            )(scope, receive, send)
            return
        if scope["type"] == "websocket" and recovery_mode():
            # Polling remains available; avoid side effects in websocket handlers.
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)

