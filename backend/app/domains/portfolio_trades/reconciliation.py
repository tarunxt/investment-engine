"""Rebuild current FIFO coverage from broker fills and an owner-scoped holdings snapshot."""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
import hashlib
import json

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, attributes

from app.domains.scorecards.rebalance_identity import swing_isin
from app.domains.zerodha.audit import ZerodhaAuditLog

from .imports import MARKET_TIME
from .models import PortfolioTrade
from .provenance import utc
from .schemas import DeliveryNetting, Market, ReconciliationIssue, ReconciliationStatus

ACTION = {"india": "portfolio_trade_reconciled_india", "us": "portfolio_trade_reconciled_us"}
VALID_ISIN = re.compile(r"^IN[A-Z0-9]{9}[0-9]$")
VALID_SYMBOL = re.compile(r"^[A-Z0-9&._-]{1,64}$")
AVERAGE_COST_TOLERANCE = Decimal("0.02")
US_QUANTITY_TOLERANCE = Decimal("0.00000001")
RECENT_IDENTITY_EVIDENCE = timedelta(days=30)


@dataclass(frozen=True)
class Holding:
    symbol: str
    listing: str
    isin: str | None
    quantity: Decimal | None
    average_price: Decimal | None
    settled_quantity: Decimal | None = None


def _amount(value) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _holdings(rows: list[dict], market: Market) -> list[Holding]:
    result = []
    for row in rows:
        symbol = str(row.get("tradingsymbol" if market == "india" else "symbol") or "").strip().upper()
        exchange = str(row.get("exchange") or "").strip().upper() if market == "india" else "US"
        if not VALID_SYMBOL.fullmatch(symbol) or (market == "india" and exchange not in {"NSE", "BSE"}):
            continue
        quantity = _amount(row.get("quantity"))
        settled = quantity
        average = _amount(row.get("average_price"))
        if market == "india":
            unsettled = _amount(row.get("t1_quantity", 0))
            quantity = quantity + unsettled if quantity is not None and unsettled is not None else None
            if row.get("discrepancy"):
                average = None
        elif average is None and quantity and (invested := _amount(row.get("invested_value"))) is not None:
            average = invested / quantity
        if quantity == 0:
            continue
        isin = str(row.get("isin") or "").strip().upper() if market == "india" else ""
        result.append(Holding(symbol, f"{exchange}:{symbol}", isin if VALID_ISIN.fullmatch(isin) else None,
                              quantity, average, settled))
    return result


def _catalog_listings(holdings: list[Holding], master: dict) -> dict[str, str]:
    # The broker's holding ISIN must also be confirmed on its exact listing.
    held_isins = {row.isin for row in holdings if row.isin and swing_isin({
        "listing": row.listing, "exchange": row.listing.split(":", 1)[0], "isin": row.isin,
    }, master)}
    candidates = {}
    for listing, instrument in master.items():
        if instrument.get("isin") not in held_isins:
            continue
        isin = swing_isin({"listing": listing, "exchange": listing.split(":", 1)[0]}, master)
        if isin:
            candidates[listing] = isin
    return candidates


def _recent_closed_venue_catalog(trades: list[PortfolioTrade], master: dict) -> dict[str, str]:
    """Resolve only recently traded, directory-confirmed dual-venue identities.

    Closed positions are absent from the holdings list, so the usual held-ISIN
    catalog cannot repair a recent cross-exchange exit. Require actual owner
    fills on both venues, an exact listed-equity identity on both, and no
    conflicting broker ISIN. Older/history-only symbols remain unmodified.
    """
    groups = defaultdict(dict)
    conflicted = set()
    for trade in trades:
        listing = f"{trade.exchange}:{trade.symbol}"
        if trade.exchange not in ("NSE", "BSE"):
            continue
        isin = swing_isin({"listing": listing, "exchange": trade.exchange}, master)
        if not isin:
            continue
        groups[isin][listing] = isin
        if trade.isin and trade.isin != isin:
            conflicted.add(isin)
    return {listing: isin for isin, listings in groups.items()
            if isin not in conflicted and {k.split(":", 1)[0] for k in listings} == {"NSE", "BSE"}
            for listing in listings}


