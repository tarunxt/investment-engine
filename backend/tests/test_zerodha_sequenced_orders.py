import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.domains.zerodha import router as zerodha_router
from app.domains.zerodha.schemas import (
    ZerodhaProtectedMarketOrderRequest,
    ZerodhaSequencedProtectedMarketRequest,
)


class FakeRepo:
    def __init__(self, db):
        pass

    async def get_plaintext_token(self, user_id):
        return "token"


class FakeAudit:
    def __init__(self, db):
        self.events = []

    async def log(self, *args, **kwargs):
        self.events.append((args, kwargs))


class FakeDb:
    async def commit(self):
        pass


@pytest.mark.anyio
async def test_tagged_basket_reserves_the_attempt_and_does_not_submit_it_twice(monkeypatch):
    tag = "cx1234567890abcdef12"
    rows = []

    class TaggedDb(FakeDb):
        def add(self, event):
            rows.append(event)

    async def connection(*_):
        return object()

    async def event(_db, owner, action, reference):
        return next((row for row in rows if row.user_id == owner and row.action == action
                     and row.details["tag"] == reference), None)

    svc = FakeSvc()
    monkeypatch.setattr(zerodha_router, "_svc", svc)
    monkeypatch.setattr(zerodha_router, "lock_connection", connection)
    monkeypatch.setattr(zerodha_router, "readable_token", lambda _: "token")
    monkeypatch.setattr(zerodha_router, "basket_event", event)
    monkeypatch.setattr(zerodha_router, "ZerodhaAuditLog", SimpleNamespace)
    body = req(order("SELLME", "SELL"), order("BUYME", "BUY", 5), basket_attempt=tag)
    user = SimpleNamespace(id=1)
    db = TaggedDb()
    response = await zerodha_router.place_protected_market_orders_sequenced(FakeRequest(), body, db, user)
    assert response.placed_count == 2
    assert [order["tag"] for order in svc.placed] == [tag, tag]
    assert rows[0].action == zerodha_router.START
    assert rows[-1].action == zerodha_router.FINISH
    with pytest.raises(HTTPException) as error:
        await zerodha_router.place_protected_market_orders_sequenced(FakeRequest(), body, db, user)
    assert error.value.status_code == 409
    assert len(svc.placed) == 2


@pytest.mark.anyio
async def test_tagged_basket_records_declines_and_keeps_uncertain_buys_reserved(monkeypatch):
    tag = "cx1234567890abcdef12"
    logs = []
    calls = []

    class TaggedDb(FakeDb):
        def add(self, event):
            logs.append(event)

    class FailingSvc(FakeSvc):
        async def place_order(self, token, order_data, *, variety="regular"):
            calls.append(asyncio.get_running_loop().time())
            if order_data["transaction_type"] == "SELL":
                raise zerodha_router.KiteError("Too many requests", status_code=429)
            return {}

    async def no_attempt(*_):
        return None

    monkeypatch.setattr(zerodha_router, "_svc", FailingSvc(margin=275, quote=100))
    monkeypatch.setattr(zerodha_router, "lock_connection", no_attempt)
    monkeypatch.setattr(zerodha_router, "readable_token", lambda _: "token")
    monkeypatch.setattr(zerodha_router, "basket_event", no_attempt)
    monkeypatch.setattr(zerodha_router, "ZerodhaAuditLog", SimpleNamespace)
    other_buy = order("OTHER", "BUY", 1).model_copy(update={"estimated_price": 100})
    body = req(order("SELLME", "SELL"), order("BUYME", "BUY", 4), other_buy, basket_attempt=tag)
    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), body, TaggedDb(), SimpleNamespace(id=1),
    )
    assert response.failed_count == 2 and response.skipped_count == 2
    assert len(calls) == 2 and calls[-1] - calls[0] >= 0.12
    finished = logs[-1].details
    assert finished["placed"] == []
    assert [(row["tradingsymbol"], row["quantity"], row["declined"]) for row in finished["failed"]] == [
        ("SELLME", 10, True), ("BUYME", 2, False),
    ]
    assert [(row["tradingsymbol"], row["quantity"]) for row in finished["skipped"]] == [
        ("BUYME", 2), ("OTHER", 1),
    ]


class FakeRequest:
    headers = {}
    client = SimpleNamespace(host="127.0.0.1")


class FakeSvc:
    direct_market_orders_enabled = True

    def __init__(self, *, sell_status="COMPLETE", margin=10_000, quote=100):
        self.sell_status = sell_status
        self.margin = margin
        self.quote = quote
        self.placed = []
        self.order_counter = 0

    async def place_order(self, token, order_data, *, variety="regular"):
        self.order_counter += 1
        order_id = f"order-{self.order_counter}"
        self.placed.append(order_data)
        return {"order_id": order_id}

    async def get_orders(self, token):
        return [
            {
                "order_id": "order-1",
                "status": self.sell_status,
                "filled_quantity": 10 if self.sell_status == "COMPLETE" else 0,
                "average_price": 100,
            }
        ]

    async def get_margins(self, token):
        return {"equity": {"available": {"live_balance": self.margin}}}

    async def get_quotes(self, token, instruments):
        return {instruments[0]: {"last_price": self.quote}}


