"""Dated, issuer-specific official financial statements for the Rebalance packet."""
import asyncio
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import httpx
from redis.exceptions import RedisError

from app.domains.zerodha.upstox_quote_guard import retry_after_seconds
from .research import INDIA, download


def published(value):
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d %b %Y %H:%M:%S"):
        try:
            return datetime.strptime(str(value), fmt).replace(tzinfo=INDIA)
        except ValueError:
            pass
    try:
        stamp = datetime.fromisoformat(str(value))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=INDIA)
    except ValueError:
        return None


def recent(rows, cutoff):
    valid = []
    for row in rows:
        try:
            stamp = datetime.fromisoformat(row["as_of"])
            comparison = datetime.fromisoformat((row.get("comparison_source") or row)["as_of"])
            if cutoff - timedelta(days=185) <= stamp <= cutoff and comparison <= cutoff:
                valid.append(row)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return valid


def comparable(facts):
    for i, a in enumerate(facts):
        a0,a1 = map(datetime.fromisoformat, a["period"])
        for b in facts[i+1:]:
            b0,b1 = map(datetime.fromisoformat, b["period"])
            if a1==b1 or abs(((a1-a0)-(b1-b0)).days)>8 or not (a1<b0 or b1<a0):
                continue
            if any(f in b["values"] and b["values"][f][1]==v[1] for f,v in a["values"].items()):
                return True
    return False


def statement(xml, stamp, url):
    from .rebalance_evidence import result_facts
    root=ElementTree.fromstring(xml)
    scope={e.text.strip().lower() for e in root.iter() if e.tag.split("}")[-1]=="NatureOfReportStandaloneConsolidated" and e.text}
    facts=result_facts(xml)
    facts=[f for f in facts if f["period"][1] <= stamp.date().isoformat()]
    return {"kind":"results","as_of":stamp.isoformat(),"url":url,"facts":facts,
            "scope":scope.pop() if len(scope)==1 else None}


def period_documents(docs):
    single=next((d for d in docs if comparable(d["facts"])),None)
    if single:
        return docs
    for i, new in enumerate(docs):
        for old in docs[i+1:]:
            if new.get("scope") not in ("standalone","consolidated") or new["scope"]!=old.get("scope"):
                continue
            facts=new["facts"]+old["facts"]
            if comparable(facts):
                joined={**new,"facts":facts,"comparison_source":{"url":old["url"],"as_of":old["as_of"]}}
                return [joined,*[d for d in docs if d["url"]!=new["url"]]]
    return docs


async def bse_filings(client, code, isin, cutoff):
    if not re.fullmatch(r"\d{6}", str(code)):
        return []
    response = await client.get("https://api.bseindia.com/BseIndiaAPI/api/Integratedfinancedata/w",
                                params={"scripcode":code}, headers={"Referer":"https://www.bseindia.com/","Origin":"https://www.bseindia.com"})
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("Table",payload.get("Data",[])) if isinstance(payload,dict) else payload
    candidates = []
    for row in rows:
        if not isinstance(row,dict):
            continue
        revised=row.get("revised_date_time")
        stamp = published(revised) if revised and str(revised).strip() not in ("-","NA") else published(row.get("filing_date_time"))
        if not stamp or not cutoff-timedelta(days=185)<=stamp<=cutoff:
            continue
        path = str(row.get("xbrlurl") or row.get("XbrlFile") or "")
        url = urljoin("https://www.bseindia.com/", re.sub(r"\.html?$",".xml",path,flags=re.I))
        parts = urlsplit(url)
        if parts.scheme=="https" and parts.netloc=="www.bseindia.com" and re.fullmatch(r"/XBRLFILES/[a-zA-Z0-9_./%()+-]+\.xml",parts.path,re.I) and not parts.query:
            candidates.append((stamp,url))
    docs=[]
    for stamp,url in sorted(set(candidates), reverse=True)[:3]:
        xml = await download(client,url)
        root=ElementTree.fromstring(xml)
        declared={e.text.strip() for e in root.iter() if e.tag.split("}")[-1].lower() in ("isin","isinofcompany","isinofcompanysequityshares") and e.text and re.fullmatch(r"IN[A-Z0-9]{10}",e.text.strip())}
        if declared and isin not in declared:
            continue
        doc=statement(xml,stamp,url)
        if doc["facts"]:
            docs.append(doc)
            if comparable(doc["facts"]):
                break
    return docs