def _repair_recent_isins(db: Session, trades: list[PortfolioTrade], catalog: dict[str, str],
                         master: dict, observed_day: date) -> int:
    # A current catalogue cannot identify a recycled symbol in old history.
    # Existing tradebook ISINs are authoritative and can contradict the catalogue.
    first_day = observed_day - RECENT_IDENTITY_EVIDENCE
    conflicts = {f"{trade.exchange}:{trade.symbol}" for trade in trades if trade.isin and
                 first_day <= trade.trade_date <= observed_day and
                 catalog.get(f"{trade.exchange}:{trade.symbol}", trade.isin) != trade.isin}
    updates = defaultdict(list)
    for trade in trades:
        listing = f"{trade.exchange}:{trade.symbol}"
        if (trade.isin or listing in conflicts or listing not in catalog
                or not first_day <= trade.trade_date <= observed_day):
            continue
        listed_on = master[listing].get("listed_on")
        if listed_on:
            try:
                first_listed = (datetime.fromtimestamp(listed_on / 1000, MARKET_TIME["india"]).date()
                                if type(listed_on) in (int, float) else date.fromisoformat(str(listed_on)[:10]))
            except (ValueError, OverflowError, OSError):
                continue
            if trade.trade_date < first_listed:
                continue
        updates[catalog[listing]].append(trade)
    repaired = 0
    for isin, rows in updates.items():
        for offset in range(0, len(rows), 250):
            batch = rows[offset:offset + 250]
            changed = set(db.scalars(update(PortfolioTrade).where(
                PortfolioTrade.user_id == batch[0].user_id, PortfolioTrade.market == "india",
                PortfolioTrade.trade_key.in_([row.trade_key for row in batch]), PortfolioTrade.isin.is_(None),
            ).values(isin=isin).returning(PortfolioTrade.trade_key).execution_options(synchronize_session=False)))
            for row in batch:
                if row.trade_key in changed:
                    attributes.set_committed_value(row, "isin", isin)
                else:
                    # A concurrent broker report may have supplied different evidence.
                    db.expire(row, ["isin"])
            repaired += len(changed)
    return repaired


def _open_lots(trades: list[PortfolioTrade], quantities: dict[str, Decimal] | None = None) -> tuple[Decimal, Decimal | None, str | None]:
    lots: deque[tuple[Decimal, Decimal]] = deque()
    buys, sells = defaultdict(set), defaultdict(set)
    earlier_sale = False
    for trade in sorted(trades, key=lambda row: (row.trade_date, utc(row.executed_at).timestamp()
                                               if row.executed_at else float("-inf"), row.trade_key)):
        part = (quantities or {}).get(trade.trade_key, trade.quantity)
        if not part:
            continue
        stamp = utc(trade.executed_at) if trade.executed_at else None
        if trade.side == "BUY":
            buys[trade.trade_date].add(stamp)
            lots.append((part, trade.price))
            continue
        sells[trade.trade_date].add(stamp)
        while part > 0 and lots:
            quantity, price = lots.popleft()
            if quantity > part:
                lots.appendleft((quantity - part, price))
            part -= quantity
        earlier_sale |= part > 0
    quantity = sum((units for units, _ in lots), Decimal(0))
    average = sum((units * price for units, price in lots), Decimal(0)) / quantity if quantity else None
    ambiguous = any(buys[day] and (None in stamps or None in buys[day] or stamps & buys[day])
                    for day, stamps in sells.items())
    issue = "execution_order_uncertain" if ambiguous else "earlier_execution_missing" if earlier_sale else None
    return quantity, average, issue


