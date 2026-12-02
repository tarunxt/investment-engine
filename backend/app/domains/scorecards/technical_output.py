"""Revision-3 annotation contract and projection. Model commentary cannot change a factor."""
import json
from collections import Counter
from hashlib import sha256
from app.domains.jobs.output_contracts.document import parse_markdown

from . import technical_records
from .technical_records import assignment_contract, legacy_eligible
from .technical_shadow import candidate
from .technical_v3 import WEIGHTS

COLUMNS = ("Listing","Score /100","Coverage","Primary setup","Entry state","Strongest driver",
           "Contrary evidence or missing input","Trigger / invalidation","Evidence IDs","Legacy five-candle trend")
HEADER = "| " + " | ".join(COLUMNS) + " |"


def incumbent_prompt_row(key, research):
    r=research["technical"].get(key,{})
    candles=sorted((bar for bar in research.get("listings",{}).get(key,[]) if isinstance(bar,dict)
                    and isinstance(bar.get("as_of"),str) and {"open","high","low","close"} <= bar.keys()),
                   key=lambda bar:bar["as_of"])[-5:]
    return {"listing":key,"score":r.get("score"),"coverage":r.get("coverage","Insufficient data"),
            "factors":{k:{field:v.get(field) for field in ("value","points","inputs","reason")} for k,v in r.get("factors",{}).items()},
            "sources":{label:{f:(src.get("last_bar") or {}).get(f) for f in ("as_of","url")} for label,src in r.get("sources",{}).items()},
            "trigger_state":r.get("readiness"),"missing":r.get("reason"),"flags":r.get("flags"),
            "evidence_ids":evidence_ids(r),"recent_candles":[[v["as_of"],v["open"],v["high"],v["low"],v["close"]] for v in candles]}


def incumbent_instructions(research):
    benchmark = research.get("benchmark_listing", "NSE:NIFTYBEES")
    return ("Assess the next 20 completed trading sessions for every listing in the frozen order. "
            "Return exactly the table below and no other text. Copy the supplied backend score, coverage and entry state. "
            "Use — for unknown. A numeric zero is valid. Cite only the supplied evidence IDs, comma-separated. "
            "Explain the largest absolute weighted move from 50, the main contrary observation or missing factor, and the confirmed or waiting trigger. "
            "Use one observed setup. The five factors are Trend 25%, Momentum 20%, Relative strength 20%, Volume 15%, Setup 20%. "
            "Trend uses the distance to SMA50 and its five-session slope scaled by the median prior true range. "
            f"Momentum uses five-session log return scaled by prior daily MAD. Relative strength uses 20-session log excess versus {benchmark} scaled by prior tracking MAD. "
            "Volume uses signed last-five volume capped at twice the preceding 20-session median. Setup uses two closes against the same earlier 20-session range. "
            "Score = 50 + sum(weight × (observed factor - 50)). Missing optional factors have zero signed contribution. "
            "For the incumbent comparison only, independently rate the latest five supplied candles on the legacy integer scale -3 strongly bearish through 0 mixed to +3 strongly bullish. "
            "Leave this comparison blank unless five dated candles are supplied. It never contributes to the v3 score.\n"
            +HEADER)


def prompt(revision, keys, research):
    market = revision.manifest.get("market", "india")
    payload = [incumbent_prompt_row(key, research) for key in keys]
    return (f"[INDEPENDENT_SCORECARD:{market}:technical:{revision.id}]\n[TECHNICAL_V3]\n[STAGE2_SHARED_EVIDENCE_ONLY]\n"
            + incumbent_instructions(research) + "\n"
            + json.dumps({"cutoff":revision.manifest["as_of"],"revision":revision.id,"assignments":payload},ensure_ascii=False,separators=(",",":")))


def evidence_ids(r):
    stock=(r.get("sources") or {}).get("stock") or {}
    ids=["STATUS"]
    if stock.get("last_bar"):
        ids.append("PRICE")
    if ((r.get("factors") or {}).get("Relative strength") or {}).get("value") is not None:
        ids.append("BENCH")
    return ids


