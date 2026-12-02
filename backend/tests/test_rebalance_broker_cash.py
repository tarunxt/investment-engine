from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.domains.indmoney_us import cash_evidence as us
from app.domains.zerodha.audit import ZerodhaAuditLog
from app.domains.zerodha.cash_evidence import equity_delivery_receipt, read_equity_delivery_receipt
from app.domains.zerodha.portfolio import build_portfolio_snapshot

CAPTURED = datetime(2026, 12, 2, 11, tzinfo=timezone.utc)
OBSERVED = CAPTURED + timedelta(seconds=1)
ACCOUNT_UUID = "3fb1e8a9-f7d5-4d90-95e2-43e7326b5636"


def kite_payload():
    return {"equity": {
        "enabled": True,
        "net": 850.781,
        "available": dict(adhoc_margin=0, collateral=0, intraday_payin=0,
                          cash=1020.001, live_balance=1000, opening_balance=1020.001),
        "utilised": dict(holding_sales=0, option_premium=0, m2m_realised=0, m2m_unrealised=0,
                         liquid_collateral=0, stock_collateral=0, debits=150.001, payout=19.219),
    }}


def test_kite_receipt_bounds_use_confirmed_cash_without_rounding_up():
    margin = kite_payload()
    snapshot = build_portfolio_snapshot([], {}, margin, captured_at=CAPTURED, broker_funds_observed_at=OBSERVED)
    assert snapshot["available_margin"] == 1000
    receipt = snapshot["equity_delivery_cash"]
    assert receipt == dict(amount=850.78, source="zerodha_equity_delivery_cash", currency="INR",
                           basis="kite_cash_only_lower_bound", as_of=OBSERVED.isoformat())
    assert "equity_delivery_cash" not in build_portfolio_snapshot([], {}, margin, captured_at=CAPTURED)


@pytest.mark.parametrize("group,field,value", [
    ("available", "collateral", 20),
    ("available", "adhoc_margin", 20),
    ("available", "intraday_payin", 20),
    ("available", "opening_balance", None),
    ("utilised", "holding_sales", -20),
    ("utilised", "option_premium", 20),
    ("utilised", "m2m_realised", 20),
    ("utilised", "debits", -20),
    ("utilised", "payout", True),
    ("utilised", "liquid_collateral", 20),
])
def test_kite_rejects_unknown_or_ineligible_broker_cash_components(group, field, value):
    margin = kite_payload()
    margin["equity"][group][field] = value
    assert equity_delivery_receipt(margin, CAPTURED, OBSERVED) is None


@pytest.mark.asyncio
async def test_kite_receipt_replays_exact_user_and_snapshot_time_only():
    from app.domains.prompts.models import Prompt  # noqa: F401; complete User relationship registry

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(ZerodhaAuditLog.__table__.create)
        receipt = equity_delivery_receipt(kite_payload(), CAPTURED, OBSERVED)
        async with async_sessionmaker(engine)() as db:
            db.add(ZerodhaAuditLog(user_id=7, action="portfolio_sync_completed", created_at=OBSERVED,
                                   details={"snapshot_id": 9, "captured_at": CAPTURED.isoformat(),
                                            "equity_delivery_cash": receipt}))
            await db.commit()
            as_of = OBSERVED + timedelta(minutes=2)
            assert await read_equity_delivery_receipt(db, 7, 9, CAPTURED, as_of) == receipt
            assert await read_equity_delivery_receipt(db, 8, 9, CAPTURED, as_of) is None
            assert await read_equity_delivery_receipt(db, 7, 8, CAPTURED, as_of) is None
            assert await read_equity_delivery_receipt(db, 7, 9, CAPTURED + timedelta(microseconds=1), as_of) is None
            assert await read_equity_delivery_receipt(db, 7, 9, CAPTURED, CAPTURED + timedelta(hours=3)) is None
    finally:
        await engine.dispose()


def configure_partner(monkeypatch, broker, account):
    monkeypatch.setenv("CREDX_INDMONEY_US_CASH_OWNER_ID", "7")
    monkeypatch.setenv("CREDX_INDMONEY_US_CASH_BROKER", broker)
    monkeypatch.setenv("CREDX_INDMONEY_US_CASH_ACCOUNT_ID", account)
    monkeypatch.setenv("CREDX_INDMONEY_US_CASH_READ_TOKEN", "unit-test-read-only-token")


@pytest.mark.asyncio
@pytest.mark.parametrize("broker", ["alpaca_gift", "drivewealth"])
async def test_us_cash_caps_by_settled_balance_and_reconciles_complete_holdings(monkeypatch, broker):
    account = ACCOUNT_UUID if broker == "alpaca_gift" else ACCOUNT_UUID + ".12345"
    configure_partner(monkeypatch, broker, account)
    captured = datetime.now(timezone.utc)
    snapshot = SimpleNamespace(user_id=7, holdings=[{"symbol": "AAPL", "quantity": 1.25}],
                               holdings_count=1, wallet_balance=999_999)
    if broker == "alpaca_gift":
        funds = dict(id=account, currency="USD", status="ACTIVE", trading_blocked=False, account_blocked=False,
                     cash="2000", multiplier="1", cash_withdrawable="800.129", buying_power="900")
        positions = [dict(symbol="AAPL", qty="1.25", side="long", asset_class="us_equity")]
        host = "broker-api.giftcity.in.alpaca.markets"
    else:
        funds = dict(accountID=account, tradingType="CASH", cash=dict(
            cashBalance=2000, cashAvailableForWithdrawal=800.129, cashAvailableForTrade=900))
        positions = dict(accountID=account, tradingType="CASH", equityPositions=[dict(symbol="AAPL", openQty=1.25, side="B")])
        host = "bo-api.drivewealth.io"
    calls = []

    def handle(request):
        calls.append(request.url.path)
        assert request.url.host == host and request.method == "GET" and account in request.url.path
        assert request.headers["Authorization"] == "Bearer unit-test-read-only-token"
        return httpx.Response(200, json=positions if request.url.path.endswith("/positions") else funds)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(us.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs))
    assert await us.read_verified_cash(8, snapshot, captured) is None
    assert await us.read_verified_cash(7, snapshot, captured - timedelta(minutes=16)) is None
    assert not calls
    result = await us.read_verified_cash(7, snapshot, captured)
    assert len(calls) == 2
    assert result["amount"] == 800.12 and result["currency"] == "USD"
    assert result["basis"] == f"{broker}_settled_cash_only"
    assert account not in str(result)
    snapshot.holdings[0]["quantity"] = 2.5
    assert await us.read_verified_cash(7, snapshot, captured) is None
    # A matching share count is not a substitute for the settled cash field.
    snapshot.holdings[0]["quantity"] = 1.25
    if broker == "alpaca_gift":
        funds.pop("cash_withdrawable")
    else:
        funds["cash"].pop("cashAvailableForWithdrawal")
    assert await us.read_verified_cash(7, snapshot, captured) is None
