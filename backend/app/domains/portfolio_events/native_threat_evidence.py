"""Validate native research against a server-frozen scope and publication window."""

from datetime import timedelta
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.domains.scorecards.market_archive import timestamp

SCORE_VERSION = "native-threat-event-v1"
LOOKBACK = timedelta(days=7)
PRIMARY = {
    "india": {"nseindia.com", "bseindia.com", "sebi.gov.in"},
    "us": {"sec.gov", "nyse.com", "nasdaqtrader.com", "finra.org"},
}
NEWS = {"reuters.com", "apnews.com", "business-standard.com", "thehindubusinessline.com"}
CRITICAL_NOTICE = re.compile(
    r"^(?:suspension of trading|delisting order|admission of insolvency petition|"
    r"cancellation of registration|order revoking registration)\b", re.I,
)
NON_FINAL_NOTICE = re.compile(r"\b(?:lifted|revoked|withdrawn|rescinded|proposal|draft|review)\b", re.I)


class RelayModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Source(RelayModel):
    url: str = Field(min_length=12, max_length=1000)
    published_at: AwareDatetime
    checked_at: AwareDatetime
    fact: str = Field(min_length=20, max_length=600)


class Assessment(RelayModel):
    row_id: str = Field(min_length=1, max_length=12)
    listing: str = Field(min_length=1, max_length=100)
    identity: str | None = Field(max_length=512)
    recommendation: Literal["No Exit Signal", "Monitor", "Urgent Exit Review", "Unverified"]
    likelihood: int | None = Field(default=None, ge=1, le=5, strict=True)
    impact: int | None = Field(default=None, ge=0, le=5, strict=True)
    confidence: Literal["low", "medium", "high"] | None = None
    analysis: str = Field(min_length=30, max_length=1200)
    horizon: str = Field(default="Next two exchange sessions", min_length=1, max_length=100)
    changes: str | None = Field(default=None, max_length=400)
    sources: list[Source] = Field(max_length=5)


class PublicationScope(RelayModel):
    lease: UUID
    market: Literal["india", "us"]
    revision_id: int | None = Field(ge=1)
    roster_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Publication(PublicationScope):
    score_version: Literal["native-threat-event-v1"]
    rows: list[Assessment] = Field(max_length=1500)
    failure: Literal["plan_limit", "research_unavailable", "executor_unavailable"] | None = None

    @model_validator(mode="after")
    def failed_request_has_no_rows(self):
        if self.failure and self.rows:
            raise ValueError("A failed execution may not submit assessment rows")
        return self


def host_group(url, market):
    try:
        value = urlsplit(url)
        host = value.hostname or ""
    except ValueError:
        return None
    if (value.scheme != "https" or value.netloc != host or value.fragment or not value.path
            or "\\" in url or any(ord(char) < 33 for char in url)):
        return None
    return next((root for root in PRIMARY[market] | NEWS if host == root or host.endswith("." + root)), None)


def unverified(expected, reason, sources=()):
    return {**expected, "recommendation": "Unverified", "score": None, "severity": None,
            "confidence": None, "analysis": reason, "sources": list(sources)}