def delivery_fingerprint(trades):
    rows = sorted((trade.trade_key, trade.isin or "", trade.exchange, trade.symbol,
                   trade.trade_date.isoformat(), utc(trade.executed_at).isoformat() if trade.executed_at else "",
                   trade.side, str(trade.quantity.normalize()), str(trade.price.normalize())) for trade in trades)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def delivery_candidate(trades, holding, expected, expected_average, original_average):
    """Infer delivery lots, not tax P&L, only from an exact broker cost tie.

    Without historical product/series metadata, do not guess partial offsets,
    combine different exchanges, or search many alternative lot permutations.
    """
    if not holding.isin or not trades or any(
            trade.isin != holding.isin or not trade.executed_at or
            trade.exchange not in {"NSE", "BSE"} for trade in trades):
        return None
    by_session = defaultdict(list)
    for trade in trades:
        by_session[trade.trade_date].append(trade)
    mixed = [rows for rows in by_session.values() if {row.side for row in rows} == {"BUY", "SELL"}]
    if len(mixed) != 1:
        return None
    rows, = mixed
    buys = [trade for trade in rows if trade.side == "BUY"]
    sells = sorted((trade for trade in rows if trade.side == "SELL"),
                   key=lambda trade: (utc(trade.executed_at), trade.trade_key))
    if len({(trade.exchange, trade.symbol) for trade in rows}) != 1 or (
            max(utc(trade.executed_at) for trade in buys) >= min(utc(trade.executed_at) for trade in sells)):
        return None
    remaining = sum((trade.quantity for trade in buys), Decimal(0))
    if not remaining or remaining > sum((trade.quantity for trade in sells), Decimal(0)):
        return None
    quantities = {trade.trade_key: Decimal(0) for trade in buys}
    for trade in sells:
        if not remaining:
            break
        offset = min(remaining, trade.quantity)
        quantities[trade.trade_key] = trade.quantity - offset
        remaining -= offset
    quantity, average, issue = _open_lots(trades, quantities)
    if issue or quantity != expected or average is None or abs(average - expected_average) > Decimal("0.005"):
        return None
    return DeliveryNetting(listing=holding.listing, isin=holding.isin, session=rows[0].trade_date,
                           fifo_average=original_average, delivery_average=average, quantities=quantities,
                           fills_sha256=delivery_fingerprint(trades))


def reconcile_holdings(db: Session, user_id: int, market: Market, rows: list[dict], captured_at: datetime,
                       now: datetime, master: dict, delivery_evidence: list[DeliveryNetting] | None = None) -> tuple[int, list[ReconciliationIssue], int]:
    holdings = _holdings(rows, market)
    symbols = {row.symbol for row in holdings}
    isins = {row.isin for row in holdings if row.isin}
    catalog = _catalog_listings(holdings, master) if market == "india" else {}
    symbols.update(listing.split(":", 1)[1] for listing in catalog)
    cutoff = utc(captured_at)
    day = cutoff.astimezone(MARKET_TIME[market]).date()
    trades = list(db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == user_id, PortfolioTrade.market == market, PortfolioTrade.trade_date <= day,
        or_(PortfolioTrade.symbol.in_(symbols), PortfolioTrade.isin.in_(isins)),
    )))
    repairs = 0
    if market == "india" and master:
        observed_day = now.astimezone(MARKET_TIME[market]).date()
        # Read recent closed-position fills separately. Do not broaden the
        # historical holdings reconciliation or infer old/recycled symbols.
        recent = [trade for trade in db.scalars(select(PortfolioTrade).where(
            PortfolioTrade.user_id == user_id, PortfolioTrade.market == market,
            PortfolioTrade.trade_date >= observed_day - RECENT_IDENTITY_EVIDENCE,
            PortfolioTrade.trade_date <= day,
        )) if not trade.executed_at or utc(trade.executed_at) <= cutoff]
        closed = _recent_closed_venue_catalog(recent, master)
        repair_catalog = {**closed, **catalog}
        repair_rows = {trade.trade_key: trade for trade in trades
                       if not trade.executed_at or utc(trade.executed_at) <= cutoff}
        repair_rows.update((trade.trade_key, trade) for trade in recent)
        if repair_catalog:
            repairs = _repair_recent_isins(db, list(repair_rows.values()), repair_catalog, master, observed_day)
    exact, by_isin, by_symbol = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in trades:
        if row.executed_at and utc(row.executed_at) > cutoff:
            continue
        exact[f"{row.exchange}:{row.symbol}"].append(row)
        by_isin[row.isin].append(row)
        by_symbol[row.symbol].append(row)

    positions = defaultdict(list)
    for row in holdings:
        positions[row.isin or row.listing].append(row)
    issues = []
    for key, position in sorted(positions.items()):
        holding = position[0]
        listing = holding.symbol if market == "us" else holding.listing
        candidates = {}
        if market == "india":
            if holding.isin:
                candidates.update((row.trade_key, row) for row in by_isin[holding.isin])
            for part in position:
                candidates.update((row.trade_key, row) for row in exact[part.listing]
                                  if not row.isin or not part.isin or row.isin == part.isin)
        else:
            candidates.update((row.trade_key, row) for row in by_symbol[holding.symbol])
        reason = None
        quantity, average, fifo_issue = _open_lots(list(candidates.values()))
        quantities = [part.quantity for part in position if part.quantity is not None]
        expected = sum(quantities, Decimal(0)) if len(quantities) == len(position) else None
        costs = [part.quantity * part.average_price for part in position
                 if part.quantity is not None and part.average_price is not None]
        expected_average = sum(costs, Decimal(0)) / expected if expected and len(costs) == len(position) else None
        tolerance = US_QUANTITY_TOLERANCE if market == "us" else Decimal(0)
        if market == "us" and len({row.exchange for row in candidates.values()} - {"US"}) > 1:
            reason = "listing_ambiguous"
        elif expected is None:
            reason = "holding_quantity_unverified"
        elif not candidates:
            reason = "execution_missing"
        elif fifo_issue:
            reason = fifo_issue
        elif abs(quantity - expected) > tolerance:
            reason = "quantity_mismatch"
        elif expected_average is None or average is None:
            reason = "holding_cost_unverified"
        elif abs(average - expected_average) > AVERAGE_COST_TOLERANCE:
            reason = "cost_mismatch"
            if market == "india" and len(position) == 1 and delivery_evidence is not None:
                receipt = delivery_candidate(list(candidates.values()), holding, expected, expected_average, average)
                if receipt:
                    delivery_evidence.append(receipt)
                    reason = None
        if reason:
            issues.append(ReconciliationIssue(key=f"{key}:{reason}", listing=listing, reason=reason,
                                              held_quantity=expected, open_quantity=quantity,
                                              held_cost=expected_average, open_cost=average))
    return len(positions), issues, repairs


