from hashlib import sha256
import json

from sqlalchemy import and_, func
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .models import PortfolioTrade
from .schemas import Fill, Market


def fill_key(market: Market, fill: Fill) -> str:
    # Kite trade IDs are matched across its API and Console exports. US execution
    # references are independent of an optional exchange included in the CSV.
    parts = [fill.trade_id, fill.symbol, fill.trade_date.isoformat()]
    if market == "india":
        parts.append(fill.exchange)
    return sha256(json.dumps(parts).encode()).hexdigest()


def save_fills(db: Session, user_id: int, market: Market, fills: list[Fill]) -> int:
    rows = {}
    for fill in fills:
        key = fill_key(market, fill)
        previous = rows.get(key)
        values = fill.model_dump(exclude={"trade_id"})
        if previous is not None:
            if any(previous[field] != values[field] for field in ("side", "quantity", "price")):
                raise ValueError("The CSV contains conflicting fills for the same trade ID")
            continue
        rows[key] = {"user_id": user_id, "market": market, "trade_key": key, **values}
    values = list(rows.values())
    if not values:
        return 0
    table = PortfolioTrade.__table__
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    imported = 0
    for offset in range(0, len(values), 250):
        statement = insert(table).values(values[offset:offset + 250])
        # Overlapping exports can supply timestamps or an ISIN that the first
        # source lacked. Preserve the originally observed fill economics.
        incoming = statement.excluded
        matching = and_(table.c.side == incoming.side, table.c.quantity == incoming.quantity,
                        table.c.price == incoming.price)
        inserted = db.execute(statement.on_conflict_do_nothing(index_elements=list(table.primary_key.columns)))
        imported += inserted.rowcount
        statement = statement.on_conflict_do_update(
            index_elements=list(table.primary_key.columns),
            set_={
                "isin": func.coalesce(table.c.isin, incoming.isin),
                "executed_at": func.coalesce(table.c.executed_at, incoming.executed_at),
                "broker_order_id": func.coalesce(table.c.broker_order_id, incoming.broker_order_id),
            },
            where=matching & (
                (table.c.isin.is_(None) & incoming.isin.is_not(None)) |
                (table.c.executed_at.is_(None) & incoming.executed_at.is_not(None)) |
                (table.c.broker_order_id.is_(None) & incoming.broker_order_id.is_not(None))
            ),
        )
        if inserted.rowcount < len(values[offset:offset + 250]):
            db.execute(statement)
    return imported
