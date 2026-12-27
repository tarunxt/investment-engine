"""Resolve CSV identifiers with the existing equity directories and listing rules."""

import asyncio
import csv
import io
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from hashlib import sha256
from time import perf_counter

import httpx
from redis.exceptions import RedisError

from app.domains.dashboard.distribution_reference import us_directory, us_ticker
from app.domains.dashboard.distribution_us import common_equity, sec_directory
from app.domains.indmoney_us.alpaca_quotes import MIC, read_verified_listings
from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments
from .csv_import_format import MARKETS, MISSING, label
from .market_archive import INDIA_EQUITY_SERIES
from .rebalance_identity import issuer_name
from .us_bottom_screener import REQUEST_HEADERS

logger = logging.getLogger(__name__)
VENUES = {
    "india": {"NSE": "NSE", "BSE": "BSE", "NSE EQ": "NSE", "BSE EQ": "BSE", "NATIONAL STOCK EXCHANGE": "NSE",
              "BOMBAY STOCK EXCHANGE": "BSE"},
    "us": {"NASDAQ": "NASDAQ", "NASDAQ GS": "NASDAQ", "NASDAQ GM": "NASDAQ", "NASDAQ CM": "NASDAQ", "XNAS": "NASDAQ",
           "NYSE": "NYSE", "XNYS": "NYSE", "AMEX": "NYSEAMERICAN", "NYSE AMERICAN": "NYSEAMERICAN", "NYSEAMERICAN": "NYSEAMERICAN",
           "XASE": "NYSEAMERICAN", "NYSE ARCA": "NYSEARCA", "NYSEARCA": "NYSEARCA", "ARCA": "NYSEARCA", "ARCX": "NYSEARCA"},
}


def india_rows(master):
    rows = []
    for listing, info in master.items():
        exchange, symbol = listing.split(":", 1)
        isin = info.get("isin") or ""
        if exchange not in ("NSE", "BSE") or not re.fullmatch(r"IN[A-Z0-9]{10}", isin):
            continue
        if exchange == "NSE" and info.get("series") not in INDIA_EQUITY_SERIES:
            continue
        if not re.fullmatch(r"[A-Z0-9&_.-]{1,64}", symbol):
            continue
        rows.append({"exchange": exchange, "symbol": symbol, "name": info.get("name") or symbol, "isin": isin,
                     "exchange_token": info.get("exchange_token"), "directory": "Upstox equity instrument directory"})
    return rows


# A verified NSE listing omitted by the broker/master at the frozen source
# capture. This is a public-identity-only fallback; never a broker instrument.
# Expanding the roster requires independent source evidence and review.
OFFICIAL_NSE_RECOVERY = {"MOTHERSON": "INE775A01035"}


def parse_official_nse_recovery(raw, wanted, as_of):
    """Exact, unambiguous EQ record, existing master not overridden."""
    table = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    names = {key.strip().replace("_", " "): key for key in table.fieldnames or ()}
    fields = ("SYMBOL", "NAME OF COMPANY", "SERIES", "ISIN NUMBER", "DATE OF LISTING")
    if any(key not in names for key in fields):
        raise ValueError("Invalid official NSE listing file")
    candidates = defaultdict(list)
    for row in table:
        symbol, name, series, isin, date = ((row.get(names[key]) or "").strip() for key in fields)
        if symbol not in wanted:
            continue
        # Conflicting/duplicate records must never admit an identity.
        candidates[symbol].append((name, series, isin, date))
    result = []
    for symbol, values in candidates.items():
        if len(values) != 1:
            continue
        name, series, isin, date = values[0]
        try:
            listed = datetime.strptime(date, "%d-%b-%Y").date()
        except ValueError:
            continue
        if not name or series != "EQ" or isin != wanted[symbol] or listed > as_of.date():
            continue
        result.append({"exchange": "NSE", "symbol": symbol, "name": name, "isin": isin,
                       "directory": "Official NSE equity listing file", "exchange_token": None})
    return result


