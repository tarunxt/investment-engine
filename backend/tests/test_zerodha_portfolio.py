import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from app.domains.zerodha import snapshot_updates, tasks
from app.domains.zerodha.portfolio import build_portfolio_snapshot, kite_holdings_totals


@pytest.mark.asyncio
@pytest.mark.parametrize("credential", [None, SimpleNamespace(expires_at=datetime(2000, 1, 1, tzinfo=timezone.utc))])
async def test_portfolio_sync_marks_missing_or_expired_kite_session(monkeypatch, credential):
    from starlette.requests import Request

    from app.domains.zerodha import router

    credentials = Mock(return_value=SimpleNamespace(get_by_user=AsyncMock(return_value=credential)))
    enqueue = Mock()
    monkeypatch.setattr(router, "ZerodhaCredentialRepository", credentials)
    monkeypatch.setattr(router.sync_portfolio_snapshot_task, "delay", enqueue)

    request = Request({"type": "http", "headers": []})
    with pytest.raises(HTTPException) as rejected:
        await router.queue_portfolio_sync(request, MagicMock(), SimpleNamespace(id=7))

    assert rejected.value.status_code == 401
    assert rejected.value.headers == {"X-CredX-Error": "ZERODHA_SESSION_EXPIRED"}
    enqueue.assert_not_called()


def test_late_kite_sync_retains_newest_capture_and_its_holdings():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.domains.auth.models import User
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
    from app.domains.zerodha.repository import SyncZerodhaPortfolioSnapshotRepository
    from app.infrastructure.database import all_models  # noqa: F401
    from app.infrastructure.database.base import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[User.__table__, ZerodhaPortfolioSnapshot.__table__])
    now = datetime(2026, 12, 8, 4, tzinfo=timezone.utc)
    positions = {"net": [], "day": []}
    first = build_portfolio_snapshot([], positions, {"equity": {"available_margin": 10}}, captured_at=now)
    holding = {"exchange": "NSE", "tradingsymbol": "LATEST", "quantity": 1, "t1_quantity": 0,
               "last_price": 50, "average_price": 45, "pnl": 5, "day_change": 2, "day_change_percentage": 4.16}
    newest = build_portfolio_snapshot([holding], positions, {"equity": {"available_margin": 70}},
                                      captured_at=now + timedelta(minutes=2), source="bottom_fishing")
    delayed = build_portfolio_snapshot([], positions, {"equity": {"available_margin": 25}},
                                       captured_at=now + timedelta(minutes=1))
    with Session(engine) as db:
        db.add(User(id=7, email="kitestore@example.test", username="kitestore", password_hash="unused"))
        db.commit()
        repo = SyncZerodhaPortfolioSnapshotRepository(db)
        saved_id = repo.upsert_snapshot(7, first).id
        db.commit()
        assert repo.upsert_snapshot(7, newest).id == saved_id
        db.commit()
        retained = repo.upsert_snapshot(7, delayed)
        db.commit()
        assert retained.id == saved_id
        assert retained.captured_at.replace(tzinfo=timezone.utc) == newest["captured_at"]
        assert retained.source == "bottom_fishing" and retained.available_margin == 70
        assert [row["tradingsymbol"] for row in retained.holdings] == ["LATEST"]


def test_build_portfolio_snapshot_computes_totals_and_ist_date():
    captured_at = datetime(2026, 5, 30, 10, 45, tzinfo=timezone.utc)
    holdings = [
        {
            "tradingsymbol": "SBIN",
            "exchange": "NSE",
            "quantity": 10,
            "t1_quantity": 0,
            "average_price": 700,
            "last_price": 720,
            "pnl": 200,
            "day_change": 5,
            "day_change_percentage": 0.7,
        },
        {
            "tradingsymbol": "INFY",
            "exchange": "NSE",
            "quantity": 5,
            "t1_quantity": 0,
            "average_price": 1500,
            "last_price": 1490,
            "pnl": -50,
            "day_change": -3,
            "day_change_percentage": -0.2,
        },
    ]
    positions = {
        "net": [
            {
                "tradingsymbol": "NIFTY26JUNFUT",
                "exchange": "NFO",
                "product": "NRML",
                "quantity": 1,
                "value": 250000,
                "pnl": 1200,
                "m2m": 900,
                "last_price": 25100,
                "average_price": 24980,
            }
        ],
        "day": [
            {
                "tradingsymbol": "NIFTY26JUNFUT",
                "exchange": "NFO",
                "day_buy_quantity": 1,
                "day_buy_value": 25100,
                "day_sell_value": 0,
                "day_sell_quantity": 0,
                "realised": 0,
                "unrealised": 1200,
                "pnl": 1200,
            }
        ],
    }

    snapshot = build_portfolio_snapshot(
        holdings,
        positions,
        {"equity": {"available": {"live_balance": 0}}},
        captured_at=captured_at,
        source="scheduled",
    )

    assert snapshot["snapshot_date"].isoformat() == "2026-05-30"
    assert snapshot["source"] == "scheduled"
    assert snapshot["holdings_count"] == 2
    assert snapshot["net_positions_count"] == 1
    assert snapshot["day_positions_count"] == 1
    assert snapshot["holdings_market_value"] == 14650.0
    assert snapshot["holdings_pnl"] == 150.0
    assert snapshot["holdings_day_change_value"] == 35.0
    assert snapshot["positions_pnl"] == 1200.0
    assert snapshot["positions_m2m"] == 900.0
    assert snapshot["holdings"][0]["tradingsymbol"] == "INFY"
    assert snapshot["holdings"][0]["market_value"] >= snapshot["holdings"][1]["market_value"]


