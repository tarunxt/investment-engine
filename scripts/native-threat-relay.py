"""Claim and publish one Cred-X native request without exposing worker credentials."""

import argparse
from datetime import UTC, datetime
import json
import re
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_urlsafe
import sys
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domains.portfolio_events.native_threat_proof import ATTEMPT_HEADER, BRANCH, HEADER, receipt_path, worker_digest

BASE = "https://api.cred-x.in/portfolio-threat-relay"
SCOPE_FIELDS = ("request_id", "market", "trigger", "sequence", "revision_id", "capture_id", "scheduled_for")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def save(path, value):
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(value, stream)
    os.replace(stream.name, path)


def open_state(directory, request_id, attempt, *, create):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077 or directory.stat().st_uid != os.getuid():
        raise ValueError("Use a private working directory owned by this task.")
    path = directory / f"{request_id}-{attempt}.json"
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            raise ValueError("The credential state must be private.")
        return path, json.loads(path.read_text())
    if not create:
        raise ValueError("No private state exists. Prepare this exact request first.")
    state = {"token": token_urlsafe(32)}
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(state, stream)
    except FileExistsError:
        return open_state(directory, request_id, attempt, create=False)
    return path, state


def relay_call(request_id, attempt, token, path, *, body=None, retry_proof=False, timeout=20):
    headers = {"Authorization": f"Bearer {token}", HEADER: str(request_id), ATTEMPT_HEADER: str(attempt)}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(BASE + path, json.dumps(body).encode() if body is not None else None, headers)
    opener = build_opener(NoRedirect())
    for retry in range(8):
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            retry_codes = {401, 429, 502, 503, 504} if retry_proof else {429, 502, 503, 504}
            if exc.code not in retry_codes or retry == 7:
                raise
        sleep(min(30, 3 * 2**retry))


def claim(request_id, attempt, path, state):
    stored = state.get("claim")
    # Never infer a live claim from a cached private packet. The exact proof
    # must still authenticate and the server must confirm the current fence.
    packets = relay_call(request_id, attempt, state["token"], "/claim", body={"request_id": str(request_id)},
                         retry_proof=True)["requests"]
    if len(packets) != 1 or packets[0]["request_id"] != str(request_id):
        raise ValueError("Cred-X returned a different request.")
    packet = packets[0]
    if stored and any(stored[key] != packet[key] for key in SCOPE_FIELDS):
        raise ValueError("The server receipt differs from the saved request scope.")
    if packet.get("lease"):
        state["claim"] = packet
    else:
        state.pop("claim", None)
    if stored or "claim" in state:
        save(path, state)
    return {key: value for key, value in packet.items() if key != "lease"}


def heartbeat(request_id, attempt, path, state):
    scope = state.get("claim")
    if not scope:
        raise ValueError("Claim the exact request before renewing its lease.")
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    receipt = relay_call(request_id, attempt, state["token"], f"/requests/{request_id}/ready",
                         body={**body, "heartbeat": True})
    if any(receipt[key] != scope[key] for key in SCOPE_FIELDS) or receipt.get("status") not in {"running", "awaiting_publication"}:
        raise ValueError("The heartbeat did not verify the current request.")
    scope["lease_until"] = receipt["lease_until"]
    save(path, state)
    return receipt


