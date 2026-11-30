"""US sources for the shared Threats evidence and assessment contract."""
import asyncio
from datetime import datetime, timedelta
import re

import httpx

from . import us_market
from .research import download
from .threat_coverage import CODES
from .threat_sources import ERRORS, KEYWORDS, excerpt, feed_items, source_id

FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"


async def fed_releases(cutoff):
    async with httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
        try:
            data = await download(client, FED_FEED, 600_000)
            candidates = feed_items(data, cutoff, ("C2", "C3"))[:3]
        except ERRORS:
            return []
        records = []
        for item in candidates:
            try:
                body = await download(client, item["url"], 1_500_000)
                text = await asyncio.to_thread(excerpt, body, item["title"])
            except ERRORS:
                continue
            if text:
                records.append({**item, "kind": "official_release", "excerpt": text})
        return records


async def collect(manifest, wanted=None, *, previous=None):
    cutoff = datetime.fromisoformat(manifest["as_of"])
    keys = [stock["listing"] for stock in manifest["stocks"] if wanted is None or stock["listing"] in wanted]
    targets = {key: list(CODES if wanted is None else wanted[key]) for key in keys}
    matrix = {key: {code: [] for code in CODES} for key in keys}
    issuer_sources, docs, trace, gaps = {}, {}, {}, {}
    prior = previous or {}
    bar_keys = [key for key in keys if "C8" in targets[key]]
    issuers, (schedule, bars), releases = await asyncio.gather(
        us_market.issuer_packets(keys, cutoff, documents=True),
        us_market.histories(bar_keys, cutoff, 5, owner=manifest.get("owner_id")),
        fed_releases(cutoff),
    )

    def add(key, document, codes):
        sid = source_id(document)
        docs[sid] = document
        for code in codes:
            if code in targets[key] and sid not in matrix[key][code]:
                matrix[key][code].append(sid)
        return sid

    for key in keys:
        issuer = issuers.get(key, {})
        issuer_sources[key] = []
        for filing in issuer.get("documents", []):
            if datetime.fromisoformat(filing["as_of"]) < cutoff - timedelta(days=90):
                continue
            document = {**filing, "kind": "exchange_notice", "listing": key}
            categories = ["C6", *(code for code, pattern in KEYWORDS.items() if re.search(pattern, filing["excerpt"], re.I))]
            issuer_sources[key].append(add(key, document, categories))
        for code, ids in prior.get("matrix", {}).get(key, {}).items():
            for sid in ids:
                if sid in prior.get("sources", {}):
                    add(key, prior["sources"][sid], [code])
        for sid in prior.get("issuer_sources", {}).get(key, []):
            if sid in prior.get("sources", {}) and sid not in issuer_sources[key]:
                issuer_sources[key].append(add(key, prior["sources"][sid], []))
        issuer_sources[key] = issuer_sources[key][:3]
        trace[key] = {"identity": f"SEC CIK {issuer['cik']}" if issuer.get("cik") else key,
                      "lookup": issuer.get("issue", "No dated primary SEC filing"), "attachment": "Unavailable"}
        if issuer_sources[key]:
            doc = docs[issuer_sources[key][0]]
            trace[key].update(lookup="Dated SEC filing located", attachment="Available", excerpt="Extracted",
                              url=doc["url"], as_of=doc["as_of"], text=doc["excerpt"])
            for release in releases:
                add(key, release, release["categories"])
        observed = bars.get(key, {})
        if key in bar_keys and len(schedule) == 5 and all(day in observed for day in schedule):
            ordered = [observed[day] for day in schedule]
            add(key, {"kind": "venue_sessions", "listing": key, "title": "Five completed US sessions",
                      "as_of": ordered[-1]["as_of"], "url": ordered[-1]["url"], "sessions": ordered}, ["C8"])
        elif key in bar_keys and not matrix[key]["C8"]:
            gaps[key] = {"reason": "Missing verified US venue sessions", "missing_sessions": [day for day in schedule if day not in observed]}
        for code, ids in matrix[key].items():
            matrix[key][code] = ids[:3]

    notices = []
    if keys and not any(issuer_sources.values()):
        notices.append("No underlying SEC filings were retrieved for the assigned listings")
    if keys and not releases:
        notices.append("US monetary policy releases unavailable at the decision cutoff")
    if gaps:
        notices.append(f"Verified US price history missing for {len(gaps)} listings")
    retained = {sid for cats in matrix.values() for ids in cats.values() for sid in ids}
    retained.update(sid for ids in issuer_sources.values() for sid in ids)
    return {"threat_version": 2, "exposure_required": True, "issuer_sources": issuer_sources,
            "issuer_trace": trace, "history_gaps": gaps, "sources": {k: docs[k] for k in sorted(retained)},
            "matrix": matrix, "targets": targets, "notices": notices}
