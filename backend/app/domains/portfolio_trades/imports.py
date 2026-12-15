from collections import Counter
from collections.abc import Sequence
from csv import Error, reader
from datetime import date, datetime, time, timezone
from hashlib import sha256
from io import StringIO
import re
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .schemas import Fill, Market

MARKET_TIME = {"india": ZoneInfo("Asia/Kolkata"), "us": ZoneInfo("America/New_York")}
VENUES = {"india": {"NSE", "BSE"}, "us": {"US", "NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN"}}
FIELDS = {
    "trade_id": ("trade_id", "fill_id", "execution_id", "transaction_id", "trade_number", "reference"),
    "symbol": ("symbol", "tradingsymbol", "trading_symbol", "ticker", "stock_symbol"),
    "exchange": ("exchange", "venue"),
    "isin": ("isin",),
    "trade_date": ("trade_date", "execution_date", "transaction_date", "date"),
    "executed_at": ("executed_at", "order_execution_time", "execution_time", "trade_time", "time"),
    "broker_order_id": ("broker_order_id", "order_id", "order_number"),
    "side": ("side", "trade_type", "transaction_type", "action", "buy_sell"),
    "quantity": ("quantity", "qty", "units", "shares", "filled_quantity"),
    "price": ("price", "price_per_share", "execution_price", "trade_price", "price_usd", "price_per_share_usd"),
    "currency": ("currency", "trade_currency"),
    "product": ("product", "product_type"),
}
EXCHANGE_NAMES = {
    "NYSE ARCA": "NYSEARCA", "NYSE AMERICAN": "NYSEAMERICAN", "AMEX": "NYSEAMERICAN",
    "XNAS": "NASDAQ", "XNYS": "NYSE", "ARCX": "NYSEARCA", "XASE": "NYSEAMERICAN",
}


