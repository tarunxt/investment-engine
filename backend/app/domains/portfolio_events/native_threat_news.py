"""Versioned native news-only assessment; no network or financial-action authority.

The authenticated native worker attests to research, not independent archive
verification. Keep the official score null and the legacy evidence quality
unqualified. News coverage and the manual score are separate projections.
"""
from datetime import date, datetime, time, timedelta, UTC
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator

from .native_threat_evidence import LOOKBACK, PublicationScope, RelayModel, timestamp, unverified
from .native_threat_engine import public_review_url, valid_packet

VERSION = "native-threat-news-v1"
LABEL = "News-based LLM assessment"
LIMITATION = "Native news research only; not exchange-verified and not a guarantee of complete disclosure coverage. Manual review only."
ADVERSE = "News reviewed — material adverse news found"
CLEAR = "News reviewed — no material adverse news found"
PARTIAL = "Partial news coverage"
UNAVAILABLE = "News unavailable / unassessed"
STATES = (ADVERSE, CLEAR, PARTIAL, UNAVAILABLE)
RECOMMENDATIONS = ("No Exit Signal", "Monitor", "Urgent Exit Review", "Unverified")
# Deliberately separate from the historical archive trust list. URLs are never
# fetched by the server and this list is not a claim of independent verification.
NEWS_HOSTS = {"reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "cnbc.com", "finance.yahoo.com",
              "business-standard.com", "thehindubusinessline.com", "thehindu.com", "economictimes.indiatimes.com",
              "livemint.com", "moneycontrol.com", "financialexpress.com", "indianexpress.com", "bloomberg.com",
              "theguardian.com", "investing.com", "marketwatch.com", "abcnews.go.com", "npr.org", "forbes.com"}
FORBIDDEN_HOSTS = {"sec.gov", "nseindia.com", "nseindia.in", "nse.in", "bseindia.com", "nyse.com", "nasdaq.com",
                   "nasdaqtrader.com", "finra.org", "sedarplus.ca", "edgar-online.com", "otcmarkets.com"}
GOVERNMENT = {"pib.gov.in", "rbi.org.in", "sebi.gov.in", "cci.gov.in", "justice.gov", "ftc.gov", "fda.gov",
              "nhtsa.gov", "federalreserve.gov", "cftc.gov", "treasury.gov", "commerce.gov", "whitehouse.gov"}


def belongs(host, roots):
    return any(host == root or host.endswith("." + root) for root in roots)


def allowed(url, channel):
    host = public_review_url(url)
    if not host or belongs(host, FORBIDDEN_HOSTS):
        return False
    path = urlsplit(url).path.lower()
    if (path.endswith(".pdf") or any(word in path for word in ("/filings", "/edgar", "/archives", "/disclosures", "/sec-filings", "/regulatory-filings"))):
        return False
    if channel == "independent_news":
        return belongs(host, NEWS_HOSTS)
    if channel == "regulators":
        # Government public news/press releases only, not a filing or order index.
        return belongs(host, GOVERNMENT) and any(x in path for x in ("press", "news", "release", "prid", "/opa/pr/"))
    return channel == "issuer_ir" and not belongs(host, GOVERNMENT | NEWS_HOSTS) and (any(x in path for x in ("press", "news", "release")) or host.startswith(("investor.", "investors.", "ir.")))


def in_window(source, cutoff):
    published = timestamp(source.get("published_at"))
    if published:
        return cutoff - LOOKBACK <= published <= cutoff
    # A date-only report is eligible only if its entire possible UTC interval
    # (all civil time zones) is inside the review window. Never impute a time.
    try:
        day = datetime.combine(date.fromisoformat(source.get("publication_date_text")), time.min, UTC)
    except (ValueError, TypeError):
        return False
    return cutoff - LOOKBACK <= day - timedelta(hours=14) and day + timedelta(hours=36) <= cutoff


