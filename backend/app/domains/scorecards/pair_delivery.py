"""Deliver due scorecard work to the equity worker, including after restarts."""
import logging
import time
from datetime import UTC, datetime
from threading import Event, Thread

from celery import bootsteps
from sqlalchemy import or_, select
from app.core.recovery import PAIRWISE_TASK, PORTFOLIO_RISK_TASK, TECHNICAL_OUTCOMES_TASK, THREATS_TASK, ANTI_CHURN_RISK_TASK, recovery_mode
from app.core.recovery import NATIVE_THREAT_TASK, native_threat_recovery_allowed
from app.domains.scorecards import pair_work, storage

log = logging.getLogger(__name__)
OUTCOME_SCAN_INTERVAL_SECONDS = 300
STRATEGY_OUTCOME_SCAN_INTERVAL_SECONDS = 900


def relay_portfolio_risk(app, now):
    """Publish only the read-only risk scan while the isolated analysis consumer is active."""
    if not recovery_mode():
        return
    from app.core.config import settings
    from app.domains.portfolio_events.risk_policy import candidate_risk_windows

    if any(settings.portfolio_held_risk_enabled
           or check.kind == "preopen" and settings.portfolio_overnight_risk_enabled
           for check in candidate_risk_windows(now)):
        app.send_task(PORTFOLIO_RISK_TASK, expires=45, retry=False)


def relay_native_threat(app):
    if not recovery_mode() or not native_threat_recovery_allowed():
        return
    from app.core.config import settings
    from app.domains.portfolio_events.native_threat import admission

    if admission(settings.native_threat_owner_id) is None:
        app.send_task(NATIVE_THREAT_TASK, expires=25, retry=False)


class PairwiseDelivery(bootsteps.StartStopStep):
    requires = ("celery.worker.consumer.connection:Connection",)

    def start(self, consumer):
        from app.core.config import settings
        from app.domains.recommendation_audit.outbox import relay_database
        from .threat_workflow import due as threats_due
        self.engine, factory = relay_database(settings.database_url)
        self.stopped = Event()

        def publish(task, due, publication, retry_seconds):
            with factory() as db:
                now = int(time.time())
                published = storage.Stage.summary_json[publication].as_integer()
                rows = list(db.scalars(select(storage.Stage).where(
                    *due(now), or_(published.is_(None), published <= now - retry_seconds)
                ).order_by(storage.Stage.id).limit(12).with_for_update(skip_locked=True)))
                ids = [row.id for row in rows]
                for row in rows:
                    row.summary_json = {**row.summary_json, publication: now}
                db.commit()
            for work_id in ids:
                if self.stopped.is_set():
                    return
                consumer.app.send_task(task, args=[work_id], expires=retry_seconds, retry=False)

        def relay():
            next_outcome_scan = time.monotonic()
            next_strategy_scan = next_outcome_scan + 60
            while not self.stopped.wait(30):
                try:
                    relay_native_threat(consumer.app)
                except Exception:
                    log.exception("Native Threat Analysis delivery deferred")
                try:
                    relay_portfolio_risk(consumer.app, datetime.now(UTC))
                except Exception:
                    log.exception("Advisory portfolio risk delivery deferred")
                for delivery in (
                    (PAIRWISE_TASK, pair_work.due, "published_at", 120),
                    (THREATS_TASK, threats_due, "threat_published_at", 45),
                ):
                    try:
                        publish(*delivery)
                    except Exception:
                        log.exception("Scorecard delivery deferred for %s; persisted work retained", delivery[0])
                now = time.monotonic()
                if not self.stopped.is_set() and now >= next_outcome_scan:
                    next_outcome_scan = now + OUTCOME_SCAN_INTERVAL_SECONDS
                    try:
                        consumer.app.send_task(TECHNICAL_OUTCOMES_TASK, expires=90, retry=False)
                        if recovery_mode():
                            consumer.app.send_task(ANTI_CHURN_RISK_TASK, expires=90, retry=False)
                    except Exception:
                        log.exception("Technical outcome scan deferred; the next scan can resume saved work")
                if not self.stopped.is_set() and now >= next_strategy_scan:
                    next_strategy_scan = now + STRATEGY_OUTCOME_SCAN_INTERVAL_SECONDS
                    try:
                        consumer.app.send_task(TECHNICAL_OUTCOMES_TASK, kwargs={"kind": "strategy"}, expires=90, retry=False)
                    except Exception:
                        log.exception("Strategy outcome archive scan deferred; next bounded batch can retry")
        self.thread = Thread(target=relay,name="pairwise-delivery",daemon=True)
        self.thread.start()

    def stop(self, consumer):
        self.stopped.set()
        self.thread.join(timeout=2)
        self.engine.dispose()

    shutdown = stop


async def advance_one(work_id):
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    try:
        async with AsyncSessionLocal() as db:
            await pair_work.advance(db,work_id)
    finally:
        await async_engine.dispose()
