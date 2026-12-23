from __future__ import annotations

import asyncio

import httpx
from celery.exceptions import MaxRetriesExceededError
from datetime import date, datetime, timezone

from app.core.logging import get_logger
from app.domains.portfolio_trades.imports import parse_kite_fills
from app.domains.portfolio_trades.repository import save_fills
from app.domains.portfolio_trades.tasks import enqueue_reconciliation
from app.domains.zerodha.audit import SyncZerodhaAuditRepository
from app.domains.zerodha.portfolio import build_portfolio_snapshot, current_snapshot_date
from app.domains.zerodha.repository import (
    SyncZerodhaCredentialRepository,
    SyncZerodhaPortfolioSnapshotRepository,
)
from app.domains.zerodha.service import KiteError, ZerodhaService, service_for_user
from app.domains.zerodha.snapshot_updates import publish_saved_snapshot
from app.infrastructure.database.sync_session import SyncSessionLocal
from app.infrastructure.messaging.celery_app import celery

logger = get_logger(__name__)
_svc = ZerodhaService()


def _error_text(exc: Exception) -> str:
    text = str(exc).strip()
    if text:
        return text[:500]
    return f"{exc.__class__.__name__}: unknown Zerodha sync error"


def _is_terminal_kite_error(exc: KiteError) -> bool:
    text = exc.message.lower()
    return any(
        marker in text
        for marker in (
            "token is invalid",
            "session is invalid",
            "invalid api key",
            "invalid token",
            "permission denied",
            "forbidden",
            "not connected",
        )
    )


def _retry_countdown(attempt: int) -> int:
    return 30 * (2 ** attempt)