async def archived_results(cache, isin, nse, cutoff):
    from .filing_archive import lookup
    key = f"rebalance:filings:v2:{isin or nse}:{cutoff.date()}"
    docs = []
    archive = "rebalance:filing-history:"+str(isin or nse)
    saved=None
    if cache is not None and (isin or nse):
        try:
            saved=await cache.get(key)
            if not saved:
                prior=await cache.get(archive)
                if prior:
                    docs=recent(json.loads(prior),cutoff)
            if saved:
                docs=recent(json.loads(saved),cutoff)
        except (RedisError, ValueError, TypeError, OSError):
            pass
    archived = recent(await lookup(cache, isin, cutoff), cutoff)
    docs.extend(archived)
    # A fresh authoritative archive record can serve the initial scorer directly.
    # Older archived filings remain available while live discovery looks for updates.
    fresh_archive = any(cutoff - timedelta(hours=6) <= datetime.fromisoformat(doc["as_of"])
                        for doc in archived)
    return rank_results(docs, cutoff), bool(saved or fresh_archive), key, archive


def rank_results(docs, cutoff):
    distinct = {}
    for doc in recent(docs, cutoff):
        try:
            if isinstance(doc.get("url"), str) and isinstance(doc.get("facts"), list):
                distinct[doc["url"]] = (comparable(doc["facts"]), doc["as_of"], doc)
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            continue
    ranked = sorted(distinct.values(), key=lambda entry: entry[:2], reverse=True)[:3]
    return period_documents([doc for _, _, doc in ranked])


async def cooldown(cache, key, ttl=None):
    if cache is None or key is None:
        return False
    try:
        if ttl is not None:
            await cache.set(key, "1", ex=ttl, nx=True)
            return False
        return bool(await cache.get(key))
    except (RedisError, OSError):
        return False


async def issuer_results(client, cache, isin, nse, bse, cutoff, *, archive_state=None):
    from .rebalance_evidence import filings
    docs, archive_fresh, key, archive = (archive_state if archive_state is not None else
                                        await archived_results(cache, isin, nse, cutoff))
    docs, reasons = list(docs), []
    for source, identifier, fetch in (("NSE",nse,lambda:filings(client,nse,cutoff,isin=isin)),
                                       ("BSE",bse,lambda:bse_filings(client,bse,isin,cutoff))):
        docs=period_documents(docs)
        if (source=="BSE" or archive_fresh) and any(comparable(d["facts"]) for d in docs):
            break
        if not identifier:
            reasons.append(source+" issuer identifier unavailable")
            continue
        provider_pause = f"rebalance:filing-pause:v1:{source}:429"
        issuer_pause = (f"rebalance:filing-pause:v1:{source}:{isin}:{cutoff.astimezone(INDIA).date()}"
                        if isin and re.fullmatch(r"IN[A-Z0-9]{10}", isin) else None)
        if await cooldown(cache, provider_pause) or await cooldown(cache, issuer_pause):
            reasons.append(source + " filing source is cooling down after a transient failure")
            continue
        try:
            records=await asyncio.wait_for(fetch(),timeout=10)
            docs.extend(records)
            if not records:
                reasons.append(source+" returned no dated readable financial results")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            reasons.append(f"{source} HTTP {status}")
            if status == 429:
                await cooldown(cache, provider_pause, min(180, retry_after_seconds(exc.response.headers.get("Retry-After"))))
            elif status >= 500:
                await cooldown(cache, issuer_pause, 90)
        except (httpx.TimeoutException, TimeoutError):
            reasons.append(source+" filing request timed out")
            await cooldown(cache, issuer_pause, 90)
        except (ValueError,TypeError,KeyError,ElementTree.ParseError,httpx.HTTPError,OSError) as exc:
            reasons.append(f"{source} filing unavailable ({type(exc).__name__})")
    docs=rank_results(docs, cutoff)
    if docs and cache:
        try:
            await cache.set(key,json.dumps(docs),ex=21600)
            await cache.set(archive,json.dumps(docs),ex=86400*185)
        except RedisError:
            pass
    return docs, reasons
