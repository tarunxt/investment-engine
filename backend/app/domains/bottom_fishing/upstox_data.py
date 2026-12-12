"""Read-only Upstox evidence for the owner's intraday Bottom Fishing screen."""

import asyncio
import calendar
import math
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import httpx

from app.domains.zerodha.upstox_history import BASE as HISTORY_URL, INDIA, _unpack as unpack_history

from .private_india import DataUnavailable, _owner_token as owner_token, action_in_window


QUOTE_URL = "https://api.upstox.com/v3/market-quote/quotes"
FUNDAMENTALS_URL = "https://api.upstox.com/v2/fundamentals"
BATCH_SIZE = 500
STOP_CODES = frozenset({"budget", "rate_limit", "access"})


class UpstoxUnavailable(Exception):
    """An evidence failure that must never be interpreted as a negative result."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


async def _get(client, guard, token, url, params=None):
    if not await guard.admit():
        raise UpstoxUnavailable("budget")
    try:
        response = await client.get(
            url, params=params, headers={"Accept": "application/json", "Content-Type": "application/json",
                                         "Authorization": "Bearer " + token},
            follow_redirects=False,
        )
        if response.status_code == 429:
            await guard.backoff(response.headers.get("Retry-After"))
            raise UpstoxUnavailable("rate_limit")
        if response.status_code in (401, 403):
            raise UpstoxUnavailable("access")
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError:
        raise UpstoxUnavailable("unavailable") from None
    except ValueError:
        raise UpstoxUnavailable("invalid_response") from None
    if not isinstance(payload, dict) or payload.get("status") != "success" or "data" not in payload:
        raise UpstoxUnavailable("invalid_response")
    return payload


def _number(value):
    if type(value) not in (int, float, str):
        return None
    try:
        number = float(value.strip().replace(",", "") if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _price_fields(row):
    price = _number(row.get("last_price"))
    traded = _number(row.get("last_trade_time"))
    if price is None or price <= 0 or traded is None or traded <= 0:
        return {}
    try:
        price_at = datetime.fromtimestamp(traded / 1000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return {}
    result = {"price": price, "price_at": price_at.isoformat()}
    previous = _number(row.get("prev_close_price"))
    if previous is not None and previous > 0:
        day_return = _number(100 * (price / previous - 1))
        if day_return is not None:
            result["day_return"] = day_return
    low, high = _number(row.get("year_low")), _number(row.get("year_high"))
    if low is not None and high is not None and 0 < low <= high:
        result.update(low_52w=low, high_52w=high)
    volume = _number(row.get("volume"))
    if volume is not None and volume >= 0:
        result["quote_volume"] = volume
    return result


async def quotes(client, guard, token, instruments):
    """Fetch V3 quote batches and retain earlier batches on provider failure."""
    keys = tuple(dict.fromkeys(instruments))
    result = {}
    try:
        async with asyncio.timeout(45):
            for offset in range(0, len(keys), BATCH_SIZE):
                batch = keys[offset:offset + BATCH_SIZE]
                payload = await _get(client, guard, token, QUOTE_URL, {"instrument_key": ",".join(batch)})
                if not isinstance(payload["data"], dict):
                    raise UpstoxUnavailable("invalid_response")
                requested = set(batch)
                seen = set()
                for row in payload["data"].values():
                    if not isinstance(row, dict) or not isinstance(key := row.get("instrument_token"), str):
                        continue
                    if key not in requested:
                        continue
                    if key in seen:
                        result.pop(key, None)
                    elif values := _price_fields(row):
                        result[key] = values
                    seen.add(key)
    except TimeoutError:
        if not result:
            raise UpstoxUnavailable("unavailable") from None
    except UpstoxUnavailable:
        if not result:
            raise
    return result


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _label(value):
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def _period(value):
    try:
        return datetime.strptime(value, "%b %Y").date()
    except (TypeError, ValueError):
        return None


def _series(rows):
    values, conflicting = {}, set()
    for row in _rows(rows):
        at, value = _period(row.get("period")), _number(row.get("value"))
        if at is None or value is None:
            continue
        if at in values and value != values[at]:
            conflicting.add(at)
        values[at] = value
    return {at: value for at, value in values.items() if at not in conflicting}


def _change_3y(values):
    if not values:
        return None
    latest = max(values)
    previous = values.get(latest.replace(year=latest.year - 3)) if latest.year > 3 else None
    if previous is None or previous <= 0 or values[latest] < 0:
        return None
    return _number(100 * ((values[latest] / previous) ** (1 / 3) - 1))


def _statement(data, time_period):
    return (isinstance(data, dict) and data.get("type") == "consolidated"
            and data.get("time_period") == time_period and data.get("units_in") == "crore")


def _category(data, collection, name):
    return next((r for r in _rows(data.get(collection)) if r.get("category") == name), {})


def _annual_income(data):
    if not _statement(data, "yearly"):
        return {}
    values = {}
    for category, field in (("revenue", "sales_3y"), ("net_profit", "profit_3y")):
        history = _category(data, "income_statement", category).get("history")
        if (growth := _change_3y(_series(history))) is not None:
            values[field] = growth
    return values


def _quarter(data):
    if not _statement(data, "quarterly"):
        return {}
    sales = _series(_category(data, "income_statement", "revenue").get("history"))
    return {"quarter": max(sales).strftime("%b %Y")} if sales else {}


def _cash(data):
    if not _statement(data, "yearly"):
        return {}
    operating = _series(_category(data, "cash_flow", "operating").get("history"))
    return {"operating_cash": operating[max(operating)]} if operating else {}


def _ratios(data):
    reported = next((row.get("company_value") for row in _rows(data) if row.get("name") == "ROCE"), None)
    value = _number(reported.strip().removesuffix("%") if isinstance(reported, str) else reported)
    return {"roce": value} if value is not None else {}


def _explicit_shares(lines):
    # The documented statement unit is crore for money. Only a dedicated share
    # count with its own unambiguous unit can supply absolute outstanding shares.
    share_labels = {"number of equity shares outstanding", "number of ordinary shares outstanding",
                    "equity shares outstanding", "ordinary shares outstanding"}
    for line in lines:
        if _label(line.get("particular")) not in share_labels:
            continue
        shares = _series([row for row in _rows(line.get("history"))
                          if _label(row.get("unit", line.get("unit"))) in {"share", "shares"}])
        if shares and (total := shares[max(shares)]) > 0 and total.is_integer():
            period = max(shares)
            period_end = period.replace(day=calendar.monthrange(period.year, period.month)[1])
            return {"shares": total, "shares_period": period_end.isoformat()}
    return {}


def _balance(data):
    if not _statement(data, "yearly"):
        return {}
    lines = _rows(data.get("full_statement"))
    values = _explicit_shares(lines)
    records = [(at, row) for row in _rows(data.get("history")) if (at := _period(row.get("period"))) is not None]
    if not records:
        return values
    at, row = max(records, key=lambda item: item[0])
    statement = {_label(line.get("particular")): _series(line.get("history")) for line in lines}

    def value_for(*labels):
        return next((statement[label][at] for label in labels if at in statement.get(label, {})), None)

    equity = value_for("total equity", "total shareholders' equity", "shareholders' equity", "total shareholders’ equity")
    if equity is None:
        capital = value_for("equity capital")
        assets, liabilities = _number(row.get("total_asset")), _number(row.get("total_liability"))
        # The documented example uses Equity Capital for total equity. Require
        # reconciliation, because elsewhere the name can mean paid-up capital.
        if capital is not None and assets is not None and liabilities is not None and 0 <= liabilities < assets:
            if math.isclose(capital, assets - liabilities, rel_tol=1e-9, abs_tol=0.01):
                equity = capital
    if equity is None or equity <= 0:
        return values
    debt = value_for("total borrowings", "borrowings", "total debt")
    if debt is None:
        current = value_for("current borrowings")
        noncurrent = value_for("non-current borrowings", "noncurrent borrowings")
        if current is not None and noncurrent is not None and min(current, noncurrent) >= 0:
            debt = current + noncurrent
    if debt is not None and debt >= 0 and (leverage := _number(debt / equity)) is not None:
        values["leverage"] = leverage
    return values


async def _verify_share_count(client, guard, token, isin, result, as_of):
    period = date.fromisoformat(result["shares_period"])
    if period > as_of or as_of - period > timedelta(days=450):
        return False
    payload = await _get(client, guard, token, f"{FUNDAMENTALS_URL}/{isin}/corporate-actions")
    events = payload["data"]
    if not isinstance(events, list):
        return False
    # A cash dividend does not change outstanding shares. Any other action
    # or unverified event metadata leaves the prior share count unresolved.
    capital_events = [event for event in events if not (isinstance(event, dict) and event.get("name") == "Dividend")]
    try:
        return not action_in_window({"data": capital_events}, period, as_of)
    except DataUnavailable:
        return False


async def fundamentals(client, guard, token, isin, fields, *, as_of=None):
    """Return available numeric fields, leaving unverified evidence absent."""
    if not re.fullmatch(r"INE[A-Z0-9]{9}", isin):
        raise UpstoxUnavailable("invalid_response")
    consolidated = {"type": "consolidated"}
    requests = (
        ({"roce"}, "key-ratios", None, _ratios),
        ({"sales_3y", "profit_3y"}, "income-statement", {**consolidated, "time_period": "yearly"}, _annual_income),
        ({"operating_cash"}, "cash-flow", consolidated, _cash),
        ({"cap", "leverage"}, "balance-sheet", {**consolidated, "fs": "true"}, _balance),
        ({"quarter"}, "income-statement", {**consolidated, "time_period": "quarterly"}, _quarter),
    )
    result = {}
    failure = None
    for wanted, endpoint, params, parse in requests:
        if wanted.isdisjoint(fields):
            continue
        try:
            payload = await _get(client, guard, token, f"{FUNDAMENTALS_URL}/{isin}/{endpoint}", params)
        except UpstoxUnavailable as exc:
            failure = exc
            if exc.code in STOP_CODES:
                break
            continue
        result.update(parse(payload["data"]))
    if "shares" in result and "cap" not in fields:
        del result["shares"], result["shares_period"]
    if "shares" in result:
        day = as_of or datetime.now(INDIA).date()
        try:
            verified = await _verify_share_count(client, guard, token, isin, result, day)
        except UpstoxUnavailable as exc:
            failure = exc
            verified = False
        if verified:
            result["shares_as_of"] = day.isoformat()
        else:
            del result["shares"], result["shares_period"]
    if not result and failure:
        raise failure
    return result


async def corporate_actions(client, guard, token, isin):
    payload = await _get(client, guard, token, f"{FUNDAMENTALS_URL}/{isin}/corporate-actions")
    if not isinstance(payload["data"], list):
        raise UpstoxUnavailable("invalid_response")
    return payload["data"]


async def daily_candles(client, guard, token, instrument, start, end):
    url = f"{HISTORY_URL}/{quote(instrument, safe='')}/days/1/{end}/{start}"
    payload = await _get(client, guard, token, url)
    try:
        return unpack_history(payload, start, end), url
    except (KeyError, TypeError, ValueError, OverflowError):
        raise UpstoxUnavailable("invalid_response") from None


async def history(client, guard, token, instrument, as_of):
    """Read completed daily candles, with no quote substituted for a missing last close."""
    end = as_of.isoformat()
    start = (as_of - timedelta(days=370)).isoformat()
    candles, _ = await daily_candles(client, guard, token, instrument, start, end)
    return {date.fromisoformat(day): row[4] for day, row in candles.items()}
