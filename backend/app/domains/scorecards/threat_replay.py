"""Versioned, zero-provider replay of a saved Threats attempt."""

from copy import deepcopy

from fastapi import HTTPException

from . import pair_evidence, storage, threat_coverage, threat_output


VERSION = 5


async def replay(db, original, owner, portfolio):
    from .router import observations, owned

    if original.data.get("threat_work") and original.row.status == "processing":
        raise HTTPException(409, "Wait for the Threats attempt to finish before replaying.")

    revision_id = original.data["revision_id"]
    workflow_id = original.row.workflow_id
    key = f"threats/replay-v{VERSION}/{original.id}"
    existing = await storage.by_key(db, "attempt", key, workflow_id=workflow_id, revision_id=revision_id)
    if existing:
        return existing.result_json

    revision = await owned(db, owner, portfolio, "revision", revision_id, card="threats")
    packet = await pair_evidence.attempt_packet(db, original)
    settings = original.data["settings"]
    if original.data.get("threat_work") or settings.get("threat_protocol") == 1:
        from .threat_workflow import _observations

        archived, _ = await _observations(db, original, owner, portfolio)
    else:
        archived = await observations(db, original, owner, portfolio)

    if archived:
        projected = threat_output.project(revision.manifest, archived, fact_packet=packet)
    else:
        projected = deepcopy(original.result_json)
        # Even an evidence-only attempt can gain newly recognised deterministic
        # facts when replayed. Preserve any historical scores without raw jobs.
        threat_output.apply_measured_facts(projected, revision.manifest, packet)
    threat_coverage.annotate(projected, packet)
    counts = projected["threat_counts"]
    if counts["complete"] == counts["expected"] and not projected["errors"]:
        status = "completed"
    else:
        status = "partial" if counts["scored"] else "unassessed"

    record = await storage.append(db, workflow_id, "attempt", key, {
        "card": "threats",
        "settings": {**settings, "parent": original.id, "assignments": []},
        "recovered_from": original.id,
        "data_recovery": True,
    }, revision_id=revision_id)
    record.row.run_id = original.row.run_id
    result = {
        **original.result_json, **projected,
        "id": record.id, "recovered_from": original.id, "scored": counts["scored"], "status": status,
        "threat_replay": {
            "version": VERSION, "source_attempt_id": original.id, "archived_jobs": len(archived),
            "provider_calls": 0, "model_cost_usd": 0, "reprojected": bool(archived),
        },
    }
    record.row.status = status
    record.row.summary_json = {**record.data, "result": result}
    await db.commit()
    return result
