"""Bounded primary-document passages and category-aware source selection."""
from datetime import datetime
import hashlib
import re


CATEGORY_TERMS = {code: re.compile(pattern, re.I) for code, pattern in {
    "C1": r"\b(?:tariffs?|trade (?:agreement|dispute|restrictions?|barriers?)|export (?:restrictions?|controls?|ban)|import dut(?:y|ies)|(?:economic|trade|financial) sanctions?|embargo)\b",
    "C2": r"\b(?:exchange rates?|currency (?:fluctuations?|risk|exposure)|foreign exchange|crude oil|global interest rates?|global financ(?:ial|ing)|cross.border funding)\b",
    "C3": r"\b(?:inflation|monetary policy|policy rates?|repo rate|federal funds rate|industrial production|gross domestic product|payrolls?|consumer price index|unemployment|domestic demand)\b",
    "C4": r"\b(?:regulatory (?:order|action|investigation|restrictions?|approval|changes?|requirements?)|final rules?|proposed rules?|rulemaking|enforcement action|licen[cs]e (?:revocation|suspension)|amended regulations)\b",
    "C5": r"\b(?:sector outlook|industry outlook|production.linked incentive|semiconductors?|renewable energy|pharmaceuticals?|product recalls?|technology (?:shift|transition)|market share loss)\b",
    "C6": r"\b(?:going concern|covenants?|credit ratings?|material weakness|restatement|defaults?|liquidity shortfall|consolidated (?:financial|results)|results of operations|net profit|inventory write.down|capital adequacy)\b",
    "C7": r"\b(?:supply chain disruptions?|cyclones?|floods?|flooding|hurricanes?|wildfires?|shutdowns?|facility fire|production outage|plant outage|work stoppages?|workers? strike|geographic exposure)\b",
}.items()}
EXPOSURE = re.compile(r"\b(?:revenue by geography|segment revenue|overseas (?:loans|revenues|operations)|"
                      r"manufacturing (?:facilit(?:y|ies)|sites?|plants?)|foreign currency exposure|"
                      r"exports?|imports?|facilities located|supply chain|funding costs?|fuel costs?)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\u0900-\u097f])")
EXPOSURE_TERMS = {code: re.compile(pattern, re.I) for code, pattern in {
    "C1": r"\b(?:exports? to|imports? from|export (?:sales|revenue|markets)|overseas (?:operations|sales|revenue)|trade restrictions?|export controls?|tariffs?)\b",
    "C2": r"\b(?:foreign (?:currency|exchange)|currency (?:risk|exposure)|cross.border funding|funding costs?|interest rate (?:risk|sensitivity)|fuel costs?|crude oil|overseas loans)\b",
    "C3": r"\b(?:domestic (?:sales|demand|consumption|revenue)|variable.rate (?:loans|financing|borrowings)|interest rate (?:risk|sensitivity)|inflationary pressure|wage costs?|funding costs?)\b",
    "C4": r"\b(?:we (?:are|remain) (?:subject to|regulated by)|regulated by (?:the|an)|licen[cs]ed (?:by|under)|regulatory approvals?|regulatory (?:capital|requirements?|restrictions?))\b",
    "C5": r"\b(?:segment revenue|business segment|semiconductors?|renewable energy|pharmaceuticals?|manufactur(?:es|ing) (?:of|and sales)|market share)\b",
    "C7": r"\b(?:(?:plants?|facilit(?:y|ies)|distribution cent(?:re|er)s?|manufacturing sites?) (?:located in|in|at)|geographic exposure|(?:supplier|production|port) concentration)\b",
}.items()}


def categories(text):
    return [code for code, pattern in CATEGORY_TERMS.items() if pattern.search(text)]


