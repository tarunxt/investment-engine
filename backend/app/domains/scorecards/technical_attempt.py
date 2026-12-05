"""Persist Technical market evidence independently of optional model execution."""
from . import storage
from .technical_output import saved_rows

COMMENTARY_LIMIT = 12


def commentary_candidates(rows, eligible):
    def priority(key):
        row = rows[key]
        points = [factor.get("points") for factor in row["factors"].values()]
        gains = sum(value for value in points if isinstance(value, (int, float)) and value > 0)
        losses = -sum(value for value in points if isinstance(value, (int, float)) and value < 0)
        return (row["coverage"] != "Provisional", -min(gains, losses), key)

    return set(sorted(eligible, key=priority)[:COMMENTARY_LIMIT])


def view(attempt, manifest, research, *, method, message=None, state=None):
    data = saved_rows(manifest, research, research.get("carried_comments", {}), [], [])
    counts = data["technical_counts"]
    status = "completed" if counts["complete"] == counts["expected"] else (
        "partial" if counts["complete"] + counts["provisional"] else "unassessed"
    )
    data.update(status=status, scored=sum(row["score"] is not None for row in data["rows"]), stage4_method=method)
    if attempt.data["settings"].get("shared_scorecard"):
        data["shared_method_version"] = 1
    notices = [*research.get("notices", ())]
    if message:
        notices.append(message)
    return {
        **data, "id": attempt.id, "revision_id": attempt.data["revision_id"],
        "card": "technical", "as_of": manifest["as_of"], "status": state or data["status"],
        "jobs": 0, "completed": 0, "attempt_cost_inr": 0, "source_hashes": {}, "research_notices": notices,
    }


def save(attempt, result, **fields):
    if result.get("scoring_version") == 3:
        from .final import annotate_technical_result

        annotate_technical_result(result)
    attempt.row.summary_json = {**attempt.data, **fields, "result": result}
    attempt.row.status = result["status"]


def response(attempt, child=None):
    if child and child.row.run_id is not None:
        return {"id": child.id, "run_id": child.row.run_id, "scoring_version": 3, "evidence_id": attempt.id}
    return {"id": attempt.id, "run_id": attempt.row.run_id, "scoring_version": 3}


async def latest_child(db, owner, portfolio, attempt):
    child = attempt.data.get("technical_commentary_id")
    return await storage.lookup(db, owner, portfolio, "attempt", child) if child else None


async def use_twenty_session_scores(db, source):
    """Publish the same saved evidence with its 20-session score selected for Stage 4."""
    if source.result_json.get("stage4_method") == "v3":
        return source
    workflow_id = source.row.workflow_id
    revision_id = source.data["revision_id"]
    identity = f"technical/twenty-session/{source.id}"
    existing = await storage.by_key(db, "attempt", identity, workflow_id=workflow_id, revision_id=revision_id)
    if existing:
        return existing
    settings = {**source.data.get("settings", {}), "stage4_method": "v3"}
    output = await storage.append(db, workflow_id, "attempt", identity, {
        "card": "technical", "settings": settings, "technical_score_source_id": source.id,
        "technical_root": source.data.get("technical_root", source.id),
    }, revision_id=revision_id)
    output.row.run_id = source.row.run_id
    save(output, {**source.result_json, "id": output.id, "stage4_method": "v3"})
    return output
