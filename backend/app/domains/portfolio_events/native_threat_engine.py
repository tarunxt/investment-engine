"""Shared native evidence-engine policy. No I/O, credentials, model or order calls.

A published request is immutable. A successor must observe its own official index;
prior documents may only save parsing work after a fresh identical byte hash.
"""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .native_threat_evidence import LOOKBACK, NEWS, PRIMARY, REVIEW_CHANNELS, host_group, timestamp

VERSION = "native-evidence-engine-v1"
CHANNELS = {"india": {"NSE", "BSE"}, "us": {"SEC EDGAR"}}
REGULATORS = {"india": {"sebi.gov.in", "rbi.org.in", "mca.gov.in", "cci.gov.in"},
              "us": {"sec.gov", "finra.org", "ftc.gov", "justice.gov", "fda.gov", "nhtsa.gov", "federalreserve.gov", "cftc.gov"}}
HASH = re.compile(r"[a-f0-9]{64}")
TRANSIENT = re.compile(r"(?:Request timed out|Transport failure \((?:ConnectError|ReadError|WriteError|CloseError|NetworkError|RemoteProtocolError)\)|HTTP (?:502|503|504)|(?:Index not verified before|Not verified before) bounded (?:row|document) deadline)")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def valid_packet(value):
    return isinstance(value, dict) and bool(HASH.fullmatch(str(value.get("digest", "")))) and value["digest"] == digest({k: v for k, v in value.items() if k != "digest"})


def temporary_failure(reason):
    if not isinstance(reason, str):
        return False
    return TRANSIENT.fullmatch(reason.removeprefix("Primary index unavailable: ")) is not None


def recoverable_index(index):
    if index.get("complete") and index.get("response_sha256"):
        return any(not item.get("document_sha256") and temporary_failure(item.get("document_error"))
                   for item in index.get("records", []))
    # No retry on schema/pagination/identity failure or a refusal. A partially
    # indexed roster is not automatically substituted by a later conflicting index.
    return not index.get("records") and temporary_failure(index.get("reason"))


def recoverable(packet):
    return valid_packet(packet) and any(recoverable_index(i) for i in packet.get("indices", []))


def old_index_for(packet, row, channel, url):
    if not valid_packet(packet):
        return None
    matches = [i for i in packet.get("indices", []) if (i.get("listing"), i.get("identity"), i.get("channel"), i.get("source_url")) ==
               (row["listing"], row["identity"], channel, url)]
    return deepcopy(matches[0]) if len(matches) == 1 else None


def document_key(row):
    return (row.get("listing"), row.get("identity"), row.get("channel"), row.get("source_url"),
            timestamp(row.get("published_at")), row.get("reason"))


def archive_documents(history, *, market, cutoff, identities):
    """Read only already persisted, exact official records from bounded owner history.

    Conflicting previous byte hashes or excerpts are excluded; cache never grants
    index or document coverage without a new retrieval in the current request.
    """
    found, conflicts = {}, set()
    for request_id, published, result in history:
        if not published or not cutoff - timedelta(days=1) <= published <= cutoff:
            continue
        for packet in (result or {}).get("evidence_packet", {}).values():
            if not valid_packet(packet):
                continue
            for index in packet.get("indices", []):
                identity = (index.get("listing"), index.get("identity"))
                checked = timestamp(index.get("checked_at"))
                if (identity not in identities or index.get("channel") not in CHANNELS[market] or
                        not HASH.fullmatch(str(index.get("response_sha256", ""))) or not checked or checked > published):
                    continue
                for item in index.get("records", []):
                    key = document_key(item)
                    at, fetched = key[4], timestamp(item.get("document_checked_at"))
                    value = (item.get("document_sha256"), item.get("excerpt"))
                    if (key[:3] != (*identity, index["channel"]) or not at or not cutoff - LOOKBACK <= at <= cutoff or
                            not fetched or not at <= fetched <= published or host_group(item.get("source_url") or "", market) not in PRIMARY[market] or
                            not HASH.fullmatch(str(value[0] or "")) or value[0] != item.get("retrieved_sha256") or
                            not isinstance(value[1], str) or not value[1].strip()):
                        continue
                    if key in found and found[key][:2] != value:
                        conflicts.add(key)
                    else:
                        found.setdefault(key, (*value, str(request_id)))
    return {key: val for key, val in found.items() if key not in conflicts}


