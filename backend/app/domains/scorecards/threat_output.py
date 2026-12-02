"""Project archived Threats jobs into auditable listing/category assessments."""
import json
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.domains.runs.threat_evidence import stock_scorecards

from .threat_coverage import annotate
from .prompts import CATEGORIES
from .scoring import json_items, parse_rows, threats, threats_by_slot
from . import threat_facts, threat_protocol


TERMINAL = {"completed", "partial", "failed", "cancelled"}


def target_gaps(rows):
    return {r["listing"]:missing for r in rows
            if (missing := [f"C{i}" for i, label in enumerate(CATEGORIES,1) if (r.get("categories") or {}).get(label) is None])}


def new_evidence_targets(packet, previous):
    return {key:changed for key, cats in packet["targets"].items()
            if (changed := [cat for cat in cats if set(packet["matrix"][key][cat]) - set(previous.get(key,{}).get(cat,[]))])}


def _structured_rows(job, packet, targets, cutoff, assessments, audits):
    responded = job.status in {"partial", "completed"} or "invalid output contract" in str(getattr(job, "error_message", ""))
    if responded:
        decisions, issues = threat_protocol.parse_records(job.response, targets)
    else:
        decisions, issues = {}, {}
    rows = defaultdict(list)
    for key, categories in targets.items():
        for category in categories:
            cell = key, category
            record = decisions.get(cell)
            if job.status not in TERMINAL:
                assessments[cell] = {"status":"pending", "reason":"Awaiting model response"}
            elif not responded:
                reason = "Model request was cancelled" if job.status == "cancelled" else "Model provider did not return a usable response"
                assessments[cell] = {"status":"provider_unavailable", "reason":reason}
            elif record is None:
                reason = issues.get(cell) or issues.get(None) or "No decision returned for this assignment"
                status = "response_invalid" if cell in issues or None in issues else "response_missing"
                assessments[cell] = {"status":status, "reason":reason}
            else:
                event, error = threat_protocol.candidate(record, key, category, packet, cutoff)
                assessments[cell] = {"status":"evidence_rejected" if error else record["status"],
                                     "reason":error or record["reason"]}
                if not error and record["status"] == "inconclusive" and record.get("source_id"):
                    assessments[cell]["source_id"] = record["source_id"]
                if error:
                    audits[key].append({"Category":category,"Scenario":record.get("scenario_id", ""),
                                        "Disposition":"Excluded: "+error,"job_id":job.id,"source_id":record.get("source_id")})
                if event:
                    rows[key].append(event)
    returned = {key for key, _ in decisions}
    return {key:{"Evidence": json.dumps(rows[key])} for key in returned}, decisions


def _frozen_reference(item, key, category, scenario, packet):
    sid = str(item.get("source_id", ""))
    source = packet["sources"].get(sid)
    if category not in packet["targets"].get(key, ()) or sid not in packet["matrix"].get(key, {}).get(category, ()):
        return item, {}, "Source is outside the assigned listing/category evidence"
    if not source:
        return item, {}, "Frozen source is missing"
    item = {**item,"source_url":source["url"],"published_at":source["as_of"]}
    trace = {"source_id":sid,"source_title":source.get("title"),"excerpt":source.get("excerpt"),
             "document_hash":source.get("document_hash")}
    for field in ("event_date", "evidence_quote", "clear_quote"):
        if field in item:
            trace[field] = item[field]
    if packet.get("exposure_required") and scenario == "clear" and not threat_protocol.quoted_excerpt(source, item.get("clear_quote")):
        return item, trace, "CLEAR lacks quoted evidence of zero exposure"
    if packet.get("exposure_required") and source.get("kind") == "official_release" and scenario != "clear":
        anchor = item.get("exposure_source_id")
        supporting = packet["sources"].get(anchor, {}) if isinstance(anchor, str) else {}
        quote = item.get("exposure_quote")
        if anchor not in packet.get("issuer_sources", {}).get(key, ()) or not threat_protocol.quoted_excerpt(supporting, quote):
            return item, trace, "Issuer exposure lacks a quoted, assigned source"
        trace.update(exposure_quote=quote, exposure_url=supporting["url"], exposure_source_id=anchor)
    return item, trace, None


