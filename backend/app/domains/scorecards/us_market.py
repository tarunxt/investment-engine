"""Point-in-time US market observations for the common equity scorecards."""
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import re
from urllib.parse import quote, urlsplit

import httpx
from lxml import etree, html
from redis.exceptions import RedisError

from app.domains.dashboard.distribution_prices import chart_timezone
from app.domains.dashboard.distribution_reference import NASDAQ_HEADERS, us_ticker
from app.domains.dashboard.distribution_us import sec_directory, sec_download
from app.domains.indmoney_us.alpaca_quotes import MIC
from app.domains.zerodha.upstox_quote_guard import redis_client
from .research import NEW_YORK, bar
from .us_market_sessions import session_schedule

BENCHMARK = "NYSEARCA:SPY"
AGENT = "Cred-X Market Research (https://cred-x.in)"
ERRORS = (httpx.HTTPError, OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, etree.LxmlError, RedisError)
FILINGS = {"10-Q", "10-K", "8-K", "20-F", "40-F", "6-K", "DEF 14A", "S-3", "F-3"}
log = logging.getLogger(__name__)
BOTTOM_PRICE_CACHE_TTL = 7 * 24 * 60 * 60


def sessions(cutoff, count):
    if cutoff.utcoffset() is None:
        raise ValueError("US market evidence requires a timezone-aware decision cutoff")
    local = cutoff.astimezone(NEW_YORK)
    completed = [(day.isoformat(), close.isoformat()) for day, close in session_schedule(local.date(), count * 2 + 15) if close <= local]
    return dict(completed[-count:])


def chart_records(result, listing, cutoff, schedule, url):
    venue, symbol = listing.split(":", 1)
    ticker = us_ticker(symbol)
    if chart_timezone(result, ticker, venue) != NEW_YORK:
        return {}
    timestamps = result["timestamp"]
    values = result["indicators"]["quote"][0]
    columns = [values[k] for k in ("open", "high", "low", "close", "volume")]
    if any(len(col) != len(timestamps) for col in columns):
        return {}
    rows, seen = {}, set()
    for epoch, *candle in zip(timestamps, *columns):
        day = datetime.fromtimestamp(epoch, NEW_YORK).date()
        day_key = day.isoformat()
        if day_key not in schedule:
            continue
        if day_key in seen:
            return {}
        seen.add(day_key)
        observation = bar(day, NEW_YORK, candle, url, cutoff, close_at=schedule[day_key])
        if observation:
            # Historical chart OHLC are presented on the provider's split-adjusted basis.
            # Never apply the same split events a second time.
            rows[day_key] = {**observation, "listing": listing, "basis": "provider-split-adjusted", "feed": "yahoo"}
    # A vendor can later restate history for a split after the frozen decision.
    # Leave that vintage unassessed unless an archived pre-split series exists.
    for event in result.get("events", {}).get("splits", {}).values():
        if datetime.fromtimestamp(event["date"], NEW_YORK) > cutoff:
            return {}
    return rows


def nasdaq_records(payload, listing, cutoff, schedule, url):
    """Use the dated, continuous suffix of published Nasdaq OHLCV."""
    _, symbol = listing.split(":", 1)
    if us_ticker(payload["symbol"]) != us_ticker(symbol):
        return {}
    records = {}
    for item in payload["tradesTable"]["rows"]:
        day = datetime.strptime(item["date"], "%m/%d/%Y").date()
        key = day.isoformat()
        if key not in schedule:
            continue
        if key in records:
            return {}
        values = [item.get(field) for field in ("open", "high", "low", "close", "volume")]
        records[key] = bar(day, NEW_YORK, values, url, cutoff, close_at=schedule[key])
    tail = {}
    next_close = None
    for day in reversed(schedule):
        candle = records.get(day)
        if not candle:
            break
        current = candle["close"]
        # This feed has no explicit split ledger. A large discontinuity cuts the usable window.
        if next_close is not None and abs(next_close / current - 1) >= .12:
            break
        tail[day] = {**candle, "listing": listing, "basis": "nasdaq-continuous", "feed": "nasdaq"}
        next_close = current
    return {key: tail[key] for key in reversed(tail)}


