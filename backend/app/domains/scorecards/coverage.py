"""Read only saved outputs from one workflow and Stage 2 revision."""
from collections import Counter
import json
import re
from sqlalchemy import Integer, case, cast, func, literal, select, true
from sqlalchemy.dialects.postgresql import JSONB
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from . import storage
from .csv_scorecard_themes import CHANNEL_CARD
from .storage import Stage
from .final import SCORECARD_MEAN, technical_stage4_score


def summary(card, rows):
    if card in ("technical","threats"):
        return sum(r.get("score") is not None for r in rows),len(rows)
    # Each verdict appears once on each side of its pair.
    judgments = 0
    for row in rows:
        value = str(row.get("valid", 0))
        if re.fullmatch(r"[0-9]{1,9}", value):
            judgments += int(value)
    return judgments // 2, len(rows) * (len(rows) - 1) // 2


def output_rank(version, counts, scored, output):
    """Shared by the live board and the paginated Technical catalogue."""
    rank = (counts["complete"], -counts["insufficient"], counts.get("stage4_scored", 0), output) if counts else (scored, 0, 0, output)
    return (version, rank)


def stage4_value(result, stock):
    version = result["scoring_version"].as_integer()
    method = result["stage4_method"].as_string()
    return case((
        (version == 3) & ((method != "v3") | method.is_(None)), stock["legacy_score"].as_string()
    ), else_=stock["score"].as_string())


def jsonb_array(value):
    document = cast(value, JSONB)
    return case((func.jsonb_typeof(document) == "array", document), else_=cast(literal("[]"), JSONB))


async def technical_catalogue(db, owner, portfolio, sequences):
    """Read only compact saved projections for this owner's visible history page."""
    if not sequences:
        return {}
    data = Stage.summary_json
    result = data["result"]
    rows = result["rows"]
    postgres = db.get_bind().dialect.name == "postgresql"
    length = func.jsonb_array_length(jsonb_array(rows)) if postgres else func.json_array_length(rows)
    if postgres:
        stocks = func.jsonb_array_elements(jsonb_array(rows)).table_valued("value").alias("stock")
        stock = cast(stocks.c.value, JSONB)
        numeric_score = stock["score"].as_string()
        effective_score = stage4_value(result, stock)
    else:
        stocks = func.json_each(rows).table_valued("value").alias("stock")
        numeric_score = func.json_extract(stocks.c.value, "$.score")
        effective_score = case((
            (result["scoring_version"].as_integer() == 3) & (func.coalesce(result["stage4_method"].as_string(), "legacy") != "v3"),
            func.json_extract(stocks.c.value, "$.legacy_score"),
        ), else_=numeric_score)
    def count_rows(value):
        return select(func.count()).select_from(stocks).where(value.is_not(None)).correlate(Stage).scalar_subquery()
    legacy_scored = count_rows(numeric_score)
    stage4_scored = case((data["card"].as_string() == "technical", count_rows(effective_score)))
    scored = case((data["card"].as_string() == "technical", func.coalesce(
        result["scored"].as_integer(), result["technical_counts"]["complete"].as_integer(), legacy_scored
    )))
    # Use the exact revision policy of available(): newest published revision or
    # revision referenced by the last attempt of ANY card for this workflow.
    docs = (await db.execute(select(
        Workflow.sequence, Stage.stage, Stage.id, Stage.run_id,
        data["revision_id"].as_integer(), data["card"].as_string(),
        result["scoring_version"].as_integer(), result["technical_counts"],
        scored, length, stage4_scored,
    ).select_from(Stage).join(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, Workflow.sequence.in_(sequences),
        storage.of_kind("attempt") | storage.of_kind("revision"),
    ).order_by(Stage.id.desc()))).all()
    revision_ids = {}
    latest_attempts = {}
    for sequence, stage, output, _, revision, *_ in docs:
        if stage.startswith(storage.prefix("revision")):
            revision_ids.setdefault(sequence, output)
        else:
            latest_attempts.setdefault(sequence, revision or 0)
    ranks, summaries = {}, {}
    for sequence, _, output, run, revision, card, version, counts, scored, length, effective in docs:
        if card != "technical" or not length or revision != max(revision_ids.get(sequence, 0), latest_attempts.get(sequence, 0)):
            continue
        if version == 3 and counts:
            counts = {**counts, "stage4_scored": effective or 0}
        rank = output_rank(version == 3, counts if portfolio == "india" or version == 3 else None, scored or 0, output)
        if sequence in ranks and ranks[sequence] >= rank:
            continue
        ranks[sequence] = rank
        summaries[sequence] = {
            "output_id": output, "run_id": run,
            "expected": counts["expected"] if counts else length,
            "scored": counts["complete"] + counts["provisional"] if counts else scored,
            "complete": counts["complete"] if counts else None,
            "provisional": counts["provisional"] if counts else None,
        }
    return summaries


