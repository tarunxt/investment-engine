"""Read independent pair records. One malformed line only affects its assignment."""
import json
from collections import Counter
from datetime import datetime
from hashlib import sha256
from math import isfinite
import os
import re
import unicodedata


def stamped(value, cutoff):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.tzinfo is not None and stamp <= datetime.fromisoformat(cutoff)
    except (TypeError, ValueError):
        return False


def records(text, pairs, packets, cutoff):
    allowed = {"~".join(sorted(pair)):tuple(sorted(pair)) for pair in pairs}
    counts, valid = Counter(), {}
    for line in (text or "").splitlines():
        try:
            row = json.loads(line.strip())
        except ValueError:
            continue
        if isinstance(row, list) and len(row) == 5:
            number, winner, reason, first_sources, second_sources = row
            if type(number) is not int or not 1 <= number <= len(pairs):
                continue
            first, second = sorted(pairs[number - 1])
            row = {"pair_id": first + "~" + second, "result": winner, "rationale": reason,
                   "evidence": {first: first_sources, second: second_sources}}
        if not isinstance(row, dict) or not isinstance(row.get("pair_id"), str):
            continue
        key = row["pair_id"]
        if key not in allowed:
            continue
        counts[key] += 1
        left, right = allowed[key]
        verdict = row.get("result")
        if verdict not in (left,right,"TIE","UNKNOWN") or not isinstance(row.get("rationale"),str) or not row["rationale"].strip():
            continue
        refs = []
        for side in (left,right):
            citations = row.get("evidence",{})
            ids = citations.get(side) if isinstance(citations,dict) else None
            packet = packets.get(side,{})
            known = packet.get("sources",{})
            if isinstance(ids,list):
                # A qualified citation must name this exact side of the assigned pair.
                ids = [i.removeprefix(side + ":") for i in ids if isinstance(i, str)]
                refs.extend({**known[i],"listing":side} for i in dict.fromkeys(x for x in ids if isinstance(x,str))
                            if i in known and stamped(known[i]["as_of"],cutoff))
        if verdict != "UNKNOWN" and {r["listing"] for r in refs} != {left,right}:
            continue
        valid[key] = {"opponent_id":right,"result":verdict,"rationale":row["rationale"],"source_refs":refs}
    return {allowed[k]:v for k,v in valid.items() if counts[k]==1}


COMPACT_MARKER = "[PAIR_RECORDS_V3]"
REVERSE_MARKER = "[PAIR_REVERSE]"
COMPACT_PROTOCOL = "records-v3"
LEGACY_PROTOCOL = "records-v2"
FEATURES = (
    ("M", "return_5_pct"),
    ("R", "relative_20_pct"),
    ("V", "relative_volume_20"),
    ("D", "volatility_20_pct"),
)
TIE_LIMITS = {"M": 0.25, "R": 0.25, "V": 0.1, "D": 0.15}
CATALYST_KINDS = ("exchange_notice", "filing_excerpt")
REASONS = {
    "M": "Five-session momentum comparison",
    "R": "Twenty-session benchmark-relative return comparison",
    "V": "Relative trading volume comparison",
    "D": "Twenty-session daily volatility comparison",
    "C": "Dated catalyst comparison",
    "X": "Insufficient comparable evidence",
}
MAX_REPLY_CHARS = 64_000
MAX_CATALYSTS = 2
MAX_CATALYST_CHARS = 240


def compact_enabled(research=None):
    protocol = ((research or {}).get("pair_policy") or {}).get("protocol")
    if protocol in (COMPACT_PROTOCOL, LEGACY_PROTOCOL):
        return protocol == COMPACT_PROTOCOL
    return os.getenv("CREDX_PAIRWISE_COMPACT_RECORDS", "true").strip().lower() in {"1", "true"}


def compact_version(prompt):
    return COMPACT_MARKER in (prompt or "")[:180]


def displayed_sides(pair, cutoff, reverse=False):
    left, right = sorted(pair)
    flip = sha256(f"{cutoff}|{left}|{right}".encode()).digest()[0] % 2
    return (right, left) if bool(flip) != reverse else (left, right)


def _text(value):
    return re.sub(r"\s+", " ", "".join(" " if unicodedata.category(c).startswith("C") else c
                                        for c in str(value or ""))).strip()


def compact_packet(packet, cutoff):
    metrics = packet.get("features", {})
    features = {}
    for code, field in FEATURES:
        value = metrics.get(field)
        if type(value) in (int, float) and isfinite(value):
            features[code] = round(value, 4)

    retained = [src for src in packet.get("sources", {}).values()
                if isinstance(src, dict) and isinstance(src.get("url"), str)
                and src["url"].startswith(("https://", "http://"))
                and stamped(src.get("as_of"), cutoff)]
    ordered = sorted(retained, key=lambda src: (datetime.fromisoformat(src["as_of"]), src["url"]), reverse=True)
    price = next((src for src in ordered if src.get("kind") == "daily_bar"), None)
    sources = {}
    if price:
        sources["1"] = {k: price[k] for k in ("url", "as_of", "kind")}
    seen = set()
    for src in ordered:
        if src.get("kind") not in CATALYST_KINDS or src["url"] in seen:
            continue
        snippet = _text(src.get("text") or src.get("summary") or src.get("title"))[:MAX_CATALYST_CHARS]
        if not snippet:
            continue
        seen.add(src["url"])
        sources[str(len(sources) + 1)] = {
            "url": src["url"], "as_of": src["as_of"], "kind": src["kind"], "excerpt": snippet,
        }
        if len(seen) == MAX_CATALYSTS:
            break
    return {"features": features, "sources": sources}