def source_identity_match(expected, source):
    """Native subject binding, not independent verification of article contents.

    Row-level identity equality alone cannot prove an article is about that
    issuer. Require the source's factual observation to identify the exact
    listing (or its saved issuer name); never use the enclosing row as proof.
    Short or ambiguous tickers require a venue-qualified symbol or cashtag.
    """
    listing = expected.get("listing") or ""
    identity = expected.get("identity")
    fact = source.get("fact") or ""
    if not identity or ":" not in listing or not isinstance(fact, str):
        return False
    _, symbol = listing.split(":", 1)
    if not symbol:
        return False

    # The native worker may format a source observation as
    # "VENUE:SYMBOL: <article observation>". That leading label is supplied
    # from the frozen row, not by the article. Counting it as attribution
    # permits an otherwise unrelated article to qualify. Strip leading
    # exact row labels (including bracketed/explicit label variants) before
    # searching for issuer attribution in the substantive observation.
    labels = [listing, "$" + symbol, symbol, identity, str(expected.get("name") or "")]
    alternatives = "|".join(re.escape(v) for v in sorted(set(filter(None, labels)), key=len, reverse=True))
    tag = r"(?:listing|issuer|ticker|symbol|security|stock)(?:\s*[:=]\s*|\s+)"
    label = rf"(?:(?:{tag})?(?:\[(?:{alternatives})\]|\((?:{alternatives})\))\s*(?:[:=—–-]\s*)?|(?:{tag})?(?:{alternatives})\s*[:=—–-]\s*)"
    fact = re.sub(rf"^(?:\s*{label})+", "", fact, flags=re.IGNORECASE).strip()

    def literal(value, text, flags=0):
        return bool(value and re.search(r"(?<![\w.])" + re.escape(value) + r"(?!\w|\.[A-Za-z0-9])", text, flags))

    if literal(listing, fact, re.IGNORECASE) or literal("$" + symbol, fact, re.IGNORECASE):
        return True
    if identity.startswith("IN") and literal(identity, fact, re.IGNORECASE):
        return True
    if len(symbol) >= 5 and literal(symbol, fact):
        return True
    # A name supplied by a saved, identity-admitted Stage 2 roster is
    # usable; generic one-token names or a ticker alone are not aliases.
    def words(value):
        normalized = re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
        return re.sub(r"(?:\s+(?:limited|ltd|incorporated|inc|corporation|corp|plc|llc))+$", "", normalized)
    name = words(str(expected.get("name") or ""))
    return len(name.split()) >= 2 and name != words(listing) and literal(name, words(fact))


def checkpoint_source(source, *, expected, cutoff, claimed_at, now):
    record = source.model_dump(mode="json")
    okay = not source.index_url and allowed(source.url, source.review_channel)
    checked = claimed_at <= source.checked_at <= now and (source.published_at is None or source.published_at <= source.checked_at)
    window = in_window(record, cutoff)
    issuer = source_identity_match(expected, record)
    return {**record, "url": source.url if okay else None, "index_url": None, "primary": False,
            "archive_match": False, "eligible_context": bool(issuer and okay and checked and window),
            "news_subject_match": issuer,
            "window_match": window, "retrieval_match": checked, "verification": "native_news_only",
            "source_quality": {"independent_news": "Independent news (native reviewed)", "issuer_ir": "Issuer statement (native reviewed)",
                               "regulators": "Government press release (native reviewed)"}.get(source.review_channel) if okay else None,
            "rejection": ("Source observation lacks exact frozen issuer attribution" if not issuer else
                          None if okay and checked and window else "Disallowed source, unverified date or retrieval/window mismatch")}


def review_bound_urls(review, sources, expected=None):
    """A generic or unrelated news page cannot certify review of a listing."""
    return {source.get("url") for source in sources if source.get("eligible_context")
            and source.get("verification") == "native_news_only"
            and source.get("review_channel") == review.get("channel")
            and source.get("url") and (expected is None or source_identity_match(expected, source))}