async def official_nse_recovery(listings, requested, as_of, *, excluded=None):
    """Use the already-approved NSE list/cache, only for missing explicit codes."""
    from .india_tight_base_archive import NSE_LISTS
    from .research import download

    existing = {row["symbol"] for row in listings if row["exchange"] == "NSE"}
    wanted = {code: isin for code, isin in OFFICIAL_NSE_RECOVERY.items()
              if code in requested and code not in existing and f"NSE:{code}" not in (excluded or {})}
    if not wanted:
        return [], None
    now = datetime.now(timezone.utc)
    # An older frozen capture needs a separately reviewed corrected revision.
    if not timedelta(0) <= now - as_of <= timedelta(days=4):
        return [], {"provider": "NSE", "status": "unverified", "reason": "historical_identity_review_required"}
    url, cache_key = NSE_LISTS[0]
    receipt = {"provider": "NSE", "url": url, "started_at": now.isoformat(), "status": "unverified",
               "reported_listings": [f"NSE:{key}" for key in wanted]}
    start = perf_counter()
    recovered = []
    try:
        async with asyncio.timeout(5), redis_client() as cache:
            raw = await cache.get(cache_key)
            receipt["cache"] = "hit" if raw else "miss"
            if not raw:
                if not await cache.set(cache_key + ":identity-fetch", "1", nx=True, ex=60):
                    receipt["reason"] = "shared_archive_lease"
                    return [], receipt
                async with httpx.AsyncClient(timeout=3, headers={"User-Agent": "Mozilla/5.0",
                                                                 "Accept": "text/csv, */*;q=0.1"}) as client:
                    raw = await download(client, url, limit=1_000_000, receipt=receipt)
                recovered = parse_official_nse_recovery(raw, wanted, as_of)
                await cache.set(cache_key, raw, ex=43200)
            else:
                if isinstance(raw, str):
                    raw = raw.encode()
                recovered = parse_official_nse_recovery(raw, wanted, as_of)
            receipt["content_sha256"] = sha256(raw).hexdigest()
            receipt["status"] = "completed" if recovered else "unverified"
            receipt["reason"] = "official_exact_identity" if recovered else "official_identity_not_verified"
            receipt["matched"] = len(recovered)
            receipt["fallback_used"] = bool(recovered)
            receipt["listing_coverage"] = [{"listing": f'NSE:{row["symbol"]}', "isin": row["isin"],
                                             "series": "EQ", "status": "completed",
                                             "reason": "official_exact_identity"} for row in recovered]
    except (httpx.HTTPError, RedisError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        receipt.update(status="failed", error_type=type(exc).__name__, reason="official_identity_retrieval_failed")
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if type(code) is int:
            receipt["http_status"] = code
        recovered = []
        logger.warning("Official NSE identity fallback failed", exc_info=True)
    finally:
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
        receipt["duration_ms"] = round((perf_counter() - start) * 1000)
    return recovered, receipt


def us_rows(directory, issuers, today):
    rows = []
    for group in directory.values():
        for row in group:
            venue, symbol = row["venue"], row["symbol"]
            cik = issuers.get(f"{venue}:{us_ticker(symbol)}")
            if (venue not in MIC or not cik or not common_equity(row, require_cap=False)
                    or not re.fullmatch(r"[A-Z0-9.\-]{1,24}", symbol)
                    or not (today - timedelta(days=7)).isoformat() <= row["as_of"] <= today.isoformat()):
                continue
            rows.append({"exchange": venue, "symbol": symbol, "name": row.get("name") or symbol,
                         "identity": {"instrument": f"{venue}:{symbol}", "symbol": symbol, "listing_mic": MIC[venue],
                                      "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol},
                         "directory": "Nasdaq and SEC equity directories"})
    return rows


async def directory_for(market, owner, now, *, requested_symbols=(), identity_diagnostics=None):
    if market == "india":
        try:
            async with asyncio.timeout(18), httpx.AsyncClient(timeout=8) as client:
                master = await technical_instruments(client)
                if identity_diagnostics is not None:
                    identity_diagnostics.update({
                        listing: {"series": info.get("series"), "isin": info.get("isin")}
                        for listing, info in master.items()
                        if listing.startswith("NSE:") and info.get("series") in {"IV", "RR"}
                        and re.fullmatch(r"IN[A-Z0-9]{10}", info.get("isin") or "")
                    })
                return india_rows(master), []
        except (httpx.HTTPError, OSError, ValueError, TimeoutError, RuntimeError):
            logger.warning("CSV India instrument directory unavailable", exc_info=True)
            return [], ["The India listing directory is unavailable. Reapply the mapping to retry verification."]
    verified = read_verified_listings(owner)["listings"]
    identity_fields = ("instrument", "symbol", "listing_mic", "security_id", "share_class")
    by_key = {item["instrument"]: {"exchange": item["instrument"].split(":", 1)[0], "symbol": item["symbol"],
                                  "name": item["symbol"], "identity": {key: item[key] for key in identity_fields},
                                  "directory": "Verified Cred-X listing directory"}
              for item in verified}
    today = now.astimezone(ZoneInfo(MARKETS[market]["timezone"])).date()
    warnings = []
    try:
        async with asyncio.timeout(22), httpx.AsyncClient(timeout=8, headers=REQUEST_HEADERS) as client, redis_client() as cache:
            # Preserve the wider legacy identity path (including class syntax);
            # a slow/unavailable JSON feed must not cancel verified text evidence.
            from .us_official_identity import official_identity_rows

            async def legacy():
                try:
                    async with asyncio.timeout(18):
                        directory, issuers = await asyncio.gather(us_directory(client, cache, today), sec_directory(client, cache, today))
                        return us_rows(directory, issuers, today)
                except (httpx.HTTPError, RedisError, OSError, ValueError, TimeoutError, RuntimeError):
                    logger.warning("Legacy US identity directory unavailable", exc_info=True)
                    return []

            listings, official = await asyncio.gather(legacy(), official_identity_rows(client, cache, now, requested_symbols))
            # Do not override legacy or configured identities, and do not
            # introduce a second security for an already observed ticker.
            observed_symbols = {us_ticker(row["symbol"]) for row in listings}
            listings.extend(row for row in official if us_ticker(row["symbol"]) not in observed_symbols)
    except (httpx.HTTPError, RedisError, OSError, ValueError, TimeoutError, RuntimeError):
        logger.warning("CSV US instrument directories unavailable", exc_info=True)
        listings = []
    if listings:
        for row in listings:
            key = row["identity"]["instrument"]
            if key in by_key:
                # Do not credit an official source for an owner-confirmed ID
                # that differs from the source's security ID.
                row = {**row, "identity": by_key[key]["identity"],
                       "directory": by_key[key]["directory"]}
                row.pop("identity_proof", None)
            by_key[key] = row
    else:
        warnings.append("The wider US listing directories are unavailable. Reapply the mapping to retry verification.")
    return list(by_key.values()), warnings


def requested_csv_symbols(columns, rows):
    """Exact supplied US symbols only; company-name guesses never trigger a source call."""
    indexes = [column["index"] for column in columns if column["kind"] == "identity" and column["field"] == "symbol"]
    result = set()
    for _, cells in rows:
        for idx in indexes:
            if idx >= len(cells):
                continue
            symbol = str(cells[idx]).strip().upper().split(":")[-1]
            if re.fullmatch(r"[A-Z0-9]{1,24}", symbol):
                result.add(symbol)
    return result


def identity_key(row):
    return row.get("isin") or row["identity"]["instrument"]


def venue_for(value, market):
    return VENUES[market].get(label(value).upper())


def company_key(value, market):
    if market == "india":
        return issuer_name(value)
    return re.sub(r"\s+(?:(?:common stock|incorporated|inc|corporation|corp|plc|co|ltd)\s*)+$", "", label(value))


class ListingIndex:
    def __init__(self, listings, market):
        self.market = market
        self.listings = {(row["exchange"], row["symbol"]): row for row in listings}
        self.symbols = defaultdict(set)
        self.names = defaultdict(set)
        self.ids = defaultdict(set)
        for key, row in self.listings.items():
            exchange, ticker = key
            self.symbols[self.ticker(ticker)].add(key)
            if row.get("exchange_token"):
                self.symbols[row["exchange_token"]].add(key)
            for name in (label(row["name"]), company_key(row["name"], market)):
                if name:
                    self.names[name].add(key)
            self.ids[identity_key(row)].add(key)

    def ticker(self, value):
        return us_ticker(value) if self.market == "us" else value.upper().removesuffix(".NS").removesuffix(".BO")

    def resolve(self, values):
        clean = {key: value.strip() for key, value in values.items() if value.strip().casefold() not in MISSING}
        exchange = venue_for(clean.get("exchange", ""), self.market)
        if clean.get("exchange") and not exchange:
            return None, None, "The stated exchange is outside this market or is unsupported."
        hints = [(field, clean[field]) for field in ("symbol", "nse", "bse", "isin") if field in clean]
        if not hints and not clean.get("name"):
            return None, None, "No stock identifier was mapped or supplied."
        candidates = []
        listing_hints = []
        for field, value in hints:
            venue = field.upper() if field in ("nse", "bse") else exchange
            prefix, sep, ticker = value.upper().partition(":")
            if sep:
                identified = venue_for(prefix, self.market)
                if not identified or venue and venue != identified:
                    return None, None, "The ticker and exchange do not agree for this market."
                venue, value = identified, ticker
            if self.market == "india" and field != "isin":
                suffix_venue = "NSE" if value.upper().endswith(".NS") else "BSE" if value.upper().endswith(".BO") else None
                if suffix_venue and venue and suffix_venue != venue:
                    return None, None, "The ticker suffix and exchange do not agree."
                venue = venue or suffix_venue
                if venue == "BSE" and re.fullmatch(r"\d+\.0+", value):
                    value = value.split(".", 1)[0]
            matches = self.ids.get(value.upper(), set()) if field == "isin" else self.symbols.get(self.ticker(value), set())
            if venue:
                matches = {key for key in matches if key[0] == venue}
            if not matches:
                return None, None, "A supplied stock identifier could not be verified in this market."
            candidates.append(matches)
            if field != "isin":
                listing_hints.append(matches)
        name = clean.get("name", "")
        named = self.names.get(label(name)) or self.names.get(company_key(name, self.market)) or set()
        if exchange:
            named = {key for key in named if key[0] == exchange}
        if named:
            candidates.append(named)
        if not candidates:
            return None, None, "No exact company-name match was found. Supply a ticker or ISIN if available."
        identities = set.intersection(*({identity_key(self.listings[key]) for key in group} for group in candidates))
        if len(identities) != 1:
            return None, None, "Stock identifiers disagree or match multiple securities. Check the ticker, exchange or company name."
        identity = identities.pop()
        listings = self.ids[identity]
        # Name and ISIN verify the issuer. They can match both venues and must
        # not erase the venue stated by a ticker or exchange code in the CSV.
        matching = set.union(*(listing_hints or candidates)) & listings
        reported = next(iter(matching)) if len(matching) == 1 else None
        # Equal ISIN verifies the venue relationship. Only one NSE listing can be preferred.
        nse = sorted(key for key in listings if key[0] == "NSE")
        if len(nse) == 1:
            return self.listings[nse[0]], (self.listings[reported] if reported else None), None
        if len(matching) == 1:
            return self.listings[reported], self.listings[reported], None
        return None, None, "The security has multiple listings. Supply its exchange and ticker."
