"""Parse external equity exports without throwing away custom columns or rejected rows."""

import csv
import io
import math
import re
import unicodedata
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

CSV_SCREENER = "csv"
CSV_NAME = "CSV Screener"
MAX_BYTES = 640 * 1024
MAX_ROWS = 2000
MAX_COLUMNS = 160
MAX_CELL = 4000
Market = Literal["india", "us"]

MARKETS = {
    "india": {"currency": "INR", "timezone": "Asia/Kolkata", "sources": ("Screener.in", "Chartink", "TradingView"),
              "benchmarks": ("Nifty 50", "Nifty sector indices")},
    "us": {"currency": "USD", "timezone": "America/New_York", "sources": ("Finviz", "TradingView"),
           "benchmarks": ("S&P 500", "Nasdaq", "US sector indices")},
}
INDIA_SECTORS = {
    "bank": "Nifty Bank", "banks": "Nifty Bank", "financial services": "Nifty Financial Services",
    "technology": "Nifty IT", "information technology": "Nifty IT", "it": "Nifty IT",
    "automobile": "Nifty Auto", "automobiles": "Nifty Auto", "energy": "Nifty Energy",
    "pharmaceuticals": "Nifty Pharma", "healthcare": "Nifty Healthcare", "metals": "Nifty Metal",
    "real estate": "Nifty Realty", "fmcg": "Nifty FMCG", "oil gas": "Nifty Oil & Gas",
}
US_SECTORS = {
    "technology": "Information Technology", "information technology": "Information Technology",
    "financial": "Financials", "financials": "Financials", "financial services": "Financials",
    "healthcare": "Health Care", "health care": "Health Care", "consumer cyclical": "Consumer Discretionary",
    "consumer discretionary": "Consumer Discretionary", "consumer defensive": "Consumer Staples",
    "consumer staples": "Consumer Staples", "industrials": "Industrials", "energy": "Energy",
    "communication services": "Communication Services", "basic materials": "Materials", "materials": "Materials",
    "real estate": "Real Estate", "utilities": "Utilities",
}

IDENTIFIERS = {
    "symbol": ("symbol", "ticker", "stock symbol", "stock ticker", "security symbol", "trading symbol", "tradingsymbol"),
    "name": ("name", "company", "company name", "stock name", "security name", "description"),
    "exchange": ("exchange", "primary exchange", "exchange name", "listing exchange", "market", "venue"),
    "as_of": ("as of", "as of date", "data date", "data as of", "timestamp", "date", "data timestamp"),
    "annual_period": ("annual period end", "fiscal year end", "annual financial period"),
    "quarter_period": ("quarter period end", "quarter end", "quarterly financial period"),
    "balance_period": ("balance sheet period end", "balance sheet date"),
    "reporting_basis": ("reporting basis", "financial reporting basis"),
}
INDIA_IDENTIFIERS = {
    "nse": ("nse", "nse code", "nse symbol", "nse ticker"),
    "bse": ("bse", "bse code", "bse symbol", "bse ticker", "scrip code"),
    "isin": ("isin", "isin code", "security isin"),
}

# Aliases enable typed lookup. Other fields retain their original labels and values.
METRICS = {
    "market_cap": ("market cap", "market capitalization", "market capitalisation", "mar cap", "market capitalization basic"),
    "price": ("price", "current price", "cmp", "close", "last price", "ltp"),
    "pe": ("pe", "p e", "stock p e", "price to earnings", "price earnings ratio", "p e ratio"),
    "pb": ("pb", "p b", "price to book", "price to book ratio", "p b ratio"),
    "roe": ("roe", "return on equity"),
    "roce": ("roce", "return on capital employed"),
    "roa": ("roa", "return on assets"),
    "debt_to_equity": ("debt to equity", "debt equity", "debt eq", "debt equity ratio"),
    "balance_debt_to_equity": ("total borrowings to positive book equity", "balance sheet total debt to equity"),
    "annual_roce_operating": ("annual operating income over assets less current liabilities", "annual operating income roce"),
    "quarterly_revenue_yoy": ("quarterly revenue growth yoy", "quarterly sales growth yoy"),
    "quarterly_profit_yoy": ("quarterly net profit growth yoy", "quarterly net income growth yoy"),
    "revenue_growth": ("sales growth", "revenue growth"),
    "earnings_growth": ("profit growth", "earnings growth"),
    "dividend_yield": ("dividend yield", "dividend"),
    "rsi_14": ("rsi 14", "relative strength index 14"),
    "volume": ("volume", "vol", "trading volume"),
    "relative_volume": ("relative volume", "rel volume", "rel vol"),
    "day_change": ("change", "change percent", "price change percent", "performance day"),
    "sector": ("sector",),
    "industry": ("industry",),
}
MARKET_METRICS = {
    "india": {"annual_roce": ("annual roce", "latest fiscal year roce"),
              "promoter_holding": ("promoter holding", "promoter holdings"),
              "pledged_percentage": ("pledged percentage", "promoter pledge"),
              "fii_holding": ("fii holding", "fii holding percentage"), "dii_holding": ("dii holding",)},
    "us": {"short_float": ("short float", "short float percent"),
           "eps_growth_next_year": ("eps next y", "eps growth next year"),
           "institutional_ownership": ("inst own", "institutional ownership"), "beta": ("beta",)},
}
PERCENT_FIELDS = {"roe", "roce", "roa", "revenue_growth", "earnings_growth", "dividend_yield", "day_change",
                  "annual_roce_operating", "quarterly_revenue_yoy", "quarterly_profit_yoy", "annual_roce",
                  "promoter_holding", "pledged_percentage", "fii_holding", "dii_holding", "short_float",
                  "eps_growth_next_year", "institutional_ownership"}
