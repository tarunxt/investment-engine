"""US sources for the shared Threats evidence and assessment contract."""
import asyncio
from collections import defaultdict
from datetime import datetime
import logging
from urllib.parse import urljoin, urlsplit

import httpx

from . import threat_archive, us_market
from .financials_us import observations
from .research import NEW_YORK, download
from .threat_coverage import CODES
from .threat_passages import categories as passage_categories, document_hash, exposure_anchors, release_categories, select_sources
from .threat_recovery import session_document, verified_session
from .threat_sources import ERRORS, document_passages, feed_items, public_document, published_at, source_id

FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
PUBLIC_FEEDS = {
    "https://www.wto.org/library/rss/latest_news_e.xml": ("C1",),
    "https://www.bls.gov/feed/cpi.rss": ("C3",),
    "https://www.bls.gov/feed/empsit.rss": ("C3",),
    "https://www.sec.gov/rss/rules/proposed.xml": ("C4",),
}
BASES = {"provider-split-adjusted", "nasdaq-continuous"}
log = logging.getLogger(__name__)


def release_url(feed_url, item):
    source = urlsplit(item["url"])
    feed = urlsplit(feed_url)
    if source.hostname != feed.hostname:
        return None
    if source.hostname == "www.bls.gov":
        series = feed.path.rsplit("/", 1)[-1].removesuffix(".rss")
        date = datetime.fromisoformat(item["as_of"]).astimezone(NEW_YORK).strftime("%m%d%Y")
        archived = f"/news.release/archives/{series}_{date}.htm"
        if source.path not in {archived, f"/news.release/{series}.nr0.htm"}:
            return None
        return urljoin(feed_url, archived)
    return item["url"]


def eligible_annual_anchor(filing, cutoff):
    return (filing.get("form") in us_market.ANNUAL_FILINGS and bool(filing.get("excerpt"))
            and published_at(filing, cutoff, days=us_market.THREAT_EXPOSURE_DAYS))


async def official_releases(client, feed_url, codes, cutoff, gate):
    try:
        data = await download(client, feed_url, 600_000)
        # The WTO feed can contain anything from meeting logistics to trade measures.
        assigned = () if urlsplit(feed_url).hostname == "www.wto.org" else codes
        items = feed_items(data, cutoff, assigned)
    except ERRORS:
        return []

    async def fetch(item):
        url = release_url(feed_url, item)
        if not url or not public_document(url):
            return None
        try:
            async with gate:
                body = await download(client, url, 1_500_000)
            title = item["title"]
            # BLS feed headlines are often prose; the linked release titles are standardized.
            if urlsplit(url).hostname == "www.bls.gov":
                title = "Consumer Price Index" if "/cpi_" in url else "Employment Situation"
            indexed = await asyncio.to_thread(document_passages, body, title)
        except ERRORS:
            return None
        actual_codes = release_categories(indexed, codes)
        if actual_codes:
            return {**item, **indexed, "url":url, "kind":"official_release", "document_hash":document_hash(body),
                    "categories":tuple(actual_codes), "discovery_source":feed_url}
        return None

    matched = (item for item in items if set(item["categories"]).intersection(codes))
    distinct = {url: item for item in matched if (url := release_url(feed_url, item))}
    return [record for record in await asyncio.gather(*(fetch(item) for item in list(distinct.values())[:3])) if record]


async def fed_releases(cutoff):
    async with httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
        return await official_releases(client, FED_FEED, ("C3",), cutoff, asyncio.Semaphore(3))


async def independent_releases(cutoff, categories):
    feeds = {url: codes for url, codes in PUBLIC_FEEDS.items() if categories.intersection(codes)}
    if not feeds:
        return []
    scopes = ["us-official:" + code for code in sorted(categories)]
    cached = await threat_archive.load(scopes, cutoff)
    async with httpx.AsyncClient(timeout=4, follow_redirects=False,
                                 headers={"User-Agent":"Cred-X research (https://cred-x.in)"}) as client:
        gate = asyncio.Semaphore(6)
        feeds = await asyncio.gather(*(official_releases(client, url, codes, cutoff, gate) for url, codes in feeds.items()))
    tracked = defaultdict(list)
    records = {source_id(row["doc"]): row["doc"] for _, row in cached if published_at(row["doc"], cutoff)}
    for group in feeds:
        for record in group:
            records[source_id(record)] = record
            for code in record["categories"]:
                tracked["us-official:" + code].append({"doc":record,"categories":[code]})
    await threat_archive.save(tracked)
    return list(records.values())


