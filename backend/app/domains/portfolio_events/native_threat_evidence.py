"""Validate native research against a server-frozen scope and publication window."""

from datetime import datetime, timedelta, timezone
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

def timestamp(value):
    # Strict timezone-aware parsing; no broker or DB dependency in evidence policy.
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc) if stamp.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


SCORE_VERSION = "native-threat-event-v1"
LOOKBACK = timedelta(days=7)
REVIEW_CHANNELS = {"issuer_ir", "regulators", "independent_news"}
PRIMARY = {
    "india": {"nseindia.com", "nsearchives.nseindia.in", "archives.nseindia.in", "www.nseindia.in", "nseindia.in", "www.nse.in", "bseindia.com", "sebi.gov.in"},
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


class NativeResearchSource(RelayModel):
    url: str = Field(min_length=12, max_length=1000)
    published_at: AwareDatetime | None = None
    publication_date_text: str | None = Field(default=None, max_length=100)
    checked_at: AwareDatetime
    fact: str = Field(min_length=20, max_length=600)
    # This is a native researcher observation, not a server-verified archive
    # match. An index URL links the reported dissemination time to its source.
    index_url: str | None = Field(default=None, max_length=1000)
    review_channel: Literal["issuer_ir", "regulators", "independent_news"] | None = None


class NativeResearchRow(RelayModel):
    row_id: str = Field(min_length=1, max_length=12)
    listing: str = Field(min_length=1, max_length=100)
    identity: str | None = Field(max_length=512)
    sources: list[NativeResearchSource] = Field(max_length=12)
    reviews: list["NativeReviewReceipt"] = Field(default_factory=list, max_length=3)
    base_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class NativeReviewReceipt(RelayModel):
    channel: Literal["issuer_ir", "regulators", "independent_news"]
    outcome: Literal["complete", "incomplete", "unavailable"]
    window_start: AwareDatetime
    window_end: AwareDatetime
    checked_at: AwareDatetime
    urls: list[Annotated[str, Field(min_length=12, max_length=1000)]] = Field(max_length=6)
    notes: str = Field(min_length=30, max_length=800)


NativeResearchRow.model_rebuild()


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
    sources: list[Source] = Field(max_length=12)
    coverage_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    research_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # Native research coverage is an explicit review attestation, not an
    # independent primary source receipt.
    reviewed_channels: list[Literal["issuer_ir", "regulators", "independent_news"]] = Field(default_factory=list, max_length=3)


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
    return next((root for root in PRIMARY[market] | NEWS if host == root or (not root.endswith(".in") and host.endswith("." + root))), None)


def unverified(expected, reason, sources=()):
    return {**expected, "recommendation": "Unverified", "score": None, "severity": None,
            "confidence": None, "analysis": reason, "sources": list(sources)}


def evaluate_row(expected, submitted, *, market, cutoff, now, archived, evidence=None, research=None):
    if not expected["identity"]:
        return unverified(expected, expected.get("gap") or "Exact listing identity is unavailable.")
    sources = []
    evidence = evidence or {}
    packet_indices = evidence.get("indices", [])
    # Only server-collected records are authoritative. Never fetch or trust a
    # task-supplied URL as a primary record. Keep conflicting dates distinct.
    qualified = dict(archived)
    for index in packet_indices:
        if (index.get("listing"), index.get("identity")) != (expected["listing"], expected["identity"]):
            continue
        for item in index.get("records", []):
            at, checked = timestamp(item.get("published_at")), timestamp(item.get("received_at"))
            if ((item.get("listing"), item.get("identity")) == (expected["listing"], expected["identity"])
                    and at and checked and cutoff - LOOKBACK <= at <= cutoff and at <= checked <= now):
                qualified.setdefault(item["source_url"], item)
    verified_source_urls = set()
    for source in submitted.sources if submitted else []:
        group = host_group(source.url, market)
        if group and cutoff - LOOKBACK <= source.published_at <= cutoff and source.published_at <= source.checked_at <= now:
            archive = qualified.get(source.url)
            timestamp_match = archive is not None and timestamp(archive.get("published_at")) == source.published_at
            archive_match = bool(timestamp_match and (source.url in archived or archive.get("document_sha256")))
            if archive_match:
                verified_source_urls.add(source.url)
            saved_source = {**source.model_dump(mode="json"), "primary": group in PRIMARY[market],
                            "archive_match": archive_match,
                            "fact": archive["reason"] if archive_match else source.fact}
            if archive_match and archive.get("document_sha256"):
                saved_source.update(document_sha256=archive["document_sha256"],
                                    excerpt=archive.get("excerpt"),
                                    document_checked_at=archive.get("document_checked_at"))
            if timestamp_match and not archive_match:
                saved_source["rejection"] = "Index timestamp matched but primary document was not verified"
            sources.append(saved_source)
        else:
            # Retain diagnostics without exposing an unsafe clickable URL.
            sources.append({"url": source.url if group else None, "published_at": source.published_at.isoformat(),
                            "checked_at": source.checked_at.isoformat(), "fact": source.fact,
                            "primary": False, "archive_match": False,
                            "rejection": "Unsupported source or publication/retrieval window mismatch"})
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
    research = research or {}
    research_matches = bool(research.get("digest")) and submitted.research_digest == research["digest"]
    researched_primary = { (s["url"], timestamp(s["published_at"])) for s in research.get("sources", [])
                          if s.get("eligible_context") and s.get("index_url") and s.get("primary") }
    cited_primary = {(s["url"], timestamp(s["published_at"])) for s in sources if s.get("primary") and not s.get("rejection")}
    if submitted.recommendation == "Unverified":
        return unverified(expected, submitted.analysis, sources)
    if research_matches and researched_primary.intersection(cited_primary) and not verified_source_urls:
        # Preserve useful native research after a server access failure. It
        # cannot establish numeric risk, absence of risk or critical action.
        return {**expected, "recommendation": "Monitor", "score": None, "severity": None,
                "quality": "provisional", "confidence": "low", "sources": sources,
                "research_digest": research["digest"],
                "analysis": "Native primary-source observation; independent server corroboration unavailable. " + submitted.analysis}
    reviewed = bool(evidence.get("digest")) and submitted.coverage_digest == evidence["digest"]
    independent_review = set(submitted.reviewed_channels) == REVIEW_CHANNELS
    available_indices = [item for item in packet_indices if item.get("response_sha256")
                         and timestamp(item.get("checked_at")) and cutoff <= timestamp(item["checked_at"]) <= now
                         and timestamp(item.get("window_start")) == cutoff - LOOKBACK
                         and timestamp(item.get("window_end")) == cutoff
                         and (item.get("listing"), item.get("identity")) == (expected["listing"], expected["identity"])]
    # A verified and fully bounded issuer index is affirmative coverage
    # evidence even when there were no filings in the window. We never infer
    # no risk from an empty/missing packet or from a single adverse filing.
    index_complete = bool(available_indices) and len(available_indices) == len(packet_indices) and all(
        index.get("complete") and index.get("documents_complete") for index in available_indices)
    # A single exchange index cannot attest to an unqueried dual listing.
    if market == "india":
        index_complete = index_complete and {i.get("channel") for i in available_indices} == {"NSE", "BSE"}
    if submitted.recommendation == "No Exit Signal" and submitted.impact == 0 and reviewed and index_complete and independent_review and submitted.confidence and submitted.likelihood:
        # Require explicit native review of all official event documents and
        # cite each of them at its archived timestamp. For a genuinely empty
        # date-filtered index there is no fictitious event citation.
        official_urls = {r["source_url"] for i in available_indices for r in i["records"]}
        if official_urls <= verified_source_urls:
            return {**expected, "recommendation": "No Exit Signal", "score": 0, "severity": "low",
                    "quality": "complete", "likelihood": submitted.likelihood, "impact": 0,
                    "confidence": submitted.confidence, "analysis": submitted.analysis,
                    "horizon": submitted.horizon, "changes": submitted.changes, "sources": sources,
                    "coverage_digest": evidence["digest"], "reviewed_channels": submitted.reviewed_channels,
                    "coverage_note": "Bounded official issuer indices verified; additional channels reviewed by native ChatGPT. Not a guarantee of no risk."}
    if reviewed and available_indices and (submitted.recommendation == "No Exit Signal" or not verified_source_urls or submitted.impact == 0):
        # A complete filing index is not the same as a complete assessment.
        # Distinguish the observed missing native-review or assessment inputs
        # from a failure to retrieve official filings. Do not change eligibility.
        if index_complete:
            gaps = []
            missing_channels = sorted(REVIEW_CHANNELS - set(submitted.reviewed_channels))
            if missing_channels:
                gaps.append("Independent review not declared for: " + ", ".join(missing_channels))
            if submitted.recommendation != "No Exit Signal":
                gaps.append("Native recommendation does not establish No Exit Signal")
            else:
                if submitted.impact != 0:
                    gaps.append("Explicit zero impact not supported or submitted")
                if submitted.confidence is None:
                    gaps.append("Assessment confidence not submitted")
                if submitted.likelihood is None:
                    gaps.append("Assessment likelihood not submitted")
                official_urls = {record["source_url"] for index in available_indices for record in index["records"]}
                if not official_urls <= verified_source_urls:
                    gaps.append("Not every official document was cited and matched")
            note = "Bounded official indices and documents verified; full assessment remains provisional. " + ". ".join(gaps) + ". "
        else:
            note = "Partial official index coverage; no reliable zero-risk or critical conclusion. "
        return {**expected, "recommendation": "Monitor", "score": None, "severity": None,
                "quality": "provisional", "confidence": "low", "sources": sources,
                "coverage_digest": evidence["digest"],
                "analysis": note + submitted.analysis}
    if not verified_source_urls or submitted.confidence is None or submitted.likelihood is None or submitted.impact is None:
        # A matched filing and an incomplete numeric assessment are different
        # failures. Retain the unassessed disposition and explain the observed
        # gap without denying archived evidence that was actually matched.
        gaps = []
        if not verified_source_urls:
            if index_complete and not any(index["records"] for index in available_indices):
                gaps.append("Bounded official indices contain no in-window documents to cite")
            else:
                gaps.append("No submitted citation matched a retained primary publication")
        if submitted.confidence is None:
            gaps.append("Assessment confidence not submitted")
        if submitted.likelihood is None:
            gaps.append("Assessment likelihood not submitted")
        if submitted.impact is None:
            gaps.append("Assessment impact not submitted")
        if index_complete:
            note = "Bounded official indices and documents verified; assessment remains unassessed. "
            if not reviewed:
                gaps.append("Coverage digest missing or mismatched")
            missing_channels = sorted(REVIEW_CHANNELS - set(submitted.reviewed_channels))
            if missing_channels:
                gaps.append("Independent review not declared for: " + ", ".join(missing_channels))
        elif verified_source_urls:
            note = "Matched primary publications retained; full-window official index coverage is not verified. Assessment remains unassessed. "
        else:
            note = "No matching primary publication in the saved evidence window. "
        return unverified(expected, note + ". ".join(gaps) + ". " + submitted.analysis, sources)
    # An individual filing can't attest that all issuer, sector, and market
    # channels were searched through the cutoff. Preserve that coverage gap.
    if submitted.recommendation == "No Exit Signal" or submitted.impact == 0:
        note = ("Bounded official indices and documents verified; assessment remains unassessed. Coverage digest missing or mismatched. "
                if index_complete and not reviewed else "Full-window primary source coverage is unavailable. ")
        return unverified(expected, note + submitted.analysis, sources)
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


def evaluate(roster, publication, *, cutoff, now, archived, evidence=None, research=None, genuine=False):
    expected = {row["row_id"]: row for row in roster}
    submissions = {}
    for row in publication.rows:
        original = expected.get(row.row_id)
        if (not original or row.row_id in submissions
                or (row.listing, row.identity) != (original["listing"], original["identity"])):
            raise ValueError("A returned row is duplicated or disagrees with the frozen listing identity.")
        submissions[row.row_id] = row
    rows = [evaluate_row(row, submissions.get(row["row_id"]), market=publication.market,
                         cutoff=cutoff, now=now, archived=archived.get((row["listing"], row["identity"]), {}),
                         evidence=(evidence or {}).get(row["row_id"]), research=(research or {}).get(row["row_id"]))
            for row in roster]
    for row in rows:
        packet = (evidence or {}).get(row["row_id"], {})
        submission = submissions.get(row["row_id"])
        # Preserve native declarations separately from qualified coverage. This
        # makes a conservative Unverified result distinguishable from missing
        # digest, omitted channels and missing exact official citations.
        if submission:
            research_row = (research or {}).get(row["row_id"], {})
            official_urls = {item["source_url"] for index in packet.get("indices", [])
                             for item in index.get("records", [])}
            matched_urls = {item["url"] for item in row.get("sources", []) if item.get("archive_match")}
            row["qualification_diagnostics"] = {
                "submitted_recommendation": submission.recommendation,
                "declared_reviewed_channels": submission.reviewed_channels,
                "missing_review_channels": sorted(REVIEW_CHANNELS - set(submission.reviewed_channels)),
                "submitted_likelihood": submission.likelihood,
                "submitted_impact": submission.impact,
                "submitted_confidence": submission.confidence,
                "coverage_digest_matches": bool(packet.get("digest") and submission.coverage_digest == packet["digest"]),
                "research_digest_matches": bool(research_row.get("digest") and submission.research_digest == research_row["digest"]),
                "official_documents": len(official_urls),
                "official_documents_cited_and_matched": len(official_urls & matched_urls),
            }
        if packet.get("digest"):
            row.setdefault("coverage_digest", packet["digest"])
            row["coverage_indices"] = [{key: index.get(key) for key in
                                        ("channel", "source_url", "checked_at", "window_start", "window_end",
                                         "complete", "documents_complete", "reason", "response_sha256")}
                                       for index in packet.get("indices", [])]
            # Context is displayed and retained, but never enters the
            # qualified source list or the score/critical-event decision.
            row["coverage_context"] = list(packet.get("context_records", [])) + [
                context for index in packet.get("indices", []) for context in index.get("context_records", [])]
            row["coverage_context_checks"] = packet.get("context_checks", [])
            if packet.get("gap"):
                row["coverage_gap"] = packet["gap"]
        row.setdefault("quality", "unassessed" if row["recommendation"] == "Unverified" else
                       "complete" if row.get("score") is not None else "provisional")
        if genuine:
            from .native_threat_engine import VERSION, genuine_gaps
            gaps, recorded = genuine_gaps(row, submission, row, market=publication.market, cutoff=cutoff, now=now,
                                           evidence=packet, research=(research or {}).get(row["row_id"]))
            # Keep individually supported adverse-event scores and verified
            # critical alerts; never label isolated evidence full-window complete.
            # A zero/no-exit disposition requires affirmative full coverage.
            if gaps and row["recommendation"] == "No Exit Signal":
                row.update(recommendation="Monitor", score=None, severity=None, confidence="low",
                           analysis="Genuine evidence coverage remains incomplete. " + row["analysis"])
            quality = "unassessed" if row["recommendation"] == "Unverified" else "provisional" if gaps else "complete"
            row.update(quality=quality, genuine_quality=quality, evidence_engine_version=VERSION)
            row.setdefault("qualification_diagnostics", {}).update(genuine_gaps=gaps, recorded_review_channels=recorded)
    quality = coverage_counts(rows)
    assessed = quality["complete"] + quality["provisional"]
    if publication.failure:
        status = "failed"
    elif not assessed:
        status = "unverified"
    else:
        status = "completed" if quality["complete"] == len(rows) else "partial"
    return status, {"rows": rows, "assessed": assessed, "expected": len(rows), "score_version": SCORE_VERSION,
                    "evidence_packet": evidence or {}, "research_packet": research or {}, "quality": quality}


def coverage_counts(rows):
    # Old immutable reports retain their historical semantics. New publications
    # count independently qualified full evidence, not merely a numeric score.
    complete = sum(row.get("genuine_quality", "complete" if row.get("score") is not None else "provisional") == "complete" for row in rows)
    unassessed = sum(row["recommendation"] == "Unverified" for row in rows)
    return {"complete": complete, "provisional": len(rows) - complete - unassessed, "unassessed": unassessed}