def ensure_ledgers(manifest, research):
    """Project a retryable placeholder when a listing's evidence packet is absent."""
    research = research or {}
    rows = dict(research.get("technical") or {})
    for stock in manifest["stocks"]:
        key = stock["listing"]
        row = rows.get(key)
        if (isinstance(row, dict) and {"score", "coverage", "factors", "readiness"} <= row.keys()
                and isinstance(row["factors"], dict) and isinstance(row["readiness"], dict)
                and all(isinstance(data, dict) and "value" in data for data in row["factors"].values())):
            continue
        cutoff = manifest.get("as_of")
        reason = "Technical evidence packet unavailable for this listing"
        rows[key] = {
            "version": 3, "listing": key, "as_of": cutoff, "session": None,
            "input_hash": sha256(json.dumps([key, cutoff, reason]).encode()).hexdigest(),
            "score": None, "coverage": "Insufficient data", "coverage_pct": 0,
            "factors": {name: {"weight": weight, "value": None, "points": None, "inputs": {}, "reason": reason}
                        for name, weight in WEIGHTS.items()},
            "reason": reason, "direction": "Unassessed", "range": None,
            "flags": [], "sources": {}, "vintage": "unavailable", "benchmark_missing_sessions": [],
            "readiness": {"setup": "20-session range", "entry": "Unassessed"},
            "provider_status": {"reason": reason},
        }
    return {**research, "listings": research.get("listings") or {}, "calendars": research.get("calendars") or {},
            "notices": research.get("notices") or [], "technical": rows}


def same_evidence(left, right):
    fingerprint = left.get("input_hash")
    return bool(fingerprint and fingerprint == right.get("input_hash"))


def carry_parent(research, previous):
    """Carry verified parent fields only when the input ledger is identical."""
    comments = dict(research.get("carried_comments", {}))
    baselines = dict(research.get("legacy_baselines", {}))
    grades = dict(research.get("carried_legacy_grades", {}))
    for row in (previous or {}).get("rows", ()):
        key = row["listing"]
        if not same_evidence(row.get("technical_v3") or {}, research.get("technical", {}).get(key) or {}):
            continue
        if row.get("raw_rows") and not row.get("model_disagreement"):
            comments[key] = (row["raw_rows"][0], row.get("commentary_job"))
        if row.get("legacy_score") is not None and baselines.get(key) is None:
            baselines[key] = row["legacy_score"]
        grade = (row.get("signed_terms") or {}).get("candles")
        if grade is not None and row.get("legacy_grade_job") is not None:
            grades[key] = (grade, row["legacy_grade_job"])
    return {**research, "carried_comments": comments, "legacy_baselines": baselines, "carried_legacy_grades": grades}


def annotations(content, assigned):
    blocks,findings=parse_markdown(content or "")
    tables=[b for b in blocks if b.kind=="table" and tuple(b.headers)==COLUMNS]
    if len(tables)!=1 or any(f.severity=="error" and f.code!="row_width" for f in findings):
        return {}, "Technical commentary requires the frozen v3 table"
    valid={}
    counts=Counter()
    for cells in tables[0].rows:
        k=cells[0] if cells else None
        if k not in assigned:
            continue
        counts[k]+=1
        if len(cells)!=len(COLUMNS):
            continue
        r=dict(zip(COLUMNS,cells))
        refs={i.strip() for i in r["Evidence IDs"].split(",")}
        if refs and refs <= set(assigned[k]) and r["Strongest driver"].strip() and r["Contrary evidence or missing input"].strip():
            valid[k]=r
    return {k:v for k,v in valid.items() if counts[k]==1},None


def project(manifest, jobs):
    latest=jobs[-1][-1]
    research=ensure_ledgers(manifest, latest)
    accepted=dict(research.get("carried_comments",{}))
    compact_grades=dict(research.get("carried_legacy_grades",{}))
    errors=[]
    for job,slot,keys,_,packet in jobs:
        assigned_packet=ensure_ledgers(manifest,packet)
        packet_rows=assigned_packet["technical"]
        job_prompt=getattr(job,"prompt","") or ""
        mode=next((mode for mode,marker in technical_records.MODE_MARKERS.items() if marker in job_prompt),None)
        issue=None
        rows={}
        if job.status not in ("completed","partial"):
            issue=job.status
        elif mode:
            rows=technical_records.response_records(job.response,assignment_contract(keys,assigned_packet,mode))
        else:
            refs={k:evidence_ids(packet_rows.get(k) or {}) for k in keys}
            rows,issue=annotations(job.response,refs)
        if issue or rows.keys()!=set(keys):
            errors.append({"job_id":job.id,"reason":issue or "Missing or invalid listing commentary"})
        for key,value in rows.items():
            ledger=research["technical"].get(key) or {}
            if packet is not latest and not same_evidence(packet_rows.get(key) or {},ledger):
                continue
            if mode=="legacy":
                compact_grades[key]=(value,job.id)
            elif mode=="commentary":
                accepted[key]=(technical_records.render_annotation(ledger,value),job.id)
            else:
                accepted[key]=(value,job.id)
    return saved_rows(manifest,research,accepted,errors,[j.id for j,*_ in jobs],compact_grades=compact_grades)


