"""Append broker-reported execution charges after exact reconciliation."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.domains.zerodha.audit import ZerodhaAuditLog

from .basket_receipts import _events, _lock_owner, _market, _utc
from .imports import MARKET_TIME
from .models import PortfolioTrade
from .schemas import Exchange, PositiveDecimal, Symbol

CHARGE = "portfolio_broker_order_charge"
CENT = Decimal("0.01")
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]
SOURCES = {
    "india": {"zerodha_console_execution_charges"},
    "us": {"indmoney_order_details", "indmoney_transactions_report"},
}


class ChargeReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["zerodha_console_execution_charges", "indmoney_order_details", "indmoney_transactions_report"]
    reference: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f\x7f]+$")
    trade_date: date
    executed_at: AwareDatetime | None = None
    broker_order_id: str | None = Field(default=None, min_length=1, max_length=128)
    exchange: Exchange
    symbol: Symbol
    side: Literal["BUY", "SELL"]
    currency: Literal["INR", "USD"]
    quantity: PositiveDecimal
    notional: Money
    charges: Money
    cash_total: Money | None = None

    @model_validator(mode="after")
    def reconcile_receipt(self):
        if not (self.broker_order_id or self.executed_at) or not self.notional:
            raise ValueError("An order ID or confirmed execution time and positive trade amount are required")
        if self.cash_total is not None:
            expected = self.notional + self.charges if self.side == "BUY" else self.notional - self.charges
            if self.cash_total != expected:
                raise ValueError("Broker cash total does not reconcile to the trade amount and charges")
        return self


class ChargeImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receipts: list[ChargeReceipt] = Field(min_length=1, max_length=250)


def charge_orders(db, owner, portfolio):
    return _events(db, owner, portfolio, CHARGE)


def match_order(db, owner, market, row):
    if row.source not in SOURCES[market] or row.currency != ("INR" if market == "india" else "USD"):
        raise ValueError("Charge source and currency must match this broker market")
    if row.executed_at is not None and row.executed_at.astimezone(MARKET_TIME[market]).date() != row.trade_date:
        raise ValueError("Receipt time and trade date must agree in the broker market timezone")
    query = select(PortfolioTrade).where(PortfolioTrade.user_id == owner, PortfolioTrade.market == market,
                                        PortfolioTrade.trade_date == row.trade_date)
    if row.broker_order_id:
        query = query.where(PortfolioTrade.broker_order_id == row.broker_order_id)
    else:
        if market == "india":
            raise ValueError("A Zerodha order ID is required to attribute execution charges")
        # INDmoney's order details can show time only to the minute. Require
        # exactly one reconciled fill in that minute with identical economics.
        minute = _utc(row.executed_at).replace(second=0, microsecond=0)
        query = query.where(PortfolioTrade.symbol == row.symbol, PortfolioTrade.side == row.side,
                            PortfolioTrade.executed_at >= minute,
                            PortfolioTrade.executed_at < minute + timedelta(minutes=1))
    fills = db.scalars(query.order_by(PortfolioTrade.trade_key).limit(501)).all()
    if not fills or len(fills) > 500 or not row.broker_order_id and len(fills) != 1:
        raise ValueError("Receipt has no unambiguous reconciled broker execution")
    if any(fill.symbol != row.symbol or fill.side != row.side or
           fill.exchange != row.exchange and not (market == "us" and "US" in (fill.exchange, row.exchange))
           for fill in fills):
        raise ValueError("Receipt listing or side conflicts with the reconciled order")
    units = sum(fill.quantity for fill in fills)
    gross = sum(fill.quantity * fill.price for fill in fills).quantize(CENT, rounding=ROUND_HALF_UP)
    if units != row.quantity or gross != row.notional:
        raise ValueError("Receipt quantity and trade amount must reconcile to all broker fills")
    return fills


def save_charges(db, owner, portfolio, receipts):
    _lock_owner(db, owner)
    market = _market(portfolio)
    existing = db.scalars(charge_orders(db, owner, portfolio)).all()
    by_fill = {key: item for item in existing for key in item.details["fill_ids"]}
    saved = []
    for row in receipts:
        fills = match_order(db, owner, market, row)
        keys = [fill.trade_key for fill in fills]
        seen = [by_fill[key] for key in keys if key in by_fill]
        if seen:
            first = seen[0]
            if first.details["fill_ids"] != keys or Decimal(first.details["charges"]) != row.charges:
                raise ValueError("Broker execution charges conflict with an existing receipt")
            saved.append(first)
            continue
        entry = ZerodhaAuditLog(user_id=owner, action=CHARGE, details={
            **row.model_dump(mode="json"), "version": 1, "portfolio": portfolio, "fill_ids": keys,
        })
        db.add(entry)
        saved.append(entry)
        by_fill.update(dict.fromkeys(keys, entry))
    db.flush()
    return [{"id": entry.id, "fills": len(entry.details["fill_ids"]), "charges": entry.details["charges"],
             "currency": entry.details["currency"]} for entry in saved]


def execution_charges(db, owner, portfolio, fill_ids):
    if not fill_ids:
        return {}
    keys = set(fill_ids)
    response = {}
    for entry in db.scalars(charge_orders(db, owner, portfolio)):
        order = entry.details
        for key in keys.intersection(order["fill_ids"]):
            response[key] = {"receipt_id": entry.id, "source": order["source"], "charge_currency": order["currency"],
                             "order_charges": order["charges"], "order_fill_count": len(order["fill_ids"])}
    return response
