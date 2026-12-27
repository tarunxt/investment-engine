"""Identity-only official Nasdaq Trader + SEC reference evidence.

This is not a US rule-screening universe and never supplies market cap, a
price, ranking eligibility, an executable order or a historical correction.
"""
import asyncio
import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

import httpx
from redis.exceptions import RedisError

from app.domains.dashboard.distribution_reference import us_ticker
from app.domains.dashboard.distribution_us import common_equity, sec_download
from .research import NEW_YORK, SEC_NAMES, download
from .us_market_sessions import completed_sessions
from .us_rule_directory import (
    MAX_AGE_DAYS, MIN_ROWS, MIN_MATCHED, OTHERLISTED, OTHERLISTED_FIELDS,
    canonical, digest, parse_official_american, parse_sec, snapshot_payload,
)

LOG = logging.getLogger(__name__)
CACHE = "screeners:us:official-identity:v1"
NASDAQLISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
NASDAQ_FIELDS = ("Symbol", "Security Name", "Market Category", "Test Issue",
                 "Financial Status", "Round Lot Size", "ETF", "NextShares")
SOURCE = "Nasdaq and SEC equity directories"
VENUES = {"NASDAQ": "XNAS", "NYSE": "XNYS", "NYSEAMERICAN": "XASE"}
# The fallback is deliberately conservative: explicit common/ordinary share
# wording plus the existing security-type exclusions, not issuer-name guessing.
COMMON = re.compile(r"\b(?:common (?:stock|shares?)|ordinary shares?|capital stock)\b", re.I)
SIMPLE = re.compile(r"[A-Z0-9]{1,24}")
SYMBOL = re.compile(r"[A-Z0-9./^$ -]{1,32}")
HEX = re.compile(r"[0-9a-f]{64}")


def parse_file(raw, url, observed, earliest):
    fields = NASDAQ_FIELDS if url == NASDAQLISTED else OTHERLISTED_FIELDS
    lines = raw.decode("utf-8-sig").splitlines()
    if len(lines) < 3 or tuple(lines[0].split("|")) != fields:
        raise ValueError("Unexpected official identity directory header")
    trailer = lines[-1].split("|")
    if (len(trailer) not in {len(fields) - 1, len(fields)} or any(trailer[1:])
            or not trailer[0].startswith("File Creation Time: ")):
        raise ValueError("Missing official identity directory trailer")
    created = datetime.strptime(trailer[0].removeprefix("File Creation Time: "), "%m%d%Y%H:%M")
    local = observed.astimezone(NEW_YORK)
    if (created > local.replace(tzinfo=None) or not earliest <= created.date() <= local.date()
            or (local.date() - created.date()).days > MAX_AGE_DAYS):
        raise ValueError("Stale or future official identity directory")
    rows = []
    counts = Counter()
    for line in lines[1:-1]:
        parts = line.split("|")
        if len(parts) != len(fields):
            raise ValueError("Malformed official identity directory row")
        if url == NASDAQLISTED:
            symbol, name, market, test, status, lot, etf, nextshares = parts
            venue, aliases = "NASDAQ", [symbol]
            if nextshares not in {"Y", "N"} or (market not in {"Q", "G", "S"} and test != "Y"):
                raise ValueError("Unexpected Nasdaq listed security flags")
            non_equity = nextshares == "Y"
        else:
            symbol, name, exchange, cqs, etf, lot, test, nasdaq = parts
            venue, aliases = {"N": "NYSE", "A": "NYSEAMERICAN"}.get(exchange), [symbol, cqs, nasdaq]
            if not exchange:
                raise ValueError("Missing exchange code")
            non_equity = False
        if not symbol or not name or test not in {"Y", "N"} or etf not in {"Y", "N"}:
            raise ValueError("Malformed official identity directory row")
        counts[venue] += 1
        # Include every alias in collision detection, even excluded securities.
        keys = {us_ticker(alias) for alias in aliases if SYMBOL.fullmatch(alias)}
        qualified = (venue in VENUES and SIMPLE.fullmatch(symbol) and keys == {symbol}
                     and test == etf == "N" and not non_equity and COMMON.search(name)
                     and common_equity({"name": name}, require_cap=False))
        rows.append((keys, venue, symbol, name, bool(qualified)))
    expected = {"NASDAQ"} if url == NASDAQLISTED else {"NYSE", "NYSEAMERICAN"}
    if any(counts[v] < MIN_ROWS[v] for v in expected):
        raise ValueError("Incomplete official identity directory")
    receipt = {"url": url, "sha256": hashlib.sha256(raw).hexdigest(),
               "created_at_et": created.isoformat(), "raw_rows": len(rows)}
    return rows, receipt


