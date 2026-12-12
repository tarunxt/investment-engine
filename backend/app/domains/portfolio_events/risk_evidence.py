"""Use public issuer sources and existing verified daily archive for advisory risk checks."""

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from math import isfinite
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

import httpx

from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.scorecards import market_archive as archive
from app.domains.scorecards import technical_sources, threat_archive, us_market
from app.domains.scorecards.research import BSE_NEWS, NSE_NEWS, download, indian_news
from app.domains.scorecards.universe import us_holding_key

from .risk_policy import LOOKBACK, held_review

log = logging.getLogger(__name__)
MAX_HOLDINGS = 120
INDIAN_NOTICE_HOSTS = {"www.nseindia.com", "nsearchives.nseindia.com",
                       "archives.nseindia.com", "www.bseindia.com", "bseindia.com"}


@dataclass(frozen=True)
class Holding:
    listing: str
    identity: str | None
    units: float


def snapshot_holdings(snapshot, market, directory=None):
    india = market == "india"
    registry = [] if india else (directory if directory is not None else read_verified_listings(snapshot.user_id)["listings"])
    result = []
    for raw in snapshot.holdings:
        units = raw.get("quantity")
        pending = raw.get("t1_quantity") if india else None
        if type(units) not in (int, float) or not isfinite(units) or units < 0:
            continue
        units += pending if type(pending) in (int, float) and isfinite(pending) and pending > 0 else 0
        if units <= 0:
            continue
        if india:
            venue, symbol = str(raw.get("exchange") or "").upper(), str(raw.get("tradingsymbol") or "").split(":")[-1].upper()
            identity = raw.get("isin")
            listing = f"{venue}:{symbol}"
        else:
            (venue, symbol), identity, safe = resolve_listing(us_holding_key(raw), registry)
            listing = f"{venue}:{symbol}"
            if not safe:
                identity = None
        if not symbol:
            continue
        result.append(Holding(listing, identity if archive.identity_matches(market, listing, identity) else None, units))
    counts = Counter(item.listing for item in result)
    return [item for item in result if counts[item.listing] == 1][:MAX_HOLDINGS]


def event_from_notice(listing, notice, after, received, cutoff, *, hosts):
    """Reject records lacking an actual publication timestamp and a safe primary link."""
    published = archive.timestamp(notice.get("as_of"))
    if not published or not after < published <= received <= cutoff:
        return None
    url = notice.get("url")
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in hosts or parsed.netloc != parsed.hostname:
            return None
    except ValueError:
        return None
    label = notice.get("title") or (f"SEC Form {notice.get('form')}" if notice.get("form") else "Exchange filing")
    if not isinstance(label, str) or not label.strip():
        return None
    text = label.casefold()
    status = "Event risk" if any(word in text for word in ("earnings", "results", "8-k", "6-k", "index")) else "Filing watch"
    return {
        "listing": listing, "status": status, "reason": label[:200], "source_url": url,
        "published_at": published.isoformat(), "received_at": received.isoformat(),
        "quote_at": None, "gap_percent": None, "spread": None,
    }


async def market_notices(market, holdings, at):
    """Collect only from issuer-linked primary sources. Failure leaves coverage unknown."""
    verified = {item.listing: item.identity for item in holdings if item.identity}
    if not verified:
        return [], set()
    if market == "us":
        packets = await us_market.issuer_packets(list(verified), at)
        observed = datetime.now(UTC)
        rows = [(key, raw, observed) for key, packet in packets.items() if key in verified
                for raw in packet.get("index", [])]
        return rows, {key for key, packet in packets.items() if "index" in packet}
    scopes = {key: f"isin:{identity}" for key, identity in verified.items()}
    archive_rows = await threat_archive.load(list(set(scopes.values())), at)
    observed = datetime.now(UTC)
    rows = [(key, item["doc"], observed) for scope, item in archive_rows for key, expected in scopes.items()
            if scope == expected and isinstance(item.get("doc"), dict)
            and item["doc"].get("issuer_isin") == verified[key]]
    covered = set()

    async def venue_feed(venue, url):
        stocks = [{"listing": key, "exchange": venue, "symbol": key.split(":", 1)[1], "name": ""}
                  for key in verified if key.startswith(venue + ":")]
        if not stocks:
            return
        try:
            data = await download(client, url, 600_000)
            observed = datetime.now(UTC)
            rows.extend((key, item, observed) for key, item in indian_news(data, venue, stocks, observed))
            covered.update({stock["listing"] for stock in stocks})
        except (httpx.HTTPError, OSError, ValueError, ParseError):
            log.warning("Portfolio risk issuer feed unavailable for %s", venue, exc_info=True)

    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
        await asyncio.gather(venue_feed("NSE", NSE_NEWS), venue_feed("BSE", BSE_NEWS))
    return rows, covered


async def read_held_reviews(db, market, holdings, cutoff, holidays):
    venues = {item.listing.split(":", 1)[0] for item in holdings if item.identity}
    history, price_basis = {}, {}
    for venue in sorted(venues):
        identities = {item.listing: item.identity for item in holdings if item.identity and item.listing.startswith(venue + ":")}
        schedule = (technical_sources.session_calendar(cutoff, venue, holidays, LOOKBACK) if market == "india"
                    else us_market.sessions(cutoff, LOOKBACK))
        if len(schedule) != LOOKBACK:
            continue
        stored = await archive.read_bars(db, market, identities, schedule, cutoff)
        windows = {}
        if market == "india":
            start, end = next(iter(schedule)), next(reversed(schedule))
            windows = await archive.read_action_windows(db, identities, {key: (start, end) for key in identities}, cutoff)
        for key, series in stored.items():
            if not all(day in series for day in schedule):
                continue
            bars = [series[day] for day in schedule]
            if market == "india":
                adjusted = key in windows and not windows[key]["actions"]
                # Allow an all-raw price basis only when verified absence of
                # corporate changes makes closes directly comparable.
            else:
                adjusted = (all(bar["basis"] == "provider-split-adjusted" for bar in bars)
                            and len({bar["received_at"] for bar in bars}) == 1)
            history[key] = bars
            price_basis[key] = adjusted
    return [held_review(item.listing, history.get(item.listing, []), identity=item.identity,
                        adjusted=price_basis.get(item.listing, False), cutoff=cutoff) for item in holdings]
