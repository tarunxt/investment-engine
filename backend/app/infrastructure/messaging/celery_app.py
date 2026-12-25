import logging
import os

from app.infrastructure.messaging.recovery_celery import RecoveryCelery, RecoveryTask, configure_recovery_queue
from app.core.recovery import recovery_mode, audit_recovery_blocked, stored_audit_recovery_enabled
from celery.signals import task_received, worker_ready
from kombu import Queue
from celery.schedules import crontab, schedule

from app.core.config import settings
from app.domains.polymarket.runtime_positions_refresh import (
    install_bullpen_ui_positions_refresh,
)
from app.domains.polymarket_auto_live.run_lifecycle import AUTO_LIVE_QUEUE

logger = logging.getLogger(__name__)

from app.domains.scorecards.pair_delivery import PairwiseDelivery
from app.domains.dashboard.market_data_queue import MarketDataRelay

# The position snapshot wrapper was originally installed only by FastAPI for UI
# reads. Auto-Live Stage 1 runs in a Celery worker, so install the same wrapper
# here as well. Non-Stage-1 execution callers still fall through to the original
# authenticated broker path; only the explicit Stage 1 analysis callers may use
# its same-wallet display/public reconciliation fallback.
install_bullpen_ui_positions_refresh()

_broker = settings.celery_broker_url or settings.redis_url
_backend = settings.celery_result_backend or settings.redis_url

celery = RecoveryCelery("worker", broker=_broker, backend=_backend, task_cls=RecoveryTask)

celery.steps["consumer"].add(PairwiseDelivery)
celery.steps["consumer"].add(MarketDataRelay)
celery.conf.imports = (
    "app.domains.scorecards.pair_task",
    "app.domains.scorecards.tasks",
    "app.domains.portfolio_events.risk_tasks",
    "app.domains.portfolio_events.protective_tasks",
    "app.domains.portfolio_events.native_threat_tasks",
    "app.domains.portfolio_trades.tasks",
)

# Recovery of advisory verification requests lives in the consumer service,
# rather than adding a recurring Beat task or touching financial workflows.
if not audit_recovery_blocked():
    from app.domains.recommendation_audit.outbox import AuditOutboxRelay
    celery.steps["consumer"].add(AuditOutboxRelay)

# ── Queue definitions ────────────────────────────────────────────────────────
# Separate queues prevent long AI tasks from starving short email/beat tasks.
celery.conf.task_queues = (
    Queue("ai"),       # AI job execution — auto-scaled by queue depth
    # Auto-Live Stage 1/2 planning has a dedicated consumer.  Long-running
    # Stage 3 reconciliation stays on ai and can no longer reserve all pool
    # slots ahead of a scheduled planning task.
    Queue(AUTO_LIVE_QUEUE),
    Queue("email"),    # Transactional email — fixed 2 replicas
    Queue("beat"),     # Periodic / outbox relay — fixed 1 replica
)
celery.conf.task_default_queue = "ai"

