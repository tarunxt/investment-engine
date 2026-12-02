"""Fill gaps in one frozen output using a new, independently addressable child output."""
from app.domains.runs.final_score_math import ACTION_HEADER, normalize_action
from .rebalance_output import BUY, FACTORS, PLAN_FIELDS, R_WEIGHTS, favorable, quantity, weighted


def gaps(result):
    if result.get("rubric_version"):
        return {row["listing"]: ["cruxx"] for row in result["rows"]
                if row.get("signed_terms", {}).get("cruxx") is None}
    missing={}
    for row in result["rows"]:
        terms=row.get("signed_terms",{})
        fields=[f for f in FACTORS if terms.get(f) is None]
        if terms.get("action") is None:
            fields.extend(["action", "cruxx", "delta", "entry", "stop", "target"])
        invalid = {f for slot in row.get("trade_gaps", {}).values() for f in slot} if not row.get("sizing_rows") else set()
        if row.get("action") in ("Buy New","Add more") and invalid.intersection({"delta","price","entry","stop","target"}):
            fields.extend(["action","cruxx","delta","entry","stop","target"])
        if row.get("action") in ("Trim","Sell All") and invalid:
            fields.extend(["action","delta","cruxx"])
        if fields:
            missing[row["listing"]]=list(dict.fromkeys(fields))
    return missing


def with_evidence(requests,packets):
    eligible={}
    for k,fields in requests.items():
        p=packets.get(k,{})
        allowed=p.get("allowed",{})
        known_units = p.get("units") is not None
        actionable = [f for f in fields if (
            allowed.get(f)
            or f == "action" and allowed.get("cruxx") and known_units
            or f == "delta" and known_units and (p.get("price") or p.get("settled"))
            or f in ("entry", "stop", "target") and known_units and p.get("price")
        )]
        if actionable:
            eligible[k]=actionable
    return eligible


def source_signature(packet, field):
    from .universe import digest
    factor = field if field in FACTORS else "cruxx"
    refs = packet.get("refs", {})
    sources = [digest({k:v for k,v in refs[r].items() if k != "received_at"}) for r in packet.get("allowed", {}).get(factor, []) if r in refs]
    return digest([sorted(sources), *([packet.get(k) for k in ("units", "settled", "price")]
                                      if field not in FACTORS else [])])


async def exclude_exhausted(db, original, eligible, packets, owner, portfolio):
    from .router import observations, owned
    remaining = {key:list(fields) for key,fields in eligible.items()}
    seen = set()
    while original and remaining and original.id not in seen:
        seen.add(original.id)
        if not original.data.get("data_recovery"):
            for job, _, _, _, previous in await observations(db, original, owner, portfolio):
                records = (job.runtime_metadata_json or {}).get("rebalance_records", {})
                for call in records.get("calls", []):
                    if call.get("phase") != "repair":
                        continue
                    for key, attempted in (call.get("requested") or {}).items():
                        if key not in remaining or key not in previous.get("packets", {}):
                            continue
                        remaining[key] = [f for f in remaining[key] if f not in attempted or
                            source_signature(previous["packets"][key], f) != source_signature(packets[key], f)]
                        if not remaining[key]:
                            del remaining[key]
        parent = original.result_json.get("recovered_from") if original.data.get("data_recovery") else original.result_json.get("repaired_from")
        original = await owned(db,owner,portfolio,"attempt",parent) if parent and remaining else None
    return remaining


def _valid_sizing_row(view, action, market):
    if normalize_action(view.get(ACTION_HEADER)) != action:
        return False
    change = quantity(view.get("Units Change"), market)
    if change is None:
        return False
    if action in BUY:
        return change > 0
    if action in ("Trim", "Sell All"):
        return change < 0
    return action == "Hold" and change == 0


def _candidate_thesis_repair(original, repair, requested):
    if not original or not repair or "cruxx" not in requested:
        return original
    if original.get("rubric_version") != repair.get("rubric_version"):
        return original
    original_factors = original.get("factor_sources", {})
    repaired_factors = repair.get("factor_sources", {})
    if "cruxx" in original_factors or "cruxx" not in repaired_factors:
        return original
    # A model repair may fill only the thesis. Preserve measured facts that
    # already explain a persisted score and route source changes separately.
    compatible = all(repaired_factors.get(factor) == component for factor, component in original_factors.items())
    return repair if compatible else original


def combine(parent, child, requested, *, market="india"):
    repairs={r["listing"]:r for r in child["rows"]}
    if parent.get("rubric_version"):
        rows = [_candidate_thesis_repair(original, repairs.get(original["listing"]), requested.get(original["listing"], ()))
                for original in parent["rows"]]
        return {**child, "rows": rows, "rubric_version": parent["rubric_version"],
                "repaired_from": parent["id"], "requested_fields": requested,
                "model_tables": [*parent.get("model_tables", []), *child.get("model_tables", [])]}
    rows=[]
    for original in parent["rows"]:
        key=original["listing"]
        fields=requested.get(key,[])
        if not fields:
            rows.append(original)
            continue
        repair=repairs.get(key, {})
        terms=dict(original.get("signed_terms",{}))
        action=original.get("action")
        for f in fields:
            if terms.get(f) is None and repair.get("signed_terms",{}).get(f) is not None:
                terms[f]=repair["signed_terms"][f]
                if f=="action":
                    action=repair["action"]
        signed,weight=weighted(terms,R_WEIGHTS)
        row={**original,"score":favorable(signed),"available_weight":weight,"action":action,"signed_terms":terms,
             "terms":{k:favorable(terms.get(k)) for k in R_WEIGHTS},
             "coverage":"Complete" if weight==sum(R_WEIGHTS.values()) else "Partial" if weight else "Unassessed"}
        if set(fields).intersection(PLAN_FIELDS) and action:
            accepted = [r for r in repair.get("sizing_rows", repair.get("raw_rows", []))
                        if _valid_sizing_row(r, action, market)]
            if accepted:
                row["sizing_rows"]=accepted
                row["trade_gaps"]={}
                if original.get("action") is None:
                    row["raw_rows"]=accepted
                    row["model_count"]=repair.get("model_count",0)
            elif original.get("action") is None:
                row["trade_gaps"]=repair.get("trade_gaps") or {"repair":["Action plan unavailable"]}
        if not row.get("sizing_rows") and any(row.get("trade_gaps",{}).values()) and row["coverage"]=="Complete":
            row["coverage"]="Partial"
        if "rubric_shadow" in original:
            row["rubric_shadow"] = _candidate_thesis_repair(original["rubric_shadow"], repair.get("rubric_shadow"), fields)
        rows.append(row)
    return {**child,"rows":rows,"repaired_from":parent["id"],"requested_fields":requested,
            "model_tables":[*parent.get("model_tables",[]),*({**t,"requested_fields":requested} for t in child["model_tables"])]}