async def history(client, listing, cutoff, schedule):
    if not schedule:
        return {}
    ticker = us_ticker(listing.split(":", 1)[1])
    start = datetime.fromisoformat(next(iter(schedule))).replace(hour=0, minute=0, second=0)
    end = datetime.now(NEW_YORK).replace(hour=0, minute=0, second=0) + timedelta(days=1)
    params = {"period1": int(start.timestamp()), "period2": int(end.timestamp()), "interval": "1d", "events": "splits"}
    best = {}
    for host in ("query2", "query1"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}"
        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            rows = chart_records(response.json()["chart"]["result"][0], listing, cutoff, schedule, str(response.request.url))
        except ERRORS:
            continue
        last = next(reversed(schedule))
        if (last in rows, len(rows)) > (last in best, len(best)):
            best = rows
        if len(best) == len(schedule):
            break
    if len(best) == len(schedule):
        return best
    venue, symbol = listing.split(":", 1)
    security = "etf" if listing == BENCHMARK or venue == "NYSEARCA" else "stocks"
    api = f"https://api.nasdaq.com/api/quote/{quote(symbol, safe='')}/historical"
    try:
        response = await client.get(api, headers=NASDAQ_HEADERS, params={
            "assetclass": security, "fromdate": next(iter(schedule)), "todate": next(reversed(schedule)),
            "limit": len(schedule) + 1,
        })
        response.raise_for_status()
        rows = nasdaq_records(response.json()["data"], listing, cutoff, schedule, str(response.request.url))
    except ERRORS:
        return best
    latest = next(reversed(schedule))
    return max((best, rows), key=lambda series: (latest in series, len(series)))


def bottom_price_cache_keys(identities, schedule):
    if not schedule:
        return {}
    keys = {}
    for listing, identity in identities.items():
        if not isinstance(identity, str) or not identity.startswith("us:") or ":" not in listing:
            continue
        venue, symbol = listing.split(":", 1)
        try:
            decoded = json.loads(identity[3:])
        except (TypeError, ValueError):
            continue
        if not isinstance(decoded, list) or len(decoded) != 3:
            continue
        security, mic, share_class = decoded
        if (not re.fullmatch(r"[A-Z0-9.-]{1,24}", symbol)
                or venue not in MIC or MIC[venue] != mic
                or not all(isinstance(part, str) and 0 < len(part.strip()) <= 160
                           for part in (security, share_class))):
            continue
        fingerprint = json.dumps([listing, security, mic, share_class, list(schedule.items())], separators=(",", ":"))
        keys[listing] = "bottom:us-daily:v1:" + sha256(fingerprint.encode()).hexdigest()
    return keys


def complete_public_window(listing, schedule, rows, cutoff):
    if not isinstance(rows, dict) or rows.keys() != schedule.keys():
        return False
    for day, item in rows.items():
        if (not isinstance(item, dict) or item.get("listing") != listing or item.get("as_of") != schedule[day]
                or item.get("feed") != "yahoo" or item.get("basis") != "provider-split-adjusted"):
            return False
        url = item.get("url")
        try:
            source = urlsplit(url) if isinstance(url, str) else None
        except ValueError:
            return False
        if (source is None or source.scheme != "https"
                or source.netloc not in ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
                or source.path != f"/v8/finance/chart/{quote(us_ticker(listing.split(':', 1)[1]), safe='')}"):
            return False
        fields = [item.get(field) for field in ("open", "high", "low", "close", "volume")]
        if (any(type(value) not in (int, float) for value in fields[:4])
                or type(fields[4]) is not int or fields[4] > 2**63 - 1
                or not bar(datetime.fromisoformat(schedule[day]).date(), NEW_YORK, fields, url, cutoff, close_at=schedule[day])):
            return False
    return True


async def read_bottom_prices(cache_keys, schedule, cutoff):
    if not cache_keys:
        return {}
    try:
        async with redis_client() as cache:
            values = await cache.mget(list(cache_keys.values()))
    except (RedisError, OSError, RuntimeError):
        return {}
    latest_close = datetime.fromisoformat(next(reversed(schedule.values())))
    found = {}
    for listing, raw in zip(cache_keys, values):
        if not raw:
            continue
        try:
            payload = json.loads(raw)
            observed = datetime.fromisoformat(payload["observed_at"])
            rows = payload["bars"]
            if (observed.utcoffset() is not None and latest_close <= observed <= cutoff
                    and complete_public_window(listing, schedule, rows, cutoff)):
                found[listing] = rows
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return found


