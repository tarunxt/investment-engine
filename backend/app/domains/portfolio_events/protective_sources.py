"""No-purchase source qualification over existing owner-scoped quote reads.

A display estimate is never promoted on freshness alone. Only an explicitly
qualified account/market/feed, verified security identity, exact price basis,
session receipt, and approved trade conditions can yield a protective receipt.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json

from .protective_contract import TradeReceipt
from .protective_math import aware, positive


@dataclass(frozen=True)
class SessionReceipt:
    market: str
    listing_venue: str
    opens: datetime
    closes: datetime
    receipt: str
    known_at: datetime
    # Verified venue calendar and an independently checked regular session.
    regular: bool

    def valid(self, m, now):
        return (self.market == m.market and self.listing_venue == m.listing.split(":", 1)[0]
                and bool(self.receipt) and self.regular is True
                and all(map(aware, (self.opens, self.closes, self.known_at, now)))
                and self.known_at <= now and self.opens <= now < self.closes)



def session_from_reviewed_schedule(*, market, venue, local_date, state, opens, closes,
                                   source_receipt, known_at, now):
    """Normalize one reviewed venue/day receipt; never infer an open session.

    Closed, holiday, special, missing and conflicting sessions are ineligible.
    A shortened US regular day must explicitly carry its reviewed close.
    This is a normalization adapter, not a calendar authority or a provider call.
    """
    from datetime import date, time
    from zoneinfo import ZoneInfo
    venue_rules = {
        "india": ({"NSE", "BSE"}, "Asia/Kolkata", time(9, 15), {time(15, 30)}),
        "us": ({"NYSE", "NASDAQ", "NYSEARCA", "NYSEAMERICAN"}, "America/New_York",
               time(9, 30), {time(16), time(13)}),
    }
    if (market not in venue_rules or type(local_date) is not date
            or state != "Regular" or not isinstance(source_receipt, str) or not source_receipt.strip()
            or not all(map(aware, (opens, closes, known_at, now)))):
        return None
    venues, timezone, open_time, close_times = venue_rules[market]
    if venue not in venues or known_at > now or opens >= closes or local_date.weekday() >= 5:
        return None
    local_open, local_close = (x.astimezone(ZoneInfo(timezone)) for x in (opens, closes))
    if (local_open.date() != local_date or local_close.date() != local_date
            or local_open.time() != open_time or local_close.time() not in close_times
            or now.astimezone(ZoneInfo(timezone)).date() != local_date or now >= closes):
        return None
    return SessionReceipt(market, venue, opens, closes, source_receipt, known_at, True)


def source_trade(row, *, membership, policy, session: SessionReceipt, now, eligible_iex_conditions=()):
    if not (policy.valid(membership, now) and session.valid(membership, now)
            and isinstance(row, dict) and row.get("instrument") == membership.listing
            and row.get("currency") == membership.currency and row.get("price_kind") == "last_trade"):
        return None
    try:
        observed, received = (datetime.fromisoformat(row[key].replace("Z", "+00:00"))
                              for key in ("as_of", "received_at"))
        price = positive(row["price"])
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    if not all(map(aware, (observed, received))) or not session.opens <= observed <= received <= now:
        return None
    if now - observed > policy.maximum_age:
        return None
    if policy.feed == "upstox-exchange-trade":
        venue = membership.listing.split(":", 1)[0]
        if (row.get("provider") != "Upstox" or row.get("isin") != membership.identity
                or row.get("instrument_token") != venue + "_EQ|" + membership.identity):
            return None
        # The provider returns an exchange last-trade timestamp, not a trade ID.
        # Retain that timestamp, exact instrument key and price for deduplication.
        trade_id = hashlib.sha256(json.dumps([row["instrument_token"], observed.isoformat(), str(price)]).encode()).hexdigest()
    elif policy.feed == "alpaca-iex-trade":
        # IEX is the execution venue, not the primary listing MIC. The
        # owner-verified primary security identity must still match exactly.
        ident = "us:" + json.dumps([row.get("security_id"), row.get("listing_mic"), row.get("share_class")], separators=(",", ":"))
        conditions = row.get("trade_conditions")
        if (row.get("provider") != "Alpaca" or row.get("feed") != "iex" or row.get("execution_venue") != "V"
                or ident != membership.identity or not isinstance(conditions, list) or not eligible_iex_conditions
                or not conditions or any(c not in eligible_iex_conditions for c in conditions)
                or not isinstance(row.get("trade_id"), (str, int)) or isinstance(row.get("trade_id"), bool)):
            return None
        trade_id = hashlib.sha256(json.dumps([row["trade_id"], observed.isoformat(), membership.listing]).encode()).hexdigest()
    else:
        # No paid SIP request or automatic fall-through to another provider.
        return None
    return TradeReceipt(membership.listing, membership.identity, membership.denomination, membership.currency,
                        policy.feed, policy.entitlement_receipt, trade_id, observed, received, price,
                        session.opens, session.closes, session.receipt, True)


async def read_existing_quotes(owner, market, listings):
    """Existing free/previously configured paths; never request SIP or trading APIs."""
    if market == "india":
        from app.domains.zerodha.upstox_quotes import read_upstox_quotes
        return await read_upstox_quotes(owner, listings)
    if market == "us":
        from app.domains.indmoney_us.alpaca_quotes import read_alpaca_quotes
        return (await read_alpaca_quotes(owner, listings))["quotes"]
    raise ValueError("Unsupported market")
