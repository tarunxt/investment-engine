"""Read executed US trades from an INDmoney Excel report."""
from base64 import b64decode
from binascii import Error as Base64Error
from collections import Counter
from datetime import datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .imports import FIELDS, MARKET_TIME, _fill
from .schemas import Fill

XML = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
MAX_IMPORT = 20_000
MAX_SHEET_BYTES = 16_000_000
INDMONEY_FIELDS = {
    **FIELDS,
    "symbol": (*FIELDS["symbol"], "stock_ticker", "ticker_symbol", "stock_code", "stock_symbol_ticker"),
    "trade_date": (*FIELDS["trade_date"], "trade_datetime", "trade_date_time", "execution_date_time",
                   "transaction_date_time", "filled_date", "executed_date", "filled_at", "trade_date_et",
                   "trade_date_est", "trade_date_ist", "date_of_transaction", "date_et", "trade_timestamp"),
    "side": (*FIELDS["side"], "order_side", "txn_type", "transaction", "order_action", "buy_or_sell",
             "transaction_side", "type", "order_type"),
    "quantity": (*FIELDS["quantity"], "executed_quantity", "traded_quantity", "filled_qty", "trade_quantity",
                 "share_quantity", "no_of_shares", "number_of_shares", "stock_quantity", "total_shares",
                 "quantity_traded", "qty_traded"),
    "price": ("execution_price_usd", "avg_price_usd", "trade_price_usd", "price_usd", "price_per_share_usd",
              "average_price_usd", "unit_price_usd", "executed_price_usd", "price_per_unit_usd", "stock_price_usd",
              "buy_sell_price_usd", "price_unit_usd",
              *FIELDS["price"], "avg_price", "average_price", "unit_price", "price_per_unit", "executed_price",
              "stock_price", "traded_price", "average_execution_price"),
    "executed_at": (*FIELDS["executed_at"], "execution_timestamp", "filled_at", "fill_timestamp"),
}
REQUIRED = {"symbol", "trade_date", "side", "quantity", "price"}
SIDE = {"b": "BUY", "buy": "BUY", "bought": "BUY", "s": "SELL", "sell": "SELL", "sold": "SELL"}


def _xml(book: ZipFile, name: str):
    member = book.getinfo(name)
    if member.file_size > MAX_SHEET_BYTES:
        raise ValueError("The Excel report is too large. Download a smaller date range.")
    content = book.read(member)
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ValueError("The Excel report contains unsupported XML")
    return ET.fromstring(content)


def _text(item) -> str:
    return "".join(part.text or "" for part in item.iter(XML + "t"))


def _rows(sheet, strings):
    for number, row in enumerate(sheet.iter(XML + "row"), start=1):
        cells = {}
        for cell in row.findall(XML + "c"):
            ref = re.match(r"^[A-Z]{1,3}", cell.get("r", ""))
            if ref is None:
                continue
            value = cell.findtext(XML + "v", "")
            if cell.get("t") == "s":
                value = strings[int(value)]
            elif cell.get("t") == "inlineStr":
                value = _text(cell)
            if value.strip():
                cells[ref[0]] = value.strip()
        if cells:
            yield int(row.get("r", number)), cells


def _column_map(values):
    names = {
        re.sub(r"[^a-z0-9]+", "_", name.lower().replace("$", " USD ")).strip("_"): key
        for key, name in values.items()
    }
    return {
        field: index for field, aliases in INDMONEY_FIELDS.items()
        if (index := next((names[name] for name in aliases if name in names), None)) is not None
    }


def _execution_day(value, epoch):
    if re.fullmatch(r"\d{4,5}(\.\d+)?", value):
        return (epoch + timedelta(days=float(value))).date(), None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for date_format in ("%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y",
                            "%d-%b-%Y", "%d %b, %Y", "%b %d, %Y", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
            try:
                return datetime.strptime(value, date_format).date(), None
            except ValueError:
                continue
        raise ValueError("Check the trade date") from None
    if stamp.tzinfo and stamp.time() != time.min:
        return stamp.astimezone(MARKET_TIME["us"]).date(), stamp.isoformat()
    return stamp.date(), None


def _sheet_trades(rows, columns, epoch) -> list[Fill]:
    trades = []
    repeats = Counter()
    for number, row in rows:
        fields = {name: row.get(index, "") for name, index in columns.items()}
        symbol = fields["symbol"]
        if not symbol or symbol.lower() in {"total", "grand total", "subtotal"}:
            continue
        if _column_map(row).keys() >= REQUIRED:
            continue
        try:
            day, stamp = _execution_day(fields["trade_date"], epoch)
            # Only an offset-qualified execution time can establish an intraday score cutoff.
            if not stamp and fields.get("executed_at"):
                exact = datetime.fromisoformat(fields["executed_at"].replace("Z", "+00:00")) if re.search(
                    r"(?:Z|[+-]\d{2}:\d{2})$", fields["executed_at"]
                ) else None
                if exact and exact.tzinfo:
                    day, stamp = exact.astimezone(MARKET_TIME["us"]).date(), exact.isoformat()
            trade_id = fields.get("trade_id")
            side = fields["side"].split(",", 1)[0].strip()
            fill = _fill("us", {**fields, "trade_id": trade_id or "indmoney-report",
                                "trade_date": day.isoformat(), "executed_at": stamp or "",
                                "side": SIDE.get(side.lower(), side)})
            if not trade_id:
                signature = "|".join((fill.symbol, fill.trade_date.isoformat(), stamp or "", fill.side,
                                      str(fill.quantity.normalize()), str(fill.price.normalize()), fill.broker_order_id or ""))
                key = sha256(signature.encode()).hexdigest()
                repeats[key] += 1
                fill = fill.model_copy(update={"trade_id": f"indmoney-report-{key}-{repeats[key]}"})
        except ValueError as exc:
            raise ValueError(f"Excel row {number}: {exc}") from None
        trades.append(fill)
        if len(trades) > MAX_IMPORT:
            raise ValueError("Import up to 20,000 trades per report")
    return trades


def parse_indmoney_workbook(encoded: str) -> list[Fill]:
    try:
        raw = b64decode(encoded, validate=True)
        if len(raw) > 2_000_000:
            raise ValueError("Choose a trade report under 2 MB")
        with ZipFile(BytesIO(raw)) as book:
            names = book.namelist()
            if len(names) > 256 or sum(item.file_size for item in book.infolist()) > 2 * MAX_SHEET_BYTES:
                raise ValueError("The Excel report is too large. Download a smaller date range.")
            workbook = _xml(book, "xl/workbook.xml")
            properties = workbook.find(XML + "workbookPr")
            mac_dates = properties is not None and properties.get("date1904") in {"1", "true"}
            epoch = datetime(1904, 1, 1) if mac_dates else datetime(1899, 12, 30)
            strings = ([_text(item) for item in _xml(book, "xl/sharedStrings.xml").findall(XML + "si")]
                       if "xl/sharedStrings.xml" in names else [])
            for name in names:
                if not re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
                    continue
                rows = _rows(_xml(book, name), strings)
                for number, values in rows:
                    columns = _column_map(values)
                    if columns.keys() >= REQUIRED:
                        trades = _sheet_trades(rows, columns, epoch)
                        if not trades:
                            raise ValueError("The Excel report contains no executed trades")
                        return trades
                    if number >= 50:
                        break
    except (BadZipFile, Base64Error, ET.ParseError, IndexError, KeyError, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Choose an unencrypted INDmoney US Stocks Trades Report in Excel format") from exc
    raise ValueError("The Excel report needs a table with ticker, trade date, side, quantity and a USD unit price")
