"""Conservative equity delivery cash from the authenticated Kite funds response."""
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_FLOOR

from sqlalchemy import select

from .audit import ZerodhaAuditLog


def _number(value):
    if type(value) not in (int, float):
        return None
    amount = Decimal(str(value))
    return amount if amount.is_finite() and abs(amount) <= 10**12 else None


def equity_delivery_receipt(margins, captured_at, observed_at):
    """Bound spendable cash using only cash terms and reject uncertain credits."""
    if observed_at is None or observed_at.tzinfo is None or not captured_at <= observed_at <= captured_at + timedelta(minutes=2):
        return None
    equity = margins.get("equity") if isinstance(margins, dict) else None
    if not isinstance(equity, dict) or equity.get("enabled") is not True:
        return None
    available, utilised = equity.get("available"), equity.get("utilised")
    if not isinstance(available, dict) or not isinstance(utilised, dict):
        return None
    # Kite's general margin and cash views may both include newly credited
    # money. Exclude the account whenever those credit fields are ambiguous.
    funding_credits = ("adhoc_margin", "collateral", "intraday_payin")
    usage_credits = ("holding_sales", "option_premium", "m2m_realised", "m2m_unrealised",
                     "liquid_collateral", "stock_collateral")
    if any(_number(available.get(name)) != 0 for name in funding_credits):
        return None
    if any(_number(utilised.get(name)) != 0 for name in usage_credits):
        return None
    net = _number(equity.get("net"))
    cash, live, opening = (_number(available.get(key)) for key in ("cash", "live_balance", "opening_balance"))
    debits, payout = (_number(utilised.get(key)) for key in ("debits", "payout"))
    if any(value is None for value in (net, cash, live, opening, debits, payout)) or debits < 0 or payout < 0:
        return None
    amount = max(Decimal(0), min(net, cash, live, opening - debits - payout))
    return {
        "amount": float(amount.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)),
        "currency": "INR",
        "as_of": observed_at.isoformat(),
        "source": "zerodha_equity_delivery_cash",
        "basis": "kite_cash_only_lower_bound",
    }


async def read_equity_delivery_receipt(db, owner, snapshot_id, captured_at, as_of):
    """Replay the receipt only for the exact owned and freshly synced snapshot."""
    if not timedelta(0) <= as_of - captured_at <= timedelta(minutes=15):
        return None
    log = ZerodhaAuditLog
    details = await db.scalar(select(log.details).where(
        log.user_id == owner,
        log.action == "portfolio_sync_completed",
        log.created_at >= captured_at,
        log.created_at <= as_of,
        log.details["snapshot_id"].as_integer() == snapshot_id,
        log.details["captured_at"].as_string() == captured_at.isoformat(),
    ).order_by(log.id.desc()).limit(1))
    receipt = details.get("equity_delivery_cash") if isinstance(details, dict) else None
    if not isinstance(receipt, dict) or receipt.get("currency") != "INR" or receipt.get("source") != "zerodha_equity_delivery_cash":
        return None
    if receipt.get("basis") != "kite_cash_only_lower_bound":
        return None
    amount = _number(receipt.get("amount"))
    try:
        observed = datetime.fromisoformat(receipt.get("as_of"))
    except (TypeError, ValueError):
        return None
    if amount is None or amount < 0 or observed.tzinfo is None or not captured_at <= observed <= as_of:
        return None
    return receipt