@celery.task(bind=True, max_retries=3, soft_time_limit=60, time_limit=90)
def sync_portfolio_snapshot_task(self, user_id: int, source: str = "manual"):
    with SyncSessionLocal() as db:
        cred_repo = SyncZerodhaCredentialRepository(db)
        snapshot_repo = SyncZerodhaPortfolioSnapshotRepository(db)
        audit = SyncZerodhaAuditRepository(db)
        now = datetime.now(tz=timezone.utc)

        cred = cred_repo.get_by_user(user_id)
        if not cred:
            audit.log(
                user_id,
                "portfolio_sync_skipped",
                details={"reason": "not_connected", "source": source},
            )
            db.commit()
            return {"status": "skipped", "reason": "not_connected"}

        if cred.expires_at <= now:
            audit.log(
                user_id,
                "portfolio_sync_skipped",
                details={"reason": "session_expired", "source": source},
            )
            db.commit()
            enqueue_reconciliation(user_id, "india")
            return {"status": "skipped", "reason": "session_expired"}

        token = cred_repo.get_plaintext_token(user_id)
        if not token:
            audit.log(
                user_id,
                "portfolio_sync_skipped",
                details={"reason": "missing_token", "source": source},
            )
            db.commit()
            enqueue_reconciliation(user_id, "india")
            return {"status": "skipped", "reason": "missing_token"}

        try:
            svc = service_for_user(user_id, _svc)
            holdings = svc.get_holdings_sync(token)
            positions = svc.get_positions_sync(token)
            margins = svc.get_margins_sync(token)
            snapshot_data = build_portfolio_snapshot(
                holdings,
                positions,
                margins,
                captured_at=now,
                source=source,
                broker_funds_observed_at=datetime.now(tz=timezone.utc),
            )
            fills = []
            trade_status = "not_requested"
            if source in {"login", "manual", "scheduled"}:
                trade_status = "unavailable"
                try:
                    fills, invalid = parse_kite_fills(svc.get_trades_sync(token), holdings)
                    trade_status = "partial" if invalid else "captured"
                    if invalid:
                        logger.warning("Skipped %s incomplete Kite equity fills for user %s", invalid, user_id)
                except (KiteError, httpx.HTTPError):
                    logger.warning("Kite equity fills unavailable for user %s", user_id, exc_info=True)
                except Exception:
                    logger.exception("Could not read Kite equity fills for user %s", user_id)
            snapshot = snapshot_repo.upsert_snapshot(user_id, snapshot_data)
            cash_receipt = snapshot_data.get("equity_delivery_cash")
            saved_at = snapshot.captured_at
            if saved_at.tzinfo is None:
                saved_at = saved_at.replace(tzinfo=timezone.utc)
            superseded = saved_at > now
            result = {
                "status": "completed",
                **({key: getattr(snapshot, key) for key in (
                    "holdings", "holdings_market_value", "holdings_pnl", "available_margin"
                )} if source == "bottom_fishing" else {}),
                "holdings_count": snapshot.holdings_count,
                "snapshot_date": snapshot.snapshot_date.isoformat(),
                "captured_at": saved_at.isoformat(),
            }
            audit.log(
                user_id,
                "portfolio_sync_superseded" if superseded else "portfolio_sync_completed",
                details={
                    "source": source,
                    "snapshot_date": result["snapshot_date"],
                    "captured_at": result["captured_at"],
                    "holdings_count": snapshot.holdings_count,
                    "available_margin": snapshot.available_margin,
                    "net_positions_count": snapshot.net_positions_count,
                    "day_positions_count": snapshot.day_positions_count,
                    **({"attempted_capture_at": now.isoformat()} if superseded else {}),
                    **({"snapshot_id": snapshot.id, "equity_delivery_cash": cash_receipt}
                       if cash_receipt and not superseded else {}),
                },
            )
            if fills:
                # Let the UI see the new holdings and fills together. Keep a
                # fill storage failure isolated from the holdings snapshot.
                try:
                    with db.begin_nested():
                        save_fills(db, user_id, "india", fills)
                except Exception:
                    trade_status = "unavailable"
                    logger.exception("Could not save Kite equity fills for user %s", user_id)
            result["trade_history_status"] = trade_status
            if trade_status in {"partial", "unavailable"}:
                audit.log(user_id, "portfolio_trade_history_incomplete", details={"status": trade_status, "source": source})
            distribution_snapshot_id = snapshot.id
            db.commit()
            enqueue_reconciliation(user_id, "india")
            if trade_status in {"partial", "unavailable"}:
                try:
                    capture_kite_trade_history.apply_async(
                        args=(user_id, current_snapshot_date().isoformat()), countdown=30, expires=600)
                except Exception:
                    logger.exception("Could not enqueue Kite trade history recovery for user %s", user_id)
            if not superseded:
                publish_saved_snapshot(user_id, saved_at)
                # Warming is read-only and conditional on recent dashboard use.
                # A cache failure cannot invalidate the committed broker snapshot.
                from app.domains.dashboard.distributions import warm_saved_distribution
                try:
                    asyncio.run(warm_saved_distribution(user_id, "india", distribution_snapshot_id, saved_at.isoformat()))
                except Exception:
                    logger.exception("Could not warm saved India distribution")
            logger.info(
                "Zerodha portfolio snapshot synced for user %s on %s via %s",
                user_id,
                result["snapshot_date"],
                source,
            )
            return result
        except KiteError as exc:
            reason = _error_text(exc)
            audit.log(
                user_id,
                "portfolio_sync_failed",
                details={"error": reason, "source": source},
            )
            db.commit()

            if _is_terminal_kite_error(exc):
                logger.warning(
                    "Terminal Zerodha portfolio sync failure for user %s: %s",
                    user_id,
                    reason,
                )
                return {"status": "failed", "reason": reason}

            try:
                raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries))
            except MaxRetriesExceededError:
                logger.exception("Max retries exceeded for Zerodha portfolio sync user %s", user_id)
                return {"status": "failed", "reason": reason}
        except httpx.HTTPError as exc:
            reason = _error_text(exc)
            audit.log(
                user_id,
                "portfolio_sync_failed",
                details={"error": reason, "source": source},
            )
            db.commit()
            try:
                raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries))
            except MaxRetriesExceededError:
                logger.exception("HTTP retries exhausted for Zerodha portfolio sync user %s", user_id)
                return {"status": "failed", "reason": reason}
        except Exception as exc:
            reason = _error_text(exc)
            logger.exception("Unexpected Zerodha portfolio sync failure for user %s", user_id)
            audit.log(
                user_id,
                "portfolio_sync_failed",
                details={"error": reason, "source": source},
            )
            db.commit()
            try:
                raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries))
            except MaxRetriesExceededError:
                return {"status": "failed", "reason": reason}