RATIO_FIELDS = {"pe", "pb", "debt_to_equity", "balance_debt_to_equity", "relative_volume", "beta"}
MISSING = {"", "-", "--", "—", "n/a", "na", "n.a.", "null", "nan", "none", "not available"}
UNIT_MULTIPLIERS = {"k": 1_000, "thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
                    "cr": 10_000_000, "crore": 10_000_000, "crores": 10_000_000,
                    "lakh crore": 1_000_000_000_000, "lakh crores": 1_000_000_000_000,
                    "lakh cr": 1_000_000_000_000, "m": 1_000_000, "mn": 1_000_000, "million": 1_000_000,
                    "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
                    "t": 1_000_000_000_000, "trillion": 1_000_000_000_000}
UNIT_PATTERN = "|".join(sorted(UNIT_MULTIPLIERS, key=len, reverse=True))


class ColumnMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(max_length=60)
    unit: Literal["auto", "absolute", "percent", "ratio", "crore", "lakh crore", "million", "billion"] = "auto"


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    columns: dict[int, ColumnMapping] = Field(default_factory=dict, max_length=MAX_COLUMNS)
    source: str | None = Field(default=None, max_length=30)
    as_of: str | None = Field(default=None, max_length=40)


def label(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("%", " percent ")
    return " ".join(re.findall(r"[a-z0-9]+", value))


def benchmark_context(market, sector=None):
    sector = label(sector or "")
    if market == "india":
        broad, sector_index = ["Nifty 50"], INDIA_SECTORS.get(sector)
    else:
        broad = ["S&P 500", "Nasdaq Composite"]
        sector_index = f"S&P 500 {US_SECTORS[sector]}" if sector in US_SECTORS else None
    return [*broad, sector_index] if sector_index else broad


def definitions(market):
    return {**IDENTIFIERS, **(INDIA_IDENTIFIERS if market == "india" else {})}, {**METRICS, **MARKET_METRICS[market]}


def read_csv(raw, *, max_bytes=MAX_BYTES, max_rows=MAX_ROWS, allow_empty=False):
    if not raw or len(raw) > max_bytes:
        raise ValueError(f"Choose a CSV file between 1 byte and {max_bytes // 1024:,} KiB.")
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            content = raw.decode("utf-16")
        else:
            try:
                content = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                content = raw.decode("cp1252")
    except UnicodeDecodeError as exc:
        raise ValueError("The CSV encoding could not be read. Export it as UTF-8.") from exc
    if "\0" in content:
        raise ValueError("The file contains binary data. Export it as CSV.")
    sample = "\n".join(line for line in content.splitlines() if line.strip())[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        first_line = sample.split("\n", 1)[0]
        delimiter = max((",", ";", "\t"), key=first_line.count)
    reader = csv.reader(io.StringIO(content, newline=""), delimiter=delimiter, strict=True)
    records = []
    try:
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not any(cell.strip() for cell in cells):
                continue
            if len(cells) > MAX_COLUMNS or any(len(cell) > MAX_CELL for cell in cells):
                raise ValueError(f"CSV row {line} exceeds {MAX_COLUMNS} columns or {MAX_CELL} characters per cell.")
            records.append((line, cells))
            if len(records) > max_rows + 9:
                raise ValueError(f"Upload at most {max_rows:,} stock records per file.")
    except csv.Error as exc:
        raise ValueError(f"CSV quoting could not be read near row {reader.line_num}. Check for unclosed quotes.") from exc
    if not records:
        raise ValueError("The CSV is empty.")
    identity_names = {name for aliases in (IDENTIFIERS | INDIA_IDENTIFIERS).values() for name in aliases}
    header = next((i for i, (_, cells) in enumerate(records[:8])
                   if any(label(cell) in identity_names for cell in cells)), 0)
    headers = records[header][1]
    body = records[header + 1:]
    if not body and not allow_empty:
        raise ValueError("The CSV contains a header and needs at least one data row.")
    if len(body) > max_rows:
        raise ValueError(f"Upload at most {max_rows:,} stock records per file.")
    width = max((len(cells) for _, cells in body), default=len(headers))
    warnings = [f"The header was detected on row {records[header][0]}."] if header else []
    if width > len(headers):
        warnings.append("Some rows extend beyond the header. Extra values are shown in unnamed columns.")
    if any(len(cells) != len(records[header][1]) for _, cells in body):
        warnings.append("Some rows have a different number of cells from the header. Review those rows before running.")
    headers = [value.strip() for value in headers] + [""] * max(0, width - len(headers))
    return headers, body, warnings


def timestamp(text, market):
    if not text or not text.strip():
        return None
    text = text.strip()
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        for pattern in ("%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y") if market == "india" else ("%m/%d/%Y", "%d-%b-%Y"):
            try:
                value = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        else:
            return None
    if value.year < 1900:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(MARKETS[market]["timezone"]))
    return value.astimezone(timezone.utc)


def as_of_day(stamp, market):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo(MARKETS[market]["timezone"])).date() if stamp else None


