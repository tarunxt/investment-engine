"""Timed entry point for the advisory portfolio-risk monitor."""

import asyncio
import logging

from app.core.recovery import PORTFOLIO_RISK_TASK, recovery_mode
from app.infrastructure.messaging.celery_app import celery

from .risk_service import run_scheduled

log = logging.getLogger(__name__)


@celery.task(name=PORTFOLIO_RISK_TASK, bind=True, soft_time_limit=65, time_limit=75, max_retries=1, ignore_result=True)
def refresh_portfolio_risk(self):
    try:
        return asyncio.run(run_scheduled())
    except Exception as exc:
        log.exception("Scheduled portfolio risk check failed")
        if recovery_mode():
            # The named relay rechecks the session on its next tick rather than scheduling a delayed retry.
            raise
        raise self.retry(exc=exc, countdown=85)