def frozen_rows(scope):
    rows = scope["rows"]
    indexed = {row["row_id"]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Claimed roster contains duplicate row IDs.")
    return indexed


def private_map(path, indexed, valid):
    if not path.exists() and not path.is_symlink():
        return {}
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid():
        raise ValueError("Checkpoint must be a private regular file owned by this task.")
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or any(key not in indexed or not valid(value) for key, value in data.items()):
        raise ValueError("Checkpoint does not match the exact claimed roster.")
    return data


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def valid_packet(value):
    if not isinstance(value, dict) or not valid_digest(value.get("digest")):
        return False
    content = {key: item for key, item in value.items() if key != "digest"}
    return value["digest"] == sha256(json.dumps(content, sort_keys=True, separators=(",", ":"),
                                                ensure_ascii=False).encode()).hexdigest()


def merge_checkpoint(prior, received, valid):
    if any(not valid(value) or (key in prior and prior[key] != value) for key, value in received.items()):
        raise ValueError("Checkpoint changed or failed digest validation; retain the previous immutable receipt.")
    prior.update(received)


def collect(request_id, attempt, state, report_path, *, held_only=False):
    scope = state.get("claim")
    if not scope:
        raise ValueError("Claim the exact request before collecting.")
    if scope.get("score_version") == "native-threat-news-v1":
        raise ValueError("News-only claim: use native research checkpoints, not official evidence collection/review.")
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    indexed = frozen_rows(scope)
    packet = private_map(report_path, indexed, valid_packet)
    # Each row can be collected and researched independently. Process held
    # rows before contenders and resume the same private, immutable receipt.
    rows = [row for row in sorted(indexed.values(), key=lambda row: not row["held"])
            if (row["held"] or not held_only) and row["row_id"] not in packet]
    for offset in range(0, len(rows), 8):
        keys = [row["row_id"] for row in rows[offset:offset + 8]]
        result = relay_call(request_id, attempt, state["token"], f"/requests/{request_id}/ready",
                             body={**body, "collect_rows": keys}, timeout=90)
        received = result.get("evidence", {})
        if result.get("request_id") != str(request_id) or set(received) != set(keys):
            raise ValueError("Evidence checkpoint did not match the claimed rows.")
        merge_checkpoint(packet, received, valid_packet)
        save(report_path, packet)
    return {"request_id": str(request_id), "evidence_rows": len(packet),
            "held_evidence_rows": sum(row["held"] and key in packet for key, row in indexed.items()),
            "expected": len(indexed), "held_expected": sum(row["held"] for row in indexed.values())}


def recover(request_id, attempt, state, report_path, *, held_only=False):
    """One server-fenced targeted repair, not a new scan or publication."""
    scope = state.get("claim")
    if not scope:
        raise ValueError("Claim the exact request before recovery.")
    if scope.get("score_version") == "native-threat-news-v1":
        raise ValueError("News-only claim: use native research checkpoints, not official evidence collection/review.")
    indexed = frozen_rows(scope)
    packet = private_map(report_path, indexed, valid_packet)
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    # Server independently checks transient eligibility, attempt bound and scope.
    # Read only incomplete checkpoints without a previous recovery lineage.
    keys = [row["row_id"] for row in sorted(indexed.values(), key=lambda row: not row["held"])
            if (row["held"] or not held_only) and row["row_id"] in packet
            and not packet[row["row_id"]].get("recovered_from_digest")
            and any(not i.get("complete") or not i.get("documents_complete") for i in packet[row["row_id"]].get("indices", []))]
    repaired = 0
    for offset in range(0, len(keys), 8):
        batch = keys[offset:offset + 8]
        result = relay_call(request_id, attempt, state["token"], f"/requests/{request_id}/ready",
                             body={**body, "recover_rows": batch}, timeout=90)
        received = result.get("evidence", {})
        if result.get("request_id") != str(request_id) or set(received) != set(batch):
            raise ValueError("Recovery did not match the claimed rows.")
        for key, value in received.items():
            if not valid_packet(value) or (value != packet[key] and value.get("recovered_from_digest") != packet[key]["digest"]):
                raise ValueError("Recovery lineage changed or failed digest validation.")
        for key, value in received.items():
            repaired += value != packet[key]
            packet[key] = value
        save(report_path, packet)
    return {"request_id": str(request_id), "checked_rows": len(keys), "recovery_receipts": repaired}


def resume(request_id, attempt, state, evidence_path, research_path, review_path, sources_path, *, held_only=False):
    """Rehydrate another lease's same-request saved packets into private files."""
    scope = state.get("claim")
    if not scope:
        raise ValueError("Claim the exact request before resuming.")
    indexed = frozen_rows(scope)
    evidence = private_map(evidence_path, indexed, valid_packet)
    digests = private_map(research_path, indexed, valid_digest)
    research = private_map(sources_path, indexed, valid_packet)
    reviews = private_map(review_path, indexed, lambda v: isinstance(v, dict) and valid_digest(v.get("digest")) and isinstance(v.get("channels"), list))
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    known = set(scope.get("checkpointed_rows", []))
    if not known <= set(indexed):
        raise ValueError("Saved checkpoint roster mismatch.")
    keys = [row["row_id"] for row in sorted(indexed.values(), key=lambda row: not row["held"]) if row["row_id"] in known and (row["held"] or not held_only)]
    for offset in range(0, len(keys), 8):
        batch = keys[offset:offset+8]
        got = relay_call(request_id, attempt, state["token"], f"/requests/{request_id}/ready", body={**body, "resume_rows": batch})
        if got.get("request_id") != str(request_id):
            raise ValueError("Resume returned a different request.")
        official, native = got.get("evidence_packet", {}), got.get("research_packet", {})
        if not (set(official) | set(native)) <= set(batch) or any(not valid_packet(v) for v in [*official.values(), *native.values()]):
            raise ValueError("Resume returned an invalid checkpoint packet.")
        for key, value in official.items():
            if key in evidence and value != evidence[key] and value.get("recovered_from_digest") != evidence[key]["digest"]:
                raise ValueError("Official resume lineage mismatch.")
        for key, value in native.items():
            row = indexed[key]
            if (value.get("listing"), value.get("identity")) != (row["listing"], row["identity"]) or (
                    key in digests and value["digest"] != digests[key] and value.get("base_digest") != digests[key]):
                raise ValueError("Native resume identity or lineage mismatch.")
        evidence.update(official)
        research.update(native)
        for key, value in native.items():
            digests[key] = value["digest"]
            reviews[key] = {"digest": value["digest"], "channels": sorted(r["channel"] for r in value.get("reviews", []) if r.get("coverage_recorded"))}
        for path, data in ((evidence_path, evidence), (research_path, digests), (review_path, reviews), (sources_path, research)):
            save(path, data)
    return {"request_id": str(request_id), "resumed_rows": len(keys), "evidence_rows": len(evidence), "research_rows": len(digests)}


def checkpoint(request_id, attempt, state, rows, path, review_path=None):
    scope = state.get("claim")
    if not scope or not isinstance(rows, list):
        raise ValueError("Claim the request and supply a private array of native research rows.")
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    indexed = frozen_rows(scope)
    seen = set()
    for row in rows:
        key = row["row_id"]
        expected = indexed.get(key)
        if not expected or key in seen or (row["listing"], row["identity"]) != (expected["listing"], expected["identity"]):
            raise ValueError("Research batch disagrees with the exact claimed roster.")
        seen.add(key)
    # Incremental research batches must not overwrite the prior local digests.
    # The server still revalidates and independently qualifies every submission.
    digests = private_map(path, indexed, valid_digest)
    def valid_reviews(v):
        return isinstance(v, dict) and valid_digest(v.get("digest")) and isinstance(v.get("channels"), list) and all(
            c in {"issuer_ir", "regulators", "independent_news"} for c in v["channels"])
    reviews = private_map(review_path, indexed, valid_reviews) if review_path else {}
    for offset in range(0, len(rows), 12):
        batch = rows[offset:offset + 12]
        keys = {row["row_id"] for row in batch}
        result = relay_call(request_id, attempt, state["token"], f"/requests/{request_id}/ready",
                             body={**body, "research_rows": batch})
        received = result.get("research_digests", {})
        if result.get("request_id") != str(request_id) or set(received) != keys:
            raise ValueError("Native evidence checkpoint did not match the claimed rows.")
        repairs = {row["row_id"]: row["base_digest"] for row in batch if row.get("base_digest")}
        for key, value in received.items():
            if not valid_digest(value) or (key in digests and digests[key] != value and repairs.get(key) != digests[key]):
                raise ValueError("Research checkpoint changed without an exact repair base digest.")
        digests.update(received)
        save(path, digests)
        if review_path:
            observed = result.get("review_channels", {})
            if set(observed) != keys:
                raise ValueError("Native channel receipts did not match the checkpoint batch.")
            for key, channels in observed.items():
                value = {"digest": received[key], "channels": channels}
                if not valid_reviews(value):
                    raise ValueError("Native channel receipts are invalid.")
                reviews[key] = value
            save(review_path, reviews)
    return {"request_id": str(request_id), "research_rows": len(digests),
            "held_research_rows": sum(row["held"] and key in digests for key, row in indexed.items()),
            "expected": len(indexed), "held_expected": sum(row["held"] for row in indexed.values())}


def review_plan(state, report, evidence_path, research_path, output_path, review_path=None):
    """Local diagnostic only; the server retains exclusive score qualification."""
    scope = state.get("claim")
    if not scope or not isinstance(report.get("rows"), list):
        raise ValueError("Claim the request and supply the private report before review.")
    if scope.get("score_version") == "native-threat-news-v1":
        raise ValueError("News-only claim: use native research checkpoints, not official evidence collection/review.")
    indexed = frozen_rows(scope)
    packets = private_map(evidence_path, indexed, valid_packet)
    digests = private_map(research_path, indexed, valid_digest)
    review_receipts = private_map(review_path, indexed, lambda v: isinstance(v, dict) and valid_digest(v.get("digest")) and
                                  isinstance(v.get("channels"), list)) if review_path else {}
    submitted = {}
    for row in report["rows"]:
        key = row["row_id"]
        original = indexed.get(key)
        if not original or key in submitted or (row["listing"], row["identity"]) != (original["listing"], original["identity"]):
            raise ValueError("Review report disagrees with the claimed roster.")
        submitted[key] = row

    def stamp(value):
        try:
            parsed = datetime.fromisoformat(value)
            return parsed if parsed.tzinfo is not None else None
        except (TypeError, ValueError):
            return None

    checks = {}
    required = {"NSE", "BSE"} if scope["market"] == "india" else {"SEC EDGAR"}
    for key, original in indexed.items():
        row = submitted.get(key)
        packet = packets.get(key, {})
        indices = packet.get("indices", [])
        gaps = []
        if original["identity"] is None:
            gaps.append("Exact listing identity unavailable.")
        if not row:
            gaps.append("No assessment draft for the frozen row.")
        else:
            if not packet or row.get("coverage_digest") != packet.get("digest"):
                gaps.append("No matching local official coverage digest.")
            if not digests.get(key) or row.get("research_digest") != digests[key]:
                gaps.append("No matching local native research digest.")
            if {index["channel"] for index in indices} != required or not all(
                    index.get("complete") and index.get("documents_complete") and index.get("response_sha256")
                    for index in indices):
                gaps.append("Official index or document coverage incomplete.")
            citations = {(source.get("url"), stamp(source.get("published_at"))) for source in row.get("sources", [])}
            official = {(record.get("source_url"), stamp(record.get("published_at")))
                        for index in indices for record in index.get("records", [])}
            if any(not url or at is None for url, at in official) or not official <= citations:
                gaps.append("Not every indexed official document is cited at its saved timestamp.")
            missing_channels = {"issuer_ir", "regulators", "independent_news"} - set(row.get("reviewed_channels", []))
            if missing_channels:
                gaps.append("Native review not declared: " + ", ".join(sorted(missing_channels)))
            if review_path:
                receipt = review_receipts.get(key, {})
                recorded = set(receipt.get("channels", [])) if receipt.get("digest") == digests.get(key) else set()
                missing_receipts = {"issuer_ir", "regulators", "independent_news"} - recorded
                if missing_receipts:
                    gaps.append("Native review receipt incomplete: " + ", ".join(sorted(missing_receipts)))
            for field in ("likelihood", "impact", "confidence"):
                if row.get(field) is None:
                    gaps.append("Assessment input unavailable: " + field)
        checks[key] = {"held": original["held"], "gaps": gaps}
    save(output_path, checks)
    return {"expected": len(indexed), "submitted": len(submitted),
            "held_expected": sum(row["held"] for row in indexed.values()),
            "held_with_diagnostic_gaps": sum(row["held"] and bool(row["gaps"]) for row in checks.values()),
            "rows_with_diagnostic_gaps": sum(bool(row["gaps"]) for row in checks.values())}


def publish(request_id, attempt, state, report):
    if set(report) - {"rows", "failure"} or not isinstance(report.get("rows"), list):
        raise ValueError("Supply only rows and an optional execution failure.")
    scope = state.get("claim")
    if not scope:
        raise ValueError("Claim the exact request before publishing.")
    token = state["token"]
    route = f"/requests/{request_id}"
    body = {key: scope[key] for key in ("market", "revision_id", "lease", "roster_digest")}
    before = relay_call(request_id, attempt, token, route + "/receipt")
    if not before.get("published_at"):
        relay_call(request_id, attempt, token, route + "/ready", body=body)
    sent = relay_call(request_id, attempt, token, route + "/publish",
                      body={**body, "score_version": scope["score_version"], **report})
    stored = relay_call(request_id, attempt, token, route + "/receipt")
    if (
        any(stored[key] != scope[key] for key in SCOPE_FIELDS)
        or not sent.get("published_at")
        or not sent.get("result_digest")
        or any(stored[key] != sent[key] for key in ("published_at", "result_digest", "status"))
        or stored.get("external_model_spend_paise") != 0
    ):
        raise ValueError("The independently read publication does not match the claimed request.")
    return stored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["proof-path", "prepare", "ack", "claim", "heartbeat", "collect", "recover", "resume", "checkpoint", "review", "publish", "receipt"])
    parser.add_argument("request_id", type=UUID)
    parser.add_argument("--attempt", required=True, type=int, choices=(1, 2, 3))
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--held-only", action="store_true", help="Collect held rows before contenders; collect mode only.")
    args = parser.parse_args()
    if args.held_only and args.mode not in {"collect", "recover", "resume"}:
        parser.error("--held-only requires collect, recover or resume")
    try:
        if args.mode == "proof-path":
            # Read-only preflight: no directory, token or proof is created.
            print(json.dumps({"branch": BRANCH, "path": receipt_path(args.request_id, args.attempt)}))
            return
        path, state = open_state(args.work, args.request_id, args.attempt, create=args.mode == "prepare")
        if args.mode == "prepare":
            result = {"branch": BRANCH, "path": receipt_path(args.request_id, args.attempt),
                      "digest": worker_digest(args.request_id, args.attempt, state["token"])}
        elif args.mode == "claim":
            result = claim(args.request_id, args.attempt, path, state)
        elif args.mode == "ack":
            packets = relay_call(args.request_id, args.attempt, state["token"], "/claim",
                                 body={"request_id": str(args.request_id), "acknowledge_only": True}, retry_proof=True)["requests"]
            if len(packets) != 1 or packets[0]["request_id"] != str(args.request_id) or packets[0].get("lease"):
                raise ValueError("The acknowledgment did not match the request.")
            result = packets[0]
        elif args.mode == "heartbeat":
            result = heartbeat(args.request_id, args.attempt, path, state)
        elif args.mode == "collect":
            # Always keep private source evidence next to the request state,
            # not in a repository, email or standard output.
            result = collect(args.request_id, args.attempt, state, args.work / f"{args.request_id}-{args.attempt}-evidence.json", held_only=args.held_only)
        elif args.mode == "recover":
            if (state.get("claim") or {}).get("evidence_engine_protocol") != "native-evidence-engine-v1":
                raise ValueError("The claimed production relay does not advertise the recovery protocol.")
            result = recover(args.request_id, args.attempt, state, args.work / f"{args.request_id}-{args.attempt}-evidence.json", held_only=args.held_only)
        elif args.mode == "resume":
            if (state.get("claim") or {}).get("evidence_engine_protocol") != "native-evidence-engine-v1":
                raise ValueError("The claimed production relay does not advertise the resume protocol.")
            prefix = f"{args.request_id}-{args.attempt}"
            result = resume(args.request_id, args.attempt, state, args.work / f"{prefix}-evidence.json",
                            args.work / f"{prefix}-research-digests.json", args.work / f"{prefix}-research-reviews.json",
                            args.work / f"{prefix}-research-sources.json", held_only=args.held_only)
        elif args.mode == "checkpoint":
            if args.report is None:
                parser.error("checkpoint requires --report with the research-only rows")
            result = checkpoint(args.request_id, args.attempt, state, json.loads(args.report.read_text()),
                                args.work / f"{args.request_id}-{args.attempt}-research-digests.json",
                                args.work / f"{args.request_id}-{args.attempt}-research-reviews.json" if (state.get("claim") or {}).get("evidence_engine_protocol") else None)
        elif args.mode == "review":
            if args.report is None:
                parser.error("review requires --report")
            result = review_plan(state, json.loads(args.report.read_text()),
                                 args.work / f"{args.request_id}-{args.attempt}-evidence.json",
                                 args.work / f"{args.request_id}-{args.attempt}-research-digests.json",
                                 args.work / f"{args.request_id}-{args.attempt}-review.json",
                                 args.work / f"{args.request_id}-{args.attempt}-research-reviews.json" if (state.get("claim") or {}).get("evidence_engine_protocol") else None)
        elif args.mode == "publish":
            if args.report is None:
                parser.error("publish requires --report")
            result = publish(args.request_id, args.attempt, state, json.loads(args.report.read_text()))
        else:
            result = relay_call(args.request_id, args.attempt, state["token"], f"/requests/{args.request_id}/receipt")
        print(json.dumps(result, ensure_ascii=False))
    except HTTPError as exc:
        parser.exit(1, f"Cred-X relay returned HTTP {exc.code}. Check the saved proof and claim before retrying.\n")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Native relay could not complete: {exc}\n")


if __name__ == "__main__":
    main()