def evaluate_row(expected, submitted, *, market, cutoff, now, archived):
    if not expected["identity"]:
        return unverified(expected, expected.get("gap") or "Exact listing identity is unavailable.")
    sources = []
    verified_source_urls = set()
    for source in submitted.sources if submitted else []:
        group = host_group(source.url, market)
        if group and cutoff - LOOKBACK <= source.published_at <= cutoff and source.published_at <= source.checked_at <= now:
            archive = archived.get(source.url)
            archive_match = archive is not None and timestamp(archive.get("published_at")) == source.published_at
            if archive_match:
                verified_source_urls.add(source.url)
            sources.append({**source.model_dump(mode="json"), "primary": group in PRIMARY[market],
                            "archive_match": archive_match,
                            "fact": archive["reason"] if archive_match else source.fact})
    # Qualification relies on an exact-identity primary notice already retained
    # by the server. Model confidence, severity and recommendation cannot open
    # an urgent review on their own, or suppress one already established here.
    critical = next((record for record in archived.values() if CRITICAL_NOTICE.search(record.get("reason", ""))
                     and not NON_FINAL_NOTICE.search(record["reason"])), None)
    if critical:
        result = critical_result(expected, market, sources, critical)
        if (submitted and submitted.recommendation in {"Monitor", "Urgent Exit Review"} and submitted.confidence
                and submitted.likelihood and submitted.impact and critical["source_url"] in verified_source_urls):
            result.update(score=4 * submitted.likelihood * submitted.impact, likelihood=submitted.likelihood,
                          impact=submitted.impact, confidence=submitted.confidence, horizon=submitted.horizon,
                          changes=submitted.changes)
        return result
    if not submitted:
        return unverified(expected, "The native task returned no evidence for this listing.")
    if submitted.recommendation == "Unverified":
        return unverified(expected, submitted.analysis, sources)
    if not verified_source_urls or submitted.confidence is None or submitted.likelihood is None or submitted.impact is None:
        return unverified(expected, "No matching primary publication in the saved evidence window. " + submitted.analysis, sources)
    # An individual filing can't attest that all issuer, sector, and market
    # channels were searched through the cutoff. Preserve that coverage gap.
    if submitted.recommendation == "No Exit Signal" or submitted.impact == 0:
        return unverified(expected, "Full-window primary source coverage is unavailable. " + submitted.analysis, sources)
    score = 4 * submitted.likelihood * submitted.impact
    severity = "high" if score >= 64 else "elevated" if score >= 36 else "low"
    return {**expected, "recommendation": "Monitor", "score": score, "severity": severity,
            "likelihood": submitted.likelihood, "impact": submitted.impact,
            "confidence": submitted.confidence, "analysis": submitted.analysis,
            "horizon": submitted.horizon, "changes": submitted.changes, "sources": sources}


def critical_result(expected, market, sources, critical):
    url, published = critical["source_url"], critical["published_at"]
    verified_source = next((item for item in sources if item["url"] == url and item["archive_match"]), None)
    if verified_source is None:
        verified_source = {"url": url, "fact": critical["reason"], "published_at": published,
                           "checked_at": critical["received_at"], "primary": True, "archive_match": True}
    sources = [verified_source] + [item for item in sources if item["url"] != url]
    result = {**expected, "recommendation": "Urgent Exit Review", "score": None, "severity": "critical",
              "confidence": "high", "analysis": critical["reason"], "sources": sources}
    if expected["held"]:
        key = f"credx:native-threat:{market}:{expected['listing']}:{expected['identity']}:{critical['source_url']}"
        result["alert"] = {"id": str(uuid5(NAMESPACE_URL, key)), "source_url": critical["source_url"],
                           "published_at": critical["published_at"], "title": critical["reason"]}
    return result


def evaluate(roster, publication, *, cutoff, now, archived):
    expected = {row["row_id"]: row for row in roster}
    submissions = {}
    for row in publication.rows:
        original = expected.get(row.row_id)
        if (not original or row.row_id in submissions
                or (row.listing, row.identity) != (original["listing"], original["identity"])):
            raise ValueError("A returned row is duplicated or disagrees with the frozen listing identity.")
        submissions[row.row_id] = row
    rows = [evaluate_row(row, submissions.get(row["row_id"]), market=publication.market,
                         cutoff=cutoff, now=now, archived=archived.get((row["listing"], row["identity"]), {}))
            for row in roster]
    quality = coverage_counts(rows)
    assessed = quality["complete"] + quality["provisional"]
    if publication.failure:
        status = "failed"
    elif not assessed:
        status = "unverified"
    else:
        status = "completed" if quality["complete"] == len(rows) else "partial"
    return status, {"rows": rows, "assessed": assessed, "expected": len(rows), "score_version": SCORE_VERSION}


def coverage_counts(rows):
    complete = sum(row.get("score") is not None for row in rows)
    unassessed = sum(row["recommendation"] == "Unverified" for row in rows)
    return {"complete": complete, "provisional": len(rows) - complete - unassessed, "unassessed": unassessed}
