from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .basket_receipts import approved_buy_evidence
from .broker_charges import execution_charges
from .imports import MARKET_TIME, VENUES
from .models import PortfolioTrade
from .provenance import linked_buy_contexts, purchase_cutoff, purchase_fields, purchase_observations, utc
from .reconciliation import delivery_fingerprint, last_reconciliation
from .schemas import ExecutionPage, HistoryFill, HoldingListing, LedgerFill, Portfolio


def _execution_fields(fill: PortfolioTrade) -> dict:
    return dict(id=fill.trade_key, symbol=fill.symbol, exchange=fill.exchange, trade_date=fill.trade_date,
                executed_at=utc(fill.executed_at) if fill.executed_at else None, side=fill.side,
                quantity=float(fill.quantity), price=float(fill.price))


def read_executions(db: Session, user_id: int, portfolio: Portfolio, offset: int, limit: int,
                    since: date | None = None) -> ExecutionPage:
    market = "india" if portfolio == "india" else "us"
    query = select(PortfolioTrade).where(PortfolioTrade.user_id == user_id, PortfolioTrade.market == market)
    if since is not None:
        query = query.where(PortfolioTrade.trade_date >= since)
    rows = db.scalars(query.order_by(PortfolioTrade.trade_date.desc(), PortfolioTrade.executed_at.desc().nulls_last(),
                                   PortfolioTrade.trade_key).offset(offset).limit(limit + 1)).all()
    charges = execution_charges(db, user_id, portfolio, [fill.trade_key for fill in rows[:limit]])
    return ExecutionPage(rows=[LedgerFill(**_execution_fields(fill), charge=charges.get(fill.trade_key))
                               for fill in rows[:limit]], has_more=len(rows) > limit)


def _same_holding(trade: PortfolioTrade, holding: HoldingListing, market: str, unique_us_symbol: bool) -> bool:
    if market == "us":
        return trade.symbol == holding.symbol and (
            trade.exchange == holding.exchange or (trade.exchange == "US" and unique_us_symbol)
        )
    if trade.isin and holding.isin:
        return trade.isin == holding.isin
    listing = f"{trade.exchange}:{trade.symbol}"
    return listing == f"{holding.exchange}:{holding.symbol}" or listing in holding.aliases