def reuse_excerpt(item, fetched_hash, cache):
    cached = cache.get(document_key(item))
    if cached and cached[0] == fetched_hash:
        return cached[1], cached[2]
    return None


def public_review_url(url):
    """Native-only text provenance; never pass it to a server HTTP client."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.netloc != host or not parsed.path or parsed.fragment or
                not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", host) or
                host.endswith((".local", ".internal", ".test", ".invalid", ".example")) or
                "\\" in url or any(ord(c) < 33 for c in url)):
            return None
        return host
    except (TypeError, ValueError):
        return None


def review_url_allowed(url, channel, market):
    host = public_review_url(url)
    if not host:
        return False
    if channel == "issuer_ir":
        # The native task must substantiate issuer linkage; never an archived
        # primary match or an independently verified issuer-domain registry.
        return True
    roots = REGULATORS[market] if channel == "regulators" else NEWS
    return any(host == root or host.endswith("." + root) for root in roots)


def review_record(review, *, market, cutoff, claimed_at, now):
    checked = timestamp(review.get("checked_at"))
    urls = review.get("urls", [])
    allowed = [url for url in urls if review_url_allowed(url, review["channel"], market)]
    window = timestamp(review.get("window_start")) == cutoff - LOOKBACK and timestamp(review.get("window_end")) == cutoff
    observed = bool(checked and max(cutoff, claimed_at) <= checked <= now)
    return {**review, "urls": allowed, "window_match": window, "retrieval_match": observed,
            "coverage_recorded": bool(review["outcome"] == "complete" and window and observed and allowed and len(allowed) == len(urls)
                                      and len(set(allowed)) == len(allowed)), "verification": "native_review_only"}


def genuine_gaps(expected, submitted, result, *, market, cutoff, now, evidence, research):
    """Evidence coverage is independent of whether an individual event was scored."""
    gaps = []
    evidence, research = evidence or {}, research or {}
    if not expected.get("identity"):
        gaps.append("identity")
    indices = evidence.get("indices", [])
    if not valid_packet(evidence) or not submitted or submitted.coverage_digest != evidence.get("digest"):
        gaps.append("official_digest")
    found = {i.get("channel") for i in indices}
    if found != CHANNELS[market] or len(indices) != len(CHANNELS[market]):
        gaps.append("official_channels")
    official = set()
    for index in indices:
        checked = timestamp(index.get("checked_at"))
        if ((index.get("listing"), index.get("identity")) != (expected["listing"], expected["identity"]) or
                not index.get("complete") or not index.get("documents_complete") or
                not HASH.fullmatch(str(index.get("response_sha256", ""))) or not checked or not cutoff <= checked <= now or
                timestamp(index.get("window_start")) != cutoff - LOOKBACK or timestamp(index.get("window_end")) != cutoff):
            gaps.append("official_index:" + str(index.get("channel")))
        for item in index.get("records", []):
            at, checked_doc = timestamp(item.get("published_at")), timestamp(item.get("document_checked_at"))
            if ((item.get("listing"), item.get("identity"), item.get("channel")) != (expected["listing"], expected["identity"], index.get("channel")) or
                    not at or not cutoff - LOOKBACK <= at <= cutoff or not checked_doc or not cutoff <= checked_doc <= now or
                    not HASH.fullmatch(str(item.get("document_sha256", ""))) or item.get("document_sha256") != item.get("retrieved_sha256") or
                    host_group(item.get("source_url") or "", market) not in PRIMARY[market]):
                gaps.append("official_document")
            official.add((item.get("source_url"), at))
    matched = {(s.get("url"), timestamp(s.get("published_at"))) for s in result.get("sources", []) if s.get("archive_match")}
    if not official <= matched:
        gaps.append("official_citations")
    if not submitted or not valid_packet(research) or submitted.research_digest != research.get("digest") or (research.get("listing"), research.get("identity")) != (expected["listing"], expected["identity"]):
        gaps.append("native_research_digest")
    reviews = research.get("reviews", [])
    recorded = {r["channel"] for r in reviews if r.get("coverage_recorded") is True}
    declared = set(submitted.reviewed_channels) if submitted else set()
    for channel in sorted(REVIEW_CHANNELS - (recorded & declared)):
        gaps.append("native_review:" + channel)
    if not submitted or submitted.likelihood is None or submitted.impact is None or submitted.confidence is None:
        gaps.append("assessment_inputs")
    if result.get("score") is None:
        gaps.append("qualified_score")
    return sorted(set(gaps)), sorted(recorded)