async def available(db, owner, portfolio, sequence, *, technical_only=False):
    def scoped(*cols):
        return select(*cols).select_from(Stage).join(Workflow).where(
            Workflow.user_id==owner, Workflow.portfolio==portfolio, Workflow.sequence==sequence)
    rev = await db.scalar(scoped(Stage.id).where(storage.of_kind("revision")).order_by(Stage.id.desc()).limit(1))
    attempt_revision = await db.scalar(scoped(Stage.summary_json["revision_id"].as_integer())
                            .where(storage.of_kind("attempt")).order_by(Stage.id.desc()).limit(1))
    rev=max((i for i in (rev,attempt_revision) if i),default=None)
    if not rev:
        from app.domains.auth.models import ActivityLog
        from .automatic_partial_merge import FINISHED, RESOURCE

        receipt = await db.scalar(select(ActivityLog.details).join(
            Workflow, Workflow.id == ActivityLog.resource_id).where(
                Workflow.user_id == owner, Workflow.portfolio == portfolio, Workflow.sequence == sequence,
                ActivityLog.user_id == owner, ActivityLog.action == FINISHED,
                ActivityLog.resource_type == RESOURCE).order_by(ActivityLog.id.desc()).limit(1))
        outcome = json.loads(receipt) if receipt else {}
        return {"revision_id":None,"cards":{},
                **({"merge_error": outcome["error"]} if outcome.get("status") == "blocked" and outcome.get("error") else {})}
    data = Stage.summary_json
    final = (await db.execute(scoped(Stage.id,data["result"]["attempts"],data["result"]["pending_cards"],data["result"]["threats"]).where(storage.of_kind("final",rev))
                             .order_by(Stage.id.desc()).limit(1))).first()
    result = data["result"]
    rows_expr = result["rows"]
    card_expr = data["card"].as_string()
    postgres = db.get_bind().dialect.name=="postgresql"
    stocks = data["manifest"]["stocks"]
    count = func.jsonb_array_length(jsonb_array(stocks)) if postgres else func.json_array_length(stocks)
    listing_count = await db.scalar(select(count).select_from(Stage).join(Workflow).where(
        Stage.id == rev, storage.of_kind("revision"), Workflow.user_id == owner, Workflow.portfolio == portfolio))
    # Decode each selected saved row array once. Correlated JSON expansion
    # repeatedly reparses large archived documents and can outlive the proxy.
    projections = [rows_expr]
    items = (await db.execute(scoped(
        Stage.id, Stage.run_id, card_expr, result["scoring_version"].as_integer(),
        result["pair_counts"], result["technical_counts"], result["technical_bullish"].as_integer(),
        func.coalesce(result["status"].as_string(), Stage.status), result["threat_diagnostics"],
        result["threat_counts"], result["jobs"].as_integer(), result["stage4_method"].as_string(), *projections,
    ).where(storage.of_kind("attempt",rev), card_expr.in_(["technical"] if technical_only else ["technical","pairwise","threats"]))
        .order_by(Stage.id.desc()))).all()
    cards = {}
    ranks={}
    for output,run,card,version,pair_counts,technical_counts,bullish,status,threat_diagnostics,threat_counts,jobs,stage4_method,*info in items:
        if not isinstance(info[0], list) or not info[0]:
            continue
        info[0] = [row for row in info[0] if isinstance(row, dict)]
        got, total = summary(card, info[0])
        scored = sum(row.get("score") is not None for row in info[0])
        returned = sum(isinstance(row.get("raw_rows"), list) and bool(row["raw_rows"]) for row in info[0])
        complete = sum(row.get("coverage") == "Complete" for row in info[0])
        method = {"scoring_version": version, "stage4_method": stage4_method}
        stage4_scored = sum(technical_stage4_score(row, method) is not None for row in info[0]) if card == "technical" else 0
        if technical_counts and card == "technical":
            technical_counts = {**technical_counts, "stage4_scored": stage4_scored or 0, "stage4_method": stage4_method or "legacy"}
            if version == 3:
                got = technical_counts["complete"] + technical_counts["provisional"]
                total = technical_counts["expected"]
        if card=="threats" and card in cards:
            continue
        if pair_counts:
            pair_counts = {**pair_counts, "scored_stocks": scored}
            got,total=pair_counts["judged"],pair_counts["expected"]
        v3=(card=="technical" and version==3) or bool(pair_counts)
        rank=output_rank(v3,technical_counts if portfolio == "india" or version == 3 else None,got,output)
        if card in cards and ranks[card]>=rank:
            continue
        ranks[card]=rank
        cards[card] = {"output_id":output,"run_id":run,"covered":got,"expected":total,
                       "used_output_id":(final[1] or {}).get(card) if final else None,"final_id":final[0] if final else None,**({"pair_counts":pair_counts} if pair_counts else {})}
        if technical_counts and card=="technical":
            cards[card]["technical_counts"]={**technical_counts,"bullish":bullish, **({"jobs_dispatched":jobs} if jobs is not None else {})}
        if card=="threats":
            cards[card].update(threat_returned=returned,threat_complete=complete,threat_status=status)
            if status in {"queued", "processing", "pending", "running"}:
                cards[card]["preview"] = True
            if threat_counts:
                cards[card].update(threat_counts=threat_counts, threat_returned=threat_counts.get("returned", returned),
                                   threat_complete=threat_counts.get("complete", complete))
            if threat_diagnostics:
                cards[card]["threat_diagnostics"] = threat_diagnostics
    threats = cards.get("threats")
    if threats and "threat_diagnostics" not in threats:
        from .threat_coverage import diagnostics
        source = await storage.lookup(db,owner,portfolio,"attempt",threats["output_id"])
        threats["threat_diagnostics"] = diagnostics(source.result_json["rows"])
    if portfolio == "india" or cards.get("technical", {}).get("technical_counts"):
        newest = (await db.execute(scoped(Stage.id, Stage.run_id, data["technical_preview"], data["result"]["status"].as_string())
                  .where(storage.of_kind("attempt", rev), data["card"].as_string()=="technical")
                  .order_by(Stage.id.desc()).limit(1))).first()
        if newest and newest[1] and newest[2] and not newest[3]:
            output, run_id, counts, _ = newest
            cards["technical"] = {"output_id":output, "run_id":run_id, "technical_counts":counts,
                                  "preview":True, "covered":counts["complete"]+counts["provisional"],
                                  "expected":counts["expected"], "used_output_id":(final[1] or {}).get("technical") if final else None,
                                  "final_id":final[0] if final else None}
    technical=cards.get("technical")
    if technical and technical.get("technical_counts"):
        root=await db.scalar(scoped(data["technical_root"].as_integer()).where(Stage.id==technical["output_id"]))
        work=await storage.by_key(db,"technical_work",str(root or technical["output_id"]),revision_id=rev)
        if work:
            from .technical_queue import summary as work_summary
            technical["technical_recovery"]=work_summary(work)
    out={"revision_id":rev,"listing_count":listing_count,"cards":cards}
    stage2_coverage = await db.scalar(scoped(data["manifest"]["stage2_coverage"]).where(Stage.id == rev, storage.of_kind("revision")))
    if stage2_coverage:
        out["stage2_coverage"] = stage2_coverage
    if technical_only:
        return out
    pair = cards.get("pairwise")
    workflow_id = await db.scalar(select(Workflow.id).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, Workflow.sequence == sequence,
    ))
    from .pair_work import progress
    active = await progress(db, rev, workflow_id)
    if active:
        preview = (await db.execute(scoped(Stage.id, Stage.run_id, data["preview"]["pair_counts"])
            .where(storage.of_kind("attempt", rev), Stage.id == active["output"], Stage.status == "processing"))).first()
        if preview and preview[2]:
            output, run_id, counts = preview
            pair = cards["pairwise"] = {
                "output_id": output, "run_id": run_id, "covered": counts["judged"], "expected": counts["expected"],
                "pair_counts": counts, "preview": True, "used_output_id": (final[1] or {}).get("pairwise") if final else None,
                "final_id": final[0] if final else None,
            }
        if pair:
            pair["recovery"] = active
    if pair and portfolio=="india" and not pair.get("pair_counts"):
        from .pair_evidence import attempt_packet
        from .pair_plan import summarize
        source=await storage.lookup(db,owner,portfolio,"attempt",pair["output_id"])
        packet=await attempt_packet(db,source)
        result=source.result_json
        if packet.get("packets"):
            pair["pair_counts"]=summarize(result["rows"],packet["packets"],"full",calls=result["jobs"],errors=len(result.get("errors",[])))
    rebalance, final_summary = await rebalance_summary(db, scoped, rev, owner, portfolio)
    if rebalance:
        cards["rebalance"]=rebalance
    if final_summary:
        if final and final[0] == final_summary["id"] and final[2]:
            final_summary["pending_cards"] = final[2]
        if final and final[0] == final_summary["id"] and final[3]:
            final_summary["threats"] = final[3]
        if pair and final and final[0]==final_summary["id"] and (used:=(final[1] or {}).get("pairwise")):
            used_counts=await db.scalar(scoped(data["result"]["pair_counts"]).where(Stage.id==used,storage.of_kind("attempt",rev)))
            if used_counts:
                final_summary["pairwise"]={"used":used,"judged":used_counts["judged"],"expected":used_counts["expected"]}
                available_counts=pair.get("pair_counts") or {}
                if (pair["output_id"]!=used and available_counts.get("mode")=="full" and pair["expected"] and
                        pair["covered"]==pair["expected"] and not available_counts.get("errors")):
                    final_summary["pairwise"]["completed_output"]=pair["output_id"]
        for card, contribution in final_summary.get("contributors", {}).items():
            if card in cards and cards[card]["output_id"] == contribution["output_id"]:
                cards[card]["used_listings"] = contribution["listings"]
        out["final_summary"]=final_summary
    return out