def newer_executions(db: Session, user_id: int, market: Market, snapshot_at: datetime) -> bool:
    day = snapshot_at.astimezone(MARKET_TIME[market]).date()
    return db.scalar(select(PortfolioTrade.trade_key).where(
        PortfolioTrade.user_id == user_id, PortfolioTrade.market == market,
        or_(PortfolioTrade.trade_date > day, PortfolioTrade.executed_at > snapshot_at),
    ).limit(1)) is not None


def _latest_event(db: Session, user_id: int, market: Market) -> ZerodhaAuditLog | None:
    return db.scalar(select(ZerodhaAuditLog).where(
        ZerodhaAuditLog.user_id == user_id, ZerodhaAuditLog.action == ACTION[market],
    ).order_by(ZerodhaAuditLog.id.desc()).limit(1))


def last_reconciliation(db: Session, user_id: int, market: Market) -> ReconciliationStatus | None:
    event = _latest_event(db, user_id, market)
    return ReconciliationStatus.model_validate(event.details) if event else None


def save_reconciliation(db: Session, user_id: int, market: Market, status: ReconciliationStatus,
                        manual: bool = False) -> set[str]:
    previous = last_reconciliation(db, user_id, market)
    prior_issues = {issue.key: issue.first_seen for issue in previous.issues} if previous else {}
    for issue in status.issues:
        issue.first_seen = prior_issues.get(issue.key) or status.checked_at
    comparable = {"checked_at", "repaired_executions"}
    if (manual or not previous or status.repaired_executions
            or status.model_dump(exclude=comparable) != previous.model_dump(exclude=comparable)
            or status.checked_at - utc(previous.checked_at) >= timedelta(hours=1)):
        db.add(ZerodhaAuditLog(user_id=user_id, action=ACTION[market], details=status.model_dump(mode="json")))
    return {issue.reason for issue in status.issues if issue.key not in prior_issues}
