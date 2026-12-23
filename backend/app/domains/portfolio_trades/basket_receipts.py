"""Append-only basket intent and explicitly confirmed broker-fill attribution.

The existing owner-scoped broker audit ledger preserves the original approval
and link events without modifying either fills or prior historical purchases.
No endpoint in this module submits, changes or cancels any broker order.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.auth.models import User
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from app.domains.scorecards.storage import of_kind
from app.domains.zerodha.audit import ZerodhaAuditLog

from .imports import MARKET_TIME, VENUES
from .models import PortfolioTrade
from .schemas import Portfolio, PositiveDecimal

APPROVAL = "portfolio_basket_approved"
LINK = "portfolio_basket_fill_linked"


class ApprovedRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing: str = Field(pattern=r"^(NSE|BSE|NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN):[A-Z0-9&._-]{1,64}$")
    action: Literal["Sell All", "Trim", "Add more", "Buy New"]
    side: Literal["BUY", "SELL"]
    quantity: PositiveDecimal | None = None
    amount: PositiveDecimal | None = None
    order_type: Literal["Market", "Limit"]
    limit_price: PositiveDecimal | None = None
    final_score: float | None = Field(default=None, ge=0, le=100)
    mean_score: float | None = Field(default=None, ge=0, le=100)
    mean_count: int = Field(default=0, ge=0, le=10000)
    mean_days: int = Field(ge=1, le=365)
    screeners: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_order(self):
        if (self.action in ("Sell All", "Trim")) != (self.side == "SELL"):
            raise ValueError("Approved action and direction disagree")
        if self.order_type == "Limit" and self.limit_price is None or self.order_type == "Market" and self.limit_price is not None:
            raise ValueError("Limit price must match the order type")
        if self.mean_score is not None and not self.mean_count:
            raise ValueError("A mean requires covered score observations")
        if any(not label.strip() or len(label) > 120 for label in self.screeners):
            raise ValueError("Invalid screener label")
        return self


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    final_id: int = Field(gt=0)
    sequence: int = Field(gt=0)
    rows: list[ApprovedRow] = Field(min_length=1, max_length=500)


class LinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing: str
    fill_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct_fill_ids(self):
        if len(set(self.fill_ids)) != len(self.fill_ids) or any(len(key) != 64 for key in self.fill_ids):
            raise ValueError("Select distinct verified ledger fills")
        return self


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _market(portfolio: Portfolio) -> str:
    return "india" if portfolio == "india" else "us"


def _events(db: Session, user_id: int, portfolio: Portfolio, action: str):
    return select(ZerodhaAuditLog).where(
        ZerodhaAuditLog.user_id == user_id, ZerodhaAuditLog.action == action,
        ZerodhaAuditLog.details["portfolio"].as_string() == portfolio,
    )


def _lock_owner(db: Session, user_id: int) -> None:
    # Keep approval idempotency and the exclusive fill-link check atomic.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).where(User.id == user_id).with_for_update())


def _get_approval(db, user_id, portfolio, approval_id):
    receipt = db.scalar(_events(db, user_id, portfolio, APPROVAL).where(ZerodhaAuditLog.id == approval_id))
    if receipt is None:
        raise ValueError("Approved basket unavailable for this portfolio")
    return receipt


def approve_basket(db: Session, user_id: int, portfolio: Portfolio, body: ApprovalRequest, guarded_review=None) -> dict:
    _lock_owner(db, user_id)
    payload = body.model_dump(mode="json")
    prior = db.scalar(_events(db, user_id, portfolio, APPROVAL).where(
        ZerodhaAuditLog.details["request_id"].as_string() == str(body.request_id)))
    if prior is not None:
        if any(prior.details.get(key) != value for key, value in payload.items()):
            raise ValueError("Approval request ID already belongs to another basket")
        return {"id": prior.id, "approved_at": _utc(prior.created_at)}
    final = db.execute(select(Stage.summary_json["result"], Workflow.sequence, Stage.created_at).join(Workflow).where(
        Stage.id == body.final_id, of_kind("final"), Stage.status == "completed",
        Workflow.user_id == user_id, Workflow.portfolio == portfolio,
    )).first()
    if not final or final[1] != body.sequence or _utc(final[2]) > datetime.now(timezone.utc):
        raise ValueError("Approve only a published final belonging to this workflow and portfolio")
    originals = final[0].get("rows", []) if isinstance(final[0], dict) else []
    market = _market(portfolio)
    keys, us_symbols = set(), set()
    for row in body.rows:
        venue, symbol = row.listing.split(":", 1)
        if venue not in VENUES[market] - {"US"} or row.listing in keys:
            raise ValueError("Each approved listing must be unique and belong to this market")
        keys.add(row.listing)
        if market == "us":
            if symbol in us_symbols:
                raise ValueError("A US symbol cannot appear on multiple venues in one approved basket")
            us_symbols.add(symbol)
        if (market == "india" or row.side == "SELL") and row.quantity is None:
            raise ValueError("Approved share quantity required")
        if market == "india" and row.quantity != row.quantity.to_integral_value():
            raise ValueError("Indian equity quantities must be whole shares")
        if market == "us" and row.side == "BUY" and row.amount is None:
            raise ValueError("Approved US buy amount required")
        matching = [item for item in originals if isinstance(item, dict) and item.get("listing") == row.listing]
        if not matching:
            matching = [item for item in originals if isinstance(item, dict)
                        and isinstance(item.get("venue_listings"), list) and row.listing in item["venue_listings"]]
        if len(matching) != 1:
            raise ValueError(f"No unique published final score for {row.listing}")
        final_score = matching[0].get("final")
        if type(final_score) not in (int, float) or row.final_score is None or abs(row.final_score - final_score) > 0.000001:
            raise ValueError(f"Saved final score changed or unavailable for {row.listing}; reopen the basket")
    receipt = ZerodhaAuditLog(user_id=user_id, action=APPROVAL,
                              details={"version": 1, "portfolio": portfolio, **payload,
                                       **({"anti_churning": {
                                           "policy": guarded_review["policy"], "checked_at": guarded_review["checked_at"],
                                           "policy_revision": guarded_review.get("policy_revision"), "policy_settings": guarded_review.get("policy_settings"),
                                           "snapshot_id": guarded_review["snapshot_id"],
                                           "weekly_sell_budget": guarded_review["weekly_sell_budget"],
                                           "rows": {row.listing: guarded_review["rows"][row.listing] for row in body.rows},
                                       }} if guarded_review else {})})
    db.add(receipt)
    db.flush()
    return {"id": receipt.id, "approved_at": _utc(receipt.created_at)}


def approval_list(db: Session, user_id: int, portfolio: Portfolio) -> list[dict]:
    return [{"id": event.id, "approved_at": _utc(event.created_at),
             "sequence": event.details["sequence"], "selected": len(event.details["rows"])}
            for event in db.scalars(_events(db, user_id, portfolio, APPROVAL)
                                    .order_by(ZerodhaAuditLog.id.desc()).limit(30))]


def _linked_fills(db, user_id, portfolio):
    linked = {}
    for event in db.scalars(_events(db, user_id, portfolio, LINK).order_by(ZerodhaAuditLog.id)):
        for key in event.details.get("fill_ids", []):
            linked.setdefault(key, event.details)
    return linked


def _eligible_candidates(db, receipt, portfolio):
    market = _market(portfolio)
    cutoff = _utc(receipt.created_at)
    until = min(cutoff + timedelta(days=7), datetime.now(timezone.utc))
    symbols = {row["listing"].split(":", 1)[1] for row in receipt.details["rows"]}
    for trade in db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == receipt.user_id, PortfolioTrade.market == market,
        PortfolioTrade.symbol.in_(symbols), PortfolioTrade.executed_at.is_not(None),
        PortfolioTrade.trade_date >= cutoff.astimezone(MARKET_TIME[market]).date(),
        PortfolioTrade.trade_date <= until.astimezone(MARKET_TIME[market]).date(),
    ).order_by(PortfolioTrade.executed_at, PortfolioTrade.trade_key)):
        # A date-only or earlier execution cannot prove that it follows approval.
        if cutoff <= _utc(trade.executed_at) <= until:
            yield trade


def _matches(row, trade, portfolio):
    venue, symbol = row["listing"].split(":", 1)
    return (trade.symbol == symbol and trade.side == row["side"] and
            (trade.exchange == venue or portfolio == "indmoney_us" and trade.exchange == "US"))


def _fill_details(trade):
    return {"id": trade.trade_key, "symbol": trade.symbol, "exchange": trade.exchange,
            "side": trade.side, "executed_at": _utc(trade.executed_at), "quantity": str(trade.quantity),
            "price": str(trade.price), "notional": str(trade.quantity * trade.price),
            "broker_order_id": trade.broker_order_id}


def approval_view(db: Session, user_id: int, portfolio: Portfolio, approval_id: int) -> dict:
    receipt = _get_approval(db, user_id, portfolio, approval_id)
    links = _linked_fills(db, user_id, portfolio)
    candidates = list(_eligible_candidates(db, receipt, portfolio))
    rows = []
    for row in receipt.details["rows"]:
        matches = [trade for trade in candidates if _matches(row, trade, portfolio)]
        confirmed = [trade for trade in matches if (link := links.get(trade.trade_key))
                     and link["approval_id"] == receipt.id and link["listing"] == row["listing"]]
        remaining = [trade for trade in matches if trade.trade_key not in links]
        quantity = sum((trade.quantity for trade in confirmed), Decimal(0))
        notional = sum((trade.quantity * trade.price for trade in confirmed), Decimal(0))
        variance = None
        status = "unlinked"
        if confirmed:
            if portfolio == "indmoney_us" and row["side"] == "BUY":
                # The ledger's notional excludes fees. It is not proof of
                # the exact wallet debit or full broker order status.
                variance = notional - Decimal(row["amount"])
                status = "amount_review"
            else:
                variance = quantity - Decimal(row["quantity"])
                tolerance = Decimal("0.00000001") if portfolio == "indmoney_us" else Decimal(0)
                status = "matched_quantity" if abs(variance) <= tolerance else "partial_quantity" if variance < 0 else "quantity_variance"
        rows.append({**row, "status": status, "linked": [_fill_details(trade) for trade in confirmed],
                     "candidates": [_fill_details(trade) for trade in remaining],
                     "filled_quantity": str(quantity), "filled_notional": str(notional),
                     "variance": str(variance) if variance is not None else None})
    return {"id": receipt.id, "approved_at": _utc(receipt.created_at), "sequence": receipt.details["sequence"],
            "final_id": receipt.details["final_id"], "rows": rows}


def link_basket_fills(db: Session, user_id: int, portfolio: Portfolio, approval_id: int, body: LinkRequest) -> dict:
    _lock_owner(db, user_id)
    receipt = _get_approval(db, user_id, portfolio, approval_id)
    row = next((row for row in receipt.details["rows"] if row["listing"] == body.listing), None)
    if row is None:
        raise ValueError("Listing is not in this approved basket")
    candidates = {trade.trade_key for trade in _eligible_candidates(db, receipt, portfolio) if _matches(row, trade, portfolio)}
    if not set(body.fill_ids) <= candidates:
        raise ValueError("Only matching, broker-confirmed executions after approval may be linked")
    links = _linked_fills(db, user_id, portfolio)
    new_ids = []
    for key in body.fill_ids:
        if key not in links:
            new_ids.append(key)
        elif links[key]["approval_id"] != approval_id or links[key]["listing"] != body.listing:
            raise ValueError("A fill is already linked to another approved order")
    if new_ids:
        db.add(ZerodhaAuditLog(user_id=user_id, action=LINK, details={
            "version": 1, "portfolio": portfolio, "approval_id": approval_id,
            "listing": body.listing, "fill_ids": new_ids,
        }))
        db.flush()
    return approval_view(db, user_id, portfolio, approval_id)


def approved_buy_evidence(db: Session, user_id: int, portfolio: Portfolio, trades: list[PortfolioTrade]) -> dict:
    buys = {trade.trade_key: trade for trade in trades if trade.side == "BUY"}
    if not buys:
        return {}
    links = {key: link for key, link in _linked_fills(db, user_id, portfolio).items() if key in buys}
    if not links:
        return {}
    receipts = {event.id: event for event in db.scalars(_events(db, user_id, portfolio, APPROVAL).where(
        ZerodhaAuditLog.id.in_({link["approval_id"] for link in links.values()})))}
    # Sibling fills share a confirmed broker order only when the full execution
    # identity agrees. Similar price, size or ticker alone is insufficient.
    def order_key(trade):
        return trade.trade_date, trade.exchange, trade.symbol, trade.broker_order_id

    order_links = defaultdict(set)
    for key, link in links.items():
        if buys[key].broker_order_id:
            order_links[order_key(buys[key])].add((link["approval_id"], link["listing"]))
    result = {}
    for key, trade in buys.items():
        if key in links:
            approval_id, listing = links[key]["approval_id"], links[key]["listing"]
        else:
            established = order_links.get(order_key(trade), set())
            if len(established) != 1 or not trade.executed_at:
                continue
            approval_id, listing = next(iter(established))
        receipt = receipts.get(approval_id)
        row = next((row for row in receipt.details["rows"] if row["listing"] == listing), None) if receipt else None
        if row is None or row["side"] != "BUY":
            continue
        if key not in links and (not _matches(row, trade, portfolio) or
                                 not _utc(receipt.created_at) <= _utc(trade.executed_at) <= _utc(receipt.created_at) + timedelta(days=7)):
            continue
        result[key] = {
            "purchase_score": row["mean_score"], "purchase_score_count": row["mean_count"],
            "purchase_score_at": _utc(receipt.created_at), "buy_screeners": row["screeners"],
            "buy_signal_sequence": receipt.details["sequence"], "buy_signal_at": _utc(receipt.created_at),
            "buy_screener_source": "approved_basket", "purchase_final_score": row["final_score"],
            "purchase_approval_id": receipt.id, "purchase_workflow_final_id": receipt.details["final_id"],
            "purchase_workflow_sequence": receipt.details["sequence"],
            "purchase_score_window_days": row["mean_days"],
            "purchase_setup": ((receipt.details.get("anti_churning") or {}).get("rows") or {})
                .get(listing, {}).get("entry_setup"),
        }
    return result
