from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.domains.runs.workflow_final_history import workflow_final_history

from .imports import MARKET_TIME, VENUES
from .models import PortfolioTrade
from .schemas import HistoryFill, HoldingListing, Portfolio


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _cutoff(trade: PortfolioTrade) -> datetime:
    if trade.executed_at is not None:
        return _utc(trade.executed_at)
    # Date-only statements cannot establish that a score published during the
    # same session was already available at execution.
    return datetime.combine(trade.trade_date, time.min, MARKET_TIME[trade.market]).astimezone(timezone.utc)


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
        for trade in matches[listing]:
            if trade.side == "BUY":
                cutoffs[_cutoff(trade)].update((trade.symbol, row.symbol))
    scores = {}
    for end, score_symbols in cutoffs.items():
        observations, truncated = workflow_final_history(
            db, user_id, score_symbols, end - timedelta(days=5), end, portfolio=portfolio,
        )
        by_listing = defaultdict(list)
        if not truncated:
            for observation in observations:
                by_listing[f'{observation["exchange"]}:{observation["symbol"]}'].append(observation["score"])
        scores[end] = by_listing
    result = {}
    for listing, fills in matches.items():
        result[listing] = []
        for fill in sorted(fills, key=lambda trade: (
            trade.trade_date, trade.executed_at is not None, _cutoff(trade), trade.trade_key,
        ), reverse=True):
            observations = scores.get(_cutoff(fill), {}) if fill.side == "BUY" else {}
            values = observations.get(f"{fill.exchange}:{fill.symbol}") or observations.get(listing, [])
            result[listing].append(HistoryFill(
                id=fill.trade_key, symbol=fill.symbol, exchange=fill.exchange, trade_date=fill.trade_date,
                executed_at=_utc(fill.executed_at) if fill.executed_at else None, side=fill.side, quantity=float(fill.quantity),
                price=float(fill.price), purchase_score=sum(values) / len(values) if values else None,
                purchase_score_count=len(values),
            ))
    return result
