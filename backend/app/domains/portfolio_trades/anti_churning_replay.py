"""Historical FIFO protection diagnostic, not a counterfactual profit forecast."""
from collections import defaultdict, deque
from decimal import Decimal
from sqlalchemy import select

from .models import PortfolioTrade

ZERO = Decimal(0)


def protection_replay(fills, sessions, protection=10):
    # Compare every threshold on the same fully verified sale cohort.
    sessions = sorted(set(sessions))
    begin = sessions[-30] if len(sessions) >= 30 else (sessions[0] if sessions else None)
    thresholds = sorted({5, 10, 15, 20, protection})
    maximum = max(thresholds)
    groups = defaultdict(list)
    for fill in fills:
        groups[fill.isin or (fill.exchange, fill.symbol)].append(fill)
    proceeds = cost = ZERO
    recent_count = known = unknown = 0
    cohort = {n: {"sell_fills": 0, "notional": ZERO, "gross_pnl": ZERO} for n in thresholds}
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
                    lots.append([day, fill.quantity, fill.price])
                    continue
                recent = begin is not None and begin <= day <= sessions[-1]
                qty = fill.quantity
                fragments = []
                if recent:
                    recent_count += 1
                valid = recent and day in sessions and not tainted and qty > ZERO
                while qty > ZERO and lots:
                    lot = lots[0]
                    matched = min(qty, lot[1])
                    if valid:
                        age = sum(lot[0] < d < day for d in sessions)
                        # A pre-calendar lot is old enough only if its lower bound
                        # exceeds every tested threshold. No invented exact age.
                        if lot[0] not in sessions and not (lot[0] < sessions[0] and age >= maximum):
                            valid = False
                        else:
                            fragments.append((age, matched * fill.price, matched * lot[2]))
                    qty -= matched
                    lot[1] -= matched
                    if not lot[1]:
                        lots.popleft()
                if qty:
                    tainted = True
                if not recent:
                    continue
                if not valid or qty or tainted:
                    unknown += 1
                    continue
                known += 1
                proceeds += sum((p for _, p, _ in fragments), ZERO)
                cost += sum((c for _, _, c in fragments), ZERO)
                for threshold, stats in cohort.items():
                    early = [(p, c) for age, p, c in fragments if age < threshold]
                    if early:
                        stats["sell_fills"] += 1
                        stats["notional"] += sum((p for p, _ in early), ZERO)
                        stats["gross_pnl"] += sum((p - c for p, c in early), ZERO)
    sensitivity = {
        str(n): {"protected_window_sell_fills": stats["sell_fills"],
                 "early_sell_notional": str(stats["notional"]),
                 "early_sale_gross_pnl": str(stats["gross_pnl"]),
                 "illustrative_early_sale_fees": {
                     str(bps): str(stats["notional"] * Decimal(bps) / 10000) for bps in (10, 25)}}
        for n, stats in cohort.items()
    }
    return {"start": str(begin) if begin else None, "end": str(sessions[-1]) if sessions else None,
            "sell_fills": recent_count, "verified_sell_fills": known, "unknown_sell_fills": unknown,
            "protection_sessions": protection, **sensitivity[str(protection)],
            "matched_sell_notional": str(proceeds), "matched_gross_pnl": str(proceeds - cost),
            "threshold_sensitivity": sensitivity, "calibration_status": "insufficient_counterfactual_evidence",
            "basis": "Fully verified actual FIFO sell fills only, last 30 completed sessions. Uncertain fills excluded in full. Same cohort across thresholds. Illustrative fees only; not actual charges or counterfactual returns."}


def read_replay(db, owner, market, sessions, protection=10):
    if not sessions:
        return protection_replay([], sessions, protection)
    fills = db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == owner, PortfolioTrade.market == market,
        PortfolioTrade.trade_date <= sessions[-1],
    ).order_by(PortfolioTrade.trade_date).limit(20001)).all()
    if len(fills) > 20000:
        return {"error": "Trade history exceeds replay coverage bound"}
    return protection_replay(fills, sessions, protection)