def infer_source(filename, headers, market):
    joined = label(filename)
    for name in MARKETS[market]["sources"]:
        if label(name) in joined:
            return name
    keys = {label(name) for name in headers}
    if market == "india" and {"nse code", "bse code"} <= keys:
        return "Screener.in"
    if market == "us" and {"ticker", "company", "market cap"} <= keys:
        return "Finviz"
    return "CSV upload"


def header_unit(header):
    phrase = label(header)
    if re.search(r"\b(?:lakh crore|lakh crores|lakh cr)$", phrase):
        return "lakh crore"
    if re.search(r"\b(?:cr|crore|crores)(?: rs)?$", phrase):
        return "crore"
    if re.search(r"\b(?:billion|bn)$", phrase) or re.search(r"\(\s*[bB]\s*\)$", header):
        return "billion"
    if re.search(r"\b(?:million|mn)$", phrase) or re.search(r"\(\s*[mM]\s*\)$", header):
        return "million"
    if "%" in header or phrase.endswith(" percent"):
        return "percent"
    return "auto"


def columns_for(headers, market, edits):
    identities, metrics = definitions(market)
    alias = {name: field for field, names in (identities | metrics).items() for name in names}
    if any(index < 0 or index >= len(headers) or entry.field not in {*identities, *metrics, "parameter"}
           for index, entry in edits.items()):
        raise ValueError("The mapping contains a column or field that is unavailable for this file and market.")
    claimed = set()
    columns = []
    for index, header in enumerate(headers):
        name = label(header)
        base = re.sub(r"(?:\s+(?:lakh (?:crores?|cr)|crores?|cr|million|billion|mn|bn|m|b|percent|rs|usd|inr))+$", "", name)
        detected = alias.get(name) or alias.get(base)
        entry = edits.get(index)
        field = entry.field if entry else detected or "parameter"
        if field in identities and field in claimed:
            if entry:
                raise ValueError(f"Use only one column for {field.replace('_', ' ')}.")
            field = "parameter"
        if field in identities:
            claimed.add(field)
        unit = entry.unit if entry and entry.unit != "auto" else header_unit(header)
        columns.append({"index": index, "name": header or f"Column {index + 1}", "field": field,
                        "kind": "identity" if field in identities else "parameter", "unit": unit,
                        "mapping": "manual" if entry else "automatic" if detected == field else "unmapped"})
    return columns


def normalized_number(value):
    # Recognize Western and Indian grouping, plus decimal commas in regional exports.
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?", value):
        return value.replace(",", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", value):
        return value.replace(".", "").replace(",", ".")
    return value.replace(",", ".") if value.count(",") == 1 and "." not in value else value


def normalize(value, column, market):
    text = unicodedata.normalize("NFKC", value).strip().replace("−", "-")
    if text.casefold() in MISSING:
        return None, None
    field, unit = column["field"], column["unit"]
    if field in ("sector", "industry"):
        return text, None
    currency = MARKETS[market]["currency"]
    amount = re.fullmatch(rf"(\()?\s*([+-])?\s*(USD|INR|US\$|\$|₹|Rs\.?\s*)?\s*([+-])?\s*"
                          rf"([\d,.][\d,.\s]*(?:[Ee][+-]?\d+)?)\s*({UNIT_PATTERN}|%|x)?\s*\s*(\))?",
                          text, re.IGNORECASE)
    if not amount or bool(amount[1]) != bool(amount[7]) or amount[2] and amount[4]:
        return text, None
    marker, suffix = (amount[i].strip().lower() if amount[i] else "" for i in (3, 6))
    value_currency = "USD" if marker in ("usd", "us$", "$") else "INR" if marker else None
    if value_currency and value_currency != currency:
        return text, value_currency
    try:
        numeric = float(normalized_number(re.sub(r"\s+", "", amount[5])))
    except ValueError:
        return text, None
    if amount[1] or (amount[2] or amount[4]) == "-":
        numeric = -numeric
    if suffix == "%" or unit == "percent" or (unit == "auto" and field in PERCENT_FIELDS):
        output_unit = "%"
    elif suffix == "x" or unit == "ratio" or (unit == "auto" and field in RATIO_FIELDS):
        output_unit = "ratio"
    else:
        scale = UNIT_MULTIPLIERS.get(suffix, UNIT_MULTIPLIERS.get(unit, 1))
        numeric *= scale
        output_unit = value_currency or (currency if field in ("price", "market_cap") else "shares" if field == "volume" else "number")
    return (numeric, output_unit) if math.isfinite(numeric) else (text, None)