celery.conf.task_routes = {
    "app.domains.sports_rankings.tasks.dispatch_refresh": {"queue": "ai"},
    "app.domains.sports_rankings.tasks.reconcile_cricket": {"queue": "ai"},
    "app.domains.sports_rankings.tasks.refresh_source": {"queue": "ai"},
    "app.domains.jobs.tasks.*": {"queue": "ai"},
    "app.domains.recommendation_audit.tasks.*": {"queue": "ai"},
    "app.domains.mails.tasks.deliver_completion_email": {"queue": "email"},
    "app.domains.mails.tasks.recover_completion_emails": {"queue": "beat"},
    "app.domains.auth.tasks.*": {"queue": "email"},
    "app.domains.runs.tasks.backfill_final_actionable_history_task": {"queue": "ai"},
    "app.domains.runs.tasks.*": {"queue": "email"},
    "app.domains.polymarket_auto_live.tasks.execute_polymarket_auto_live_run": {"queue": AUTO_LIVE_QUEUE},
    "app.domains.polymarket_auto_live.tasks.dispatch_bullpen_workflow_trigger_batch": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.execute_auto_live_order_intent": {"queue": "ai"},
    "app.domains.polymarket_auto_live.tasks.reconcile_auto_live_order_intent": {"queue": "ai"},
    "app.domains.polymarket_auto_live.tasks.retry_auto_live_order_intent": {"queue": "ai"},
    "app.domains.polymarket_auto_live.tasks.enqueue_due_polymarket_auto_live_runs": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.dispatch_due_auto_live_order_intents": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.watchdog_requeue_stale_auto_live_order_intents": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.reconcile_auto_live_run_orders": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.reconcile_all_pending_auto_live_orders": {"queue": "beat"},
    "app.domains.polymarket_auto_live.tasks.reconcile_interrupted_auto_live_runs_after_startup_grace": {"queue": AUTO_LIVE_QUEUE},
    # Universal catalogue capture is independent from Bullpen planning. Keep
    # it on the multi-process AI pool so a long or redelivered scan cannot hold
    # the single-consumer Stage 1/2 planning lane.
    "app.domains.trading_bots.tasks.execute_universal_polymarket_scan": {"queue": "ai"},
    "app.domains.trading_bots.tasks.enqueue_due_universal_polymarket_scans": {"queue": "beat"},
    "app.domains.trading_bots.tasks.reconcile_completed_universal_scan_workflow_triggers": {"queue": "beat"},
    "app.domains.bullpen_run_audit.tasks.generate_bullpen_run_audit_feedback": {"queue": "ai"},
    "app.domains.bullpen_run_audit.tasks.refresh_bullpen_run_audit_snapshot": {"queue": "ai"},
    "app.domains.bullpen_run_audit.tasks.prune_unreferenced_bullpen_run_audit_blobs": {"queue": "beat"},
    "app.domains.bullpen008.tasks.execute_bullpen008_run": {"queue": AUTO_LIVE_QUEUE},
    "app.domains.bullpen008.tasks.enqueue_due_bullpen008_runs": {"queue": "beat"},
    "app.domains.bullpen008.tasks.refresh_bullpen008_position_alerts": {"queue": "beat"},
    "app.domains.bullpen008.tasks.recover_bullpen008_executions": {"queue": "ai"},
    "app.domains.bullpen_trade_analysis.tasks.refresh_bullpen_trade_analysis_history": {"queue": "ai"},
    "app.domains.fx_rates.tasks.refresh_usd_inr_rate": {"queue": "beat"},
    "app.domains.dashboard.tasks.capture_daily_dashboard_portfolios": {"queue": "beat"},
    "app.domains.bottom_fishing.tasks.*": {"queue": "ai"},
    "app.domains.swing_playbooks.tasks.*": {"queue": "ai"},
    "app.domains.scorecards.tasks.run_india_bottom_scorecard": {"queue": "ai"},
    "app.domains.scorecards.tasks.run_us_bottom_scorecard": {"queue": "ai"},
    "app.domains.zerodha.tasks.*": {"queue": "ai"},
    "app.domains.portfolio_trades.tasks.reconcile_trade_history": {"queue": "ai"},
    "app.domains.portfolio_trades.tasks.enqueue_portfolio_trade_reconciliations": {"queue": "beat"},
    "app.infrastructure.database.outbox.tasks.*": {"queue": "beat"},
}