def checkpoint_review(review, *, sources, cutoff, claimed_at, now):
    record = review.model_dump(mode="json")
    urls = [url for url in review.urls if allowed(url, review.channel)]
    window = review.window_start == cutoff - LOOKBACK and review.window_end == cutoff
    checked = max(cutoff, claimed_at) <= review.checked_at <= now
    bound = set(urls) & review_bound_urls(record, sources)
    return {**record, "urls": urls, "window_match": window, "retrieval_match": checked,
            "news_subject_bound_urls": sorted(bound),
            "coverage_recorded": bool(review.outcome == "complete" and window and checked and urls and len(urls) == len(review.urls) == len(set(urls)) and bound == set(urls)),
            "verification": "native_news_review_only"}


class NewsAssessment(RelayModel):
    row_id: str = Field(min_length=1, max_length=12)
    listing: str = Field(min_length=1, max_length=100)
    identity: str | None = Field(max_length=512)
    recommendation: Literal["No Exit Signal", "Monitor", "Urgent Exit Review", "Unverified"]
    news_status: Literal[ADVERSE, CLEAR, PARTIAL, UNAVAILABLE]
    event_status: Literal["confirmed", "allegation", "conflicting", "none"]
    analysis: str = Field(min_length=30, max_length=1200)
    event: str | None = Field(default=None, max_length=600)
    likelihood: int | None = Field(default=None, ge=1, le=5, strict=True)
    impact: int | None = Field(default=None, ge=0, le=5, strict=True)
    confidence: Literal["low", "medium", "high"] | None = None
    research_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    source_urls: list[str] = Field(default_factory=list, max_length=12)


class NewsPublication(PublicationScope):
    score_version: Literal[VERSION]
    rows: list[NewsAssessment] = Field(max_length=1500)
    failure: Literal["plan_limit", "research_unavailable", "executor_unavailable"] | None = None

    @model_validator(mode="after")
    def failure_rows(self):
        if self.failure and self.rows:
            raise ValueError("A failed execution may not submit assessment rows")
        return self


def blank(expected, reason):
    return {**unverified(expected, reason), "quality": "unassessed", "assessment_type": LABEL,
            "news_status": UNAVAILABLE, "news_limitation": LIMITATION, "news_score": None,
            "event_status": "none", "financial_action_qualified": False}


