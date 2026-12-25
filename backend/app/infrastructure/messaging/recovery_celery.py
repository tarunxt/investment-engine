"""Same Redis connection, independent recovery queues/reservations/results."""
from functools import cached_property

from celery import Celery, Task
from celery.apps.worker import Worker
from app.domains.jobs.resource_policy import MAX_TARGETS
from kombu import Queue
from app.core.recovery import (
    ANALYSIS_TASK, AUDIT_TASK, RECOVERY_TASKS, ANALYSIS_QUEUE, NATIVE_THREAT_TASK, TRANSPORT_PREFIX,
    RecoveryBlocked, recovery_mode, require_task_allowed, recovery_tasks,
)


def require_isolated_transport(app, options):
    if (app.conf.broker_transport_options.get("global_keyprefix") != TRANSPORT_PREFIX
            or app.conf.result_backend_transport_options.get("global_keyprefix") != TRANSPORT_PREFIX):
        raise RecoveryBlocked("Unisolated analysis transport")
    if options.get("producer") is not None or options.get("publisher") is not None:
        raise RecoveryBlocked("External producer override")
    connection = options.get("connection")
    if connection is not None:
        try:
            canonical = (
                connection.transport_options.get("global_keyprefix") == TRANSPORT_PREFIX
                and connection.as_uri(include_password=True) == app.connection_for_write().as_uri(include_password=True)
            )
        except Exception:
            canonical = False
        if not canonical: raise RecoveryBlocked("External connection override")


class RecoveryTask(Task):
    def apply_async(self, args=None, kwargs=None, **options):
        require_task_allowed(self.name)
        if recovery_mode():
            require_isolated_transport(self.app, options)
            options.update(queue=ANALYSIS_QUEUE, routing_key=ANALYSIS_QUEUE,
                           exchange=ANALYSIS_QUEUE)
        return super().apply_async(args=args, kwargs=kwargs, **options)

    def before_start(self, task_id, args, kwargs):
        require_task_allowed(self.name)
        return super().before_start(task_id, args, kwargs)

    def __call__(self, *args, **kwargs):
        require_task_allowed(self.name)
        return super().__call__(*args, **kwargs)


class EquityAnalysisWorker(Worker):
    """Size the isolated analysis pool for simultaneous model slots."""

    def __init__(self, *args, **options):
        # Existing recovery units may specify a solo worker or a single process.
        # Prefork preserves per-job task IDs, cancellation and hard time limits.
        options.update(pool_cls="prefork", concurrency=2, autoscale=(MAX_TARGETS, 2),
                       prefetch_multiplier=1)
        super().__init__(*args, **options)


class RecoveryCelery(Celery):
    @cached_property
    def Worker(self):
        if recovery_mode():
            return self.subclass_with_self(EquityAnalysisWorker, reverse="Worker")
        return super().Worker

    def send_task(self, name, args=None, kwargs=None, **options):
        require_task_allowed(name)
        if recovery_mode():
            require_isolated_transport(self, options)
            options.update(queue=ANALYSIS_QUEUE, routing_key=ANALYSIS_QUEUE,
                           exchange=ANALYSIS_QUEUE)
        return super().send_task(name, args=args, kwargs=kwargs, **options)


def configure_recovery_queue(app):
    if not recovery_mode():
        return
    from urllib.parse import urlsplit
    if any(urlsplit(str(url or "")).scheme not in {"redis", "rediss"}
           for url in (app.conf.broker_url, app.conf.result_backend)):
        raise RecoveryBlocked("Recovery requires Redis broker and result backend")
    # Redis transport reservation keys are global unless explicitly prefixed.
    allowed_tasks = recovery_tasks()
    optional_imports = tuple(
        name.rsplit(".", 1)[0] for name in (AUDIT_TASK, NATIVE_THREAT_TASK) if name in allowed_tasks
    )
    app.conf.update(
        task_queues=(Queue(ANALYSIS_QUEUE, exchange=ANALYSIS_QUEUE,
                          routing_key=ANALYSIS_QUEUE),),
        task_default_queue=ANALYSIS_QUEUE,
        task_default_exchange=ANALYSIS_QUEUE,
        task_default_routing_key=ANALYSIS_QUEUE,
        task_routes={name: {"queue": ANALYSIS_QUEUE} for name in allowed_tasks},
        task_create_missing_queues=False,
        broker_transport_options={"global_keyprefix": TRANSPORT_PREFIX},
        result_backend_transport_options={"global_keyprefix": TRANSPORT_PREFIX},
        beat_schedule={},
        task_always_eager=False,
        worker_enable_remote_control=False,
        imports=(
            "app.domains.jobs.tasks", "app.domains.zerodha.tasks", "app.domains.scorecards.pair_task",
            "app.domains.scorecards.tasks", "app.domains.bottom_fishing.tasks", "app.domains.dashboard.tasks",
            "app.domains.mails.tasks", "app.domains.swing_playbooks.tasks", "app.domains.portfolio_events.risk_tasks",
            "app.domains.portfolio_trades.tasks",
        ) + optional_imports,
    )
