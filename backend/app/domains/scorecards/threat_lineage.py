"""Trace Threats assessments separately from the scores used in a basket."""
from datetime import datetime

from sqlalchemy import select

from . import storage


async def latest_assessment(db, *, workflow_id=None, revision_id=None, owner=None):
    stage = storage.Stage
    query = select(stage).where(
        storage.of_kind("attempt", revision_id),
        stage.summary_json["card"].as_string() == "threats",
        stage.summary_json["result"]["status"].as_string().is_not(None),
        stage.status.in_(("completed", "partial", "unassessed")),
    )
    if workflow_id is not None:
        query = query.where(stage.workflow_id == workflow_id)
    else:
        query = query.join(storage.Workflow).where(
            storage.Workflow.user_id == owner, storage.Workflow.portfolio == "india",
        )
    row = await db.scalar(query.order_by(stage.id.desc()).limit(1))
    return storage.Document(row) if row else None


def cutoff(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.tzinfo is not None else None


def freshness(source_revision, source_time, target_revision, target_time):
    source, target = cutoff(source_time), cutoff(target_time)
    if not source or not target or source > target:
        return "unverified"
    if source_revision == target_revision:
        return "current" if source == target else "unverified"
    return "carried"


def security_identity(stock):
    if stock.get("isin"):
        return stock["isin"]
    identity = stock.get("identity")
    return identity if isinstance(identity, str) and identity.startswith("us:") else None


def matches(source, current, same_revision):
    if not source or source.get("listing") != current.get("listing"):
        return False
    old, new = security_identity(source), security_identity(current)
    return old == new if old and new else same_revision


def admitted_rows(attempt, source_revision, stock_inputs, current_cutoff):
    """Keep independently selected historical rows only for the same security."""
    source = source_revision.manifest
    prior = {row["listing"]: row for row in source["stocks"]}
    result = attempt.result_json
    accepted = []
    for row in result["rows"]:
        if row["listing"] not in stock_inputs:
            continue
        current, revision = stock_inputs[row["listing"]]
        state = freshness(source_revision.id, result.get("as_of") or source.get("as_of"),
                          revision, current_cutoff.get(revision))
        same_revision = source_revision.id == revision
        historical_without_cutoff = same_revision and not source.get("as_of") and not result.get("as_of")
        if matches(prior.get(row["listing"]), current, same_revision) and (
            state in {"current", "carried"} or historical_without_cutoff
        ):
            accepted.append(row)
    return {**result, "rows": accepted}


def _reference(attempt, revision):
    if attempt is None or revision is None:
        return None
    result = attempt.result_json
    return dict(output_id=attempt.id, run_id=attempt.row.run_id, revision_id=revision.id,
                as_of=result.get("as_of") or revision.manifest.get("as_of"),
                status=result.get("status") or attempt.row.status)


def _severe(assessment):
    return any(
        event.get("Disposition") == "Accepted" and str(event.get("Impact")) == "5"
        and event.get("Source") and event.get("As of")
        for event in assessment.get("evidence", ())
    )


def decorate(rows, *, assessment, assessment_revision, used, used_revision,
             revision_id, as_of, assigned_weight, available_weight, stock_inputs=None, cutoffs=None):
    """Attach source IDs and dates independently of ranking and broker eligibility."""
    latest = _reference(assessment, assessment_revision)
    scored = _reference(used, used_revision)
    reference = {}
    for prefix, item in (("assessment", latest), ("scoring", scored)):
        reference.update({f"{prefix}_{field}": item[field] if item else None
                          for field in ("output_id", "run_id", "revision_id", "as_of", "status")})
        reference[f"{prefix}_freshness"] = (
            freshness(item["revision_id"], item["as_of"], revision_id, as_of) if item else "unavailable"
        )
    reference.update(assigned_weight=assigned_weight, available_weight=available_weight)
    assessments = {row["listing"]: row for row in assessment.result_json.get("rows", ())} if latest else {}
    assessed_inputs = {row["listing"]: row for row in assessment_revision.manifest["stocks"]} if latest else {}
    for row in rows:
        key = row["listing"]
        stock, row_revision = stock_inputs[key] if stock_inputs else (row, revision_id)
        row_cutoff = (cutoffs or {}).get(row_revision, as_of)
        grade = assessments.get(key)
        assessment_state = "unavailable"
        if grade and matches(assessed_inputs.get(key), stock, row_revision == latest["revision_id"]):
            assessment_state = freshness(latest["revision_id"], latest["as_of"], row_revision, row_cutoff)
            if assessment_state == "unverified":
                grade = None
        else:
            grade = None
        details = row.get("score_details", {}).get("threats")
        has_score = scored and row.get("scores", {}).get("threats") is not None
        effective = details["effective"] if has_score and details else (
            100 * available_weight / row["available_weight"] if has_score and row.get("available_weight") else 0
        )
        row["threats"] = {
            "assessment_status": grade.get("coverage", "Unassessed") if grade else "Unassessed",
            "verified_categories": grade.get("assessed") if grade else None,
            "severe": bool(grade and _severe(grade)),
            "effective_weight": effective,
            "assessment_freshness": assessment_state,
            "scoring_freshness": freshness(scored["revision_id"], scored["as_of"], revision_id, as_of) if has_score else "unavailable",
        }
    return reference


async def final_threats(db, workflow_id, revision, rows, config, used, *, available_weight=None):
    assigned = config["weights"].get("threats", 0)
    if not assigned and not used:
        return None
    latest = await latest_assessment(db, workflow_id=workflow_id, revision_id=revision.id)
    assessment = latest or used
    used = used if assigned and any(row.get("scores", {}).get("threats") is not None for row in rows) else None
    return decorate(rows, assessment=assessment, assessment_revision=revision,
                    used=used, used_revision=revision, revision_id=revision.id,
                    as_of=revision.manifest.get("as_of"), assigned_weight=assigned,
                    available_weight=(available_weight if available_weight is not None else assigned) if used else 0)