def evaluate_row(expected, submitted, packet):
    row = blank(expected, "Exact listing identity or matching native news checkpoint is unavailable.")
    if not expected.get("identity") or not submitted or not valid_packet(packet) or submitted.research_digest != packet["digest"]:
        return row
    if (packet.get("listing"), packet.get("identity")) != (expected["listing"], expected["identity"]):
        return row
    packet_sources = packet.get("sources", [])
    def matched_review(r):
        return set(r.get("urls") or []) & review_bound_urls(r, packet_sources, expected)
    # A resumed pre-fix checkpoint may have a stored complete flag. Keep its
    # digest and bytes intact; only the new publication projection is fenced.
    reviews = [{**r, "news_subject_bound_urls": sorted(matched_review(r)),
                "coverage_recorded": bool(r.get("coverage_recorded") and matched_review(r)
                                          and matched_review(r) == set(r.get("urls") or []))}
               for r in packet.get("reviews", [])]
    full = any(r.get("channel") == "independent_news" and r.get("coverage_recorded")
               and r.get("verification") == "native_news_review_only" and matched_review(r)
               and matched_review(r) == set(r["urls"]) for r in reviews)
    observed = any(r.get("window_match") and r.get("retrieval_match") and matched_review(r)
                   and r.get("outcome") != "unavailable" for r in reviews)
    requested = set(submitted.source_urls)
    sources, conflicts = {}, set()
    for source in packet_sources:
        url = source.get("url")
        if not source.get("eligible_context") or source.get("verification") != "native_news_only" or url not in requested or not source_identity_match(expected, source):
            continue
        if url in sources and sources[url] != source:
            conflicts.add(url)
        sources[url] = source
    for url in conflicts:
        sources.pop(url, None)
    all_cited = set(sources) == requested
    adverse = bool(sources and all_cited and submitted.event and submitted.event_status != "none" and submitted.impact != 0)
    independent = any(s.get("review_channel") == "independent_news" for s in sources.values())
    if submitted.news_status == CLEAR and full and all_cited and submitted.event_status == "none" and not submitted.event and submitted.impact in (None, 0) and submitted.recommendation == "No Exit Signal":
        coverage, recommendation = CLEAR, "No Exit Signal"
    elif submitted.news_status in (ADVERSE, PARTIAL) and adverse:
        coverage = ADVERSE if full and submitted.news_status == ADVERSE else PARTIAL
        # Urgent is a manual news review only; an existing official urgent
        # alert still requires its old independent authorization path.
        recommendation = "Urgent Exit Review" if (submitted.recommendation == "Urgent Exit Review" and
            submitted.event_status == "confirmed" and independent and submitted.confidence == "high" and
            submitted.likelihood is not None and submitted.impact is not None and 4 * submitted.likelihood * submitted.impact >= 64) else "Monitor"
    elif observed or sources:
        coverage, recommendation = PARTIAL, "Unverified"
    else:
        coverage, recommendation = UNAVAILABLE, "Unverified"
    # Keep the original private checkpoint, including rejection detail, but
    # don't project an unsupported adverse-event narrative as an issuer fact.
    binding_gap = any(source.get("url") in requested and not source_identity_match(expected, source)
                      for source in packet_sources) or any(r.get("urls") and matched_review(r) != set(r["urls"]) for r in reviews)
    analysis = ("The cited source or review could not be tied to the exact frozen issuer; no adverse or clear conclusion is qualified."
                if binding_gap and recommendation == "Unverified" else submitted.analysis)
    if coverage == UNAVAILABLE:
        return {**row, "analysis": analysis, "news_reviews": reviews, "research_digest": packet["digest"]}
    confidence = submitted.confidence if submitted.event_status in ("confirmed", "none") else "low"
    score = None
    if adverse and recommendation != "Unverified" and confidence and submitted.likelihood and submitted.impact is not None and submitted.event_status == "confirmed":
        score = 4 * submitted.likelihood * submitted.impact
    elif coverage == CLEAR:
        score = 0
    return {**row, "news_status": coverage, "recommendation": recommendation, "analysis": analysis,
            "event": submitted.event if adverse else None, "event_status": submitted.event_status if adverse else "none",
            "news_score": score, "news_severity": ("high" if score >= 64 else "elevated" if score >= 36 else "low") if score is not None else None,
            "likelihood": submitted.likelihood if adverse else None, "impact": submitted.impact if adverse else None,
            "confidence": confidence if recommendation != "Unverified" else None,
            "quality": "provisional" if recommendation != "Unverified" else "unassessed",
            "sources": list(sources.values()), "research_digest": packet["digest"], "news_reviews": reviews}


def counts(rows):
    return {state: sum(row.get("news_status") == state for row in rows) for state in STATES}


def recommendation_counts(rows):
    return {state: sum(row.get("recommendation") == state for row in rows) for state in RECOMMENDATIONS}


def evaluate(roster, publication, research):
    expected = {row["row_id"]: row for row in roster}
    submitted = {}
    for row in publication.rows:
        original = expected.get(row.row_id)
        if not original or row.row_id in submitted or (row.listing, row.identity) != (original["listing"], original["identity"]):
            raise ValueError("A returned row is duplicated or disagrees with the frozen listing identity.")
        submitted[row.row_id] = row
    rows = [evaluate_row(row, submitted.get(row["row_id"]), research.get(row["row_id"])) for row in roster]
    quality = counts(rows)
    assessed = len(rows) - quality[UNAVAILABLE]
    status = "failed" if publication.failure else "completed" if quality[ADVERSE] + quality[CLEAR] == len(rows) else "partial" if assessed else "unverified"
    return status, {"rows": rows, "score_version": VERSION, "assessed": assessed, "expected": len(rows),
                    "research_packet": research, "news_coverage": quality, "assessment_type": LABEL}

