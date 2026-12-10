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
    skipped = {order_key(order): order for order in finished.get("skipped", [])}
    failed = {order_key(order): order for order in finished.get("failed", [])}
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
    rows = []
    unresolved = 0
    declined = 0
    for key, quantity in expected.items():
        exchange, symbol, side = key
        omitted = skipped.get(key, {}).get("quantity", 0)
        failure = failed.get(key, {})
        row = {
            "exchange": exchange, "tradingsymbol": symbol, "transaction_type": side,
            "reviewed_quantity": quantity, "skipped_quantity": omitted, "state": "unverified",
        }
        rows.append(row)
        matches = candidates[key]
        if not matches and not failure and key not in receipt_ids and omitted == quantity:
            row.update(state="skipped", filled_quantity=0,
                       reason=skipped[key].get("error") or "Cred-X skipped this row before submitting it to Kite.")
            continue
        if not matches and key not in receipt_ids and failure.get("declined") and failure["quantity"] + omitted == quantity:
            row.update(state="declined", filled_quantity=0, reason=failure["error"])
            declined += 1
            continue
        if len(matches) != 1:
            row["reason"] = (
                "Multiple Kite orders match this listing and side." if matches else
                "Kite has yet to return a matching order for the saved order ID." if key in receipt_ids else
                failure.get("error") or ("Submission ended without a recorded Kite order ID or a complete skip for this row."
                                         if finished else "No matching Kite order or completed submission record is available.")
            )
            unresolved += 1
            continue
        order = matches[0]
        order_id = str(order["order_id"])
        status = order.get("status")
        filled = order.get("filled_quantity")
        submitted = order.get("quantity")
        if (order.get("product") != "CNC" or
                failure.get("declined") or type(submitted) is not int or submitted <= 0 or
                submitted + omitted != quantity or type(filled) is not int or not 0 <= filled <= submitted or
                (status == "COMPLETE" and filled != submitted) or
                (key in receipt_ids and order_id != receipt_ids[key])):
            row["reason"] = "The Kite receipt conflicts with the saved basket quantity, order ID or submission outcome."
            unresolved += 1
            continue
        row.update(order_id=order_id, broker_status=status, submitted_quantity=submitted, filled_quantity=filled)
        if status not in TERMINAL:
            row.update(state="open", reason="The matching Kite order has yet to reach a terminal status.")
            unresolved += 1
            continue
        row["state"] = "verified"
        if order.get("status_message"):
            row["reason"] = str(order["status_message"])[:300]
        elif omitted and skipped[key].get("error"):
            row["reason"] = skipped[key]["error"]
        if type(order.get("average_price")) in {int, float}:
            row["average_price"] = order["average_price"]
        results.append({
            "exchange": exchange, "tradingsymbol": symbol, "transaction_type": side,
            "order_id": order_id, "status": status, "quantity": submitted, "filled_quantity": filled,
            "average_price": order.get("average_price"),
        })

    return {
        "resolved": bool(expected) and not unresolved and not conflicts,
        "expected": len(expected), "unresolved": unresolved, "conflict": conflicts,
        "skipped": len(skipped), "declined": declined,
        "submission_finished": bool(finished), "orders": results, "rows": rows,
    }