def _records(parsed, packet, job, modern, structured, accepted_categories, definitions, audits, assessments, cutoff):
    shared = {}
    if modern and not structured:
        for row in parsed.values():
            for item in json_items(row.get("Evidence")):
                identifier = str(item.get("scenario_id", "")).strip().lower()
                if identifier and identifier != "clear" and item.get("trigger") and item.get("likelihood"):
                    shared.setdefault(identifier, {k:item[k] for k in ("category", "trigger", "likelihood", "source_id") if k in item})
    supported = {}
    for key, row in parsed.items():
        items = []
        allowed = {r["url"] for r in packet.get("listings", {}).get(key, []) if r["kind"] != "filing_index"} | set(getattr(job, "web_sources", None) or [])
        for item in json_items(row.get("Evidence")):
            scenario = str(item.get("scenario_id", "")).strip().lower()
            item = {**shared.get(scenario, {}), **item}
            category = str(item.get("category", "")).strip().upper()
            category = "C"+category if category.isdigit() else category
            trace, reason = {}, None
            if modern:
                item, trace, reason = _frozen_reference(item, key, category, scenario, packet)
                if structured and "claim_provenance" in item:
                    trace["claim_provenance"] = item["claim_provenance"]
            elif packet and item.get("source_url") not in allowed:
                reason = "URL was absent from the archived source set"
            else:
                try:
                    if urlsplit(str(item.get("source_url", ""))).path.strip("/").lower() in ("", "chart"):
                        reason = "Generic page cannot establish a dated scenario"
                except ValueError:
                    reason = "Invalid source URL"
            if not reason and not structured and category in accepted_categories[key]:
                reason = "Category already resolved by an earlier attempt"
            if not reason and scenario != "clear" and scenario in definitions:
                if definitions[scenario] != (category, str(item.get("likelihood"))):
                    reason = "Scenario conflicts with its frozen category or likelihood"
            if reason:
                audits[key].append({"Category":category,"Scenario":scenario,"Source":str(item.get("source_url", "")),
                                    "Disposition":"Excluded: "+reason,"job_id":job.id,**trace})
                if structured:
                    assessments[key, category] = {"status":"evidence_rejected","reason":reason}
                continue
            items.append({**item, "category":category, "_evidence_trace":trace})
        supported[key] = {"Evidence":json.dumps(items)}
    return threats_by_slot(supported, cutoff, typed_confidence=True, include_trace=True)[1]


def _retain_event(active, event, scenario, category, structured):
    identity = category, scenario
    prior = active.get(identity)
    if prior is not None:
        if not structured or not event.get("Publication timestamp") or not prior.get("Publication timestamp"):
            event["Disposition"] = "Excluded: duplicate scenario without a newer frozen source"
            return
        current_date = datetime.fromisoformat(event["Publication timestamp"].split(";", 1)[0].split()[0])
        prior_date = datetime.fromisoformat(prior["Publication timestamp"].split(";", 1)[0].split()[0])
        if (event.get("source_id") == prior.get("source_id") or current_date <= prior_date):
            event["Disposition"] = "Excluded: duplicate scenario without a newer frozen source"
            return
        prior["Disposition"] = "Superseded by newer frozen evidence"
    if structured and scenario == "clear" and any(cat == category and name != "clear" for cat, name in active):
        event["Disposition"] = "Excluded: CLEAR conflicts with an accepted adverse event"
        return
    if structured and scenario != "clear" and (category, "clear") in active:
        active.pop((category, "clear"))["Disposition"] = "Superseded by accepted adverse evidence"
    active[identity] = event