def test_saved_market_value_preserves_settled_basis_with_t1_exposure():
    raw = {"tradingsymbol": "SYNTHETIC", "exchange": "NSE", "quantity": 10,
           "t1_quantity": 2, "last_price": 100, "average_price": 80, "pnl": 200, "day_change": 0}
    snapshot = build_portfolio_snapshot([raw], {"net": [], "day": []}, {"equity": {"available": {"live_balance": 300}, "net": 300}})
    assert snapshot["holdings_market_value"] == 1000
    assert snapshot["holdings"][0]["market_value"] == 1000
    assert snapshot["holdings"][0]["t1_quantity"] == 2
    assert raw == {"tradingsymbol": "SYNTHETIC", "exchange": "NSE", "quantity": 10,
                   "t1_quantity": 2, "last_price": 100, "average_price": 80, "pnl": 200, "day_change": 0}


def test_kite_totals_revalue_legacy_captures_and_reconcile_broker_cost():
    rows = [
        dict(quantity=0, t1_quantity=4, last_price=120, average_price=115,
             pnl=20, close_price=121.25, market_value=0),
        dict(quantity=12, t1_quantity=4, last_price=75, average_price=72.22,
             pnl=44.51, day_change=0.35, market_value=900),
    ]
    # A T1 share that settles moves between the two quantity fields.
    settled = [dict(rows[0], quantity=4, t1_quantity=0), rows[1]]
    expected = dict(market_value=1680, invested_value=1615.49, day_change_value=0.60)
    assert kite_holdings_totals(rows, 2) == expected
    assert kite_holdings_totals(settled, 2) == expected
    assert kite_holdings_totals(rows, 3)["market_value"] is None
    assert kite_holdings_totals([dict(rows[0], t1_quantity=None)], 1)["market_value"] is None
    assert kite_holdings_totals([], 0)["market_value"] == 0


@pytest.mark.parametrize(
    "superseded,redis_unavailable", [(False, False), (False, True), (True, False)],
)
def test_sync_notifies_dashboard_after_snapshot_and_trade_history_commit(monkeypatch, superseded, redis_unavailable):
    db = MagicMock()
    session = MagicMock()
    session.__enter__.return_value = db
    credentials = SimpleNamespace(
        get_by_user=lambda _: SimpleNamespace(expires_at=datetime.now(timezone.utc) + timedelta(days=1)),
        get_plaintext_token=lambda _: "test-token",
    )
    broker = Mock()
    broker.get_holdings_sync.return_value = []
    broker.get_positions_sync.return_value = {}
    broker.get_margins_sync.return_value = {"equity": {"available": {"live_balance": 0}}}
    broker.get_trades_sync.return_value = [dict(
        trade_id="trade1", tradingsymbol="ALPHA", product="CNC", exchange="NSE", transaction_type="BUY",
        quantity=1, average_price=100, fill_timestamp="2026-10-28 10:00:00",
    )]
    snapshots = Mock()
    def save_snapshot(_, data):
        captured_at = data["captured_at"] + timedelta(seconds=1 if superseded else 0)
        return SimpleNamespace(**{**data, "captured_at": captured_at, "id": 7})

    snapshots.upsert_snapshot.side_effect = save_snapshot
    monkeypatch.setattr(tasks, "SyncSessionLocal", lambda: session)
    monkeypatch.setattr(tasks, "SyncZerodhaCredentialRepository", lambda _: credentials)
    monkeypatch.setattr(tasks, "SyncZerodhaPortfolioSnapshotRepository", lambda _: snapshots)
    monkeypatch.setattr(tasks, "SyncZerodhaAuditRepository", lambda _: Mock())
    monkeypatch.setattr(tasks, "service_for_user", lambda *_: broker)
    store_trades = Mock(side_effect=lambda *_: db.commit.assert_not_called())
    monkeypatch.setattr(tasks, "save_fills", store_trades)
    reconcile = Mock(side_effect=lambda *_: db.commit.assert_called_once())
    monkeypatch.setattr(tasks, "enqueue_reconciliation", reconcile)

    redis_connection = MagicMock()
    publisher = redis_connection.__enter__.return_value

    def publish(channel, event):
        db.commit.assert_called_once()
        store_trades.assert_called_once()
        snapshots.upsert_snapshot.assert_called_once()
        assert channel == "zerodha_portfolio_updates:7"
        assert json.loads(event) == {
            "type": "zerodha.portfolio_snapshot_saved",
            "captured_at": snapshots.upsert_snapshot.call_args.args[1]["captured_at"].isoformat(),
        }
        if redis_unavailable:
            raise snapshot_updates.redis.ConnectionError("fixture outage")

    publisher.publish.side_effect = publish
    monkeypatch.setattr(snapshot_updates.redis, "from_url", lambda *args, **kwargs: redis_connection)

    from app.domains.dashboard import distributions
    warm = AsyncMock(side_effect=lambda *_: db.commit.assert_called_once())
    monkeypatch.setattr(distributions, "warm_saved_distribution", warm)

    result = tasks.sync_portfolio_snapshot_task.run(7, "scheduled")

    assert result["status"] == "completed"
    reconcile.assert_called_once_with(7, "india")
    if superseded:
        publisher.publish.assert_not_called()
        warm.assert_not_awaited()
    else:
        publisher.publish.assert_called_once()
        warm.assert_awaited_once_with(7, "india", 7, result["captured_at"])


