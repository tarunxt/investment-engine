import pytest

from app.domains.zerodha.basket_reconciliation import reconcile_basket
from app.domains.zerodha.service import KiteError, ZerodhaService

TAG = "cx1234567890abcdef12"
REVIEWED = [
    {"exchange": "NSE", "tradingsymbol": "SELLME", "transaction_type": "SELL", "quantity": 5},
    {"exchange": "BSE", "tradingsymbol": "BUYME", "transaction_type": "BUY", "quantity": 3},
]


def kite(index, **changes):
    return {**REVIEWED[index], "tag": TAG, "order_id": str(index + 1), "status": "COMPLETE",
            "product": "CNC", "filled_quantity": REVIEWED[index]["quantity"], "average_price": 100, **changes}


def test_reconciles_full_tagged_receipts_even_if_submission_response_was_lost():
    result = reconcile_basket(TAG, REVIEWED, [kite(0), kite(1)], {})
    assert result["resolved"]
    assert len(result["orders"]) == 2


def test_recent_manual_or_open_orders_do_not_release_an_uncertain_basket():
    for order in (kite(1, tag=None), kite(1, status="OPEN", filled_quantity=0),
                  kite(1, quantity=2, filled_quantity=2), kite(1, exchange="NSE")):
        result = reconcile_basket(TAG, REVIEWED, [kite(0), order], {})
        assert not result["resolved"]
        assert [row["order_id"] for row in result["orders"]] == ["1"]


def test_reconciles_confirmed_reductions_and_broker_rejections_without_counting_as_full_fills():
    result = reconcile_basket(TAG, REVIEWED, [
        kite(0, status="REJECTED", filled_quantity=0),
        kite(1, quantity=2, filled_quantity=2),
    ], {"skipped": [{**REVIEWED[1], "quantity": 1}]})
    assert result["resolved"]
    assert result["skipped"] == 1
    assert result["orders"][0]["status"] == "REJECTED"
    assert result["orders"][1]["filled_quantity"] == 2


def test_accepts_only_the_exact_audited_receipt_when_a_tag_is_missing():
    history = {"placed": [{**REVIEWED[1], "order_id": "2"}]}
    assert reconcile_basket(TAG, REVIEWED, [kite(0), kite(1, tag=None)], history)["resolved"]
    assert not reconcile_basket(TAG, REVIEWED, [kite(0), kite(1, order_id="different")], history)["resolved"]


def test_duplicate_or_unreviewed_broker_orders_keep_the_attempt_pending():
    assert not reconcile_basket(TAG, REVIEWED, [kite(0), kite(1), kite(1)], {})["resolved"]
    result = reconcile_basket(TAG, REVIEWED, [kite(0), kite(1), kite(1, order_id="4", tradingsymbol="OTHER")], {})
    assert result["conflict"] and not result["resolved"]


def test_legacy_missing_receipt_remains_unverified_after_submission_finishes():
    receipt = reconcile_basket(TAG, REVIEWED, [kite(0)], {"placed": [{**REVIEWED[0], "order_id": "1"}], "skipped": []})
    assert receipt["submission_finished"] and not receipt["resolved"]
    assert receipt["unresolved"] == 1
    assert receipt["rows"][0]["filled_quantity"] == 5
    assert receipt["rows"][1]["state"] == "unverified"
    assert "without a recorded Kite order ID" in receipt["rows"][1]["reason"]


def test_only_proven_declines_count_as_terminal_without_an_order_id():
    for declined in (False, True):
        finished = {
            "failed": [{**REVIEWED[1], "quantity": 2, "error": "Recorded response", "declined": declined}],
            "skipped": [{**REVIEWED[1], "quantity": 1, "error": "Reduced to affordable quantity"}],
        }
        result = reconcile_basket(TAG, REVIEWED, [kite(0)], finished)
        assert result["resolved"] is declined
        assert result["rows"][1]["reason"] == "Recorded response"
        assert result["rows"][1]["state"] == ("declined" if declined else "unverified")
    assert not reconcile_basket(TAG, REVIEWED, [kite(0), kite(1, quantity=2, filled_quantity=2)], finished)["resolved"]


@pytest.mark.anyio
async def test_missing_order_book_never_passes_as_an_empty_book(monkeypatch):
    service = ZerodhaService()

    async def request(*args, **kwargs):
        return payload

    monkeypatch.setattr(service, "_request_async", request)
    for payload in (None, {}, [None]):
        with pytest.raises(KiteError, match="incomplete order book"):
            await service.get_orders("fixture")
    payload = []
    assert await service.get_orders("fixture") == []
