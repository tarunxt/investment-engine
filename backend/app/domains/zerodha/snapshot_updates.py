"""Notify the dashboard when one of the owner's broker snapshots is saved."""

import json
from datetime import datetime

import redis
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import settings
from app.core.logging import get_logger
from app.shared.ws_relay import relay_channel, user_id_from_ws_token

logger = get_logger(__name__)
router = APIRouter(tags=["websocket"])


def _channel(user_id: int) -> str:
    return f"zerodha_portfolio_updates:{user_id}"


def publish_saved_snapshot(user_id: int, captured_at: datetime) -> None:
    _publish(user_id, {
        "type": "zerodha.portfolio_snapshot_saved",
        "captured_at": captured_at.isoformat(),
    })


def publish_indmoney_snapshot(user_id: int, snapshot_id: int) -> None:
    _publish(user_id, {
        "type": "indmoney.portfolio_snapshot_saved",
        "snapshot_id": snapshot_id,
    })


def _publish(user_id: int, event: dict) -> None:
    try:
        with redis.from_url(
            settings.redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            client.publish(_channel(user_id), json.dumps(event))
    except redis.RedisError:
        # The snapshot is already durable. Dashboard clients can check saved revisions.
        logger.warning("Could not notify user %s of the saved portfolio snapshot", user_id, exc_info=True)


@router.websocket("/ws/zerodha/portfolio")
async def ws_portfolio_updates(websocket: WebSocket, token: str | None = Query(None)):
    user_id = await user_id_from_ws_token(token)
    if user_id is None:
        await websocket.close(code=4001, reason="Unauthorized")
        return

    await websocket.accept()
    try:
        await relay_channel(websocket, _channel(user_id), auth_identity=user_id)
    except WebSocketDisconnect:
        pass
