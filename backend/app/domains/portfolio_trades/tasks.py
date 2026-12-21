"""Trade reconciliation after broker writes and after each regular market close."""
import asyncio
from datetime import UTC, datetime
import logging

from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.dashboard.market_sessions import kite_capture_session
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.scorecards.rebalance_identity import india_swing_directory
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.repository import SyncZerodhaCredentialRepository
from app.infrastructure.database.sync_session import SyncSessionLocal
from app.infrastructure.messaging.celery_app import celery

from .imports import MARKET_TIME
from .provenance import utc
from .reconciliation import newer_executions, reconcile_holdings, save_reconciliation
from .schemas import Market, ReconciliationIssue, ReconciliationStatus

logger = logging.getLogger(__name__)
SNAPSHOTS = {"india": ZerodhaPortfolioSnapshot, "us": IndMoneyUsPortfolioSnapshot}


def enqueue_reconciliation(user_id: int, market: Market, *, manual: bool = False) -> bool:
    try:
        reconcile_trade_history.apply_async(args=(user_id, market), kwargs={"manual": manual}, expires=900)
    except Exception:
        logger.exception("Could not queue %s trade reconciliation for user %s", market, user_id)
        return False
    return True


@celery.task(bind=True, max_retries=2, soft_time_limit=65, time_limit=80)
def reconcile_trade_history(self, user_id: int, market: Market, manual: bool = False):
    model = SNAPSHOTS[market]
    try:
        master = asyncio.run(india_swing_directory()) if market == "india" else {}
        with SyncSessionLocal() as db:
            # One owner-scoped reconciliation at a time. FK checks on fills can still proceed.
            owner = db.scalar(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
            if owner is None:
                return {"status": "skipped", "reason": "owner_unavailable"}
            now = datetime.now(UTC)
            snapshot = db.scalar(select(model).where(model.user_id == user_id)
                                 .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
            status = ReconciliationStatus(checked_at=now)
            retry_today = False
            if snapshot is None:
                status.issues.append(ReconciliationIssue(key="holdings_snapshot_missing", reason="holdings_snapshot_missing"))
            else:
                status.snapshot_id = snapshot.id
                status.snapshot_at = utc(snapshot.captured_at)
                count, issues, repairs = reconcile_holdings(db, user_id, market, snapshot.holdings,
                                                            status.snapshot_at, now, master, status.delivery_netting)
                status.holding_count = count
                status.reconciled_count = count - len(issues)
                status.repaired_executions = repairs
                status.issues = issues
                if newer_executions(db, user_id, market, status.snapshot_at):
                    status.issues.append(ReconciliationIssue(key="holdings_snapshot_pending", reason="holdings_snapshot_pending"))
                if market == "india":
                    credential = SyncZerodhaCredentialRepository(db).get_by_user(user_id)
                    connected = bool(credential and utc(credential.expires_at) > now)
                    session = kite_capture_session(now)
                    verified_session = snapshot.market_session_date or kite_capture_session(status.snapshot_at)
                    current_day = now.astimezone(MARKET_TIME[market]).date()
                    if session is not None and not connected and (not verified_session or session > verified_session or issues):
                        status.issues.append(ReconciliationIssue(key="kite_session_unavailable", reason="kite_session_unavailable"))
                    retry_today = connected and session == current_day
            opened = save_reconciliation(db, user_id, market, status, manual)
            db.commit()
        if retry_today and opened & {"execution_missing", "quantity_mismatch", "earlier_execution_missing"}:
            try:
                from app.domains.zerodha.tasks import capture_kite_trade_history

                capture_kite_trade_history.apply_async(args=(user_id, current_day.isoformat()), countdown=30, expires=600)
            except Exception:
                logger.exception("Could not queue recovery capture for user %s", user_id)
        return {"status": "completed", **status.model_dump(mode="json")}
    except Exception as exc:
        logger.exception("%s trade reconciliation failed for user %s", market, user_id)
        raise self.retry(exc=exc, countdown=30 * (2 ** self.request.retries))


@celery.task(bind=True, max_retries=2, soft_time_limit=80, time_limit=95)
def enqueue_portfolio_trade_reconciliations(self, market: Market):
    model = SNAPSHOTS[market]
    try:
        with SyncSessionLocal() as db:
            owners = list(db.scalars(select(model.user_id).distinct()))
        queued = sum(enqueue_reconciliation(owner, market) for owner in owners)
        if queued < len(owners):
            raise RuntimeError(f"Queued {queued}/{len(owners)} portfolio trade reconciliations")
        return {"status": "queued", "users": queued}
    except Exception as exc:
        logger.exception("Could not queue post-close %s trade reconciliations", market)
        raise self.retry(exc=exc, countdown=30 * (2 ** self.request.retries))
