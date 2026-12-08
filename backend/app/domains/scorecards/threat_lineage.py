"""Trace Threats assessments separately from the scores used in a basket."""
from datetime import datetime, timedelta
from math import isfinite

from sqlalchemy import select

from app.domains.runs.threat_scores import top_three
from . import storage
from .final import SCORECARD_MEAN
from .market_policy import ThreatStage4Policy
from .prompts import CATEGORIES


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


def actual_cutoff(result, manifest):
    expected, received = manifest.get("as_of"), result.get("as_of")
    if received is not None and (not cutoff(received) or expected and cutoff(expected) != cutoff(received)):
        return None
    return received or (expected if cutoff(expected) else None)


def final_source(attempt, revision, workflow_id=None):
    """Validate a Stage 4 input against the exact revision and optional workflow."""
    result = attempt.result_json
    if (not result or (workflow_id is not None and attempt.row.workflow_id != workflow_id)
            or attempt.data["revision_id"] != revision.id
            or result.get("revision_id", revision.id) != revision.id):
        return False
    if not (revision.manifest.get("as_of") or result.get("as_of") or result.get("assessment_version")):
        # Pre-receipt finals kept a same-revision result without cutoff or status metadata.
        return True
    return (
        attempt.row.status in {"completed", "partial", "unassessed"}
        and actual_cutoff(result, revision.manifest) is not None
    )


def method_version(result):
    return [result.get("assessment_version"), result.get("threat_protocol")]


def carry_status(result, source_time, target_time, rollout, current_result=None):
    """Evaluate carry eligibility without silently changing the incumbent."""
    source, target = cutoff(source_time), cutoff(target_time)
    if not source or not target or source > target:
        return "unverified"
    if target - source > timedelta(hours=rollout.carry_hours):
        return "expired"
    version = method_version(result)
    if version not in ([3, None], [3, 1]) or current_result and version != method_version(current_result):
        return "method_mismatch"
    return "eligible"


def admitted_rows(attempt, source_revision, stock_inputs, current_cutoff, *, rollout=None, current_result=None):
    """Keep independently selected historical rows only for the same security."""
    source = source_revision.manifest
    prior = {row["listing"]: row for row in source["stocks"]}
    result = attempt.result_json
    source_time = actual_cutoff(result, source)
    rollout = rollout or ThreatStage4Policy()
    newest_revision = max(current_cutoff, default=source_revision.id)
    accepted = []
    for row in result["rows"]:
        if row["listing"] not in stock_inputs:
            continue
        current, revision = stock_inputs[row["listing"]]
        if rollout.enforce_carry and revision < newest_revision:
            continue  # No confirmed identity in the latest preview's Stage 2 scope.
        target_time = current_cutoff.get(revision)
        state = freshness(source_revision.id, source_time, revision, target_time)
        same_revision = source_revision.id == revision
        historical_without_cutoff = same_revision and not source.get("as_of") and not result.get("as_of")
        if state == "carried" and rollout.enforce_carry and carry_status(
            result, source_time, target_time, rollout, current_result,
        ) != "eligible":
            continue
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
                as_of=actual_cutoff(result, revision.manifest),
                status=result.get("status") or attempt.row.status, method_version=method_version(result))


def _severe(assessment):
    return any(
        event.get("Disposition") == "Accepted" and str(event.get("Impact")) == "5"
        and event.get("Source") and event.get("As of")
        for event in assessment.get("evidence", ())
    )


def shadow_review(grade, severe):
    """Calculate a proposed risk interval and review state without touching scores."""
    by_category = (grade or {}).get("categories") or {}
    risks = [value for name in CATEGORIES if type(value := by_category.get(name)) in (int, float)
             and isfinite(value) and 0 <= value <= 100]
    unknown = len(CATEGORIES) - len(risks)
    return {
        "reason": "severe_verified_event" if severe else "risk_evidence_incomplete" if unknown else None,
        "known_risk_floor": round(top_three(risks), 2) if risks else None,
        "known_risk_ceiling": round(top_three([*risks, *([100] * unknown)]), 2) if risks else None,
    }


def decorate(rows, *, assessment, assessment_revision, used, used_revision,
             revision_id, as_of, assigned_weight, available_weight, stock_inputs=None, cutoffs=None,
             rollout=None, exclusion_reason=None):
    """Attach source IDs and dates independently of ranking and broker eligibility."""
    latest = _reference(assessment, assessment_revision)
    scored = _reference(used, used_revision)
    rollout = rollout or ThreatStage4Policy()
    reference = {}
    for prefix, item in (("assessment", latest), ("scoring", scored)):
        reference.update({f"{prefix}_{field}": item[field] if item else None
                          for field in ("output_id", "run_id", "revision_id", "as_of", "status", "method_version")})
        reference[f"{prefix}_freshness"] = (
            freshness(item["revision_id"], item["as_of"], revision_id, as_of) if item else "unavailable"
        )
    reference.update(assigned_weight=assigned_weight, available_weight=available_weight,
                     consumption_enabled=rollout.consume, shadow_review=rollout.shadow_review,
                     strict_carry=rollout.enforce_carry, carry_hours=rollout.carry_hours)
    scoring_carry = None
    if scored and reference["scoring_freshness"] == "carried":
        scoring_carry = carry_status(used.result_json, scored["as_of"], as_of, rollout,
                                     assessment.result_json if latest and latest["revision_id"] == revision_id else None)
        reference["scoring_carry_status"] = scoring_carry
    if exclusion_reason:
        reference["scoring_excluded_reason"] = exclusion_reason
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
        if has_score and row.get("aggregation") == SCORECARD_MEAN:
            effective = 100 / sum(score is not None for score in row["scores"].values())
        severe = bool(grade and _severe(grade))
        row["threats"] = {
            "assessment_status": grade.get("coverage", "Unassessed") if grade else "Unassessed",
            "verified_categories": grade.get("assessed") if grade else None,
            "severe": severe,
            "effective_weight": effective,
            "assessment_freshness": assessment_state,
            "scoring_freshness": freshness(scored["revision_id"], scored["as_of"], revision_id, as_of) if has_score else "unavailable",
        }
        if has_score and scoring_carry:
            row["threats"]["scoring_carry_status"] = scoring_carry
        if rollout.shadow_review:
            row["threats"]["shadow_review"] = shadow_review(grade, severe)
    return reference


async def final_threats(db, workflow_id, revision, rows, config, used, *, available_weight=None,
                        rollout=None, exclusion_reason=None):
    assigned = config["weights"].get("threats", 0)
    if not assigned and not used:
        return None
    latest = await latest_assessment(db, workflow_id=workflow_id, revision_id=revision.id)
    assessment = latest if latest and final_source(latest, revision, workflow_id) else used
    used = used if assigned and any(row.get("scores", {}).get("threats") is not None for row in rows) else None
    return decorate(rows, assessment=assessment, assessment_revision=revision,
                    used=used, used_revision=revision, revision_id=revision.id,
                    as_of=revision.manifest.get("as_of"), assigned_weight=assigned,
                    available_weight=(available_weight if available_weight is not None else assigned) if used else 0,
                    rollout=rollout, exclusion_reason=exclusion_reason)