def passages(raw, title, *, require_anchor=False):
    """Return bounded verbatim spans from normalized text, with offsets for auditing."""
    text = " ".join(raw.split())[:450_000]
    if len(text) < 80:
        return {}
    anchors = {0}
    for pattern in (*CATEGORY_TERMS.values(), *EXPOSURE_TERMS.values()):
        seen_regions = set()
        for match in pattern.finditer(text):
            region = match.start() // 3000
            if region not in seen_regions:
                seen_regions.add(region)
                anchors.add(max(0, match.start() - 140))
    location = text.casefold().find(title.casefold()[:55]) if title else -1
    if location >= 0:
        anchors.add(location)
    if require_anchor and location < 0 and len(anchors) == 1 and not categories(text[:140]):
        return {}
    windows = []
    for start in sorted(anchors):
        # Prefer whole sentences where possible without dropping an anchor near the end.
        while start > 0 and not text[start - 1].isspace():
            start -= 1
        limit = min(start + 1000, len(text))
        endings = list(_SENTENCE.finditer(text, start + 360, limit))
        end = endings[-1].start() if endings else text.rfind(" ", start + 360, limit)
        end = limit if end < 0 or limit == len(text) else end
        content = text[start:end].strip()
        if len(content) < 80:
            continue
        signals = categories(content)
        evidence = len(signals) + 2 * ("C6" in signals) + 2 * any(p.search(content) for p in EXPOSURE_TERMS.values())
        windows.append((start, content, signals, evidence))
    selected, known = [], set()
    while windows and len(selected) < 3:
        index = max(range(len(windows)), key=lambda i: (
            len(set(windows[i][2]) - known), windows[i][3], -windows[i][0]))
        start, content, signals, evidence = windows[index]
        if selected and not evidence and not (start <= location < start + len(content)):
            break
        selected.append((start, content, signals))
        known.update(signals)
        end = start + len(content)
        windows = [candidate for candidate in windows if candidate[0] >= end or candidate[0] + len(candidate[1]) <= start]

    combined, spans, offset = [], [], 0
    for start, content, signals in sorted(selected):
        combined.append(content)
        exposures = [code for code, pattern in EXPOSURE_TERMS.items() if pattern.search(content)]
        spans.append({"start":offset,"end":offset + len(content),"source_start":start,
                      "categories":signals,"exposure_categories":exposures})
        offset += len(content) + 2
    return {"excerpt": "\n\n".join(combined), "passage_spans": spans} if combined else {}


def document_hash(data):
    return hashlib.sha256(data).hexdigest()


def exposure_anchors(documents, listing_sources):
    """Candidate issuer exposure by category. A quote still needs causal validation."""
    def scoped(doc, category, pattern):
        if "passage_spans" not in doc:
            return bool(pattern.search(doc.get("excerpt", "")))
        return any(category in span.get("exposure_categories", ()) for span in doc["passage_spans"])

    return {key:{category:[sid for sid in ids if scoped(documents[sid], category, pattern)]
                 for category, pattern in EXPOSURE_TERMS.items()}
            for key, ids in listing_sources.items()}


def release_categories(indexed, requested, *, foreign_monetary=False):
    """Route official releases only when a retained passage addresses the category."""
    verified = set()
    for span in indexed.get("passage_spans", ()):
        codes = span["categories"]
        text = indexed["excerpt"][span["start"]:span["end"]]
        if (foreign_monetary and "C2" not in codes and "C3" in codes
                and re.search(r"federal funds rate|federal open market committee", text, re.I)):
            codes.append("C2")
        verified.update(codes)
    return [code for code in requested if code in verified]


def select_sources(documents, ids, limit, *, category=None, prefer_exchange=False):
    """Retain relevant evidence and one copy of each source document per cell."""
    def priority(sid):
        doc = documents[sid]
        text = doc.get("excerpt", "")
        candidate = CATEGORY_TERMS.get(category)
        terms = len({m.group(0).casefold() for m in candidate.finditer(text)}) if candidate else 0
        coverage = sum(bool(pattern.search(text)) for pattern in EXPOSURE_TERMS.values()) if not category else 0
        return (bool(doc.get("financial_facts") and category == "C6"), terms, coverage,
                bool(EXPOSURE.search(text)), datetime.fromisoformat(doc["as_of"]), sid)

    picked, seen_urls, seen_hashes = [], set(), set()
    ordered = sorted(set(ids), key=priority, reverse=True)
    first_issuer = next((sid for sid in ordered if documents[sid].get("kind") == "exchange_notice"), None)
    if prefer_exchange and first_issuer:
        ordered.remove(first_issuer)
        ordered.insert(0, first_issuer)
    for sid in ordered:
        doc = documents[sid]
        url = doc.get("url", "").split("#", 1)[0]
        # Distinct financial facts and prose can come from the same verified filing.
        label = bool(doc.get("financial_facts"))
        digest = doc.get("document_hash") or document_hash(" ".join(doc.get("excerpt", "").split()).encode())
        if (url, label) in seen_urls or (digest, label) in seen_hashes:
            continue
        picked.append(sid)
        if len(picked) == limit:
            break
        seen_urls.add((url, label))
        seen_hashes.add((digest, label))
    return picked