celery.conf.task_serializer = "json"
celery.conf.result_serializer = "json"
celery.conf.accept_content = ["json"]
celery.conf.update(
    timezone="UTC",
    enable_utc=True
)
celery.conf.beat_schedule = {
    "anti-churning-risk-admissions": {
        "task": "app.domains.scorecards.tasks.admit_anti_churning_risk",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "ai", "expires": 240},
    },
    "portfolio-advisory-risk": {
        "task": "app.domains.portfolio_events.risk_tasks.refresh_portfolio_risk",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "beat", "expires": 240},
    },
    "india-rebalance-issuer-statements": {
        "task":"app.domains.scorecards.tasks.refresh_rebalance_filing_archive",
        "schedule":crontab(minute=28,hour="*/4"),
        "options":{"queue":"beat","expires":600},
    },
    "india-threats-public-releases": {
        "task": "app.domains.scorecards.tasks.refresh_threat_archive",
        "schedule": crontab(minute=17,hour="*/4"),
        "options": {"queue":"beat","expires":3600},
    },
    "cricket-rankings-daily-reconciliation": {
        "task": "app.domains.sports_rankings.tasks.reconcile_cricket",
        "schedule": crontab(minute=10, hour=3),
    },
    "sports-rankings-refresh": {
        "task": "app.domains.sports_rankings.tasks.dispatch_refresh",
        "schedule": crontab(minute="*/15"),
        "options": {"expires": 900},
    },
    "completion-mail-outbox-recovery": {
        "task": "app.domains.mails.tasks.recover_completion_emails",
        "schedule": crontab(minute="*"),
    },
    "verified-usd-inr-rate-refresh": {
        "task": "app.domains.fx_rates.tasks.refresh_usd_inr_rate",
        "schedule": crontab(minute=7, hour="*/6"),
    },
    # 18:25 UTC == 23:55 IST. The row is idempotent per user/date.
    # Closed-market Zerodha and INDmoney values carry forward, while Bullpen is
    # captured every calendar day.
    "dashboard-daily-portfolio-history": {
        "task": "app.domains.dashboard.tasks.capture_daily_dashboard_portfolios",
        "schedule": crontab(minute=25, hour=18),
    },
    # 10:40 UTC == 16:10 IST, shortly after Indian market close.
    "zerodha-daily-portfolio-sync": {
        "task": "app.domains.zerodha.tasks.enqueue_daily_portfolio_sync",
        "schedule": crontab(minute=40, hour=10),
    },
    # 09:30–18:15 IST. The read-only tradebook is separate from the holdings sync.
    "zerodha-executed-trades": {
        "task": "app.domains.zerodha.tasks.enqueue_kite_trade_history",
        "schedule": crontab(minute="*/15", hour="4-12"),
        "options": {"expires": 600},
    },
    # After each broker's regular close, allowing the holdings capture to settle.
    "india-portfolio-trade-reconciliation": {
        "task": "app.domains.portfolio_trades.tasks.enqueue_portfolio_trade_reconciliations",
        "schedule": crontab(minute=15, hour=13),
        "args": ("india",),
        "options": {"expires": 1800},
    },
    "us-portfolio-trade-reconciliation": {
        "task": "app.domains.portfolio_trades.tasks.enqueue_portfolio_trade_reconciliations",
        "schedule": crontab(minute=15, hour=1),
        "args": ("us",),
        "options": {"expires": 1800},
    },
    "polymarket-auto-live-due-run-scan": {
        "task": "app.domains.polymarket_auto_live.tasks.enqueue_due_polymarket_auto_live_runs",
        # Auto-Live users can choose an exact start minute from the UI.  A
        # minute-only beat tick can miss that timestamp for almost a full minute
        # when the user starts just after the tick, so scan due runs frequently
        # while the actual planning work stays isolated on ``auto_live``.
        "schedule": schedule(run_every=10.0),
    },
    "universal-polymarket-scan-due-run-scan": {
        "task": "app.domains.trading_bots.tasks.enqueue_due_universal_polymarket_scans",
        "schedule": schedule(run_every=10.0),
    },
    "universal-polymarket-stage1-handoff-recovery": {
        "task": "app.domains.trading_bots.tasks.reconcile_completed_universal_scan_workflow_triggers",
        "schedule": schedule(run_every=10.0),
    },
    "bullpen008-shadow-due-run-scan": {
        "task": "app.domains.bullpen008.tasks.enqueue_due_bullpen008_runs",
        "schedule": crontab(minute="*"),
    },
    "bullpen008-held-position-alert-refresh": {
        "task": "app.domains.bullpen008.tasks.refresh_bullpen008_position_alerts",
        "schedule": crontab(minute="*"),
    },
    "bullpen008-execution-recovery": {
        "task": "app.domains.bullpen008.tasks.recover_bullpen008_executions",
        "schedule": crontab(minute="*"),
    },
    "polymarket-auto-live-order-intent-dispatch": {
        "task": "app.domains.polymarket_auto_live.tasks.dispatch_due_auto_live_order_intents",
        "schedule": crontab(minute="*"),
    },
    "polymarket-auto-live-order-intent-watchdog": {
        "task": "app.domains.polymarket_auto_live.tasks.watchdog_requeue_stale_auto_live_order_intents",
        "schedule": schedule(run_every=30.0),
    },
    "polymarket-auto-live-order-intent-reconcile": {
        "task": "app.domains.polymarket_auto_live.tasks.reconcile_all_pending_auto_live_orders",
        "schedule": crontab(minute="*"),
    },
    "bullpen-run-audit-blob-gc": {
        "task": "app.domains.bullpen_run_audit.tasks.prune_unreferenced_bullpen_run_audit_blobs",
        # Content-addressed payloads can become orphaned when a working audit
        # snapshot is rebuilt. Reclaim only aged, unreferenced blobs in small
        # batches so PostgreSQL storage cannot grow without bound.
        "schedule": crontab(minute=37, hour="*/6"),
    },
}

