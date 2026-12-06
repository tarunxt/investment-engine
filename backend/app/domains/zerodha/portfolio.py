from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
import math
from zoneinfo import ZoneInfo

from typing_extensions import TypedDict

from app.domains.dashboard.market_sessions import kite_capture_session

IST = ZoneInfo("Asia/Kolkata")


def current_snapshot_date() -> date:
    return snapshot_date_from_datetime(datetime.now(tz=timezone.utc))


def snapshot_date_from_datetime(value: datetime) -> date:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST).date()


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        if isinstance(value, str):
            return int(value)
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            return int(value)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _product(left: float | None, right: float | None) -> float | None:
    return _as_float(round(left * right, 2)) if left is not None and right is not None else None


class KiteHoldingValues(TypedDict):
    quantity: int | None
    market_value: float | None
    invested_value: float | None
    day_change_value: float | None


class KiteHoldingsTotals(TypedDict):
    market_value: float | None
    invested_value: float | None
    day_change_value: float | None


def kite_holding_values(row: dict[str, Any]) -> KiteHoldingValues:
    """Value a saved holdings row on the same quantity basis as Kite Equity."""
    settled = _as_int(row.get("quantity"))
    t1 = _as_int(row.get("t1_quantity"))
    if settled is None or settled < 0 or t1 is None or t1 < 0:
        return KiteHoldingValues(quantity=None, market_value=None, invested_value=None, day_change_value=None)
    quantity = settled + t1
    if quantity == 0:
        return KiteHoldingValues(quantity=0, market_value=0, invested_value=0, day_change_value=0)

    last_price = _as_float(row.get("last_price"))
    average_price = _as_float(row.get("average_price"))
    pnl = _as_float(row.get("pnl"))
    day_change = _as_float(row.get("day_change"))
    if day_change is None:
        close_price = _as_float(row.get("close_price"))
        if last_price is not None and close_price is not None and close_price > 0:
            day_change = last_price - close_price

    value = _product(quantity, last_price) if last_price is not None and last_price > 0 else None
    cost = None
    if average_price is not None and average_price >= 0 and not row.get("discrepancy"):
        # Broker P&L retains the precision lost when displaying the unit cost.
        if average_price > 0 and value is not None and pnl is not None and value >= pnl:
            cost = round(value - pnl, 2)
        else:
            cost = _product(quantity, average_price)
    return KiteHoldingValues(
        quantity=quantity,
        market_value=value,
        invested_value=cost,
        day_change_value=_product(quantity, day_change),
    )


def _sum_complete(values: list[float | None]) -> float | None:
    if any(value is None for value in values):
        return None
    return round(sum(value for value in values if value is not None), 2)


def kite_holdings_totals(
    rows: list[dict[str, Any]] | None, count: int,
) -> KiteHoldingsTotals:
    if rows is None or len(rows) != count or any(not isinstance(row, dict) for row in rows):
        return KiteHoldingsTotals(market_value=None, invested_value=None, day_change_value=None)
    holdings = [kite_holding_values(row) for row in rows]
    return KiteHoldingsTotals(
        market_value=_sum_complete([row["market_value"] for row in holdings]),
        invested_value=_sum_complete([row["invested_value"] for row in holdings]),
        day_change_value=_sum_complete([row["day_change_value"] for row in holdings]),
    )


def _require_numbers(record: dict[str, Any], fields: tuple[str, ...], path: str) -> None:
    for field in fields:
        if _as_float(record.get(field)) is None:
            # Field paths preserve missing/invalid provenance without leaking broker data.
            raise ValueError(f"Unusable broker numeric input: {path}.{field}")


def _with_numeric_provenance(item: dict[str, Any], normalized: dict[str, Any]) -> dict[str, Any]:
    derived = {"market_value", "invested_value", "day_change_value"}
    normalized["numeric_input_status"] = {
        key: ("known" if value is not None else "missing" if item.get(key) in (None, "") else "invalid")
        for key, value in normalized.items()
        if key not in derived and (value is None or isinstance(value, (int, float)))
        and key not in {"isin", "product", "authorised_date", "collateral_type", "discrepancy"}
    }
    return normalized


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return bool(value)


def normalize_holding(item: dict[str, Any]) -> dict[str, Any]:
    quantity = _as_int(item.get("quantity"))
    last_price = _as_float(item.get("last_price"))
    average_price = _as_float(item.get("average_price"))
    day_change = _as_float(item.get("day_change"))

    return _with_numeric_provenance(item, {
        "tradingsymbol": _as_str(item.get("tradingsymbol")) or "",
        "exchange": _as_str(item.get("exchange")) or "",
        "instrument_token": _as_int(item.get("instrument_token")) or None,
        "isin": _as_str(item.get("isin")),
        "product": _as_str(item.get("product")),
        "quantity": quantity,
        "used_quantity": _as_int(item.get("used_quantity")),
        "t1_quantity": _as_int(item.get("t1_quantity")),
        "realised_quantity": _as_int(item.get("realised_quantity")),
        "authorised_quantity": _as_int(item.get("authorised_quantity")),
        "authorised_date": _as_str(item.get("authorised_date")),
        "opening_quantity": _as_int(item.get("opening_quantity")),
        "short_quantity": _as_int(item.get("short_quantity")),
        "collateral_quantity": _as_int(item.get("collateral_quantity")),
        "collateral_type": _as_str(item.get("collateral_type")),
        "discrepancy": _as_bool(item.get("discrepancy")),
        "average_price": average_price,
        "last_price": last_price,
        "close_price": _as_float(item.get("close_price")),
        "pnl": _as_float(item.get("pnl")),
        "day_change": day_change,
        "day_change_percentage": _as_float(item.get("day_change_percentage")),
        "market_value": _product(quantity, last_price),
        "invested_value": _product(quantity, average_price),
        "day_change_value": _product(quantity, day_change),
    })


