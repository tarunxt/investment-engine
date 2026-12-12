"""Timed entry point for the advisory portfolio-risk monitor."""

import asyncio
import logging

from app.infrastructure.messaging.celery_app import celery

from .risk_service import run_scheduled

log = logging.getLogger(__name__)


@celery.task(bind=True, soft_time_limit=65, time_limit=75, max_retries=1)
def refresh_portfolio_risk(self):
    try:
        return asyncio.run(run_scheduled())
    except Exception as exc:
        log.exception("Scheduled portfolio risk check failed")
        raise self.retry(exc=exc, countdown=85)
