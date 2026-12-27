"""Bounded filing-cover evidence for exact, otherwise unclassified listings."""
import asyncio
import hashlib
import re
from collections import defaultdict
from datetime import date, timedelta

from lxml import etree, html
from app.domains.dashboard.distribution_us import common_equity, sec_download

SUBMISSIONS = "https://data.sec.gov/submissions/CIK"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data/"
FORMS = {"10-K", "10-Q", "20-F", "40-F"}
MAX_FILING_AGE = 190
MAX_FILING_BYTES = 12_000_000
FIELDS = {"dei:tradingsymbol", "dei:security12btitle", "dei:securityexchangename"}
EXCHANGES = {
    "NASDAQ": {"nasdaq", "the nasdaq stock market", "the nasdaq stock market llc",
               "nasdaq stock market", "nasdaq global select market", "nasdaq global market", "nasdaq capital market"},
    "NYSE": {"new york stock exchange", "the new york stock exchange", "nyse"},
    "NYSEAMERICAN": {"nyse american", "nyse american llc"},
}
COMMON = re.compile(r"\b(?:common (?:stock|shares?)|ordinary shares?|capital stock)\b", re.I)


def filing_ref(submissions, cik, symbol, now):
    """The latest supported periodic filing, never an older favorable filing."""
    if int(submissions["cik"]) != cik or symbol not in submissions["tickers"]:
        raise ValueError("SEC issuer or ticker disagrees")
    recent = submissions["filings"]["recent"]
    size = len(recent["form"])
    keys = ("form", "filingDate", "accessionNumber", "primaryDocument")
    if any(len(recent[k]) != size for k in keys):
        raise ValueError("Malformed SEC filing index")
    # Filing index can contain an amendment; do not skip a newer periodic filing.
    entries = [(date.fromisoformat(recent["filingDate"][i]), i) for i in range(size)
               if recent["form"][i].removesuffix("/A") in FORMS]
    if not entries:
        raise ValueError("No SEC periodic filing")
    newest, i = max(entries)
    form = recent["form"][i]
    accession = recent["accessionNumber"][i]
    filename = recent["primaryDocument"][i]
    # Only direct SEC archive document URLs, not arbitrary provider URLs.
    if (not now.date() - timedelta(days=MAX_FILING_AGE) <= newest <= now.date()
            or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.html?", filename, re.I)):
        raise ValueError("Unusable SEC periodic filing")
    return {"cik": cik, "form": form, "filing_date": newest.isoformat(),
            "accession": accession, "document_url": f"{ARCHIVES}{cik}/{accession.replace('-', '')}/{filename}"}


def cover_security(raw, symbol, venue):
    """Require exactly one same-context ticker, exchange and share-class title."""
    try:
        root = html.fromstring(raw, parser=html.HTMLParser(no_network=True))
    except (etree.LxmlError, ValueError) as exc:
        raise ValueError("Invalid SEC cover document") from exc
    contexts = defaultdict(lambda: defaultdict(set))
    for node in root.iter():
        if not isinstance(node.tag, str) or node.tag.lower() != "ix:nonnumeric":
            continue
        field = node.get("name", "").lower()
        if field not in FIELDS:
            continue
        context = node.get("contextref")
        if not context or node.get("continuedat"):
            continue
        value = " ".join(node.text_content().split())
        if value:
            contexts[context][field].add(value)
    matching = [(context, facts) for context, facts in contexts.items()
                if symbol in facts["dei:tradingsymbol"]]
    if len(matching) != 1:
        raise ValueError("Ambiguous or missing SEC trading-symbol context")
    context, facts = matching[0]
    if any(len(facts[k]) != 1 for k in FIELDS):
        raise ValueError("Incomplete or conflicting SEC security context")
    ticker, title, exchange = (next(iter(facts[k])) for k in
                              ("dei:tradingsymbol", "dei:security12btitle", "dei:securityexchangename"))
    if (ticker != symbol or exchange.casefold() not in EXCHANGES.get(venue, set())
            or not COMMON.search(title) or not common_equity({"name": title}, require_cap=False)):
        raise ValueError("SEC cover does not establish exact common-equity listing")
    return {"context": context, "symbol": symbol, "venue": venue,
            "security_title": title, "exchange_title": exchange}


async def fetch_cover(client, cache, row, now):
    identity = row["identity"]
    symbol, venue = row["symbol"], row["exchange"]
    cik = int(identity["security_id"].split(":")[1])
    submission = await sec_download(client, cache, f"{SUBMISSIONS}{cik:010d}.json", 4_000_000)
    ref = filing_ref(submission, cik, symbol, now)
    raw = await sec_download(client, cache, ref["document_url"], MAX_FILING_BYTES, decode=False)
    return {**ref, **(await asyncio.to_thread(cover_security, raw, symbol, venue)),
            "document_sha256": hashlib.sha256(raw).hexdigest(), "verified_at": now.isoformat()}


def valid_cover(proof, row, now):
    """Validate a checksummed normalized receipt before admitting the candidate."""
    symbol, venue = row["symbol"], row["exchange"]
    cik = int(row["identity"]["security_id"].split(":")[1])
    filed = date.fromisoformat(proof["filing_date"])
    from datetime import datetime
    seen = datetime.fromisoformat(proof["verified_at"])
    accession = proof["accession"]
    path = f"{ARCHIVES}{cik}/{accession.replace('-', '')}/"
    url = proof["document_url"]
    if not (proof["cik"] == cik and proof["symbol"] == symbol and proof["venue"] == venue
            and proof["form"].removesuffix("/A") in FORMS
            and now.date() - timedelta(days=MAX_FILING_AGE) <= filed <= seen.date() <= now.date()
            and seen.tzinfo is not None and seen <= now
            and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
            and url.startswith(path) and re.fullmatch(r"[A-Za-z0-9_-]+\.html?", url[len(path):], re.I)
            and re.fullmatch(r"[0-9a-f]{64}", proof["document_sha256"])
            and proof["context"] and proof["exchange_title"].casefold() in EXCHANGES.get(venue, set())
            and COMMON.search(proof["security_title"])
            and common_equity({"name": proof["security_title"]}, require_cap=False)):
        raise ValueError("Invalid SEC cover receipt")
    return proof
