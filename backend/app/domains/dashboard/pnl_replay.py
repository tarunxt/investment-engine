"""Reconstruct end-of-session equity quantities from broker fills and holdings."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from math import fsum, isfinite

from app.domains.zerodha.portfolio import kite_holding_values

# Version 3 replays US dates previously covered only by ambiguous broker price observations.
VALUE_HISTORY_VERSION = 3


@dataclass(frozen=True)
class Equity:
    symbol: str
    venue: str
    isin: str | None

    @property
    def listing(self):
        return f"{self.venue}:{self.symbol}"


def snapshot_positions(market, snapshot, *, sold=False):
    holdings = snapshot.holdings or []
    if len(holdings) != snapshot.holdings_count or not all(isinstance(row, dict) for row in holdings):
        return None
    if market == "us" and (snapshot.parse_status == "unparsed" or
                          snapshot.reported_holdings_count not in (None, len(holdings))):
        return None
    result = []
    for row in holdings:
        india = market == "india"
        raw = str(row.get("tradingsymbol" if india else "symbol") or "").upper().strip()
        prefix, separator, ticker = raw.partition(":")
        symbol = ticker if separator else prefix
        exchange = str(row.get("exchange") or (prefix if separator else "") or ("" if india else "US")).upper()
        if sold:
            quantity = row.get("used_quantity") or 0
        else:
            quantity = kite_holding_values(row)["quantity"] if india else row.get("quantity")
        if (not symbol or not exchange or type(quantity) not in (int, float) or
                not isfinite(quantity) or quantity < 0):
            return None
        if quantity:
            result.append((Equity(symbol, exchange, row.get("isin") if india else None), Decimal(str(quantity))))
    return result


def same_positions(left, right, market):
    tolerance = Decimal("0.000001") if market == "us" else Decimal(0)
    return all(abs(left.get(key, 0) - right.get(key, 0)) <= tolerance for key in left.keys() | right.keys())


def move_positions(positions, events, direction):
    result = positions.copy()
    for key, quantity in events.items():
        balance = result.get(key, Decimal(0)) + direction * quantity
        if abs(balance) <= Decimal("0.000001"):
            result.pop(key, None)
        else:
            result[key] = balance
    return result


def reconcile_kite_anchors(days, known, changes, unsettled):
    """Keep same-day delivery fills only when another holdings capture corroborates them."""
    def choices(day):
        yield 0, known[day]
        if day in unsettled:
            # Kite already deducted sales from holdings. Same-day net buys can
            # remain in Positions until settlement, including a subsequent buy
            # after a sale that reduced the settled balance.
            sold = unsettled[day]
            pending = {key: qty + sold.get(key, 0) for key, qty in changes[day].items()
                       if qty + sold.get(key, 0) > 0}
            if pending:
                yield -1, move_positions(known[day], pending, 1)

    steps = sorted(known)
    # Each path ends at one interpretation of the last anchor. Prefer the path
    # that verifies the most sessions, then the one with fewer adjustments.
    paths = [(0, adjustment, [holdings]) for adjustment, holdings in choices(steps[0])]

    for left, right in zip(steps, steps[1:]):
        interval = [day for day in days if left < day <= right]
        predictions = []
        for score, edits, path in paths:
            expected = path[-1]
            for day in interval:
                expected = move_positions(expected, changes[day], 1)
                if any(qty < 0 for qty in expected.values()):
                    expected = None
                    break
            predictions.append((score, edits, path, expected))

        paths = [max(
            ((score + (len(interval) if expected == choice else 0), edits + adjustment, [*path, choice])
             for score, edits, path, expected in predictions), key=lambda candidate: candidate[:2],
        ) for adjustment, choice in choices(right)]

    return dict(zip(steps, max(paths, key=lambda candidate: candidate[:2])[2]))


def replay_positions(market, days, anchors, trades, *, unsettled=None):
    """Validate replay between independent broker holdings, preserving verified intervals."""
    if not anchors or not days:
        return {}, {}
    refs = [equity for day in sorted(anchors, reverse=True) for equity, _ in anchors[day]]
    refs.extend(Equity(trade.symbol, trade.exchange, trade.isin if market == "india" else None) for trade in trades)
    by_symbol = defaultdict(set)
    for eq in refs:
        if eq.isin:
            by_symbol[eq.symbol].add(eq.isin)
    if any(len(identities) > 1 for identities in by_symbol.values()):
        raise ValueError("A ticker in the trade history has more than one security identity")

    def key(eq):
        return eq.isin or next(iter(by_symbol[eq.symbol]), eq.symbol)

    securities = {}
    for equity in refs:
        identifier = key(equity)
        securities.setdefault(identifier, Equity(equity.symbol, equity.venue, identifier if identifier != equity.symbol else None))

    known = {}
    for day, positions in anchors.items():
        values = defaultdict(Decimal)
        for equity, quantity in positions:
            values[key(equity)] += quantity
        known[day] = dict(values)
    changes = defaultdict(lambda: defaultdict(Decimal))
    for trade in trades:
        changes[trade.trade_date][key(Equity(trade.symbol, trade.exchange, trade.isin if market == "india" else None))] += (
            trade.quantity if trade.side == "BUY" else -trade.quantity
        )

    if market == "india" and unsettled:
        sold = {day: {key(equity): qty for equity, qty in rows} for day, rows in unsettled.items()}
        known = reconcile_kite_anchors(days, known, changes, sold)
    latest = max(known)
    confirmed = dict(known)
    inferred = {}
    current = known[latest]
    consistent = True
    for day in reversed([day for day in days if day <= latest]):
        if day in known:
            if consistent and same_positions(current, known[day], market):
                confirmed.update(inferred)
            inferred = {}
            current = known[day]
            consistent = True
        elif consistent and all(quantity >= 0 for quantity in current.values()):
            inferred[day] = current
        else:
            inferred = {}
            consistent = False
        current = move_positions(current, changes[day], -1)
    confirmed.update(inferred)

    current = known[latest]
    for day in (day for day in days if day > latest):
        current = move_positions(current, changes[day], 1)
        if any(quantity < 0 for quantity in current.values()):
            break
        confirmed[day] = current
    return confirmed, securities


def closing_pair(key, closes, prior, day):
    series, split = closes.get(key, ({}, None))
    if split and prior < split:
        return None
    pair = series.get(prior.isoformat()), series.get(day.isoformat())
    if all(type(price) in (float, int) and isfinite(price) and price > 0 for price in pair):
        return pair
    return None


def price_portfolio(positions, closes, prior, day, *, official=None, include_value=False):
    """Use identical quantities on both sides of the close-to-close comparison."""
    baseline, moves, current = [], [], []
    for key, qty in positions.items():
        pair = (official or {}).get(key) or closing_pair(key, closes, prior, day)
        if pair is None:
            return None
        before, after = pair
        baseline.append(float(qty) * before)
        moves.append(float(qty) * (after - before))
        current.append(float(qty) * after)
    pnl = fsum(moves)
    previous_value = fsum(baseline)
    result = {"pnl": round(pnl, 2), "return_pct": 100 * pnl / previous_value if previous_value > 0 else None}
    if include_value:
        result["market_value"] = round(fsum(current), 2)
    return result