def apply_measured_facts(result, manifest, *packets):
    """Annotate frozen results without altering model-derived coverage or scores."""
    result["unresolved_inputs"] = [
        {field:row[field] for field in ("exchange", "symbol", "origin", "reason") if isinstance(row.get(field), str)}
        for row in manifest.get("unresolved", ()) if isinstance(row, dict)
    ]
    packets = [packet for packet in packets if isinstance(packet, dict) and packet.get("matrix")]
    if not packets:
        return result
    stocks = {stock["listing"]:stock for stock in manifest["stocks"]}
    measured_cells = 0
    for row in result["rows"]:
        stock = stocks.get(row["listing"])
        if stock is None:
            continue
        facts = threat_facts.measured(stock, packets, manifest.get("as_of"))
        if facts:
            row["measured_facts"] = facts
            measured_cells += len(facts)
        else:
            row.pop("measured_facts", None)
    result["fact_method_version"] = threat_facts.VERSION
    result.setdefault("threat_counts", {})["measured_fact_cells"] = measured_cells
    return result


def _catalysts(events, listing, as_of):
    indian = listing.split(":", 1)[0] in {"NSE", "BSE"}
    zone = ZoneInfo("Asia/Kolkata" if indian else "America/New_York")
    cutoff = datetime.fromisoformat(as_of).astimezone(zone).date()
    upcoming = []
    for event in events:
        if not (event.get("event_date") and event.get("claim_provenance")):
            continue
        days = (date.fromisoformat(event["event_date"]) - cutoff).days
        if 0 <= days <= 90:
            upcoming.append({"event_date":event["event_date"],"days_until":days,"trigger":event["Trigger"],
                             "category":"C"+event["Category ID"],"source_id":event["source_id"]})
    return sorted(upcoming, key=lambda event:(event["event_date"],event["category"],event["source_id"]))