def saved_rows(manifest,research,accepted,errors,job_ids,*,compact_grades=None):
    research=ensure_ledgers(manifest,research)
    compact_grades=compact_grades or research.get("carried_legacy_grades",{})
    results=[]
    for stock in manifest["stocks"]:
        key=stock["listing"]
        r=research["technical"][key]
        a,job=accepted.get(key,({},None))
        mismatch=False
        if a and "Score /100" in a:
            try:
                copied=None if a["Score /100"] in ("—","-","") else float(a["Score /100"])
                mismatch=copied!=r["score"] or a["Coverage"]!=r["coverage"]
            except (ValueError,TypeError):
                mismatch=True
        legacy,legacy_job=compact_grades.get(key,(None,None))
        bars={b["as_of"][:10] for b in research["listings"].get(key,[]) if isinstance(b,dict)
              and b.get("kind")=="daily_bar" and isinstance(b.get("as_of"),str)}
        days=list(research["calendars"].get(key.split(":")[0],{}))[-5:]
        if legacy is None and a.get("Legacy five-candle trend") in ("-3","-2","-1","0","1","2","3","+1","+2","+3") and len(days)==5 and set(days)<=bars and "PRICE" in {v.strip() for v in a.get("Evidence IDs","").split(",")}:
            legacy=int(a["Legacy five-candle trend"])
            legacy_job=job
        baseline=research.get("legacy_baselines",{}).get(key)
        if baseline is None and legacy is not None:
            baseline=(legacy+3)*100/6
        results.append({"listing":key,"score":r["score"],"coverage":r["coverage"],"reason":technical_records.default_reason(r),"technical_v3":r,
                        "terms":{k:v["value"] for k,v in r["factors"].items()},"readiness":r["readiness"],
                        "legacy_score":baseline,"signed_terms":{"candles":legacy},
                        "raw_rows":[a] if a else [],"commentary_job":job,"model_disagreement":mismatch,
                        **({"legacy_shadow":candidate(research,key,r)} if manifest.get("market","india")=="india" else {}),
                        **({"legacy_grade_job":legacy_job} if legacy_job is not None else {})})
    groups={}
    for row in results:
        key=row["technical_v3"].get("canonical_listing",row["listing"])
        groups.setdefault(key,[]).append(row)
    # Source references are retained for traceability. A verified same-venue alias counts once.
    count=Counter("Complete" if all(v["coverage"]=="Complete" for v in rows) else
                  "Insufficient data" if any(v["score"] is None for v in rows) else "Provisional"
                  for rows in groups.values())
    counts={"expected":len(groups),"complete":count["Complete"],"provisional":count["Provisional"],
            "insufficient":count["Insufficient data"],"commentary":sum(bool(row["raw_rows"]) for row in results),
            "commentary_eligible":sum(row["score"] is not None for row in results),
            "commentary_missing":sum(row["score"] is not None and (not row["raw_rows"] or row["model_disagreement"]) for row in results),
            "legacy_scored":sum(row["legacy_score"] is not None for row in results)}
    counts["jobs_dispatched"] = len(set(job_ids))
    counts["timing"] = research.get("timing", {})
    if "market_archive" in research:
        counts["market_archive"] = research["market_archive"]
    gaps = {}
    for row in results:
        listing, ledger = row["listing"], row["technical_v3"]
        if ledger["coverage"] == "Complete":
            continue
        session = ledger.get("session") or "Unknown session"
        reason = (ledger.get("provider_status") or {}).get("reason")
        if ledger.get("stock_close_missing"):
            gaps.setdefault(f"Stock close · {session}", []).append(listing)
        missing = ledger.get("benchmark_missing_sessions")
        if missing:
            benchmark = ledger.get("benchmark", "NSE:NIFTYBEES").split(":")[-1]
            gaps.setdefault(f"{benchmark} · {len(missing)} missing sessions · latest {missing[-1]}", []).append(listing)
        if ledger.get("stock_close_missing") and ledger.get("archive_status"):
            gaps.setdefault(f"{listing.partition(':')[0]} archive · {ledger['archive_status']}", []).append(listing)
        if reason:
            gaps.setdefault(reason, []).append(listing)
    counts["evidence_gaps"] = gaps
    if len(groups)!=len(results):
        counts["source_rows"]=len(results)
    return {"scoring_version":3,"rows":results,"errors":errors,"model_tables":[],"recovered_pairs":[],
            "job_ids":job_ids,"technical_counts":counts,
            "technical_bullish":sum(all(r["coverage"]=="Complete" and r["score"]>55 for r in refs) for refs in groups.values())}
