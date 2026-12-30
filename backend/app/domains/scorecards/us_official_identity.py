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
from .us_sec_cover_identity import fetch_cover, valid_cover
from .us_rule_directory import (
    MAX_AGE_DAYS, MIN_ROWS, MIN_MATCHED, OTHERLISTED, OTHERLISTED_FIELDS,
    canonical, digest, parse_official_american, parse_sec, snapshot_payload,
)

LOG = logging.getLogger(__name__)
CACHE = "screeners:us:official-identity:v2"
MAX_COVER_TARGETS = 4
MAX_COVER_LOOKUPS = 64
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
        candidate = (venue in VENUES and SIMPLE.fullmatch(symbol) and keys == {symbol}
                     and test == etf == "N" and not non_equity
                     and common_equity({"name": name}, require_cap=False))
        rows.append((keys, venue, symbol, name, bool(candidate), bool(candidate and COMMON.search(name))))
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
    rows, pending = [], []
    for aliases, venue, symbol, name, candidate, qualified in first + second:
        if not candidate or any(len(by_symbol[alias]) != 1 for alias in aliases):
            continue
        key = f"{venue}:{symbol}"
        cik = issuers.get(key)
        if not cik or any(f"{other_venue}:{symbol}" in issuers for other_venue in VENUES if other_venue != venue):
            continue
        (rows if qualified else pending).append({"exchange": venue, "symbol": symbol, "name": name, "directory": SOURCE,
                     "identity": {"instrument": key, "symbol": symbol, "listing_mic": VENUES[venue],
                                  "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol}})
    counts = Counter(r["exchange"] for r in rows)
    if any(counts[v] < MIN_MATCHED[v] for v in VENUES):
        raise ValueError("Insufficient official identity intersection")
    return {"observed_at": observed.isoformat(), "files": [nr, other_receipt],
            "sec_sha256": digest(sec), "counts": dict(counts), "rows": rows, "pending": pending}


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
    for row, qualified in [(r, True) for r in rows] + [(r, False) for r in payload["pending"]]:
        venue, symbol, identity = row["exchange"], row["symbol"], row["identity"]
        if (venue not in VENUES or not SIMPLE.fullmatch(symbol) or symbol in symbols
                or row["directory"] != SOURCE or bool(COMMON.search(row["name"])) != qualified
                or not common_equity(row, require_cap=False)
                or identity != {"instrument": f"{venue}:{symbol}", "symbol": symbol,
                                "listing_mic": VENUES[venue], "security_id": identity.get("security_id"),
                                "share_class": symbol}
                or not re.fullmatch(r"SEC:[1-9][0-9]*:" + symbol, identity.get("security_id", ""))):
            raise ValueError("Invalid official identity cache row")
        symbols.add(symbol)
        if qualified:
            counts[venue] += 1
            verified.append({**row, "identity_proof": receipt})
    if dict(counts) != payload["counts"] or any(counts[v] < MIN_MATCHED[v] for v in VENUES):
        raise ValueError("Incomplete official identity cache")
    return verified


async def supplement_requested(client, cache, payload, rows, now, requested):
    """Only exact requested candidates; never harvest the entire generic roster."""
    if not requested:
        return rows
    order = list(dict.fromkeys(sorted(requested) if isinstance(requested, (set, frozenset)) else requested))
    priority = {symbol: i for i, symbol in enumerate(order)}
    candidates = sorted((r for r in payload["pending"] if r["symbol"] in priority),
                        key=lambda r: priority[r["symbol"]])[:MAX_COVER_LOOKUPS]
    if not candidates:
        return rows
    receipt = rows[0]["identity_proof"]

    def key_for(row):
        return CACHE + ":cover:" + digest(row["identity"])

    def enriched(row, proof):
        return {**row, "identity_proof": {**receipt, "filing_cover": proof}}

    async def cached(row):
        key = key_for(row)
        try:
            proof = valid_cover(snapshot_payload(await cache.get(key)), row, now)
            return enriched(row, proof), False
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return None, not bool(await cache.get(key + ":attempt"))

    # Cached receipts do not consume the external request budget. Prioritize
    # holdings and let future calls progress past already verified/cooled rows.
    try:
        states = await asyncio.gather(*(cached(row) for row in candidates))
    except (RedisError, OSError, TimeoutError):
        LOG.warning("SEC filing-cover cache lookup failed", exc_info=True)
        return rows
    rows = rows + [row for row, _ in states if row is not None]
    targets = [row for row, (_, available) in zip(candidates, states) if available][:MAX_COVER_TARGETS]
    if not targets:
        return rows

    async def one(row):
        key = key_for(row)
        try:
            if not await cache.set(key + ":attempt", "1", nx=True, ex=120):
                return None
            async with asyncio.timeout(8):
                proof = valid_cover(await fetch_cover(client, cache, row, now), row, now)
            await cache.set(key, canonical({"payload": proof, "sha256": digest(proof)}), ex=86400)
            return enriched(row, proof)
        except (httpx.HTTPError, RedisError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, TimeoutError, RuntimeError):
            LOG.warning("SEC filing cover could not verify requested exact listing %s", row["symbol"], exc_info=True)
            return None
    tasks = [asyncio.create_task(one(row)) for row in targets]
    try:
        done, _ = await asyncio.wait(tasks, timeout=8)
        return rows + [task.result() for task in tasks if task in done and task.result() is not None]
    finally:
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def official_identity_rows(client, cache, now, requested=()):
    """Bounded fleet-shared reference snapshot, distinct from the rule cache."""
    if now.astimezone(NEW_YORK).date() != datetime.now(timezone.utc).astimezone(NEW_YORK).date():
        return []
    earliest = completed_sessions(now, 1)[0][-1]
    async def read():
        try:
            payload = snapshot_payload(await cache.get(CACHE))
            return payload, validated(payload, now, earliest)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return None

    try:
        saved = await read()
        if not saved:
            async with cache.lock(CACHE + ":lock", timeout=24, blocking_timeout=2):
                saved = await read()
                if not saved:
                    if not await cache.set(CACHE + ":attempt", "1", nx=True, ex=60):
                        return []
                    async with asyncio.timeout(9):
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
                    saved = payload, rows
        payload, rows = saved
        return await supplement_requested(client, cache, payload, rows, datetime.now(timezone.utc), requested)
    except (httpx.HTTPError, RedisError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, TimeoutError, RuntimeError):
        LOG.warning("Official identity-only directory unavailable; no identity evidence admitted", exc_info=True)
        return []

async def _read_held_identity_rows(cache, as_of, requested, *, observed_after=None):
    """Use only cached identity and filing receipts knowable at the given time."""
    try:
        payload = snapshot_payload(await cache.get(CACHE))
        earliest = completed_sessions(as_of, 1)[0][-1]
        rows = validated(payload, as_of, earliest)
        observed = datetime.fromisoformat(payload["observed_at"])
        if observed_after is not None and observed < observed_after:
            return []
        receipt = rows[0]["identity_proof"]
        rows = [row for row in rows if row["symbol"] in requested]
        for row in payload["pending"]:
            if row["symbol"] not in requested:
                continue
            try:
                proof = valid_cover(snapshot_payload(await cache.get(CACHE + ":cover:" + digest(row["identity"]))), row, as_of)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                continue
            # Its independently validated filing may predate the replay; the
            # enclosing exchange-directory observation is the new receipt.
            rows.append({**row, "identity_proof": {**receipt, "filing_cover": proof}})
        return rows
    except (RedisError, OSError, TimeoutError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        LOG.warning("Saved US holding identity evidence unavailable", exc_info=True)
        return []


async def read_retrospective_identity_rows(cache, now, completed_at, requested):
    """Read separate post-run identity evidence for an analysis-only replay."""
    if (not requested or completed_at is None or completed_at.tzinfo is None
            or not 0 <= (now - completed_at).total_seconds() <= 86400):
        return []
    return await _read_held_identity_rows(cache, now, requested, observed_after=completed_at)


async def pre_run_identity_rows(now, captured_at, completed_at, requested):
    """Read official identity evidence already known at the exact Stage 1 capture."""
    from app.domains.zerodha.upstox_quote_guard import redis_client

    if (not requested or captured_at is None or captured_at.tzinfo is None
            or not captured_at <= completed_at <= now or (now - completed_at).total_seconds() > 86400):
        return []
    try:
        async with asyncio.timeout(5), redis_client() as cache:
            return await _read_held_identity_rows(cache, captured_at, requested)
    except (RedisError, OSError, TimeoutError):
        LOG.warning("Pre-run US holding identity cache could not be read", exc_info=True)
        return []


async def retrospective_identity_rows(now, completed_at, requested):
    from app.domains.zerodha.upstox_quote_guard import redis_client

    try:
        async with asyncio.timeout(5), redis_client() as cache:
            return await read_retrospective_identity_rows(cache, now, completed_at, requested)
    except (RedisError, OSError, TimeoutError):
        LOG.warning("Saved retrospective US identity cache could not be read", exc_info=True)
        return []
