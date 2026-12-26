"""Bounded, request-scoped public primary evidence. No model or broker calls.

Only fixed official endpoints are requested, using verified public identifiers.
An index receipt is not an assertion that all risks have been investigated.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from .native_threat_evidence import LOOKBACK, PRIMARY, host_group

INDIA = ZoneInfo("Asia/Kolkata")
NSE = "https://www.nseindia.com/api/corporate-announcements"
BSE = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
SEC = "https://data.sec.gov/submissions/"
SEC_DIRECTORY = "https://www.sec.gov/files/company_tickers_exchange.json"
MAX_RECORDS = 30
MAX_BYTES = 2_000_000


def stamp(value, *, indian=False):
    # Dates without a published time are never promoted to midnight/end of day.
    if not isinstance(value, str) or not re.search(r"\d{2}:\d{2}:\d{2}", value):
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        if not indian:
            return None
        try:
            result = datetime.strptime(value, "%d-%b-%Y %H:%M:%S")
        except ValueError:
            return None
    if result.tzinfo is None:
        if not indian:
            return None
        result = result.replace(tzinfo=INDIA)
    return result


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def record(row, url, at, checked, fact, *, channel):
    return {"listing": row["listing"], "identity": row["identity"], "source_url": url,
            "published_at": at.isoformat(), "received_at": checked.isoformat(),
            "reason": fact[:600], "channel": channel, "critical_eligible": False}


def index_result(row, channel, url, checked, cutoff, records, *, complete, reason, fingerprint=None):
    return {"listing": row["listing"], "identity": row["identity"], "channel": channel,
            "source_url": url, "checked_at": checked.isoformat(),
            "window_start": (cutoff - LOOKBACK).isoformat(), "window_end": cutoff.isoformat(),
            "complete": complete, "reason": reason, "response_sha256": fingerprint, "records": records}


def sec_index(row, payload, cik, checked, cutoff):
    url = f"{SEC}CIK{cik:010}.json"
    if int(payload.get("cik") or 0) != cik:
        raise ValueError("SEC issuer index identity mismatch")
    # Match listing venue and symbol together. Never use issuer CIK alone to
    # establish the class of a cross-listed stock.
    venue, symbol = row["listing"].split(":", 1)
    labels = {"NASDAQ": "nasdaq", "NYSE": "nyse", "NYSEAMERICAN": "nyse american", "NYSEARCA": "nyse arca"}
    tickers, exchanges = payload.get("tickers", []), payload.get("exchanges", [])
    if len(tickers) != len(exchanges) or (symbol, labels.get(venue)) not in {
            (str(t).upper(), str(e).lower()) for t, e in zip(tickers, exchanges)}:
        raise ValueError("SEC listing venue or share-class mismatch")
    filings = payload["filings"]["recent"]
    columns = [filings[k] for k in ("acceptanceDateTime", "form", "accessionNumber", "primaryDocument")]
    if len({len(c) for c in columns}) != 1 or not columns[0]:
        raise ValueError("SEC filing index is incomplete")
    records, times, invalid = [], [], False
    for raw, form, accession, doc in zip(*columns):
        at = stamp(raw)
        if not at:
            invalid = True
            continue
        times.append(at)
        if not cutoff - LOOKBACK <= at <= cutoff:
            continue
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession or "") or not re.fullmatch(r"[\w.-]+\.html?", doc or ""):
            invalid = True
            continue
        link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{doc}"
        records.append(record(row, link, at, checked, f"SEC filing accepted: form {form}, accession {accession}.", channel="SEC EDGAR"))
    # Recent submissions can roll off into older files. Require an observed
    # lower boundary, not merely a successful HTTP response.
    complete = bool(times) and min(times) <= cutoff - LOOKBACK and not invalid and len(records) <= MAX_RECORDS
    return index_result(row, "SEC EDGAR", url, checked, cutoff, records[:MAX_RECORDS], complete=complete,
                        reason="Full requested issuer filing index" if complete else "Index boundary, timestamp or record limit incomplete") | {"sec_cik": cik}


def india_index(row, payload, channel, symbol, url, checked, cutoff):
    if channel == "NSE":
        if not isinstance(payload, list):
            raise ValueError("NSE announcement response schema mismatch")
        rows, count_known = payload, len(payload) < 100
    else:
        if not isinstance(payload, dict) or not isinstance(payload.get("Table"), list):
            raise ValueError("BSE announcement response schema mismatch")
        rows = payload["Table"]
        totals = payload.get("Table2") or []
        count_known = (isinstance(totals, list) and len(totals) == 1 and
                       str(totals[0].get("ROWCNT", "")).isdigit() and int(totals[0]["ROWCNT"]) == len(rows))
    records, context, invalid = [], [], False
    for item in rows:
        if not isinstance(item, dict):
            invalid = True
            continue
        if channel == "NSE":
            if item.get("symbol") != symbol or (item.get("isin") and item["isin"] != row["identity"]):
                invalid = True
                continue
            at, link = stamp(item.get("exchdisstime") or item.get("an_dt"), indian=True), item.get("attchmntFile")
            fact = item.get("desc") or item.get("attchmntText")
        else:
            if str(item.get("SCRIP_CD")) != symbol:
                invalid = True
                continue
            at = stamp(item.get("DissemDT"), indian=True)
            name = str(item.get("ATTACHMENTNAME") or "")
            folder = "AttachHis" if str(item.get("OLD")) == "1" else "AttachLive"
            link = f"https://www.bseindia.com/xml-data/corpfiling/{folder}/{name}" if re.fullmatch(r"[A-Za-z0-9_.-]+\.pdf", name, re.I) else None
            fact = item.get("NEWSSUB") or item.get("HEADLINE")
        if not at:
            invalid = True
            continue
        if not isinstance(link, str) or host_group(link, "india") not in PRIMARY["india"] or not isinstance(fact, str) or not fact.strip():
            invalid = True
            continue
        item_record = record(row, link, at, checked, fact, channel=channel)
        if cutoff - LOOKBACK <= at <= cutoff:
            records.append(item_record)
        else:
            if at <= cutoff:
                context.append({**item_record, "exclusion": "Before frozen assessment window; context only"})
            # Future material is not passed into a historical analysis.
    complete = count_known and not invalid and len(records) <= MAX_RECORDS and len({row["source_url"] for row in records}) == len(records)
    return index_result(row, channel, url, checked, cutoff, records[:MAX_RECORDS], complete=complete,
                        reason="Date-filtered issuer announcement index" if complete else "Index pagination, timestamp or record limit incomplete") | {"context_records": context[:MAX_RECORDS]}


async def get_bytes(client, url):
    headers = {"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com"} if url.startswith("https://api.bseindia.com/") else {}
    async with client.stream("GET", url, headers=headers) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > MAX_BYTES:
                raise ValueError("Primary index response limit")
            data.extend(chunk)
    return bytes(data)


async def get_index(client, url):
    data = await get_bytes(client, url)
    return json.loads(data), sha256(data).hexdigest()


async def collect(market, rows, cutoff):
    """Collect fixed official indices, preserve gaps and verified publication metadata.

    The caller provides rows from the server-owned immutable roster. New index
    observations never authorize a deterministic critical alert by themselves.
    """
    from app.domains.scorecards.market_archive import identity_matches
    from app.domains.zerodha.upstox_quotes import technical_instruments
    headers = {"User-Agent": "Cred-X Market Research (https://cred-x.in)"}
    if market == "india":
        headers["Referer"] = "https://www.nseindia.com/"
    result = {}
    # A small bounded batch allows the native task to checkpoint before scoring.
    async with httpx.AsyncClient(timeout=5, headers=headers, follow_redirects=False) as client:
        master, sec_directory = {}, {}
        if market == "india":
            try:
                async with asyncio.timeout(8):
                    master = await technical_instruments(client)
            except (httpx.HTTPError, OSError, ValueError, RuntimeError, TimeoutError):
                pass
        else:
            try:
                directory, _ = await get_index(client, SEC_DIRECTORY)
                fields = directory["fields"]
                positions = [fields.index(field) for field in ("cik", "ticker", "exchange")]
                for item in directory["data"]:
                    cik, ticker, exchange = (item[i] for i in positions)
                    key = (str(ticker).upper(), str(exchange).lower())
                    sec_directory.setdefault(key, set()).add(int(cik))
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError):
                pass
        gate = asyncio.Semaphore(4)

        async def one(row):
            listings = []
            if not identity_matches(market, row["listing"], row["identity"]):
                return {"indices": [], "gap": "Exact listing identity unavailable."}
            if market == "us":
                security, _, _ = json.loads(row["identity"][3:]) if row["identity"].startswith("us:") else ("", "", "")
                symbol = row["listing"].split(":", 1)[1]
                match = re.fullmatch(r"SEC:(\d+):" + re.escape(symbol), security)
                labels = {"NASDAQ": "nasdaq", "NYSE": "nyse", "NYSEAMERICAN": "nyse american", "NYSEARCA": "nyse arca"}
                venue = row["listing"].split(":", 1)[0]
                candidates = sec_directory.get((symbol, labels.get(venue)), set())
                if match and (not candidates or candidates == {int(match[1])}):
                    cik = int(match[1])
                elif not match and len(candidates) == 1:
                    cik = next(iter(candidates))
                else:
                    cik = None
                if cik:
                    listings.append(("SEC EDGAR", f"{SEC}CIK{cik:010}.json", cik))
            else:
                if master.get(row["listing"], {}).get("isin") != row["identity"]:
                    return {"indices": [], "gap": "Current exchange directory did not verify the frozen listing/ISIN."}
                start = (cutoff - LOOKBACK - timedelta(days=1)).astimezone(INDIA)
                end = cutoff.astimezone(INDIA)
                for channel in ("NSE", "BSE"):
                    peers = [(key, m) for key, m in master.items() if key.startswith(channel + ":") and m.get("isin") == row["identity"]]
                    if len(peers) != 1:
                        continue
                    key, info = peers[0]
                    symbol = key.split(":", 1)[1] if channel == "NSE" else str(info.get("exchange_token") or "")
                    if channel == "NSE":
                        params = {"index": "equities", "symbol": symbol,
                                  "from_date": start.strftime("%d-%m-%Y"), "to_date": end.strftime("%d-%m-%Y")}
                        url = NSE + "?" + urlencode(params)
                    elif re.fullmatch(r"\d{6}", symbol):
                        params = {"pageno": 1, "strCat": -1, "subcategory": -1, "strSearch": "P", "strType": "C",
                                  "strScrip": symbol, "strPrevDate": start.strftime("%Y%m%d"), "strToDate": end.strftime("%Y%m%d")}
                        url = BSE + "?" + urlencode(params)
                    else:
                        continue
                    listings.append((channel, url, symbol))

            async def read(channel, url, identifier):
                async with gate:
                    try:
                        payload, fingerprint = await get_index(client, url)
                        checked = datetime.now(UTC)
                        receipt = sec_index(row, payload, identifier, checked, cutoff) if market == "us" else india_index(
                            row, payload, channel, identifier, url, checked, cutoff)
                        receipt["response_sha256"] = fingerprint
                        # Bound document reads. An incomplete publication index or
                        # unreadable attachment must not masquerade as full review.
                        for item in receipt["records"][:3]:
                            try:
                                raw = await get_bytes(client, item["source_url"])
                                if market == "us":
                                    from app.domains.scorecards.us_market import filing_excerpt
                                    excerpt = await asyncio.to_thread(filing_excerpt, raw)
                                else:
                                    from app.domains.scorecards.threat_sources import document_passages
                                    extracted = await asyncio.to_thread(document_passages, raw, item["reason"])
                                    excerpt = extracted.get("excerpt")
                                if isinstance(excerpt, str) and excerpt.strip():
                                    item["excerpt"] = excerpt[:1500]
                                    item["document_sha256"] = sha256(raw).hexdigest()
                                    item["document_checked_at"] = datetime.now(UTC).isoformat()
                            except (httpx.HTTPError, OSError, ValueError, TypeError, RuntimeError):
                                pass
                        receipt["documents_complete"] = all(item.get("document_sha256") for item in receipt["records"])
                        return receipt
                    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError):
                        return index_result(row, channel, url, datetime.now(UTC), cutoff, [], complete=False,
                                            reason="Primary index unavailable or failed schema/identity verification")
            indices = await asyncio.gather(*(read(*item) for item in listings))
            return {"indices": indices, "gap": None if indices else "Exact official issuer query identity unavailable."}

        async def store(row):
            try:
                async with asyncio.timeout(45):
                    result[row["row_id"]] = await one(row)
            except TimeoutError:
                result[row["row_id"]] = {"indices": [], "gap": "Bounded primary index request timed out."}
        await asyncio.gather(*(store(row) for row in rows))
    return {key: {**value, "digest": digest(value)} for key, value in result.items()}