def validation_packets(packets, keys, cutoff):
    return {key: compact_packet(packets.get(key, {}), cutoff) for key in keys}


def fingerprint(packet, cutoff):
    normalized = compact_packet(packet, cutoff)
    return sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def prompt_rows(packets):
    for key, packet in packets.items():
        cites = [[int(i), "P" if s["kind"] == "daily_bar" else "C", s["as_of"],
                  *([s["excerpt"]] if "excerpt" in s else [])]
                 for i, s in packet["sources"].items()]
        yield [key, [packet["features"].get(k) for k, _ in FEATURES], cites]


def _reply_rows(content):
    # Accept common JSON wrappers and salvage completed independent lines after truncation.
    lines = content.strip().splitlines()
    if lines and lines[0].strip().casefold() in ("```", "```json", "```jsonl"):
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines.pop()
    wrapped = "\n".join(lines)
    try:
        value = json.loads(wrapped)
    except (ValueError, RecursionError):
        for line in lines:
            line = line.strip()
            if not line or line.startswith("```"):
                continue
            try:
                yield json.loads(line)
            except (ValueError, RecursionError):
                yield None
    else:
        if isinstance(value, list) and all(isinstance(row, list) for row in value):
            yield from value
        else:
            yield value


def _citation(packet, raw, cutoff):
    if type(raw) is not int or raw < 1:
        return None
    source = packet.get("sources", {}).get(str(raw))
    return source if source and stamped(source.get("as_of"), cutoff) else None


def _normalized_vote(row, pair, packets, cutoff, reverse):
    if len(row) != 5 or row[1] not in ("A", "B", "T", "U") or not isinstance(row[2], str):
        return None, "malformed_record"
    _, verdict, code, a_source, b_source = row
    a, b = displayed_sides(pair, cutoff, reverse)
    base = {"opponent_id": pair[1], "contract_version": 3, "reason_code": code}
    if verdict == "U":
        if (code, a_source, b_source) != ("X", None, None):
            return None, "malformed_record"
        return {**base, "result": "UNKNOWN", "source_refs": [], "rationale": REASONS["X"]}, "explicit_abstention"
    references = [_citation(packets.get(side, {}), raw, cutoff) for side, raw in ((a, a_source), (b, b_source))]
    if any(src is None for src in references):
        return None, "invalid_citation"

    if code == "C":
        supported = verdict != "T" and any(src["kind"] in CATALYST_KINDS for src in references)
    elif code in dict(FEATURES):
        first, second = [packets.get(side, {}).get("features", {}).get(code) for side in (a, b)]
        supported = (first is not None and second is not None
                     and all(src["kind"] == "daily_bar" for src in references))
        if supported and verdict == "T":
            a_metrics, b_metrics = (packets[side]["features"] for side in (a, b))
            supported = all(round(abs(a_metrics[metric] - b_metrics[metric]), 4) <= limit
                            for metric, limit in TIE_LIMITS.items() if metric in a_metrics and metric in b_metrics)
        elif supported:
            preferred, other = (first, second) if verdict == "A" else (second, first)
            supported = preferred < other if code == "D" else preferred > other
    else:
        supported = False
    if not supported:
        return None, "unsupported_reason"
    refs = [{**src, "listing": side} for side, src in zip((a, b), references, strict=True)]
    return {**base, "result": {"A": a, "B": b, "T": "TIE"}[verdict],
            "source_refs": refs, "rationale": REASONS[code]}, None


def compact_records(text, pairs, packets, cutoff, *, reverse=False):
    pairs = [tuple(sorted(pair)) for pair in pairs]
    accepted, conflicts = {}, set()
    diagnostics = dict.fromkeys(pairs, "missing_record")
    malformed_lines, unknown_assignments = 0, 0
    for row in _reply_rows((text or "")[:MAX_REPLY_CHARS]):
        if not isinstance(row, list) or not row or type(row[0]) is not int:
            malformed_lines += 1
            continue
        ordinal = row[0]
        if not 1 <= ordinal <= len(pairs):
            unknown_assignments += 1
            continue
        pair = pairs[ordinal - 1]
        if pair in conflicts:
            continue
        vote, reason = _normalized_vote(row, pair, packets, cutoff, reverse)
        if vote is None:
            if pair not in accepted:
                diagnostics[pair] = reason
            continue
        if pair in accepted and accepted[pair] != vote:
            conflicts.add(pair)
            del accepted[pair]
            diagnostics[pair] = "conflicting_duplicate"
            continue
        accepted[pair] = vote
        if reason:
            diagnostics[pair] = reason
        else:
            diagnostics.pop(pair, None)
    return accepted, {
        "pairs": [{"pair": list(pair), "reason": diagnostics[pair]} for pair in pairs if pair in diagnostics],
        "unknown_assignments": unknown_assignments,
        "malformed_lines": malformed_lines,
    }


def evidence_packets(research, cutoff):
    from .signals import features
    packets = {}
    for listing, observations in research["listings"].items():
        daily = sorted((r for r in observations if r["kind"]=="daily_bar"), key=lambda r:r["as_of"])
        sources = {}
        for obs in [*daily[-1:], *(r for r in observations if r["kind"] in ("exchange_notice","filing_excerpt"))]:
            if obs.get("url") and stamped(obs.get("as_of"),cutoff):
                sources[str(len(sources)+1)] = {k:obs[k] for k in ("url","as_of","title","summary","text","kind") if k in obs}
        metric = features(observations,cutoff,research.get("benchmark",[]),optional_volume=True)
        packets[listing] = {"features":{k:v for k,v in metric.items() if k!="shadow_score"},"sources":sources}
    return packets