def build_snapshot(nasdaq, other, sec, observed, earliest):
    first, nr = parse_file(nasdaq, NASDAQLISTED, observed, earliest)
    second, other_receipt = parse_file(other, OTHERLISTED, observed, earliest)
    if nr["created_at_et"][:10] != other_receipt["created_at_et"][:10]:
        raise ValueError("Incoherent official exchange directory dates")
    american, _ = parse_official_american(other, observed, earliest)
    issuers = parse_sec(sec, official_american=american)
    by_symbol = defaultdict(list)
    for row in first + second:
        for alias in row[0]:
            by_symbol[alias].append(row)
    rows = []
    for aliases, venue, symbol, name, qualified in first + second:
        if not qualified or any(len(by_symbol[alias]) != 1 for alias in aliases):
            continue
        key = f"{venue}:{symbol}"
        cik = issuers.get(key)
        if not cik or any(f"{other_venue}:{symbol}" in issuers for other_venue in VENUES if other_venue != venue):
            continue
        rows.append({"exchange": venue, "symbol": symbol, "name": name, "directory": SOURCE,
                     "identity": {"instrument": key, "symbol": symbol, "listing_mic": VENUES[venue],
                                  "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol}})
    counts = Counter(r["exchange"] for r in rows)
    if any(counts[v] < MIN_MATCHED[v] for v in VENUES):
        raise ValueError("Insufficient official identity intersection")
    return {"observed_at": observed.isoformat(), "files": [nr, other_receipt],
            "sec_sha256": digest(sec), "counts": dict(counts), "rows": rows}


def validated(payload, now, earliest):
    seen = datetime.fromisoformat(payload["observed_at"])
    local = now.astimezone(NEW_YORK)
    if (seen.tzinfo is None or seen > now or seen.astimezone(NEW_YORK).date() < earliest
            or (local.date() - seen.astimezone(NEW_YORK).date()).days > MAX_AGE_DAYS):
        raise ValueError("Stale or future identity cache")
    files = payload["files"]
    if {r["url"] for r in files} != {NASDAQLISTED, OTHERLISTED} or len(files) != 2:
        raise ValueError("Missing official identity file receipt")
    for r in files:
        stamp = datetime.fromisoformat(r["created_at_et"])
        if (stamp.tzinfo is not None or not earliest <= stamp.date() <= local.date()
                or stamp > seen.astimezone(NEW_YORK).replace(tzinfo=None)
                or not HEX.fullmatch(r["sha256"]) or type(r["raw_rows"]) is not int or r["raw_rows"] < 50):
            raise ValueError("Invalid official identity file receipt")
    if (files[0]["created_at_et"][:10] != files[1]["created_at_et"][:10]
            or not HEX.fullmatch(payload["sec_sha256"])):
        raise ValueError("Invalid official identity evidence")
    rows = payload["rows"]
    counts = Counter()
    symbols = set()
    receipt = {"observed_at": payload["observed_at"], "files": files,
               "sec_sha256": payload["sec_sha256"], "snapshot_sha256": digest(payload)}
    verified = []
    for row in rows:
        venue, symbol, identity = row["exchange"], row["symbol"], row["identity"]
        if (venue not in VENUES or not SIMPLE.fullmatch(symbol) or symbol in symbols
                or row["directory"] != SOURCE or not COMMON.search(row["name"])
                or not common_equity(row, require_cap=False)
                or identity != {"instrument": f"{venue}:{symbol}", "symbol": symbol,
                                "listing_mic": VENUES[venue], "security_id": identity.get("security_id"),
                                "share_class": symbol}
                or not re.fullmatch(r"SEC:[1-9][0-9]*:" + symbol, identity.get("security_id", ""))):
            raise ValueError("Invalid official identity cache row")
        symbols.add(symbol)
        counts[venue] += 1
        verified.append({**row, "identity_proof": receipt})
    if dict(counts) != payload["counts"] or any(counts[v] < MIN_MATCHED[v] for v in VENUES):
        raise ValueError("Incomplete official identity cache")
    return verified


async def official_identity_rows(client, cache, now):
    """Bounded fleet-shared reference snapshot, distinct from the rule cache."""
    if now.astimezone(NEW_YORK).date() != datetime.now(timezone.utc).astimezone(NEW_YORK).date():
        return []  # This current reference path cannot backdate a historical capture.
    earliest = completed_sessions(now, 1)[0][-1]
    async def read():
        try:
            return validated(snapshot_payload(await cache.get(CACHE)), now, earliest)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return None

    try:
        if rows := await read():
            return rows
        async with cache.lock(CACHE + ":lock", timeout=24, blocking_timeout=2):
            if rows := await read():
                return rows
            if not await cache.set(CACHE + ":attempt", "1", nx=True, ex=60):
                return []
            async with asyncio.timeout(9):
                # Plain text is required by these official exchange files.
                headers = {"Accept": "text/plain, */*;q=0.1"}
                responses = await asyncio.gather(
                    download(client, NASDAQLISTED, 2_500_000, headers=headers, timeout=7),
                    download(client, OTHERLISTED, 2_500_000, headers=headers, timeout=7),
                    sec_download(client, cache, SEC_NAMES, 4_000_000),
                    return_exceptions=True,
                )
                if any(isinstance(r, BaseException) for r in responses):
                    raise ValueError("One or more official identity sources unavailable")
                nasdaq, other, sec = responses
            seen = datetime.now(timezone.utc)
            payload = build_snapshot(nasdaq, other, sec, seen, earliest)
            rows = validated(payload, seen, earliest)
            await cache.set(CACHE, canonical({"payload": payload, "sha256": digest(payload)}), ex=4 * 86400)
            LOG.info("Official identity-only snapshot verified: counts=%s sha256=%s", payload["counts"], digest(payload))
            return rows
    except (httpx.HTTPError, RedisError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, TimeoutError, RuntimeError):
        LOG.warning("Official identity-only directory unavailable; no identity evidence admitted", exc_info=True)
        return []