async def saved_result_rows(db, owner, portfolio, revision, record_id, kind, fields, *, card=None):
    data = Stage.summary_json
    rows = data["result"]["rows"]

    def scoped(*columns):
        query = select(*columns).select_from(Stage).join(Workflow).where(
            Stage.id == record_id, storage.of_kind(kind, revision),
            Workflow.user_id == owner, Workflow.portfolio == portfolio,
        )
        return query.where(data["card"].as_string() == card) if card is not None else query

    if db.get_bind().dialect.name != "postgresql":
        return (await db.scalar(scoped(rows))) or []
    # Only transfer the columns needed from this saved output.
    array = func.jsonb_array_elements(jsonb_array(rows)).table_valued("value").lateral()
    row = cast(array.c.value, JSONB)
    columns = [
        (row[name] if name in ("scores", "contributions") else row[name].as_string()).label(name)
        for name in fields
    ]
    return (await db.execute(scoped(*columns).join(array, true()))).mappings().all()


async def tight_base_chart_counts(db, owner, portfolio, revision, attempt_id):
    rows = await saved_result_rows(
        db, owner, portfolio, revision, attempt_id, "attempt", ("channel_verified",), card=CHANNEL_CARD,
    )
    flags = Counter(str(row.get("channel_verified")).lower() for row in rows)
    return {"verified": flags["true"], "csv_only": flags["false"],
            "unknown": len(rows) - flags["true"] - flags["false"]}


