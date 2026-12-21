"""Historical FIFO protection diagnostic, not a counterfactual profit forecast."""
from collections import defaultdict, deque
from decimal import Decimal
from sqlalchemy import select

from .models import PortfolioTrade

ZERO = Decimal(0)


def protection_replay(fills, sessions, protection=10):
    begin = sessions[-30] if len(sessions) >= 30 else (sessions[0] if sessions else None)
    groups = defaultdict(list)
    for fill in fills:
        # Without a verified cross-venue identity, never merge symbols.
        groups[fill.isin or (fill.exchange, fill.symbol)].append(fill)
    proceeds = cost = early_proceeds = early_cost = ZERO
    recent_count = early_count = unknown = 0
    for group in groups.values():
        days = defaultdict(list)
        for fill in group:
            days[fill.trade_date].append(fill)
        lots = deque()
        tainted = False
        for day, events in sorted(days.items()):
            stamps = [f.executed_at for f in events]
            if len({f.side for f in events}) > 1 and (None in stamps or len(set(stamps)) < len(stamps)):
                tainted = True
            for fill in sorted(events, key=lambda f: (str(f.executed_at or ""), f.trade_key)):
                if fill.side == "BUY":
                    lots.append([fill.trade_date, fill.quantity, fill.price])
                    continue
                recent = begin is not None and begin <= day <= sessions[-1]
                qty = fill.quantity
                short = False
                if recent:
                    recent_count += 1
                while qty > ZERO and lots:
                    lot = lots[0]
                    matched = min(qty, lot[1])
                    if recent and not tainted:
                        if lot[0] >= sessions[0] and day in sessions:
                            age = sum(lot[0] < d < day for d in sessions)
                            proceeds += matched * fill.price
                            cost += matched * lot[2]
                            if age < protection:
                                early_proceeds += matched * fill.price
                                early_cost += matched * lot[2]
                                short = True
                        elif sum(lot[0] < d < day for d in sessions) >= protection:
                            proceeds += matched * fill.price
                            cost += matched * lot[2]
                        else:
                            tainted = True
                    qty -= matched
                    lot[1] -= matched
                    if not lot[1]:
                        lots.popleft()
                if qty or tainted:
                    tainted = True
                    if recent:
                        unknown += 1
                if short:
                    early_count += 1
    return {"start": str(begin) if begin else None, "end": str(sessions[-1]) if sessions else None,
            "sell_fills": recent_count, "protected_window_sell_fills": early_count, "unknown_sell_fills": unknown,
            "matched_sell_notional": str(proceeds), "early_sell_notional": str(early_proceeds),
            "matched_gross_pnl": str(proceeds - cost), "early_sale_gross_pnl": str(early_proceeds - early_cost),
            "illustrative_early_sale_fees": {str(bps): str(early_proceeds * Decimal(bps) / 10000) for bps in (10, 25)},
            "basis": "Actual matched FIFO sell fragments; 30 completed sessions. Fee sensitivity only; not verified charges or counterfactual returns."}


def read_replay(db, owner, market, sessions):
    if not sessions:
        return protection_replay([], sessions)
    fills = db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == owner, PortfolioTrade.market == market,
        PortfolioTrade.trade_date <= sessions[-1],
    ).order_by(PortfolioTrade.trade_date).limit(20001)).all()
    if len(fills) > 20000:
        return {"error": "Trade history exceeds replay coverage bound"}
    return protection_replay(fills, sessions)