def req(*orders, **kwargs):
    return ZerodhaSequencedProtectedMarketRequest(orders=list(orders), **kwargs)


def order(symbol, side, quantity=10):
    return ZerodhaProtectedMarketOrderRequest(
        tradingsymbol=symbol,
        exchange="NSE",
        transaction_type=side,
        quantity=quantity,
        market_protection="-1",
    )


@pytest.fixture(autouse=True)
def patch_repos(monkeypatch):
    monkeypatch.setattr(zerodha_router, "ZerodhaCredentialRepository", FakeRepo)
    monkeypatch.setattr(zerodha_router, "ZerodhaAuditRepository", FakeAudit)


@pytest.mark.anyio
async def test_sequenced_sell_complete_places_affordable_buys(monkeypatch):
    svc = FakeSvc(margin=1_000, quote=100)
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), req(order("SELLME", "SELL"), order("BUYME", "BUY", 5), safety_buffer_amount=50), FakeDb(), SimpleNamespace(id=1)
    )

    assert response.sell_phase_complete is True
    assert response.placed_count == 2
    assert [placed["transaction_type"] for placed in svc.placed] == ["SELL", "BUY"]


@pytest.mark.anyio
async def test_sequenced_uses_completed_sell_proceeds_when_margin_is_stale(monkeypatch):
    svc = FakeSvc(margin=0, quote=100)
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), req(order("SELLME", "SELL"), order("BUYME", "BUY", 5), safety_buffer_amount=50), FakeDb(), SimpleNamespace(id=1)
    )

    assert response.sell_phase_complete is True
    assert response.placed_count == 2
    assert response.skipped_count == 0
    assert [placed["transaction_type"] for placed in svc.placed] == ["SELL", "BUY"]
    assert "Using detected completed sell proceeds" in "; ".join(response.messages)


@pytest.mark.anyio
async def test_sequenced_sell_rejected_skips_unaffordable_buys(monkeypatch):
    svc = FakeSvc(sell_status="REJECTED", margin=0, quote=100)
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), req(order("SELLME", "SELL"), order("BUYME", "BUY", 5)), FakeDb(), SimpleNamespace(id=1)
    )

    assert response.skipped_count == 1
    assert [placed["transaction_type"] for placed in svc.placed] == ["SELL"]


@pytest.mark.anyio
async def test_sequenced_partial_margin_clamps_buy_quantity(monkeypatch):
    svc = FakeSvc(margin=350, quote=100)
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), req(order("SELLME", "SELL"), order("BUYME", "BUY", 5), safety_buffer_amount=50, wait_for_sell_completion=False), FakeDb(), SimpleNamespace(id=1)
    )

    assert response.buy_results[0].quantity == 3
    assert response.skipped_count == 1


@pytest.mark.anyio
async def test_sequenced_uses_client_price_when_buy_quote_refresh_fails(monkeypatch):
    class QuoteFailSvc(FakeSvc):
        async def get_quotes(self, token, instruments):
            quote_calls.append(instruments)
            raise zerodha_router.KiteError("quote permission denied", "PermissionException")

    quote_calls = []
    svc = QuoteFailSvc(margin=1_000, quote=100)
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    buy_order = order("BUYME", "BUY", 5).model_copy(update={"estimated_price": 100, "last_price": 100})
    other_buy = buy_order.model_copy(update={"tradingsymbol": "BUYTOO", "quantity": 1})
    response = await zerodha_router.place_protected_market_orders_sequenced(
        FakeRequest(), req(order("SELLME", "SELL"), buy_order, other_buy, safety_buffer_amount=50), FakeDb(), SimpleNamespace(id=1)
    )

    assert response.placed_count == 3
    assert response.skipped_count == 0
    assert quote_calls == [["NSE:BUYME", "NSE:BUYTOO"]]
    assert [placed["transaction_type"] for placed in svc.placed] == ["SELL", "BUY", "BUY"]
    assert "using client basket price" in "; ".join(response.messages)


@pytest.mark.anyio
async def test_sequenced_direct_market_disabled_returns_503(monkeypatch):
    svc = FakeSvc()
    svc.direct_market_orders_enabled = False
    monkeypatch.setattr(zerodha_router, "_svc", svc)

    with pytest.raises(HTTPException) as exc:
        await zerodha_router.place_protected_market_orders_sequenced(
            FakeRequest(), req(order("SELLME", "SELL")), FakeDb(), SimpleNamespace(id=1)
        )
    assert exc.value.status_code == 503