def normalize_position(item: dict[str, Any]) -> dict[str, Any]:
    return _with_numeric_provenance(item, {
        "tradingsymbol": _as_str(item.get("tradingsymbol")) or "",
        "exchange": _as_str(item.get("exchange")) or "",
        "instrument_token": _as_int(item.get("instrument_token")) or None,
        "product": _as_str(item.get("product")),
        "quantity": _as_int(item.get("quantity")),
        "overnight_quantity": _as_int(item.get("overnight_quantity")),
        "multiplier": _as_float(item.get("multiplier")),
        "average_price": _as_float(item.get("average_price")),
        "close_price": _as_float(item.get("close_price")),
        "last_price": _as_float(item.get("last_price")),
        "value": _as_float(item.get("value")),
        "pnl": _as_float(item.get("pnl")),
        "m2m": _as_float(item.get("m2m")),
        "unrealised": _as_float(item.get("unrealised")),
        "realised": _as_float(item.get("realised")),
        "buy_quantity": _as_int(item.get("buy_quantity")),
        "buy_price": _as_float(item.get("buy_price")),
        "buy_value": _as_float(item.get("buy_value")),
        "buy_m2m": _as_float(item.get("buy_m2m")),
        "sell_quantity": _as_int(item.get("sell_quantity")),
        "sell_price": _as_float(item.get("sell_price")),
        "sell_value": _as_float(item.get("sell_value")),
        "sell_m2m": _as_float(item.get("sell_m2m")),
        "day_buy_quantity": _as_int(item.get("day_buy_quantity")),
        "day_buy_price": _as_float(item.get("day_buy_price")),
        "day_buy_value": _as_float(item.get("day_buy_value")),
        "day_sell_quantity": _as_int(item.get("day_sell_quantity")),
        "day_sell_price": _as_float(item.get("day_sell_price")),
        "day_sell_value": _as_float(item.get("day_sell_value")),
    })


def build_portfolio_snapshot(
    holdings_payload: list[dict[str, Any]],
    positions_payload: dict[str, Any],
    margins_payload: dict[str, Any] | None = None,
    *,
    captured_at: datetime | None = None,
    source: str = "manual",
    broker_funds_observed_at: datetime | None = None,
) -> dict[str, Any]:
    captured_at = captured_at or datetime.now(tz=timezone.utc)
    if captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=timezone.utc)

    holdings = [normalize_holding(item) for item in holdings_payload]
    for index, holding in enumerate(holdings):
        _require_numbers(holding, ("quantity", "t1_quantity", "last_price", "average_price", "pnl", "day_change", "market_value", "invested_value", "day_change_value"), f"holdings[{index}]")
    holdings.sort(key=lambda item: item["market_value"], reverse=True)

    net_positions = [normalize_position(item) for item in positions_payload.get("net", [])]
    for index, position in enumerate(net_positions):
        _require_numbers(position, ("quantity", "last_price", "value", "pnl", "m2m"), f"net_positions[{index}]")
    net_positions.sort(key=lambda item: abs(item["value"]), reverse=True)

    day_positions = [normalize_position(item) for item in positions_payload.get("day", [])]
    for index, position in enumerate(day_positions):
        _require_numbers(position, ("day_buy_value", "day_sell_value"), f"day_positions[{index}]")
    day_positions.sort(
        key=lambda item: abs(item["day_buy_value"]) + abs(item["day_sell_value"]),
        reverse=True,
    )

    equity_margins = (margins_payload or {}).get("equity") or {}
    available_margin = _as_float(
        equity_margins.get("available", {}).get("live_balance")
        if isinstance(equity_margins.get("available"), dict)
        else equity_margins.get("available_margin")
    )

    _require_numbers({"available_margin": available_margin}, ("available_margin",), "margins.equity")

    snapshot = {
        "snapshot_date": snapshot_date_from_datetime(captured_at),
        "market_session_date": kite_capture_session(captured_at),
        "captured_at": captured_at,
        "source": source,
        "holdings_count": len(holdings),
        "net_positions_count": len(net_positions),
        "day_positions_count": len(day_positions),
        "holdings_market_value": round(sum(item["market_value"] for item in holdings), 2),
        "holdings_pnl": round(sum(item["pnl"] for item in holdings), 2),
        "holdings_day_change_value": round(
            sum(item["day_change_value"] for item in holdings), 2
        ),
        "available_margin": round(available_margin, 2),
        "positions_pnl": round(sum(item["pnl"] for item in net_positions), 2),
        "positions_m2m": round(sum(item["m2m"] for item in net_positions), 2),
        "holdings": holdings,
        "net_positions": net_positions,
        "day_positions": day_positions,
    }
    if broker_funds_observed_at is not None:
        from .cash_evidence import equity_delivery_receipt

        if all(row["day_sell_value"] == 0 for row in day_positions):
            snapshot["equity_delivery_cash"] = equity_delivery_receipt(
                margins_payload, captured_at, broker_funds_observed_at,
            )
    _require_numbers(snapshot, ("holdings_market_value", "holdings_pnl", "holdings_day_change_value", "available_margin", "positions_pnl", "positions_m2m"), "snapshot")
    return snapshot
