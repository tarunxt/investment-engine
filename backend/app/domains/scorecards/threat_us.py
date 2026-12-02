"""US sources for the shared Threats evidence and assessment contract."""
import asyncio
from datetime import datetime, timedelta
import logging
import re

import httpx

from . import us_market
from .financials_us import observations
from .research import download
from .threat_coverage import CODES
from .threat_recovery import session_document, verified_session
from .threat_sources import ERRORS, KEYWORDS, excerpt, feed_items, published_at, source_id

FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
BASES = {"provider-split-adjusted", "nasdaq-continuous"}
log = logging.getLogger(__name__)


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
    exposure_needed = any(set(targets[key]) & {"C2", "C3"} for key in filing_keys)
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
        return await us_market.issuer_packets(filing_keys, cutoff, documents=True, facts=True) if filing_keys else {}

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

    issuers, (schedule, bars), releases = await asyncio.gather(
        collect_lane(issuer_lane(), {}, "SEC issuer", 40),
        collect_lane(history_lane(), (expected, {}), "US venue history", 50),
        collect_lane(releases_lane(), [], "Federal Reserve", 25),
    )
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
        previous_cik_matches = frozen_cik and (not cik or frozen_cik == cik)
        issuer_sources[key] = []
        for filing in issuer.get("documents", []):
            if not published_at(filing, cutoff) or not filing.get("excerpt"):
                continue
            document = {**filing, "kind": "exchange_notice", "listing": key, "cik": cik}
            categories = ["C6", *(code for code, pattern in KEYWORDS.items() if re.search(pattern, filing["excerpt"], re.I))]
            issuer_sources[key].append(add(key, document, categories))
        facts = observations(issuer, cutoff)
        for filing in issuer.get("index", []):
            if not published_at(filing, cutoff):
                continue
            candidates = [(end, start, value, tag) for rows in facts.values()
                          for (start, end), (value, accession, tag) in rows.items()
                          if accession == filing["accession"]]
            if not candidates:
                continue
            text = "\n".join(f"{tag} for {start} to {end}: {value:g} USD" if start
                             else f"{tag} as of {end}: {value:g} USD"
                             for end, start, value, tag in sorted(candidates, key=lambda fact: fact[0], reverse=True)[:16])
            sid = add(key, {**filing, "kind": "exchange_notice", "listing": key, "cik": cik,
                            "title": f"SEC Form {filing['form']} reported XBRL facts", "excerpt": text}, ["C6"])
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
                    previous_cik_matches and doc.get("cik") == frozen_cik and doc.get("listing") == key
                ):
                    add(key, doc, [code])
        for sid in prior.get("issuer_sources", {}).get(key, []):
            doc = prior.get("sources", {}).get(sid)
            if (previous_cik_matches and doc and doc.get("cik") == frozen_cik
                    and doc.get("listing") == key and published_at(doc, cutoff) and sid not in issuer_sources[key]):
                issuer_sources[key].append(add(key, doc, []))
        issuer_sources[key] = issuer_sources[key][:3]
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
            matrix[key][code] = ids[:3]

    if filing_keys and not any(issuer_sources.values()):
        notices.append("No underlying SEC filings were retrieved for the assigned listings")
    if exposure_needed and not releases:
        notices.append("US monetary policy releases unavailable at the decision cutoff")
    if gaps:
        notices.append(f"Verified US price history missing for {len(gaps)} listings")
    retained = {sid for cats in matrix.values() for ids in cats.values() for sid in ids}
    retained.update(sid for ids in issuer_sources.values() for sid in ids)
    return {"threat_version": 2, "exposure_required": True, "issuer_sources": issuer_sources,
            "issuer_trace": trace, "history_gaps": gaps, "sources": {k: docs[k] for k in sorted(retained)},
            "matrix": matrix, "targets": targets, "notices": notices}