# Retry failed tasks with exponential backoff + jitter
celery.conf.task_acks_late = True          # ack only after task completes
celery.conf.task_reject_on_worker_lost = True  # requeue if worker crashes mid-task
celery.conf.task_track_started = True
# A prefork process must not reserve a hidden backlog of long-lived AI tasks.
# The no-Docker worker scripts expose the same setting as an explicit CLI
# flag; this configuration keeps Docker/local workers safe as well.
try:
    _prefetch_multiplier = max(1, int(os.getenv("CELERY_WORKER_PREFETCH_MULTIPLIER", "1")))
except ValueError:
    logger.warning("Invalid CELERY_WORKER_PREFETCH_MULTIPLIER; using 1")
    _prefetch_multiplier = 1
celery.conf.worker_prefetch_multiplier = _prefetch_multiplier

celery.autodiscover_tasks((["app.domains.jobs", "app.domains.zerodha"] + (["app.domains.recommendation_audit"] if stored_audit_recovery_enabled() else [])) if recovery_mode() else [
    "app.domains.bottom_fishing",
    "app.domains.sports_rankings",
    "app.domains.scorecards",
    "app.domains.swing_playbooks",
    "app.domains.jobs",
    "app.domains.auth",
    "app.domains.mails",
    "app.domains.runs",
    "app.domains.recommendation_audit",
    "app.domains.google_sheets",
    "app.domains.bullpen_run_audit",
    "app.domains.bullpen008",
    "app.domains.bullpen_trade_analysis",
    "app.domains.dashboard",
    "app.domains.fx_rates",
    "app.domains.polymarket_auto_live",
    "app.domains.trading_bots",
    "app.domains.zerodha",
    "app.infrastructure.database.outbox",
])