def project(manifest, jobs, *, fact_packet=None):
    keys = [s["listing"] for s in manifest["stocks"]]
    rows_seen, audits = defaultdict(list), defaultdict(list)
    seen_sources = defaultdict(lambda:defaultdict(set))
    slots, definitions = defaultdict(lambda:defaultdict(dict)), defaultdict(dict)
    accepted_categories = defaultdict(lambda:defaultdict(set))
    failed_assignments, returned, assessments = {}, set(), {}
    assigned_listings, assigned_cells, returned_cells = set(), set(), set()
    used_protocol = False
    for job, slot, assigned, _, *packets in jobs:
        assigned_listings.update(assigned)
        packet = (packets[0] if packets else None) or {}
        modern = packet.get("threat_version") == 2
        structured = modern and (packet.get("threat_protocol") == threat_protocol.VERSION
                                 or threat_protocol.MARKER in (getattr(job, "prompt", None) or ""))
        used_protocol |= structured
        error = None
        if structured:
            targets = {key:packet["targets"].get(key, ()) for key in assigned}
            assigned_cells.update((key, category) for key, categories in targets.items() for category in categories)
            parsed, decisions = _structured_rows(job, packet, targets, manifest["as_of"], assessments, audits)
            returned_cells.update(decisions)
        else:
            parsed, error = parse_rows(job.response, "threats", set(assigned))
            if job.status not in ("partial", "completed") and "invalid output contract" not in str(getattr(job, "error_message", "")):
                parsed, error = {}, getattr(job, "error_message", None) or job.status
        for key in assigned:
            for category, ids in packet.get("matrix", {}).get(key, {}).items():
                seen_sources[key][category].update(ids)
            if key in parsed:
                failed_assignments.pop((slot, key), None)
            elif job.status in TERMINAL:
                failed_assignments[slot, key] = {"job_id":job.id,"reason":error or f"Missing or duplicate row for {key}"}
        for key, row in parsed.items():
            returned.add(key)
            raw = {k:v for k,v in row.items() if k != "Evidence"}
            if raw:
                rows_seen[key].append(raw)
        records = _records(parsed, packet, job, modern, structured, accepted_categories[slot],
                           definitions[slot], audits, assessments, manifest["as_of"])
        for record in records:
            trace = record.pop("_evidence_trace")
            key = record["Exchange"]+":"+record["Symbol"]
            category = "C"+record.get("Category ID", record["Category"])
            scenario = record["Scenario"].strip().lower()
            entry = {**record, "job_id":job.id, **trace}
            if entry["Disposition"] == "Accepted":
                _retain_event(slots[slot][key], entry, scenario, category, structured)
            if entry["Disposition"] == "Accepted":
                accepted_categories[slot][key].add(category)
                if scenario != "clear":
                    definitions[slot][scenario] = category, record["Likelihood"]
                if structured:
                    assessments[key, category] = {"status":"verified","reason":entry["Rationale"],"source_id":entry.get("source_id")}
            elif structured:
                assessments[key, category] = {"status":"evidence_rejected","reason":entry["Disposition"]}
            audits[key].append(entry)
    catalogue, active_evidence, tables = {}, defaultdict(list), []
    for slot, group in slots.items():
        slot_events = []
        for key, decisions in group.items():
            for (category, scenario), entry in decisions.items():
                slot_events.append(entry)
                active_evidence[key].append(entry)
                if scenario != "clear":
                    catalogue.setdefault(f"{slot}:{scenario}", {"scenario":entry["Scenario"],"category":category,
                                         "trigger":entry["Trigger"],"likelihood":entry["Likelihood"],"slot":slot+1})
        tables.append(({":".join(key):value for key,value in stock_scorecards(
            [{**entry,"Category":entry["Category ID"]} for entry in slot_events]).items()}, []))
    result = []
    for key in keys:
        row = threats(key,tables,rows_seen[key])
        row["evidence"] = audits[key]
        row["extreme"] = any(entry.get("Impact") == "5" for entry in active_evidence[key])
        row["source_ids"] = {category:sorted(ids) for category,ids in seen_sources[key].items()}
        row["listing"] = key
        if row["score"] is None:
            row.update(coverage="Unassessed",reason="Insufficient verified risk categories")
        if used_protocol:
            active_categories = {"C"+entry["Category ID"]:entry for entry in active_evidence[key]}
            states = {}
            for i in range(1, len(CATEGORIES)+1):
                category = f"C{i}"
                if entry := active_categories.get(category):
                    states[category] = {"status":"verified","reason":entry["Rationale"],"source_id":entry.get("source_id")}
                else:
                    states[category] = assessments.get((key, category), {"status":"not_dispatched","reason":"No eligible frozen source was dispatched"})
            row["category_assessments"] = states
            leading = max((entry for entry in active_evidence[key] if entry.get("Scenario", "").lower() != "clear"),
                          key=lambda entry: int(entry["Likelihood"])*int(entry["Impact"]), default=None)
            if leading:
                row["leading_threat"] = {"scenario":leading["Scenario"],"category":"C"+leading["Category ID"],
                                         "trigger":leading["Trigger"],"event_date":leading.get("event_date"),
                                         "source_id":leading.get("source_id")}
            if upcoming := _catalysts(active_evidence[key], key, manifest["as_of"]):
                row["catalysts"] = upcoming
        result.append(row)
    counts = {"expected":len(keys),"returned":len(returned),"scored":sum(r["score"] is not None for r in result),
              "complete":sum(r["coverage"]=="Complete" for r in result),
              "verified_cells":sum(r["assessed"] for r in result),"jobs_passed":sum(j.status=="completed" for j,*_ in jobs)}
    if used_protocol:
        counts.update(assigned=len(assigned_listings), assigned_cells=len(assigned_cells), returned_cells=len(returned_cells))
    result = {"threat_version":2,"assessment_version":3,"scenarios":list(catalogue.values()),"rows":result,
              "threat_counts":counts,"errors":list(failed_assignments.values()),"job_ids":[j.id for j,*_ in jobs]}
    if used_protocol:
        result["threat_protocol"] = threat_protocol.VERSION
    measured_packets = []
    for job in jobs:
        if len(job) > 4 and isinstance(job[4], dict):
            annotate(result, job[4])
            if job[4].get("threat_protocol") == threat_protocol.VERSION:
                measured_packets.append(job[4])
    apply_measured_facts(result, manifest, *measured_packets, fact_packet)
    return annotate(result, {})