async def save_bottom_prices(cache_keys, schedule, fetched, cutoff):
    if not fetched:
        return
    observed = datetime.now(timezone.utc)
    if next(reversed(sessions(observed, 1).values()), None) != next(reversed(schedule.values()), None):
        return
    entries = {}
    for listing, rows in fetched.items():
        try:
            if complete_public_window(listing, schedule, rows, cutoff):
                entries[cache_keys[listing]] = json.dumps({"observed_at": observed.isoformat(), "bars": rows}, allow_nan=False)
        except (TypeError, ValueError, OverflowError):
            continue
    if entries:
        try:
            async with redis_client() as cache, cache.pipeline(transaction=False) as batch:
                for key, value in entries.items():
                    batch.set(key, value, ex=BOTTOM_PRICE_CACHE_TTL, nx=True)
                await batch.execute()
        except (RedisError, OSError, RuntimeError):
            return


async def histories(listings, cutoff, count, previous=None, *, owner=None, bottom_identities=None):
    schedule = sessions(cutoff, count)
    keys = sorted(set(listings))
    prior = (previous or {}).get("listings", {})
    cache_keys = bottom_price_cache_keys({key: identity for key, identity in (bottom_identities or {}).items()
                                        if key in keys}, schedule)
    cached = await read_bottom_prices(cache_keys, schedule, cutoff)
    fetched = {}
    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": AGENT}, follow_redirects=False) as client:
        gate = asyncio.Semaphore(8)

        async def load(key):
            if key in cached:
                return cached[key]
            archived = {row["as_of"][:10]: row for row in prior.get(key, [])
                        if row.get("listing") == key and row.get("basis")
                        and schedule.get(row["as_of"][:10]) == row["as_of"]}
            if len({(row["basis"], row.get("feed")) for row in archived.values()}) > 1:
                archived = {}
            if len(archived) == len(schedule):
                return archived
            async with gate:
                fresh = await history(client, key, cutoff, schedule)
            if key in cache_keys and len(fresh) == len(schedule):
                fetched[key] = fresh
            # Fill gaps only if the provider and archived prices agree on their overlapping basis.
            overlap = archived.keys() & fresh.keys()
            fields = ("open", "high", "low", "close", "volume")
            if overlap and all(
                archived[day]["basis"] == fresh[day].get("basis")
                and archived[day].get("feed") == fresh[day].get("feed")
                and all(archived[day][f] == fresh[day][f] for f in fields)
                for day in overlap
            ):
                return {**fresh, **archived}
            last = next(reversed(schedule), None)
            return max((archived, fresh), key=lambda rows: (last in rows, len(rows)))

        async def load_listing(key):
            try:
                return await load(key)
            except Exception:
                log.exception("US history failed for listing %s", key)
                return {}

        tasks = {key: asyncio.create_task(load_listing(key)) for key in keys}
        if tasks:
            try:
                await asyncio.wait(tasks.values(), timeout=38)
            finally:
                for task in tasks.values():
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks.values(), return_exceptions=True)
        observed = {key: task.result() if not task.cancelled() else {} for key, task in tasks.items()}
        pending = [key for key, rows in observed.items() if len(rows) != len(schedule)]
        if owner is not None and pending and schedule:
            from .us_technical import alpaca_history
            closes = {datetime.fromisoformat(close).date(): datetime.fromisoformat(close) for close in schedule.values()}
            # Keep each provider on its own adjustment and volume basis.
            try:
                fallback = await asyncio.wait_for(alpaca_history(client, owner, pending, cutoff, closes), timeout=9)
            except (TimeoutError, *ERRORS):
                fallback = {}
            except Exception:
                log.exception("US fallback price feed unavailable")
                fallback = {}
            latest = next(reversed(schedule))
            for key, raw in fallback.items():
                rows = {day.isoformat(): {**item, "listing": key, "basis": "provider-split-adjusted", "feed": "iex"}
                        for day, item in raw.items() if item}
                earlier = observed[key]
                if (latest in rows, len(rows)) > (latest in earlier, len(earlier)):
                    observed[key] = rows
    await save_bottom_prices(cache_keys, schedule, fetched, cutoff)
    return schedule, observed


def filing_index(payload, cik, cutoff):
    if int(payload.get("cik") or 0) != cik:
        return []
    rows = payload["filings"]["recent"]
    entries = zip(*(rows[field] for field in ("acceptanceDateTime", "form", "accessionNumber", "primaryDocument")))
    filings = []
    for stamp, form, accession, document in entries:
        try:
            at = datetime.fromisoformat(stamp)
        except (ValueError, TypeError):
            continue
        if (form not in FILINGS or not at.tzinfo or not cutoff - timedelta(days=120) <= at <= cutoff
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
                or not re.fullmatch(r"[\w.-]+\.html?", document)):
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{document}"
        filings.append({"form": form, "url": url, "as_of": at.isoformat(), "accession": accession})
    filings.sort(key=lambda item: datetime.fromisoformat(item["as_of"]), reverse=True)
    periodic = next((item for item in filings if item["form"] in ("10-K", "10-Q", "20-F", "40-F")), None)
    return [*filings[:3]] if periodic in filings[:3] or periodic is None else [*filings[:2], periodic]