def test_kite_snapshot_updates_subscribe_only_to_the_authenticated_owner(monkeypatch):
    auth = AsyncMock(side_effect=lambda ticket: 7 if ticket == "test-ticket" else None)
    relay = AsyncMock()
    monkeypatch.setattr(snapshot_updates, "user_id_from_ws_token", auth)
    monkeypatch.setattr(snapshot_updates, "relay_channel", relay)
    app = FastAPI()
    app.include_router(snapshot_updates.router)

    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as denied:
            with client.websocket_connect("/ws/zerodha/portfolio?user_id=7"):
                pytest.fail("socket accepted without authentication")
        assert denied.value.code == 4001
        relay.assert_not_awaited()

        with client.websocket_connect("/ws/zerodha/portfolio?token=test-ticket&user_id=8"):
            pass
        relay.assert_awaited_once()
        assert relay.await_args.args[1] == "zerodha_portfolio_updates:7"
        assert relay.await_args.kwargs["auth_identity"] == 7


def test_trade_capture_uses_only_todays_confirmed_stock_fills(monkeypatch):
    trade_day = date.fromisoformat("2026-10-28")
    monkeypatch.setattr(tasks, "current_snapshot_date", lambda: trade_day)
    assert tasks.capture_kite_trade_history.run(7, "2026-10-27")["reason"] == "trade_day_changed"
    db = MagicMock()
    db.__enter__.return_value = db
    broker = Mock()
    broker.get_trades_sync.return_value = [dict(
        trade_id=ref, tradingsymbol="ALPHA", exchange="NSE", transaction_type=side,
        product=product, quantity=1, average_price=100, fill_timestamp=f"{day} 10:00:00",
    ) for ref, side, product, day in [
        ("one", "BUY", "CNC", "2026-10-28"), ("two", "SELL", "CNC", "2026-10-28"),
        ("three", "BUY", "MIS", "2026-10-28"), ("four", "SELL", "CNC", "2026-10-27"),
    ]]
    creds = SimpleNamespace(get_by_user=lambda _: SimpleNamespace(expires_at=datetime.now(timezone.utc) + timedelta(days=1)),
                            get_plaintext_token=lambda _: "fixture")
    store = Mock(return_value=2)
    monkeypatch.setattr(tasks, "SyncSessionLocal", lambda: db)
    monkeypatch.setattr(tasks, "SyncZerodhaCredentialRepository", lambda _: creds)
    monkeypatch.setattr(tasks, "SyncZerodhaPortfolioSnapshotRepository", lambda _: Mock(get_by_user_and_date=lambda *_: None))
    monkeypatch.setattr(tasks, "service_for_user", lambda *_: broker)
    monkeypatch.setattr(tasks, "save_fills", store)
    def verify_committed(*_):
        assert db.commit.call_count == 2

    reconcile = Mock(side_effect=verify_committed)
    monkeypatch.setattr(tasks, "enqueue_reconciliation", reconcile)
    sync = Mock()
    monkeypatch.setattr(tasks.sync_portfolio_snapshot_task, "apply_async", sync)
    assert tasks.capture_kite_trade_history.run(7, trade_day.isoformat())["imported"] == 2
    assert [(row.trade_id, row.side) for row in store.call_args.args[3]] == [("one", "BUY"), ("two", "SELL")]
    assert [call[0] for call in broker.method_calls] == ["get_trades_sync"]
    reconcile.assert_called_once_with(7, "india")
    sync.assert_called_once_with(args=(7, "trade_capture"), countdown=45, expires=600)
