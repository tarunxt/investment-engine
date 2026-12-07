"""Reconcile a reviewed basket using account-scoped audit rows and Kite receipts."""

from sqlalchemy import select

from .audit import ZerodhaAuditLog

BASKET_TAG_PATTERN = r"^cx[0-9a-f]{18}$"
START = "protected_basket_started"
FINISH = "protected_basket_submission_finished"
RECONCILED = "protected_basket_reconciled"
TERMINAL = {"COMPLETE", "REJECTED", "CANCELLED"}


async def basket_event(db, owner: int, action: str, tag: str):
    return await db.scalar(select(ZerodhaAuditLog).where(
        ZerodhaAuditLog.user_id == owner,
        ZerodhaAuditLog.action == action,
        ZerodhaAuditLog.details["tag"].as_string() == tag,
    ).order_by(ZerodhaAuditLog.id.desc()).limit(1))


def order_key(order):
    return (order.get("exchange", ""), order.get("tradingsymbol", ""), order.get("transaction_type", ""))


def reconcile_basket(tag, reviewed, order_book, finished):
    expected = {order_key(order): order["quantity"] for order in reviewed}
    skipped = {order_key(order): order["quantity"] for order in finished.get("skipped", [])}
    receipt_ids = {order_key(order): order["order_id"] for order in finished.get("placed", []) if order["order_id"]}
    known_ids = set(receipt_ids.values())
    candidates = {key: [] for key in expected}
    conflicts = False
    seen = set()
    for order in order_book:
        order_id = str(order.get("order_id") or "")
        if order.get("tag") != tag and order_id not in known_ids:
            continue
        key = order_key(order)
        if key not in expected or not order_id or order_id in seen:
            conflicts = True
            continue
        seen.add(order_id)
        candidates[key].append(order)

    results = []
    unresolved = 0
    for key, quantity in expected.items():
        omitted = skipped.get(key, 0)
        if not candidates[key] and omitted == quantity:
            continue
        if len(candidates[key]) != 1:
            unresolved += 1
            continue
        order = candidates[key][0]
        order_id = str(order["order_id"])
        status = order.get("status")
        filled = order.get("filled_quantity")
        submitted = order.get("quantity")
        if (order.get("product") != "CNC" or
                status not in TERMINAL or type(submitted) is not int or submitted <= 0 or
                submitted + omitted != quantity or type(filled) is not int or not 0 <= filled <= submitted or
                (status == "COMPLETE" and filled != submitted) or
                (key in receipt_ids and order_id != receipt_ids[key])):
            unresolved += 1
            continue
        exchange, symbol, side = key
        results.append({
            "exchange": exchange, "tradingsymbol": symbol, "transaction_type": side,
            "order_id": order_id, "status": status, "quantity": submitted, "filled_quantity": filled,
            "average_price": order.get("average_price"),
        })

    return {
        "resolved": bool(expected) and not unresolved and not conflicts,
        "expected": len(expected), "unresolved": unresolved, "conflict": conflicts,
        "skipped": len(skipped), "orders": results,
    }
