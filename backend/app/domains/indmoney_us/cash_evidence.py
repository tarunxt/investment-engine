"""Read settled cash only from an explicitly bound INDmoney US custodian account."""
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)
ALPACA_GIFT_ACCOUNT = "https://broker-api.giftcity.in.alpaca.markets/v1/trading/accounts"
DRIVEWEALTH_ACCOUNT = "https://bo-api.drivewealth.io/back-office/accounts"
MAX_BYTES = 262_144
FRESH_SNAPSHOT = timedelta(minutes=15)
TICKER = re.compile(r"[A-Z][A-Z0-9.\-]{0,14}")
DRIVEWEALTH_ID = re.compile(r"([0-9a-f\-]{36})\.[0-9]{1,24}", re.ASCII)


def _number(value):
    if type(value) not in (str, int, float) or len(str(value)) > 40:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 <= number <= 10**12 else None


def _holdings(rows, quantity_key, *, side=None, asset_class=None):
    if not isinstance(rows, list):
        return None
    holdings = {}
    for row in rows:
        if not isinstance(row, dict) or side is not None and row.get("side") != side:
            return None
        if asset_class is not None and row.get("asset_class") != asset_class:
            return None
        symbol, quantity = row.get("symbol"), _number(row.get(quantity_key))
        if not isinstance(symbol, str) or not TICKER.fullmatch(symbol) or symbol in holdings or not quantity:
            return None
        holdings[symbol] = quantity
    return holdings


def _account_configuration(owner):
    if os.getenv("CREDX_INDMONEY_US_CASH_OWNER_ID") != str(owner):
        return None
    broker = os.getenv("CREDX_INDMONEY_US_CASH_BROKER")
    token = os.getenv("CREDX_INDMONEY_US_CASH_READ_TOKEN", "")
    account = os.getenv("CREDX_INDMONEY_US_CASH_ACCOUNT_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9._~+/=\-]{12,8192}", token):
        return None
    try:
        if broker == "alpaca_gift" and str(UUID(account)) == account:
            return broker, account, token
        match = DRIVEWEALTH_ID.fullmatch(account) if broker == "drivewealth" else None
        if match and str(UUID(match[1])) == match[1]:
            return broker, account, token
    except ValueError:
        return None
    return None


def _alpaca_cash(account, cash, positions):
    if not isinstance(cash, dict) or not (
        cash.get("id") == account and cash.get("currency") == "USD" and cash.get("status") == "ACTIVE"
        and cash.get("trading_blocked") is False and cash.get("account_blocked") is False
    ):
        return None, None
    buying_power_field = "buying_power" if _number(cash.get("multiplier")) == 1 else "non_marginable_buying_power"
    amounts = [_number(cash.get(field)) for field in ("cash_withdrawable", "cash", buying_power_field)]
    return amounts, _holdings(positions, "qty", side="long", asset_class="us_equity")


def _drivewealth_cash(account, cash, positions):
    if not all(isinstance(payload, dict) and payload.get("accountID") == account
               and payload.get("tradingType") == "CASH" and payload.get("currency", "USD") == "USD"
               for payload in (cash, positions)):
        return None, None
    available = cash.get("cash")
    if not isinstance(available, dict) or available.get("noBuyingPowerReason") not in (None, []):
        return None, None
    if positions.get("optionPositions"):
        return None, None
    amounts = [_number(available.get(field)) for field in ("cashAvailableForWithdrawal", "cashAvailableForTrade", "cashBalance")]
    return amounts, _holdings(positions.get("equityPositions"), "openQty", side="B")


async def _read_json(client, url):
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Broker response exceeded its size limit")
        return json.loads(data)


async def read_verified_cash(owner, snapshot, captured):
    """Read at most two live GETs only for the configured, exact owner.

    The configured account need not match a financial claim in user-pasted
    text. Its full live equity positions must reconcile to that snapshot.
    """
    config = _account_configuration(owner)
    if not config or snapshot.user_id != owner:
        return None
    if not timedelta(0) <= datetime.now(timezone.utc) - captured <= FRESH_SNAPSHOT:
        return None
    expected = _holdings(snapshot.holdings, "quantity")
    if expected is None or len(expected) != snapshot.holdings_count:
        return None
    broker, account, token = config
    if broker == "alpaca_gift":
        account_url = f"{ALPACA_GIFT_ACCOUNT}/{account}"
        cash_url, positions_url = f"{account_url}/account", f"{account_url}/positions"
        parse = _alpaca_cash
    else:
        summary_url = f"{DRIVEWEALTH_ACCOUNT}/{account}/summary"
        cash_url, positions_url = f"{summary_url}/money", f"{summary_url}/positions"
        parse = _drivewealth_cash
    try:
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=3, follow_redirects=False, trust_env=False,
        ) as client:
            async with asyncio.timeout(4):
                cash, positions = await asyncio.gather(_read_json(client, cash_url), _read_json(client, positions_url))
    except (httpx.HTTPError, ValueError, TimeoutError):
        logger.warning("INDmoney US broker cash or holdings could not be verified")
        return None
    amounts, holdings = parse(account, cash, positions)
    if amounts is None or None in amounts or holdings != expected:
        return None
    observed_at = datetime.now(timezone.utc)
    if not timedelta(0) <= observed_at - captured <= FRESH_SNAPSHOT:
        return None
    return {
        "amount": float(min(amounts).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)),
        "currency": "USD",
        "as_of": observed_at.isoformat(),
        "source": "indmoney_us_cash_available_to_trade",
        "basis": f"{broker}_settled_cash_only",
    }