async def collect(manifest, wanted=None, *, previous=None, venue_history=None):
    cutoff = datetime.fromisoformat(manifest["as_of"])
    keys = [stock["listing"] for stock in manifest["stocks"] if wanted is None or stock["listing"] in wanted]
    targets = {key: list(CODES if wanted is None else wanted[key]) for key in keys}
    matrix = {key: {code: [] for code in CODES} for key in keys}
    issuer_sources, docs, trace, gaps = {}, {}, {}, {}
    prior = previous or {}
    bar_keys = [key for key in keys if "C8" in targets[key]]
    stocks = {stock["listing"]: stock for stock in manifest["stocks"]}
    filing_keys = [key for key in keys if any(cat != "C8" for cat in targets[key])]
    release_categories = {code for key in filing_keys for code in targets[key] if code != "C8"}
    exposure_needed = bool(release_categories & {"C2", "C3"})
    expected = us_market.sessions(cutoff, 5)
    notices = []

    async def collect_lane(awaitable, fallback, name, budget):
        try:
            return await asyncio.wait_for(awaitable, timeout=budget)
        except Exception:
            log.warning("US Threats %s evidence lane unavailable", name, exc_info=True)
            notices.append(f"{name} evidence unavailable")
            return fallback

    async def issuer_lane():
        expected_ciks = {}
        for key in filing_keys:
            raw = stocks[key].get("cik") or prior.get("issuer_trace", {}).get(key, {}).get("cik")
            if type(raw) in (int, str) and str(raw).isdigit() and 0 < int(raw) < 10**10:
                expected_ciks[key] = int(raw)
        return await us_market.issuer_packets(filing_keys, cutoff, documents=True, facts=True,
                                              expected_ciks=expected_ciks, ranked_passages=True) if filing_keys else {}

    async def releases_lane():
        return await fed_releases(cutoff) if exposure_needed else []

    saved = {}
    for key in bar_keys:
        candidates = {}
        for record in (venue_history or {}).get("listings", {}).get(key, []):
            row, _, canonical = record
            if canonical == key:
                day = verified_session(row, key, expected, cutoff, BASES)
                if day:
                    identity = (row["basis"], *(row[field] for field in ("open", "high", "low", "close", "volume")))
                    candidates.setdefault(day, {})[identity] = row
        # Only reuse a complete, consistently sourced series. Partial series are
        # filled by the market service within the same provider/basis.
        series = {day: next(iter(options.values())) for day, options in candidates.items() if len(options) == 1}
        if session_document(key, expected, series):
            saved[key] = list(series.values())
        for sid in prior.get("matrix", {}).get(key, {}).get("C8", []):
            document = prior.get("sources", {}).get(sid, {})
            if key in saved or document.get("kind") != "venue_sessions" or document.get("listing") != key:
                continue
            series = {}
            rows = document.get("sessions")
            if not isinstance(rows, list) or len(rows) != 5:
                continue
            for row in rows:
                day = verified_session(row, key, expected, cutoff, BASES)
                if day:
                    series[day] = row
            if session_document(key, expected, series):
                saved[key] = list(series.values())

    async def history_lane():
        if not bar_keys:
            return expected, {}
        return await us_market.histories(bar_keys, cutoff, 5, {"listings": saved}, owner=manifest.get("owner_id"))

    issuers, (schedule, bars), monetary, other_releases = await asyncio.gather(
        collect_lane(issuer_lane(), {}, "SEC issuer", 40),
        collect_lane(history_lane(), (expected, {}), "US venue history", 50),
        collect_lane(releases_lane(), [], "Federal Reserve", 25),
        collect_lane(independent_releases(cutoff, release_categories), [], "WTO, BLS and SEC", 18),
    )
    releases = [doc for doc in (*monetary, *other_releases) if published_at(doc, cutoff)]
    if len(schedule) == 5:
        schedule = expected

    def add(key, document, codes):
        sid = source_id(document)
        docs[sid] = document
        for code in codes:
            if code in targets[key] and sid not in matrix[key][code]:
                matrix[key][code].append(sid)
        return sid

    for key in keys:
        issuer = issuers.get(key, {})
        frozen_cik = stocks[key].get("cik") or prior.get("issuer_trace", {}).get(key, {}).get("cik")
        cik = issuer.get("cik")
        if frozen_cik and cik and str(frozen_cik) != str(cik):
            issuer = {"issue": "Current SEC issuer differs from the frozen listing"}
            cik = None
        previous_cik_matches = frozen_cik and (not cik or str(frozen_cik) == str(cik))
        issuer_sources[key] = []
        for filing in issuer.get("documents", []):
            if not filing.get("excerpt"):
                continue
            document = {**filing, "kind": "exchange_notice", "listing": key, "cik": cik}
            if not published_at(filing, cutoff):
                if eligible_annual_anchor(filing, cutoff):
                    issuer_sources[key].append(add(key, {**document, "exposure_only":True}, []))
                continue
            categories = ["C6", *(code for code in passage_categories(filing["excerpt"]) if code != "C6")]
            issuer_sources[key].append(add(key, document, categories))
        facts = observations(issuer, cutoff)
        for filing in issuer.get("index", []):
            if not published_at(filing, cutoff):
                continue
            candidates = [(end, start, value, tag, concept) for concept, rows in facts.items()
                          for (start, end), (value, accession, tag) in rows.items()
                          if accession == filing["accession"]]
            if not candidates:
                continue
            selected = sorted(candidates, key=lambda fact: (fact[0], fact[1] is None, fact[4]), reverse=True)[:16]
            text = "\n".join(f"{tag} for {start} to {end}: {value:g} USD" if start
                             else f"{tag} as of {end}: {value:g} USD"
                             for end, start, value, tag, _ in selected)
            typed = [{"concept":concept,"value":value,"unit":"USD","period_end":end.isoformat(),
                      **({"period_start":start.isoformat()} if start else {})}
                     for end, start, value, _, concept in selected]
            sid = add(key, {**filing, "kind": "exchange_notice", "listing": key, "cik": cik,
                            "title": f"SEC Form {filing['form']} reported XBRL facts", "excerpt": text,
                            "financial_facts":typed}, ["C6"])
            if sid in matrix[key]["C6"]:
                matrix[key]["C6"].remove(sid)
                matrix[key]["C6"].insert(0, sid)
            break
        for code, ids in prior.get("matrix", {}).get(key, {}).items():
            for sid in ids:
                doc = prior.get("sources", {}).get(sid)
                if not doc or code == "C8" or not published_at(doc, cutoff):
                    continue
                if doc.get("kind") == "official_release" or (
                    previous_cik_matches and str(doc.get("cik")) == str(frozen_cik) and doc.get("listing") == key
                ):
                    add(key, doc, [code])
        for sid in prior.get("issuer_sources", {}).get(key, []):
            doc = prior.get("sources", {}).get(sid)
            if (previous_cik_matches and doc and str(doc.get("cik")) == str(frozen_cik) and doc.get("listing") == key
                    and (published_at(doc, cutoff) or doc.get("exposure_only") and eligible_annual_anchor(doc, cutoff))
                    and sid not in issuer_sources[key]):
                issuer_sources[key].append(add(key, doc, []))
        issuer_sources[key] = select_sources(docs, issuer_sources[key], 3)
        trace[key] = {"identity": f"SEC CIK {cik or frozen_cik}" if cik or frozen_cik else key, "cik": cik or frozen_cik,
                      "lookup": issuer.get("issue", "No dated primary SEC filing"), "attachment": "Unavailable"}
        if issuer_sources[key]:
            doc = docs[issuer_sources[key][0]]
            trace[key].update(lookup="Dated SEC filing located", attachment="Available", excerpt="Extracted",
                              url=doc["url"], as_of=doc["as_of"], text=doc["excerpt"])
            for release in releases:
                add(key, release, release["categories"])
        if key in bar_keys:
            observed = {day: row for row in bars.get(key, {}).values()
                        if (day := verified_session(row, key, schedule, cutoff, BASES))}
            doc = session_document(key, schedule, observed)
            if not doc and key in saved:
                doc = session_document(key, expected, {row["as_of"][:10]: row for row in saved[key]})
            if doc:
                add(key, doc, ["C8"])
            else:
                missing = [day for day in schedule if day not in observed]
                gaps[key] = {"reason": "Missing verified US venue sessions" if missing else "Unverified US price basis",
                             "missing_sessions": missing}
        for code, ids in matrix[key].items():
            matrix[key][code] = select_sources(docs, ids, 3, category=code, prefer_exchange=True)

    if filing_keys and not any(issuer_sources.values()):
        notices.append("No underlying SEC filings were retrieved for the assigned listings")
    if exposure_needed and not monetary:
        notices.append("US monetary policy releases unavailable at the decision cutoff")
    if gaps:
        notices.append(f"Verified US price history missing for {len(gaps)} listings")
    retained = {sid for cats in matrix.values() for ids in cats.values() for sid in ids}
    retained.update(sid for ids in issuer_sources.values() for sid in ids)
    return {"threat_version": 2, "exposure_required": True, "issuer_sources": issuer_sources,
            "issuer_sources_by_category": exposure_anchors(docs, issuer_sources),
            "issuer_trace": trace, "history_gaps": gaps, "sources": {k: docs[k] for k in sorted(retained)},
            "matrix": matrix, "targets": targets, "notices": notices}