@task_received.connect
def mark_received_auto_live_planning_task(**kwargs) -> None:
    if recovery_mode():
        return
    """Record broker receipt before a prefork pool slot starts the task.

    Celery's main consumer receives/reserves a message before the child process
    invokes the task body.  Persisting ``RESERVED`` here is what lets the UI
    correctly say "Received — waiting for pool slot" instead of declaring a
    healthy queued task dead because Stage 1 has not started yet.
    """

    request = kwargs.get("request")
    sender = kwargs.get("sender")
    task_name = str(getattr(sender, "name", "") or getattr(request, "name", ""))
    if task_name != "app.domains.polymarket_auto_live.tasks.execute_polymarket_auto_live_run":
        return
    args = getattr(request, "args", ()) or ()
    if len(args) < 2:
        return
    run_id = str(args[1])
    task_id = getattr(request, "id", None)
    if not isinstance(task_id, str) or not task_id:
        return
    try:
        from app.domains.polymarket_auto_live.run_lifecycle import (
            AUTO_LIVE_QUEUE,
            update_auto_live_run_task_lifecycle_sync,
        )
        from app.infrastructure.database.sync_session import SyncSessionLocal

        delivery_info = getattr(request, "delivery_info", None)
        received_queue = (
            str(delivery_info.get("routing_key"))
            if isinstance(delivery_info, dict) and delivery_info.get("routing_key")
            else AUTO_LIVE_QUEUE
        )
        with SyncSessionLocal() as session:
            updated = update_auto_live_run_task_lifecycle_sync(
                session,
                run_id=run_id,
                state="RESERVED",
                task_id=task_id,
                queue=received_queue,
                worker_hostname=getattr(request, "hostname", None),
                expected_task_id=task_id,
            )
            if updated is None:
                session.rollback()
                return
            session.commit()
    except Exception:
        # Receipt accounting is observability only. The task's run-level lease
        # remains the duplicate-execution safety boundary.
        logger.exception(
            "Failed to persist RESERVED lifecycle state for Auto-Live task %s.",
            task_id,
        )


@worker_ready.connect
def reconcile_interrupted_auto_live_runs_after_worker_restart(**_kwargs) -> None:
    if recovery_mode():
        return
    """Schedule, rather than immediately perform, destructive restart recovery.

    Late-acknowledged tasks can be redelivered several seconds after systemd
    sends SIGTERM.  An immediate worker-ready sweep used to mark their parent
    runs failed before the new consumer had a chance to reserve/start them.
    The delayed task applies lifecycle/heartbeat/inspect checks again.
    """

    sender = _kwargs.get("sender")
    worker_hostname = str(getattr(sender, "hostname", "") or "")
    # This signal is emitted by every Celery consumer.  Only the dedicated
    # planner worker should schedule restart recovery; otherwise an ordinary
    # ai/beat worker restart creates redundant destructive recovery sweeps.
    if not worker_hostname.startswith("auto-live-worker@"):
        return

    from app.domains.polymarket_auto_live.tasks import (
        reconcile_interrupted_auto_live_runs_after_startup_grace,
    )
    from app.domains.polymarket_auto_live.run_lifecycle import (
        AUTO_LIVE_RUN_STARTUP_RECOVERY_GRACE_SECONDS,
    )

    try:
        reconcile_interrupted_auto_live_runs_after_startup_grace.apply_async(
            countdown=AUTO_LIVE_RUN_STARTUP_RECOVERY_GRACE_SECONDS,
            queue=AUTO_LIVE_QUEUE,
        )
    except Exception:
        logger.exception(
            "Could not schedule delayed Auto-Live restart recovery; no automatic "
            "Stage 3 retry was requested."
        )

# Do not silently add a running scheduler. Existing containment still wins.
if settings.protective_monitor_enabled and not recovery_mode():
    celery.conf.beat_schedule["independent-technical-protective-cycle"] = {
        "task": "app.domains.portfolio_events.protective_tasks.check",
        "schedule": 30.0, "options": {"queue": "ai", "expires": 25},
    }
if settings.protective_mail_enabled and not recovery_mode():
    celery.conf.beat_schedule["protective-initial-mail-outbox"] = {
        "task": "app.domains.portfolio_events.protective_tasks.mail",
        "schedule": 15.0, "options": {"queue": "email", "expires": 12},
    }
if settings.native_threat_enabled and not recovery_mode():
    celery.conf.beat_schedule["native-chatgpt-threat-request-relay"] = {
        "task": "app.domains.portfolio_events.native_threat_tasks.dispatch",
        "schedule": 20.0, "options": {"queue": "email", "expires": 18},
    }

# Apply last so no default route/scheduler overwrites recovery isolation.
configure_recovery_queue(celery)