def _trade_date(value: str, market: Market) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        if market == "india" and re.fullmatch(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", value):
            return datetime.strptime(value.replace("/", "-"), "%d-%m-%Y").date()
        raise ValueError("Use YYYY-MM-DD for the trade date") from None


def _execution(value: str, trade_date: date, market: Market) -> datetime | None:
    if not value:
        return None
    if re.fullmatch(r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?", value):
        stamp = datetime.combine(trade_date, time.fromisoformat(value))
    else:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    local = stamp.replace(tzinfo=MARKET_TIME[market]) if stamp.tzinfo is None else stamp.astimezone(MARKET_TIME[market])
    if local.date() != trade_date:
        raise ValueError("The execution timestamp and trade date must match in the market timezone")
    return local.astimezone(timezone.utc)


def _fill(market: Market, fields: dict[str, str]) -> Fill:
    trade_date = _trade_date(fields["trade_date"], market)
    if not date(1970, 1, 1) <= trade_date <= datetime.now(MARKET_TIME[market]).date():
        raise ValueError("The trade date is outside the supported range")
    exchange = fields.get("exchange", "").upper() or ("US" if market == "us" else "")
    exchange = EXCHANGE_NAMES.get(exchange, exchange)
    if exchange not in VENUES[market]:
        raise ValueError("The exchange does not match this equity market")
    currency = "INR" if market == "india" else "USD"
    if fields.get("currency") and fields["currency"].upper() != currency:
        raise ValueError(f"Trade prices must be in {currency}")
    price = fields["price"].removeprefix("$" if market == "us" else "₹").strip().replace(",", "")
    try:
        fill = Fill(
            trade_id=fields["trade_id"], symbol=fields["symbol"].upper(), exchange=exchange,
            isin=fields.get("isin", "").upper() or None, trade_date=trade_date,
            executed_at=_execution(fields.get("executed_at", ""), trade_date, market),
            broker_order_id=fields.get("broker_order_id") or None,
            side=fields["side"].upper(), quantity=fields["quantity"].replace(",", ""), price=price,
        )
    except ValidationError as exc:
        field = exc.errors(include_input=False)[0]["loc"][0]
        raise ValueError(f"Check the {field} field") from None
    if market == "india" and fill.quantity != fill.quantity.to_integral_value():
        raise ValueError("Indian equity quantities must be whole shares")
    return fill


def parse_tradebook(raw: str, market: Market) -> tuple[list[Fill], int]:
    records = reader(StringIO(raw.lstrip("\ufeff")), strict=True)
    required = {"symbol", "trade_date", "side", "quantity", "price"}
    if market == "india":
        required.update({"trade_id", "exchange"})
    fills, ignored = [], 0
    repeats: Counter[str] = Counter()
    columns = None
    try:
        for row in records:
            if not any(cell.strip() for cell in row):
                continue
            if columns is None:
                names = [re.sub(r"[^a-z0-9]+", "_", cell.strip().lower()).strip("_") for cell in row]
                indexes = {field: next((names.index(name) for name in aliases if name in names), None)
                           for field, aliases in FIELDS.items()}
                if all(indexes[key] is not None for key in required):
                    columns = {key: idx for key, idx in indexes.items() if idx is not None}
                elif records.line_num >= 30:
                    break
                continue
            fields = {key: row[idx].strip() if idx < len(row) else "" for key, idx in columns.items()}
            if market == "india" and fields.get("product", "").upper() in {"MIS", "CO", "INTRADAY"}:
                ignored += 1
                continue
            if not all(fields[key] for key in required):
                raise ValueError(f"CSV row {records.line_num}: missing a required trade field")
            try:
                fills.append(_indmoney_fill(fields, repeats) if market == "us" else _fill(market, fields))
            except ValueError as exc:
                raise ValueError(f"CSV row {records.line_num}: {exc}") from exc
            if len(fills) > 20_000:
                raise ValueError("Import up to 20,000 trades per CSV")
    except Error as exc:
        raise ValueError(f"CSV row {records.line_num}: invalid CSV formatting") from exc
    if columns is None:
        raise ValueError("CSV needs these columns: " + ", ".join(sorted(required)))
    if not fills and not ignored:
        raise ValueError("The CSV contains no trades")
    return fills, ignored


def _indmoney_fill(fields: dict[str, str], repeats: Counter[str]) -> Fill:
    trade_id = fields.get("trade_id")
    fill = _fill("us", {**fields, "trade_id": trade_id or "indmoney-report"})
    if trade_id:
        return fill
    signature = "|".join((fill.symbol, fill.trade_date.isoformat(), fields.get("executed_at", ""), fill.side,
                          str(fill.quantity.normalize()), str(fill.price.normalize()), fill.broker_order_id or ""))
    key = sha256(signature.encode()).hexdigest()
    repeats[key] += 1
    return fill.model_copy(update={"trade_id": f"indmoney-report-{key}-{repeats[key]}"})


def parse_kite_fills(rows: list[dict], holdings: Sequence[dict] = ()) -> tuple[list[Fill], int]:
    isins = {}
    for holding in holdings:
        isin = str(holding.get("isin") or "").strip().upper()
        if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
            listing = (holding.get("exchange"), holding.get("tradingsymbol"))
            isins.setdefault(listing, set()).add(isin)
    fills, invalid = [], 0
    for row in rows:
        if not isinstance(row, dict) or row.get("product") != "CNC":
            continue
        stamp = str(row.get("fill_timestamp") or row.get("exchange_timestamp") or "")
        if not stamp:
            invalid += 1
            continue
        try:
            local = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            day = local.astimezone(MARKET_TIME["india"]).date() if local.tzinfo else local.date()
            listing_isins = isins.get((row.get("exchange"), row.get("tradingsymbol")), set())
            fills.append(_fill("india", {
                "trade_id": str(row.get("trade_id") or ""), "symbol": str(row.get("tradingsymbol") or ""),
                "exchange": str(row.get("exchange") or ""), "trade_date": day.isoformat(),
                "isin": next(iter(listing_isins)) if len(listing_isins) == 1 else "",
                "executed_at": stamp, "side": str(row.get("transaction_type") or ""),
                "broker_order_id": str(row.get("order_id") or ""),
                "quantity": str(row.get("quantity") or ""), "price": str(row.get("average_price") or ""),
            }))
        except ValueError:
            invalid += 1
    return fills, invalid