def read_history(
    db: Session, user_id: int, portfolio: Portfolio, listings: list[HoldingListing],
    as_of: datetime | None = None,
) -> dict[str, list[HistoryFill]]:
    market = "india" if portfolio == "india" else "us"
    if any(row.exchange not in VENUES[market] - {"US"} or
           (market == "us" and (row.isin or row.aliases)) for row in listings):
        raise ValueError("Choose verified listings in this market")
    requested = {f"{row.exchange}:{row.symbol}": row for row in listings}
    symbols = {row.symbol for row in listings}
    symbols.update(alias.split(":", 1)[1] for row in listings for alias in row.aliases)
    isins = {row.isin for row in listings if row.isin}
    cutoff = utc(as_of) if as_of else None
    query = select(PortfolioTrade).where(
        PortfolioTrade.user_id == user_id, PortfolioTrade.market == market,
        or_(PortfolioTrade.symbol.in_(symbols), PortfolioTrade.isin.in_(isins)),
    )
    if cutoff:
        query = query.where(PortfolioTrade.trade_date <= cutoff.astimezone(MARKET_TIME[market]).date(),
                            or_(PortfolioTrade.executed_at.is_(None), PortfolioTrade.executed_at <= cutoff))
    trades = db.scalars(query.order_by(PortfolioTrade.trade_date.desc(),
                                      PortfolioTrade.executed_at.desc().nulls_last(), PortfolioTrade.trade_key))
    by_symbol = defaultdict(list)
    by_isin = defaultdict(list)
    for trade in trades:
        by_symbol[trade.symbol].append(trade)
        if trade.isin:
            by_isin[trade.isin].append(trade)
    # An early Kite fill may lack the ISIN if the holding was reported on
    # the other exchange. Corroborate that exact trading listing with a
    # nearby, ISIN-bearing execution from this same owner's tradebook.
    # Never assume that identical NSE/BSE ticker strings identify one asset.
    listing_evidence = defaultdict(list)
    if market == "india":
        for fills in by_symbol.values():
            for trade in fills:
                if trade.isin:
                    listing_evidence[(trade.exchange, trade.symbol)].append(trade)

    def matches_holding(trade, row, unique_us_symbol):
        if _same_holding(trade, row, market, unique_us_symbol):
            return True
        if market != "india" or trade.isin or not row.isin:
            return False
        evidence = listing_evidence[(trade.exchange, trade.symbol)]
        return bool(evidence) and {item.isin for item in evidence} == {row.isin} and any(
            abs(item.trade_date - trade.trade_date) <= timedelta(days=30) for item in evidence
        )

    matches = {}
    cutoffs = defaultdict(set)
    us_venues = defaultdict(set)
    for row in requested.values():
        us_venues[row.symbol].add(row.exchange)
    for listing, row in requested.items():
        candidates = {trade.trade_key: trade for trade in by_symbol[row.symbol]}
        for alias in row.aliases:
            candidates.update((trade.trade_key, trade) for trade in by_symbol[alias.split(":", 1)[1]])
        candidates.update((trade.trade_key, trade) for trade in by_isin[row.isin])
        matches[listing] = [
            trade for trade in candidates.values() if matches_holding(trade, row, len(us_venues[row.symbol]) == 1)
        ]
    matched_trades = list({trade.trade_key: trade for fills in matches.values() for trade in fills}.values())
    linked, snapshots = linked_buy_contexts(db, user_id, matched_trades)
    # Explicit approval provenance takes priority over reconstructed signals.
    # Do not mutate an older order receipt; it remains in the audit ledger.
    snapshots.update(approved_buy_evidence(db, user_id, portfolio, matched_trades))
    for listing, fills in matches.items():
        row = requested[listing]
        for trade in fills:
            if trade.side == "BUY" and trade.trade_key not in snapshots:
                cutoffs[purchase_cutoff(trade)].update(
                    (trade.symbol, row.symbol, *(alias.split(":", 1)[1] for alias in row.aliases)),
                )
    scores = {}
    payload_cache, manifests = {}, {}
    for end, score_symbols in sorted(cutoffs.items()):
        scores[end] = purchase_observations(db, user_id, portfolio, score_symbols, end, payload_cache)
    # Use only a reconciliation receipt for this exact requested snapshot.
    # Historical reports without that receipt keep their original raw fills.
    rec = last_reconciliation(db, user_id, market) if market == "india" and cutoff else None
    deliveries = {receipt.listing: receipt for receipt in rec.delivery_netting} if (
        rec and rec.snapshot_at and utc(rec.snapshot_at) == cutoff) else {}
    # A receipt is valid for its confirmed ISIN, including a frozen alias.
    result = {}
    for listing, fills in matches.items():
        row = requested[listing]
        matching = [receipt for receipt in deliveries.values() if receipt.isin == row.isin
                    and (receipt.listing == listing or receipt.listing in row.aliases)]
        offsets = {}
        if len(matching) == 1:
            proposed = matching[0].quantities
            originals = {fill.trade_key: fill for fill in fills}
            if matching[0].fills_sha256 == delivery_fingerprint(fills) and all(
                    key in originals and originals[key].isin == row.isin and 0 <= units <= originals[key].quantity
                    for key, units in proposed.items()):
                offsets = proposed
        result[listing] = []
        for fill in sorted(fills, key=lambda trade: (
            trade.trade_date, trade.executed_at is not None, purchase_cutoff(trade), trade.trade_key,
        ), reverse=True):
            identities = (f"{fill.exchange}:{fill.symbol}", listing, *requested[listing].aliases)
            evidence = snapshots.get(fill.trade_key)
            if evidence is None and fill.side == "BUY":
                evidence = purchase_fields(db, identities, scores[purchase_cutoff(fill)], linked.get(fill.trade_key), manifests)
            result[listing].append(HistoryFill(**_execution_fields(fill), **(evidence or {}),
                                                delivery_quantity=float(offsets[fill.trade_key]) if fill.trade_key in offsets else None))
    return result

