"""Bounded, request-scoped public primary evidence. No model or broker calls.

Only fixed official endpoints are requested, using verified public identifiers.
An index receipt is not an assertion that all risks have been investigated.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import re
from urllib.parse import urlencode, quote, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

from .native_threat_evidence import LOOKBACK, PRIMARY, host_group
from . import native_threat_engine as engine
from copy import deepcopy

INDIA = ZoneInfo("Asia/Kolkata")
NSE = "https://www.nseindia.com/api/corporate-announcements"
BSE = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
SEC = "https://data.sec.gov/submissions/"
SEC_DIRECTORY = "https://www.sec.gov/files/company_tickers_exchange.json"
MAX_RECORDS = 30
# Assessment.sources is bounded to 12 entries. Read up to that real citation
# capacity rather than silently stopping after three official filings.
MAX_DOCUMENTS = 12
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
        # EDGAR Form 144 and ownership forms can use a relative XSL rendering
        # directory and XML primary document. Keep official accession paths
        # exact; reject traversal, URL components, encoding and arbitrary hosts.
        safe_document = (isinstance(doc, str) and len(doc) <= 240 and
                         re.fullmatch(r"(?:[A-Za-z0-9_-]+/)?[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:html?|xml|txt)", doc, re.I))
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession or "") or not safe_document:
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
            at, link = stamp(item.get("exchdisstime"), indian=True), item.get("attchmntFile")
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
        if not isinstance(link, str) or host_group(link, "india") not in PRIMARY["india"] or not isinstance(fact, str) or not fact.strip():
            invalid = True
            continue
        if not at:
            invalid = True
            # Receipt time is not exchange dissemination time. Retain it as
            # explicitly ineligible context, never substitute it for publication.
            receipt = stamp(item.get("an_dt"), indian=True) if channel == "NSE" else None
            if receipt and receipt <= cutoff:
                context.append({**record(row, link, receipt, checked, fact, channel=channel),
                                "published_at": None, "discovery_timestamp": receipt.isoformat(),
                                "exclusion": "Exchange dissemination time unavailable; receipt time is not publication"})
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


def failure_reason(error):
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return "Request timed out"
    if isinstance(error, httpx.HTTPError):
        return f"Transport failure ({type(error).__name__})"
    return f"Response schema, identity or size validation failed ({type(error).__name__})"


# Exact identity registry, not a search result or user-supplied network URL.
# Additional issuer archives require separately verified identity, domain and
# parser. An issuer calendar date cannot prove exchange dissemination time.
BPCL_ARCHIVE = ("https://www.bharatpetroleum.in/bharat-petroleum-for/investors/"
                "disclosure-under-regulation-46-and-62-of-sebi-lodr-regulations/"
                "stock-exchange-filings/corporate-announcement")
# BPCL identifies both listings/ISIN and its own website in the exchange-hosted
# BRSR. The exchange filing also links its corporate announcement archive.
# https://nsearchives.nseindia.com/corporate/BPCL22_03082026194130_stexintimatoinbrsrintimation3826s.pdf
ISSUER_ARCHIVES = {"INE257A01026": "https://www.bhel.com/announcements?page=0",
                   "INE029A01011": BPCL_ARCHIVE}


def bpcl_document_url(href):
    if not isinstance(href, str) or not re.fullmatch(
            r"(?:https://www\.bharatpetroleum\.in)?/images/files/[A-Za-z0-9][A-Za-z0-9_.-]*\.pdf", href, re.I):
        return None
    target = urljoin(BPCL_ARCHIVE, href)
    parsed = urlsplit(target)
    return target if parsed.scheme == "https" and parsed.netloc == "www.bharatpetroleum.in" else None


async def get_document_bytes(client, item):
    """Follow only the observed BPCL same-file case-normalization redirect."""
    original = item["source_url"]
    try:
        return await get_bytes(client, original)
    except httpx.HTTPStatusError as error:
        if (item.get("identity") != "INE029A01011" or item.get("listing") not in {"NSE:BPCL", "BSE:BPCL"}
                or item.get("channel") != "Issuer IR" or item.get("index_url") != BPCL_ARCHIVE
                or error.response.status_code not in {301, 302, 307, 308}
                or bpcl_document_url(original) != original):
            raise
        target = bpcl_document_url(error.response.headers.get("Location"))
        if not target or target == original or urlsplit(target).path.casefold() != urlsplit(original).path.casefold():
            raise
        data = await get_bytes(client, target)
        item["archive_source_url"] = original
        item["source_url"] = target
        return data


def bpcl_context(row, root, url, checked, cutoff):
    """Retain date-labelled issuer documents, not exchange-time evidence."""
    if (row["identity"] != "INE029A01011" or row["listing"] not in {"NSE:BPCL", "BSE:BPCL"}
            or url != BPCL_ARCHIVE):
        return []
    first = (cutoff - LOOKBACK).astimezone(INDIA).date()
    last = cutoff.astimezone(INDIA).date()
    result, seen = [], set()
    for label in root.xpath("//p[contains(concat(' ',normalize-space(@class),' '),' date ')]"):
        raw_date = " ".join(" ".join(label.itertext()).split())
        match = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th) ([A-Za-z]+) (\d{4})", raw_date, re.I)
        if not match:
            continue
        try:
            day = datetime.strptime(" ".join(match.groups()), "%d %B %Y").date()
        except ValueError:
            continue
        if not first - timedelta(days=1) <= day < last:
            continue
        # The observed archive pairs a date element with its immediately
        # following single-link paragraph. Do not guess across intervening
        # elements or assign a date to several unrelated links.
        paragraph = label.getnext()
        if paragraph is None or paragraph.tag != "p" or "date" in paragraph.get("class", "").split():
            continue
        links = paragraph.xpath(".//a[@href]")
        if len(links) != 1:
            continue
        link = links[0]
        href = link.get("href") or ""
        # Validate before URL resolution, including the relative path itself.
        target = bpcl_document_url(href)
        if not target:
            continue
        title = " ".join(" ".join(link.itertext()).split())
        if not title or (target, day) in seen:
            continue
        seen.add((target, day))
        result.append({"listing": row["listing"], "identity": row["identity"], "source_url": target,
                       "index_url": url, "channel": "Issuer IR", "published_at": None,
                       "publication_date": day.isoformat(), "received_at": checked.isoformat(),
                       "reason": title[:600], "critical_eligible": False,
                       "exclusion": ("Before frozen assessment window; issuer publication date only; context only"
                                     if day < first else "Issuer publication date only; precise dissemination time unverified")})
    # A bounded archive may contain thousands of older documents. Preserve
    # distinct date/source records newest first, with no absolute timestamp.
    return sorted(result, key=lambda item: item["publication_date"], reverse=True)[:MAX_DOCUMENTS]


def issuer_context(row, raw, url, checked, cutoff):
    from lxml import html, etree
    if ISSUER_ARCHIVES.get(row["identity"]) != url:
        return []
    try:
        root = html.fromstring(raw)
    except (etree.ParserError, ValueError):
        return []
    if url == BPCL_ARCHIVE:
        return bpcl_context(row, root, url, checked, cutoff)
    if row["listing"] not in {"NSE:BHEL", "BSE:BHEL"}:
        return []
    result = []
    for link in root.xpath("//a[@href]"):
        target = urljoin(url, link.get("href"))
        p = urlsplit(target)
        if p.scheme != "https" or p.netloc != "www.bhel.com" or not re.fullmatch(r"/sites/default/files/[A-Za-z0-9_.%-]+\.pdf", p.path, re.I) or p.query or p.fragment:
            continue
        # A single link and a single published-date marker in the same
        # record. Ambiguous markup fails closed.
        for parent in list(link.iterancestors())[:5]:
            body = " ".join(" ".join(parent.itertext()).split())
            matches = re.findall(r"Published on\s*:\s*(\d{2}-\d{2}-\d{4})", body, re.I)
            if len(matches) != 1 or len(parent.xpath(".//a[contains(translate(@href,'PDF','pdf'),'.pdf')]")) != 1:
                continue
            try:
                day = datetime.strptime(matches[0], "%d-%m-%Y").date()
            except ValueError:
                break
            if (cutoff - LOOKBACK).astimezone(INDIA).date() <= day < cutoff.astimezone(INDIA).date():
                result.append({"listing": row["listing"], "identity": row["identity"],
                               "source_url": target, "index_url": url, "channel": "Issuer IR",
                               "published_at": None, "publication_date": day.isoformat(),
                               "received_at": checked.isoformat(), "reason": " ".join(" ".join(link.itertext()).split())[:600],
                               "critical_eligible": False,
                               "exclusion": "Issuer publication date only; precise dissemination time unverified"})
            break
    return result[:3]


def discovery_context(row, raw, code, url, checked, cutoff):
    from app.domains.scorecards.threat_issuer import indexed_filings
    result = []
    for item in indexed_filings(raw, code, cutoff):
        at = stamp(item["as_of"])
        if not at or at > cutoff:
            continue
        result.append({"listing": row["listing"], "identity": row["identity"],
                       "source_url": item["url"], "index_url": url, "channel": "Secondary BSE discovery",
                       "published_at": None, "discovery_timestamp": at.isoformat(), "received_at": checked.isoformat(),
                       "reason": item["title"], "critical_eligible": False,
                       "exclusion": ("Before frozen assessment window; context only" if at < cutoff - LOOKBACK else
                                     "Third-party discovery time; official BSE dissemination and attachment match unverified")})
    return result


async def get_index(client, url):
    data = await get_bytes(client, url)
    return json.loads(data), sha256(data).hexdigest()


SEC_VENUES = {"nasdaq": ("NASDAQ", "XNAS"), "nyse": ("NYSE", "XNYS"),
              "nyse american": ("NYSEAMERICAN", "XASE"), "nyse arca": ("NYSEARCA", "ARCX")}


def sec_identity_candidates(payload, requested):
    """Only unique exact symbol/venue candidates from the official SEC directory."""
    fields = payload["fields"]
    positions = [fields.index(field) for field in ("cik", "ticker", "exchange")]
    candidates = {}
    for item in payload["data"]:
        cik, symbol, label = (item[i] for i in positions)
        venue = SEC_VENUES.get(str(label).lower())
        if not venue or not str(cik).isdigit() or int(cik) <= 0:
            continue
        symbol = str(symbol).upper()
        if not re.fullmatch(r"[A-Z0-9.\-]{1,24}", symbol):
            continue
        candidates.setdefault(symbol, set()).add((venue[0], venue[1], int(cik)))
    matched = {}
    for venue, symbol in requested:
        choices = {candidate for candidate in candidates.get(symbol, set()) if venue == "US" or venue == candidate[0]}
        if len(choices) == 1:
            choice = next(iter(choices))
            matched[(venue, symbol)] = choice
    return matched


def sec_identity_row(symbol, match, payload, proof):
    venue, mic, cik = match
    labels = {key: value[0] for key, value in SEC_VENUES.items()}
    tickers, exchanges = payload.get("tickers", []), payload.get("exchanges", [])
    if (int(payload.get("cik") or 0) != cik or not tickers or len(tickers) != len(exchanges) or
            (symbol, venue) not in {(str(ticker).upper(), labels.get(str(exchange).lower()))
                                    for ticker, exchange in zip(tickers, exchanges)}):
        return None
    return {"exchange": venue, "symbol": symbol, "name": payload.get("name") or symbol,
            "identity": {"instrument": f"{venue}:{symbol}", "symbol": symbol, "listing_mic": mic,
                         "security_id": f"SEC:{cik}:{symbol}", "share_class": symbol},
            "directory": "SEC exchange directory and exact issuer submissions identity",
            "identity_proof": proof}


async def sec_identity_rows(requested, *, diagnostics=None):
    """Native periodic research only. Do not change saved broker/order registry.

    Within the isolated worker's deadline, independently confirm the exact
    ticker and exchange in the issuer submissions record; never infer a CIK
    from a symbol, a company name, or a similarly named share class. Optional
    reason codes remain in the owner-scoped frozen research roster.
    """
    results = {}
    requested = sorted(set(requested))
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics.update({key: "SEC exchange directory not verified" for key in requested})
    try:
        async with asyncio.timeout(17), httpx.AsyncClient(timeout=4,
                headers={"User-Agent": "Cred-X Market Research (https://cred-x.in)"}, follow_redirects=False) as client:
            payload, directory_hash = await get_index(client, SEC_DIRECTORY)
            directory_checked = datetime.now(UTC).isoformat()
            candidates = sec_identity_candidates(payload, requested)
            queued = sorted({(symbol, match) for (_, symbol), match in candidates.items()})[:32]
            waiting = set(queued)
            for key in requested:
                if key not in candidates:
                    diagnostics[key] = "SEC directory has no unique exact ticker/venue candidate"
                elif (key[1], candidates[key]) not in waiting:
                    diagnostics[key] = "SEC issuer verification omitted by bounded candidate limit"
                else:
                    diagnostics[key] = "SEC issuer verification did not complete within bounded deadline"
            gate = asyncio.Semaphore(3)
            async def verify(symbol, match):
                keys = [key for key, candidate in candidates.items() if key[1] == symbol and candidate == match]
                async with gate:
                    await asyncio.sleep(.35)  # bounded request rate, no retries
                    try:
                        url = f"{SEC}CIK{match[2]:010}.json"
                        issuer, issuer_hash = await get_index(client, url)
                        proof = {"directory_url": SEC_DIRECTORY, "directory_sha256": directory_hash,
                                 "directory_checked_at": directory_checked, "issuer_url": url,
                                 "issuer_sha256": issuer_hash, "issuer_checked_at": datetime.now(UTC).isoformat()}
                        if row := sec_identity_row(symbol, match, issuer, proof):
                            results[row["identity"]["instrument"]] = row
                            reason = "Exact SEC directory and issuer identity verified"
                        else:
                            reason = "SEC issuer CIK, ticker or venue did not match directory"
                    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError) as error:
                        reason = "SEC issuer verification failed: " + failure_reason(error)
                    for key in keys:
                        diagnostics[key] = reason
            await asyncio.gather(*(verify(symbol, match) for symbol, match in queued))
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError, TimeoutError) as error:
        for key in requested:
            if diagnostics[key] == "SEC exchange directory not verified":
                diagnostics[key] = "SEC exchange directory verification failed: " + failure_reason(error)
    return list(results.values())


async def read_index_documents(receipt, document):
    """Attempt bounded official-document coverage and explicitly retain omissions."""
    records = receipt["records"]
    for item in records[:MAX_DOCUMENTS]:
        await document(item)
    for item in records[MAX_DOCUMENTS:]:
        item["document_error"] = "Not retrieved: official document limit (12 per index)"
    receipt["documents_complete"] = all(item.get("document_sha256") for item in records)
    return receipt


async def read_context_documents(records, document, *, timeout=8):
    """Preserve verified context and explicit omissions on an issuer timeout."""
    try:
        async with asyncio.timeout(timeout):
            for item in records:
                await document(item)
    except TimeoutError:
        for item in records:
            if not item.get("document_sha256"):
                item.setdefault("document_error", "Not verified before bounded issuer document deadline")
    return sum(bool(item.get("document_sha256")) for item in records)


async def read_index_with_retry(client, url, errors):
    """One bounded retry for transient transport/server failures, never 403/429."""
    for attempt in range(2):
        try:
            return await get_index(client, url)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as error:
            errors.append(failure_reason(error))
            transient = not isinstance(error, httpx.HTTPStatusError) or error.response.status_code in (502, 503, 504)
            if attempt or not transient:
                raise
            await asyncio.sleep(0.25)


async def collect_row(row, one, *, timeout=60):
    """Retain completed checkpoints if another index or context read times out."""
    progress = {"indices": [], "context_records": [], "context_checks": []}
    try:
        async with asyncio.timeout(timeout):
            return await one(row, progress)
    except TimeoutError:
        for index in progress["indices"]:
            for item in index["records"]:
                if not item.get("document_sha256"):
                    item.setdefault("document_error", "Not verified before bounded row deadline")
            # Do not promote an unfinished index. A completed index retains
            # its own previously recorded qualification and document flags.
            index.setdefault("documents_complete", False)
        return {**progress, "gap": "Bounded primary index request timed out; retained available evidence."}


async def collect(market, rows, cutoff, *, reusable=None, recovery=None):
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
    reusable, recovery = reusable or {}, recovery or {}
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

        async def one(row, progress):
            prior = recovery.get(row["row_id"])
            if prior:
                # Same exact request and frozen window. Seed previous successes
                # before any directory or transport work can fail.
                progress.update({k: deepcopy(prior.get(k, [])) for k in ("indices", "context_records", "context_checks")})
            listings = []
            if not identity_matches(market, row["listing"], row["identity"]):
                return {**progress, "gap": "Exact listing identity unavailable."}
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
                    return {**progress, "gap": "Current exchange directory did not verify the frozen listing/ISIN."}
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

            async def document(item):
                try:
                    raw = await get_document_bytes(client, item)
                    # Store the actual retrieval receipt before bounded parsing;
                    # cancellation during extraction must not erase a download.
                    item["document_checked_at"] = datetime.now(UTC).isoformat()
                    item["retrieved_sha256"] = sha256(raw).hexdigest()
                    reused = engine.reuse_excerpt(item, item["retrieved_sha256"], reusable)
                    if reused:
                        excerpt, request_id = reused
                        item["excerpt_reused_from_request"] = request_id
                    elif market == "us":
                        from app.domains.scorecards.us_market import filing_excerpt
                        excerpt = await asyncio.to_thread(filing_excerpt, raw)
                    else:
                        if raw.startswith(b"%PDF-"):
                            from .native_threat_pdf import extract_pdf_text
                            from app.domains.scorecards.threat_passages import passages
                            words = await asyncio.to_thread(extract_pdf_text, raw)
                            excerpt = passages(words, item["reason"]).get("excerpt") if words else None
                        else:
                            from app.domains.scorecards.threat_sources import document_passages
                            extracted = await asyncio.to_thread(document_passages, raw, item["reason"])
                            excerpt = extracted.get("excerpt")
                    if isinstance(excerpt, str) and excerpt.strip():
                        item["excerpt"] = excerpt[:1500]
                        item["document_sha256"] = item["retrieved_sha256"]
                        item.pop("document_error", None)
                    else:
                        item["document_error"] = "No readable factual excerpt"
                        # Do not imply verified document coverage from bytes alone.
                except (httpx.HTTPError, OSError, ValueError, TypeError, RuntimeError) as error:
                    item["document_error"] = failure_reason(error)

            # Install an explicit incomplete placeholder for every expected
            # index before starting requests. A deadline cannot erase a channel.
            if not prior:
                progress["indices"] = [index_result(row, channel, url, datetime.now(UTC), cutoff, [], complete=False,
                                                reason="Index not verified before bounded row deadline")
                                   for channel, url, _ in listings]

            async def read(position, channel, url, identifier):
                errors = []
                try:
                    # Release the shared gate between documents so a busy
                    # issuer cannot block other issuers' initial index reads.
                    async with gate:
                        payload, fingerprint = (await get_index(client, url) if prior else await read_index_with_retry(client, url, errors))
                        checked = datetime.now(UTC)
                    receipt = sec_index(row, payload, identifier, checked, cutoff) if market == "us" else india_index(
                        row, payload, channel, identifier, url, checked, cutoff)
                    receipt["response_sha256"] = fingerprint
                    if errors:
                        receipt["index_attempt_errors"] = errors
                    progress["indices"][position] = receipt

                    async def gated_document(item):
                        async with gate:
                            await document(item)

                    # Keep partial receipts rather than losing the index and
                    # completed documents if the per-index document budget expires.
                    try:
                        async with asyncio.timeout(30):
                            return await read_index_documents(receipt, gated_document)
                    except TimeoutError:
                        for item in receipt["records"]:
                            if not item.get("document_sha256"):
                                item.setdefault("document_error", "Not verified before bounded document deadline")
                        receipt["documents_complete"] = False
                        return receipt
                except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
                    receipt = index_result(row, channel, url, datetime.now(UTC), cutoff, [], complete=False,
                                           reason="Primary index unavailable: " + failure_reason(error))
                    if errors:
                        receipt["index_attempt_errors"] = errors
                    progress["indices"][position] = receipt
                    return receipt
            if prior:
                # One bounded targeted repair: do not refetch complete channels,
                # unavailable/refused sources, or successful attachments. Only
                # use URLs freshly resolved to the exact same listing mapping.
                async def recover_index(position, previous):
                    matches = [item for item in listings if item[:2] == (previous.get("channel"), previous.get("source_url"))]
                    if len(matches) != 1 or not engine.recoverable_index(previous):
                        return
                    if previous.get("complete") and previous.get("response_sha256"):
                        async def retry_docs():
                            for item in previous.get("records", [])[:MAX_DOCUMENTS]:
                                if not item.get("document_sha256") and engine.temporary_failure(item.get("document_error")):
                                    async with gate:
                                        await document(item)
                        try:
                            async with asyncio.timeout(30):
                                await retry_docs()
                        except TimeoutError:
                            pass
                        previous["documents_complete"] = all(item.get("document_sha256") for item in previous.get("records", []))
                    else:
                        await read(position, *matches[0])
                await asyncio.gather(*(recover_index(i, item) for i, item in enumerate(progress["indices"])))
                indices = progress["indices"]
            else:
                indices = await asyncio.gather(*(read(i, *item) for i, item in enumerate(listings)))
            context, context_checks = progress["context_records"], progress["context_checks"]
            if not prior and market == "india" and (not indices or not all(i.get("complete") and i.get("documents_complete") for i in indices)):
                # Discover candidates only, scoped to the already verified BSE
                # identity. The third-party mirror may be incomplete and cannot
                # qualify a primary record or raise an alert.
                bse_codes = [identifier for channel, _, identifier in listings if channel == "BSE"]
                nse_symbols = [identifier for channel, _, identifier in listings if channel == "NSE"]
                if len(bse_codes) == 1:
                    symbol = nse_symbols[0] if len(nse_symbols) == 1 else bse_codes[0]
                    url = "https://www.screener.in/company/" + quote(symbol, safe="") + "/"
                    try:
                        async with asyncio.timeout(4), gate:
                            raw = await get_bytes(client, url)
                            checked = datetime.now(UTC)
                            found = discovery_context(row, raw, bse_codes[0], url, checked, cutoff)
                            context.extend(found)
                            context_checks.append({"source_url": url, "checked_at": checked.isoformat(),
                                                   "response_sha256": sha256(raw).hexdigest(),
                                                   "reason": "Discovery only; exact BSE candidates: " + str(len(found))})
                    except (httpx.HTTPError, OSError, ValueError, TypeError, TimeoutError) as error:
                        context_checks.append({"source_url": url, "checked_at": datetime.now(UTC).isoformat(),
                                               "reason": failure_reason(error)})
                if url := ISSUER_ARCHIVES.get(row["identity"]):
                    try:
                        async with asyncio.timeout(8), gate:
                            raw = await get_bytes(client, url)
                            checked = datetime.now(UTC)
                        found = issuer_context(row, raw, url, checked, cutoff)
                        context.extend(found)
                        # Retain the successful issuer index even if a later
                        # attachment times out, and preserve every omission.
                        check = {"source_url": url, "checked_at": checked.isoformat(),
                                 "response_sha256": sha256(raw).hexdigest(),
                                 "reason": "Issuer archive; date-only context: " + str(len(found))}
                        context_checks.append(check)
                        async def context_document(item):
                            async with gate:
                                await document(item)
                        check["documents_verified"] = await read_context_documents(found, context_document)
                    except (httpx.HTTPError, OSError, ValueError, TypeError, TimeoutError) as error:
                        context_checks.append({"source_url": url, "checked_at": datetime.now(UTC).isoformat(),
                                               "reason": failure_reason(error)})
            return {"indices": indices, "context_records": context, "context_checks": context_checks,
                    "gap": None if indices else "Exact official issuer query identity unavailable."}

        async def store(row):
            result[row["row_id"]] = await collect_row(row, one)
        await asyncio.gather(*(store(row) for row in rows))
    return {key: {**value, "digest": digest(value)} for key, value in result.items()}