async def rebalance_summary(db, scoped, revision, owner, portfolio):
    from .rebalance_audit import coverage_counts, final_counts
    from .universe import utc
    data = Stage.summary_json
    result = data["result"]
    readiness=result["rebalance_readiness"]
    latest = (await db.execute(scoped(Stage.id,Stage.run_id, result["phase_seconds"].label("phase_seconds"),readiness["leading_factor"].as_string().label("leading_factor"),readiness["affected"].as_integer().label("affected"), *(readiness[k].as_integer().label(k) for k in ("ready","provisional","awaiting"))).where(storage.of_kind("attempt",revision),
              data["card"].as_string()=="rebalance", result["status"].as_string().in_(["completed","partial","unassessed"]))
              .order_by(Stage.id.desc()).limit(1))).first()
    final = (await db.execute(scoped(Stage.id, result["attempts"]["rebalance"].as_integer(),
              result["policy"]["weights"], result["attempts"], result["policy"]["aggregation"].as_string(),
              Stage.created_at, result["analysis_only"].as_boolean().label("analysis_only"))
              .where(storage.of_kind("final",revision))
              .order_by(Stage.id.desc()).limit(1))).first()
    has_output=None
    if latest:
        rows=await saved_result_rows(db, owner, portfolio, revision, latest.id, "attempt", ("score", "coverage", "action"))
        counts=coverage_counts(rows)
        has_output={"output_id":latest.id,"run_id":latest.run_id,"covered":counts["assessed"],"expected":len(rows),
                    "used_output_id":final[1] if final else None,"final_id":final[0] if final else None,
                    "counts":counts,"actions":dict(Counter(r.get("action") or "Unavailable" for r in rows))}
        if latest.phase_seconds:
            has_output["phase_seconds"] = latest.phase_seconds
        if latest.leading_factor:
            has_output["leading_factor"] = latest.leading_factor
            has_output["affected"] = latest.affected
        elif latest.ready is not None and (latest.provisional or latest.awaiting):
            # Historical snapshots predate the compact leading-factor summary.
            saved = await db.scalar(scoped(readiness["rows"]).where(Stage.id == latest.id))
            blockers = Counter(f for row in saved or [] for f in row.get("missing", {}))
            if blockers:
                has_output["leading_factor"], has_output["affected"] = blockers.most_common(1)[0]
        if latest.ready is not None:
            has_output["readiness"]={k:getattr(latest,k) for k in ("ready","provisional","awaiting")}
    summary=None
    if final:
        used=final[1]
        inputs=(has_output["expected"] if latest and used==latest.id else
                len(await saved_result_rows(db, owner, portfolio, revision, used, "attempt", ("coverage",))) if used else None)
        rows = await saved_result_rows(
            db, owner, portfolio, revision, final[0], "final",
            ("status", "action", "sizing_reason", "final", "scores", "contributions"),
        )
        summary={"id":final[0],"rebalance_output":used,"rebalance_inputs":inputs,**final_counts(rows)}
        if final.created_at is not None:
            summary["published_at"] = utc(final.created_at).isoformat()
        if final.analysis_only:
            summary["analysis_only"] = True
        if portfolio == "indmoney_us":
            summary["action_signals"] = sum(
                row.get("status") == "Complete" and row.get("action") in {"Buy New", "Add more", "Trim", "Sell All"}
                for row in rows
            )
        mean_policy = final[4] == SCORECARD_MEAN
        if final[2] is not None or mean_policy:
            summary["contributors"] = {}
        for card, attempt_id in (final[3] or {}).items():
            weight = (final[2] or {}).get(card, 0)
            count = sum((r.get("contributions") or r.get("scores") or {}).get(card) is not None and r.get("final") is not None for r in rows)
            if (mean_policy or weight > 0) and count:
                summary["contributors"][card] = {"output_id": attempt_id, "listings": count}
        if tight_base := summary.get("contributors", {}).get(CHANNEL_CARD):
            summary["tight_base_chart"] = await tight_base_chart_counts(
                db, owner, portfolio, revision, tight_base["output_id"],
            )
        if any(r.get("final") is not None for r in rows):
            summary["scored"]=sum(r.get("final") is not None for r in rows)
        elif rows and all(r.get("status")=="Unassessed" for r in rows):
            summary["scored"]=0
    return has_output,summary