def is_weekend_snapshot_date(value: date) -> bool:
    return value.weekday() >= 5


@celery.task(bind=True, max_retries=2, soft_time_limit=15, time_limit=25)
def capture_kite_trade_history(self, user_id: int, trade_day: str):
    # Kite serves the current tradebook only. A delayed task cannot backfill a prior session.
    if trade_day != current_snapshot_date().isoformat():
        return {"status": "skipped", "reason": "trade_day_changed"}
    with SyncSessionLocal() as db:
        credentials = SyncZerodhaCredentialRepository(db)
        connection = credentials.get_by_user(user_id)
        if not connection or connection.expires_at <= datetime.now(timezone.utc):
            return {"status": "skipped", "reason": "session_unavailable"}
        token = credentials.get_plaintext_token(user_id)
        if not token:
            return {"status": "skipped", "reason": "session_unavailable"}
        db.commit()
        try:
            rows = service_for_user(user_id, _svc).get_trades_sync(token)
            snapshot = SyncZerodhaPortfolioSnapshotRepository(db).get_by_user_and_date(user_id, date.fromisoformat(trade_day))
            fills, invalid = parse_kite_fills(rows, snapshot.holdings if snapshot else ())
            current_fills = [fill for fill in fills if fill.trade_date.isoformat() == trade_day]
            if invalid:
                logger.warning("Skipped %s incomplete Kite equity fills for user %s", invalid, user_id)
            imported = save_fills(db, user_id, "india", current_fills)
            db.commit()
            enqueue_reconciliation(user_id, "india")
            if imported:
                try:
                    sync_portfolio_snapshot_task.apply_async(args=(user_id, "trade_capture"), countdown=45, expires=600)
                except Exception:
                    logger.exception("Could not queue holdings refresh after trade capture for user %s", user_id)
            return {"status": "completed", "imported": imported, "observed": len(current_fills), "invalid": invalid}
        except KiteError as exc:
            db.rollback()
            if _is_terminal_kite_error(exc):
                logger.warning("Kite trade capture needs a renewed session for user %s", user_id)
                return {"status": "skipped", "reason": "session_unavailable"}
            logger.warning("Kite trade capture failed for user %s", user_id, exc_info=True)
            raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries))
        except Exception as exc:
            db.rollback()
            logger.exception("Kite trade capture failed for user %s", user_id)
            raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries))


@celery.task(soft_time_limit=30, time_limit=45)
def enqueue_kite_trade_history():
    trade_day = current_snapshot_date().isoformat()
    with SyncSessionLocal() as db:
        users = SyncZerodhaCredentialRepository(db).list_active_user_ids(datetime.now(timezone.utc))
    for user_id in users:
        capture_kite_trade_history.apply_async(args=(user_id, trade_day), expires=600)
    return {"status": "queued", "users": len(users), "trade_day": trade_day}


@celery.task(bind=True, max_retries=2, soft_time_limit=120, time_limit=180)
def enqueue_daily_portfolio_sync(self):
    snapshot_date = current_snapshot_date()
    if is_weekend_snapshot_date(snapshot_date):
        logger.info(
            "Skipped Zerodha daily portfolio sync on closed weekend %s",
            snapshot_date,
        )
        return {
            "status": "skipped",
            "reason": "market_closed_weekend",
            "snapshot_date": snapshot_date.isoformat(),
        }

    with SyncSessionLocal() as db:
        cred_repo = SyncZerodhaCredentialRepository(db)
        active_user_ids = cred_repo.list_active_user_ids(datetime.now(tz=timezone.utc))

    for user_id in active_user_ids:
        sync_portfolio_snapshot_task.delay(user_id, "scheduled")  # type: ignore[attr-defined]

    logger.info(
        "Queued daily Zerodha portfolio sync for %s users on %s",
        len(active_user_ids),
        snapshot_date,
    )
    return {
        "status": "queued",
        "users": len(active_user_ids),
        "snapshot_date": snapshot_date.isoformat(),
    }

