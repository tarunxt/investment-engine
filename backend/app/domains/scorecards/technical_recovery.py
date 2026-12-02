"""Append an evidence-only revision; historical outputs and baskets are immutable."""
from datetime import datetime, timezone
from . import storage
from .final import annotate_technical_result
from .technical_output import saved_rows
from .technical_sources import collect
from .universe import digest


def prior_evidence_is_stronger(prior, current):
    if current is None or current.get("coverage_pct", 0) < prior.get("coverage_pct", 0):
        return True
    if prior.get("score") is not None and current.get("score") is None:
        return True
    factors = current.get("factors", {})
    return any(value.get("value") is not None and factors.get(name, {}).get("value") is None
               for name, value in prior.get("factors", {}).items())


def same_ledger(prior, current):
    return bool(prior.get("input_hash") and current and current.get("input_hash") == prior["input_hash"])


def merge_evidence(old, previous, updated, requested):
    """Merge repaired evidence without modifying untouched rows and their provenance."""
    already_v3 = old.get("scoring_version") == 3
    technical = {**previous.get("technical", {}), **updated.get("technical", {})}
    listings = {**previous.get("listings", {}), **updated.get("listings", {})}
    fresh_baselines = updated.get("legacy_baselines", {})
    baselines = {**previous.get("legacy_baselines", {}), **fresh_baselines}
    annotations = dict(previous.get("original_annotations", {}))
    refs = {}
    for row in old["rows"]:
        key = row["listing"]
        if not already_v3:
            if row.get("score") is not None:
                baselines[key] = row["score"]
            continue
        prior = row["technical_v3"]
        current = technical.get(key)
        if key not in requested or prior_evidence_is_stronger(prior, current):
            technical[key] = current = prior
            listings[key] = previous.get("listings", {}).get(key, [])
            baselines[key] = row.get("legacy_score")
        unchanged = same_ledger(prior, current)
        if not unchanged and key not in fresh_baselines:
            baselines.pop(key, None)
        if unchanged and row.get("legacy_score") is not None:
            # Frozen, already available grades keep their previous source. A prior
            # null must never replace a grade computed from recovered US candles.
            baselines[key] = row["legacy_score"]
        if row.get("raw_rows"):
            annotation = row["raw_rows"][0]
            job = row.get("commentary_job")
            annotations.setdefault(key, {"row": annotation, "job": job, "input_hash": prior.get("input_hash")})
            if unchanged:
                refs[key] = (annotation, job)
    return {**updated, "technical": technical, "listings": listings, "carried_comments": refs,
            "legacy_baselines": baselines, "original_annotations": annotations}


async def recover(db, original, owner, username, only=None, commit=True, portfolio="india"):
    old=original.result_json
    rev_id=original.data["revision_id"]
    rev=await storage.lookup(db,owner,portfolio,"revision",rev_id,card="technical")
    packet_id=original.data["settings"].get("packet_id")
    packet=await storage.lookup(db,owner,portfolio,"packet",packet_id) if packet_id else None
    previous=packet.data["research"] if packet else {}
    already_v3=old.get("scoring_version")==3
    requested={r["listing"] for r in old["rows"] if not already_v3 or r["coverage"]!="Complete"}
    if only is not None:
        requested.intersection_update(only)
    if not requested:
        return old
    manifest=rev.manifest
    workflow_id=original.row.workflow_id
    run_id=original.row.run_id
    original_id=original.id
    settings=dict(original.data["settings"])
    from .technical_history import prior_bars
    prior=await prior_bars(db,manifest,requested) if portfolio == "india" else {}
    await db.commit()
    if previous and not already_v3:
        # Earlier packets hold raw exchange bars and provider bars of unknown adjustment basis.
        def frozen_bars(rows):
            return [{**bar,"basis":"venue-raw" if "nseindia.com/" in bar.get("url","") or "bseindia.com/" in bar.get("url","") else "unverified-provider"}
                    for bar in rows if bar.get("kind")=="daily_bar"]
        previous={"listings":{key:frozen_bars(rows) for key,rows in previous.get("listings",{}).items()}}
    updated=await collect(manifest,username,{**previous,"prior_bars":prior},requested,
                          recovery_as_of=datetime.now(timezone.utc), durable=True)
    updated = merge_evidence(old, previous, updated, requested)
    refs = updated["carried_comments"]
    annotations = updated["original_annotations"]
    signature = digest([[key, ledger.get("input_hash"), updated["legacy_baselines"].get(key)]
                        for key, ledger in sorted(updated["technical"].items())])
    if already_v3 and all(
        same_ledger(row["technical_v3"], updated["technical"].get(row["listing"]))
        and row.get("legacy_score") == updated["legacy_baselines"].get(row["listing"])
        for row in old["rows"]
    ):
        return old
    await storage.lookup(db,owner,portfolio,"revision",rev_id,lock=True)
    identity=f"technical/recover/{original_id}/{signature}"
    existing=await storage.by_key(db,"attempt",identity,revision_id=rev_id)
    if existing:
        return existing.result_json
    packet=await storage.append(db,workflow_id,"packet",identity,{"research":updated},revision_id=rev_id)
    settings.update(packet_id=packet.id,parent=None,assignments=[])
    root=original.data.get("technical_root",original_id)
    record=await storage.append(db,workflow_id,"attempt",identity,{"card":"technical","settings":settings,
                                "recovered_from":original_id,"technical_root":root,"data_recovery":True},revision_id=rev_id)
    record.row.run_id=run_id
    result=saved_rows(manifest,updated,refs,[],[])
    counts=result["technical_counts"]
    if annotations:
        counts["commentary"]=len(annotations)
        counts["current_commentary"]=len(refs)
        for row in result["rows"]:
            if row["listing"] in annotations and not row["raw_rows"]:
                row["original_annotation"]=annotations[row["listing"]]
    scored=sum(row["score"] is not None for row in result["rows"])
    status="completed" if counts["complete"]==counts["expected"] else "partial" if scored else "unassessed"
    out={**result,"id":record.id,"revision_id":rev_id,"card":"technical","status":status,"scored":scored,
         "jobs":0,"completed":0,"research_notices":updated.get("notices", []),"recovered_from":original_id,
         "stage4_method":old.get("stage4_method","legacy"),"source_hashes":{}}
    if settings.get("shared_scorecard"):
        out.update(shared_method_version=1, as_of=manifest["as_of"])
    annotate_technical_result(out)
    record.row.status=status
    record.row.summary_json={**record.data,"result":out}
    if commit:
        await db.commit()
    else:
        await db.flush()
    return out
