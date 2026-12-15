from collections import defaultdict
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .imports import VENUES
from .models import PortfolioTrade
from .provenance import linked_buy_contexts, purchase_cutoff, purchase_fields, purchase_observations, utc
from .schemas import ExecutionFill, ExecutionPage, HistoryFill, HoldingListing, Portfolio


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
    return ExecutionPage(rows=[ExecutionFill(**_execution_fields(fill)) for fill in rows[:limit]], has_more=len(rows) > limit)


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
) -> dict[str, list[HistoryFill]]:
    market = "india" if portfolio == "india" else "us"
    if any(row.exchange not in VENUES[market] - {"US"} or
           (market == "us" and (row.isin or row.aliases)) for row in listings):
        raise ValueError("Choose verified listings in this market")
    requested = {f"{row.exchange}:{row.symbol}": row for row in listings}
    symbols = {row.symbol for row in listings}
    symbols.update(alias.split(":", 1)[1] for row in listings for alias in row.aliases)
    isins = {row.isin for row in listings if row.isin}
    trades = db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == user_id, PortfolioTrade.market == market,
        or_(PortfolioTrade.symbol.in_(symbols), PortfolioTrade.isin.in_(isins)),
    ).order_by(PortfolioTrade.trade_date.desc(), PortfolioTrade.executed_at.desc().nulls_last(), PortfolioTrade.trade_key))
    by_symbol = defaultdict(list)
    by_isin = defaultdict(list)
    for trade in trades:
        by_symbol[trade.symbol].append(trade)
        if trade.isin:
            by_isin[trade.isin].append(trade)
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
            trade for trade in candidates.values() if _same_holding(trade, row, market, len(us_venues[row.symbol]) == 1)
        ]
    linked, snapshots = linked_buy_contexts(db, user_id, list({
        trade.trade_key: trade for fills in matches.values() for trade in fills
    }.values()))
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
    result = {}
    for listing, fills in matches.items():
        result[listing] = []
        for fill in sorted(fills, key=lambda trade: (
            trade.trade_date, trade.executed_at is not None, purchase_cutoff(trade), trade.trade_key,
        ), reverse=True):
            identities = (f"{fill.exchange}:{fill.symbol}", listing, *requested[listing].aliases)
            evidence = snapshots.get(fill.trade_key)
            if evidence is None and fill.side == "BUY":
                evidence = purchase_fields(db, identities, scores[purchase_cutoff(fill)], linked.get(fill.trade_key), manifests)
            result[listing].append(HistoryFill(**_execution_fields(fill), **(evidence or {})))
    return result
