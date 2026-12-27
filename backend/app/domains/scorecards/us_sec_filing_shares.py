"""Offline qualification of dated SEC XBRL share facts, not a capitalization feed.

This module has no acquisition, scheduler, cache, broker, provider or scoring
integration. A caller must independently authenticate the official extracted
instance, issuer, accession and acceptance timestamp before supplying it here.
A caller must also independently verify public dissemination before its cutoff;
acceptance alone does not establish actual availability at a historical cutoff.
Even a successful result is only reported shares on the filing's fact date.
It must never be treated as same-session shares or market capitalization.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import re
from zoneinfo import ZoneInfo

from lxml import etree

XBRLI = "http://www.xbrl.org/2003/instance"
XBRLDI = "http://xbrl.org/2006/xbrldi"
CIK_SCHEME = "http://www.sec.gov/CIK"
NY = ZoneInfo("America/New_York")
MAX_BYTES = 12_000_000
DEI = re.compile(r"http://xbrl\.sec\.gov/dei/20\d{2}(?:q[1-4])?")
GAAP = re.compile(r"http://fasb\.org/us-gaap/20\d{2}(?:q[1-4])?")
IFRS = re.compile(r"https?://xbrl\.ifrs\.org/taxonomy/20\d{2}-\d{2}-\d{2}/ifrs-full")
COMMON = re.compile(r"\b(?:common (?:stock|shares?)|ordinary shares?|capital stock)\b", re.I)
NONCOMMON = re.compile(r"\b(?:depositary|depository|ADR|ADS|preferred|warrants?|notes?|bonds?|debentures?|ETF|ETN|rights|units)\b", re.I)
FIELDS = ("TradingSymbol", "Security12bTitle", "SecurityExchangeName")
VENUES = {"NASDAQ": "XNAS", "NYSE": "XNYS", "NYSEAMER": "XASE", "NYSEAMERICAN": "XASE", "NYSE AMERICAN": "XASE"}


@dataclass(frozen=True)
class ReportedShares:
    cik: int
    accession: str
    symbol: str
    mic: str
    security_title: str
    class_dimension: tuple[str, str] | None
    class_member: tuple[str, str] | None
    reported_on: date
    accepted_at: datetime
    shares_as_reported: int
    decimals: str
    document_sha256: str
    evidence_type: str = "dated-sec-reported-shares-only"


def _tag(ns, name):
    return f"{{{ns}}}{name}"


def _one(elements, label):
    if len(elements) != 1:
        raise ValueError(f"Missing or ambiguous {label}")
    return elements[0]


def _text(element):
    if len(element) or element.get("{http://www.w3.org/2001/XMLSchema-instance}nil") in {"true", "1"}:
        raise ValueError("Non-scalar or nil XBRL fact")
    value = " ".join((element.text or "").split())
    if not value:
        raise ValueError("Empty XBRL fact")
    return value


def _qname(element, value):
    # XML Schema QName values resolve in the namespace context of the
    # element carrying the value, including its in-scope default namespace.
    # Real extracted SEC instances can use an unprefixed "shares" measure.
    # Never infer a namespace merely from the local spelling or element tag.
    if not value or value.count(":") > 1:
        raise ValueError("Invalid XBRL QName")
    if ":" in value:
        prefix, local = value.split(":")
        if not re.fullmatch(r"[A-Za-z_][\w.-]*", prefix):
            raise ValueError("Invalid XBRL QName prefix")
    else:
        prefix, local = None, value
    namespace = element.nsmap.get(prefix)
    if not namespace or not re.fullmatch(r"[A-Za-z_][\w.-]*", local):
        raise ValueError("Unbound or invalid XBRL QName")
    return namespace, local


def _axis(qname):
    namespace, local = qname
    return ((local == "StatementClassOfStockAxis" and GAAP.fullmatch(namespace))
            or (local == "ClassesOfShareCapitalAxis" and IFRS.fullmatch(namespace)))


def _context(context, cik):
    entity = _one(context.findall(_tag(XBRLI, "entity")), "entity")
    identifier = _one(entity.findall(_tag(XBRLI, "identifier")), "CIK")
    raw = _text(identifier)
    if identifier.get("scheme") != CIK_SCHEME or not raw.isascii() or not raw.isdecimal() or int(raw) != cik:
        raise ValueError("Context belongs to another issuer")
    if context.findall(_tag(XBRLI, "scenario")):
        raise ValueError("Scenario dimension not supported")
    segments = entity.findall(_tag(XBRLI, "segment"))
    dimension = None
    if segments:
        segment = _one(segments, "segment")
        member = _one(list(segment), "stock-class dimension")
        if member.tag != _tag(XBRLDI, "explicitMember"):
            raise ValueError("Unsupported stock-class dimension")
        axis = _qname(member, member.get("dimension"))
        if not _axis(axis):
            raise ValueError("Unsupported stock-class axis")
        dimension = (axis, _qname(member, _text(member)))
    if any(child.tag not in {_tag(XBRLI, "identifier"), _tag(XBRLI, "segment")} for child in entity):
        raise ValueError("Unexpected entity qualifiers")
    period = _one(context.findall(_tag(XBRLI, "period")), "period")
    return dimension, period


def _common(title):
    return bool(COMMON.search(title) and not NONCOMMON.search(title))


def reported_shares(raw, *, cik, accession, form, accepted_at, cutoff, symbol, mic, expected_sha256):
    """Return a dated, independently identified share fact or raise ValueError.

    ``symbol`` is the exact SEC cover symbol, not a guessed alias. All times
    must be aware; accession/acceptance and hash are from a verified SEC source
    receipt, not supplied by a market-cap vendor. The caller must verify the
    instance was publicly available by cutoff. Multi-class joins use the
    expanded axis/member QNames rather than labels, titles, or context IDs.
    """
    if (type(cik) is not int or cik <= 0 or form not in {"10-K", "10-Q", "20-F", "40-F"}
            or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
            or accepted_at.utcoffset() is None or cutoff.utcoffset() is None or accepted_at > cutoff
            or mic not in VENUES.values() or not symbol or not isinstance(raw, bytes)
            or not 0 < len(raw) <= MAX_BYTES or hashlib.sha256(raw).hexdigest() != expected_sha256):
        raise ValueError("Unusable filing source receipt")
    # No external entities, DTD, XInclude, schema lookup or recovery parsing.
    try:
        root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True,
                                    load_dtd=False, recover=False, huge_tree=False))
    except etree.LxmlError as exc:
        raise ValueError("Malformed extracted XBRL instance") from exc
    if root.tag != _tag(XBRLI, "xbrl") or root.getroottree().docinfo.doctype:
        raise ValueError("Expected an extracted XBRL instance without DTD")
    contexts, units = {}, {}
    for tag, target in ((_tag(XBRLI, "context"), contexts), (_tag(XBRLI, "unit"), units)):
        for node in root.findall(tag):
            key = node.get("id")
            if not key or key in target:
                raise ValueError("Missing or duplicate XBRL identifier")
            target[key] = node
    facts, dei_namespaces = {}, set()
    for node in root:
        if not isinstance(node.tag, str):
            continue
        qn = etree.QName(node)
        if not qn.namespace or not DEI.fullmatch(qn.namespace):
            continue
        if qn.localname in (*FIELDS, "DocumentType", "DocumentPeriodEndDate", "EntityCommonStockSharesOutstanding"):
            dei_namespaces.add(qn.namespace)
            facts.setdefault(qn.localname, []).append(node)
    if len(dei_namespaces) != 1:
        raise ValueError("Absent or mixed DEI taxonomy versions")

    def fact_context(node):
        ref = node.get("contextRef")
        if ref not in contexts:
            raise ValueError("Unresolved XBRL fact context")
        return _context(contexts[ref], cik)

    def filing_period(period):
        tags = tuple(child.tag for child in period)
        if tags == (_tag(XBRLI, "startDate"), _tag(XBRLI, "endDate")):
            start, end = (date.fromisoformat(_text(x)) for x in period)
            if start > end:
                raise ValueError("Inverted filing period")
            return (start, end)
        if tags == (_tag(XBRLI, "instant"),):
            return (date.fromisoformat(_text(period[0])),)
        raise ValueError("Unsupported filing period")

    def document_fact(name):
        node = _one(facts.get(name, []), name)
        dimension, period = fact_context(node)
        if dimension is not None:
            raise ValueError("Unexpected dimension on document fact")
        return _text(node), filing_period(period)

    document_type, required_period = document_fact("DocumentType")
    if document_type != form:
        raise ValueError("Filing form disagrees with source receipt")
    period_value, period_context = document_fact("DocumentPeriodEndDate")
    period_end = date.fromisoformat(period_value)
    if period_context != required_period or period_end != required_period[-1]:
        raise ValueError("Filing period does not reconcile")
    by_context = {}
    for field in FIELDS:
        for node in facts.get(field, []):
            by_context.setdefault(node.get("contextRef"), {}).setdefault(field, []).append(node)
    matched, common_contexts, common_dimensions = [], set(), {}
    for ref, row in by_context.items():
        # Incomplete or ambiguous different rows cannot be used to infer a
        # single-class issuer. Matching-symbol rows must establish all fields.
        tickers = [_text(x) for x in row.get("TradingSymbol", [])]
        titles = [_text(x) for x in row.get("Security12bTitle", [])]
        if any(_common(x) for x in titles):
            common_contexts.add(ref)
            dim, _ = fact_context(row["Security12bTitle"][0])
            common_dimensions.setdefault(dim, set()).add(ref)
        if symbol not in tickers:
            continue
        values = [_text(_one(row.get(name, []), name)) for name in FIELDS]
        if not _common(values[1]) or VENUES.get(values[2].upper()) != mic:
            raise ValueError("Not the exact common equity and exchange")
        dimension, period = fact_context(row["TradingSymbol"][0])
        if filing_period(period) != required_period:
            raise ValueError("Trading symbol is not in the required filing period")
        matched.append((ref, values[1], dimension))
    ref, title, dimension = _one(matched, "exact traded security")
    if common_dimensions.get(dimension) != {ref}:
        raise ValueError("Multiple common securities share the same class context")
    candidates, dimensions = [], set()
    for node in facts.get("EntityCommonStockSharesOutstanding", []):
        dim, period = fact_context(node)
        if dim in dimensions:
            raise ValueError("Duplicate share-class facts")
        dimensions.add(dim)
        instant = _one(list(period), "shares instant")
        if instant.tag != _tag(XBRLI, "instant"):
            raise ValueError("Shares outstanding must be an instant fact")
        reported_on = date.fromisoformat(_text(instant))
        if not period_end <= reported_on <= accepted_at.astimezone(NY).date():
            raise ValueError("Share date is outside the filed period")
        unit = units.get(node.get("unitRef"))
        if unit is None:
            raise ValueError("Missing shares unit")
        measure = _one(list(unit), "shares measure")
        if measure.tag != _tag(XBRLI, "measure") or _qname(measure, _text(measure)) != (XBRLI, "shares"):
            raise ValueError("Fact uses a non-share unit")
        raw_value, decimals = _text(node), node.get("decimals", "")
        if not re.fullmatch(r"[0-9]{1,30}(?:\.[0-9]{1,10})?", raw_value) or not re.fullmatch(r"INF|-?[0-9]{1,3}", decimals):
            raise ValueError("Unsupported share precision or numeric format")
        try:
            value = Decimal(raw_value)
        except InvalidOperation as exc:
            raise ValueError("Invalid share count") from exc
        if not 0 < value == value.to_integral_value():
            raise ValueError("Share count must be positive and integral")
        if dim == dimension:
            candidates.append((reported_on, int(value), decimals))
    if dimension is None and (common_contexts != {ref} or dimensions != {None}):
        raise ValueError("Issuer-wide share count is not an exact class fact")
    if dimension is not None and (None in dimensions or len(dimensions) < 2 or
                                  any(d[0] != dimension[0] for d in dimensions)):
        raise ValueError("Incoherent class-specific share facts")
    reported_on, value, decimals = _one(candidates, "exact class share fact")
    return ReportedShares(cik, accession, symbol, mic, title,
                          dimension[0] if dimension else None, dimension[1] if dimension else None,
                          reported_on, accepted_at, value, decimals, expected_sha256)