def fact_acceptances(payload):
    recent = payload["filings"]["recent"]
    accessions, stamps = recent["accessionNumber"], recent["acceptanceDateTime"]
    if len(accessions) != len(stamps):
        return {}
    acceptances = {}
    for accession, stamp in zip(accessions, stamps):
        try:
            acceptance = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if (acceptance.utcoffset() is not None and isinstance(accession, str)
                and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)):
            acceptances[accession] = acceptance.isoformat()
    return acceptances


def filing_excerpt(data):
    document = html.fromstring(data)
    for node in document.xpath("//*[local-name()='ix:header' or local-name()='ix:hidden']|//script|//style"):
        node.drop_tree()
    content = " ".join(" ".join(document.itertext()).split())
    match = re.search(r"\b(?:Item\s+(?:1A|1\.01|2\.02|7\.01|8\.01)|Risk Factors|Results of Operations)\b", content, re.I)
    start = max(0, match.start() - 300) if match else 0
    excerpt = content[start:start + 2200]
    return excerpt if len(excerpt) >= 100 else None


async def issuer_packets(listings, cutoff, *, documents=False, facts=False, expected_ciks=None):
    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": AGENT}, follow_redirects=False) as client:
        async with redis_client() as cache:
            try:
                directory = await sec_directory(client, cache, datetime.now(NEW_YORK).date())
            except ERRORS:
                return {}
            keys = {key: directory.get(key.split(":")[0] + ":" + us_ticker(key.split(":")[1])) for key in listings}
            mismatches = {key for key, cik in (expected_ciks or {}).items() if keys.get(key) not in (None, cik)}
            for key in mismatches:
                keys[key] = None
            gate = asyncio.Semaphore(6)

            async def load(cik):
                async with gate:
                    url = f"https://data.sec.gov/submissions/CIK{cik:010}.json"
                    try:
                        submission = await sec_download(client, cache, url, 5_000_000)
                        index = filing_index(submission, cik, cutoff)
                    except ERRORS:
                        return {"cik": cik, "documents": [], "issue": "SEC issuer filing index unavailable"}
                    result = {"cik": cik, "documents": [], "index": index}
                    if documents:
                        for filing in index:
                            try:
                                page = await sec_download(client, cache, filing["url"], 15_000_000, decode=False)
                                excerpt = await asyncio.to_thread(filing_excerpt, page)
                            except ERRORS:
                                continue
                            if excerpt:
                                result["documents"].append({**filing, "title": f"SEC Form {filing['form']}", "excerpt": excerpt})
                    if facts:
                        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json"
                        try:
                            payload = await sec_download(client, cache, url, 20_000_000)
                            if int(payload.get("cik") or 0) == cik:
                                result["facts"] = payload.get("facts", {})
                                result["facts_url"] = url
                                if "acceptanceDateTime" in submission["filings"]["recent"]:
                                    result["fact_acceptances"] = fact_acceptances(submission)
                            else:
                                result["issue"] = "SEC company facts identity mismatch"
                        except ERRORS:
                            result["issue"] = "SEC company facts unavailable"
                    return result

            async def load_issuer(cik):
                try:
                    return await load(cik)
                except Exception:
                    log.exception("US issuer evidence failed for CIK %s", cik)
                    return {"cik": cik, "documents": [], "issue": "SEC issuer evidence unavailable"}

            tasks = {cik: asyncio.create_task(load_issuer(cik)) for cik in set(keys.values()) if cik}
            if tasks:
                try:
                    await asyncio.wait(tasks.values(), timeout=35)
                finally:
                    for task in tasks.values():
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks.values(), return_exceptions=True)
            return {
                key: ({"issue": "Frozen US listing identity differs from the SEC issuer"}
                      if key in mismatches else tasks[cik].result() if cik and not tasks[cik].cancelled()
                      else {"issue": "SEC issuer evidence timed out" if cik else "SEC issuer identity unavailable"})
                for key, cik in keys.items()
            }
