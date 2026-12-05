"""Select terminal descendants of the exact outputs pinned by a saved calculation."""
from sqlalchemy import select
from . import storage


def preserves_scores(previous, candidate):
    if previous.get("stage4_method") != candidate.get("stage4_method"):
        return False
    if (previous.get("pair_counts") or {}).get("mode") != (candidate.get("pair_counts") or {}).get("mode"):
        return False
    before = {row["listing"]: row for row in previous["rows"]}
    after = {row["listing"]: row for row in candidate["rows"]}
    if before.keys() != after.keys() or len(before) != len(previous["rows"]) or len(after) != len(candidate["rows"]):
        return False
    for key, old in before.items():
        new = after[key]
        if any(old.get(field) is not None and new.get(field) is None for field in ("score", "legacy_score")):
            return False
        if old.get("coverage") == "Complete" and new.get("coverage") != "Complete":
            return False
        if new.get("valid", 0) < old.get("valid", 0):
            return False
        if any(value is not None and (new.get("terms") or {}).get(k) is None for k, value in (old.get("terms") or {}).items()):
            return False
    return True


async def recovered_outputs(db, workflow_id, revision, selected):
    """Unrelated reruns and overlapping trial schedules cannot replace chosen inputs."""
    if not selected:
        return selected
    stage = storage.Stage
    data = stage.summary_json
    links = (await db.execute(select(stage.id, data["card"].as_string(), data["recovered_from"].as_integer(),
                                    data["settings"]["parent"].as_integer(), data["technical_evidence_id"].as_integer()).where(
        stage.workflow_id == workflow_id, storage.of_kind("attempt", revision),
        stage.id > min(doc.id for doc in selected.values()),
        stage.status.in_(("completed", "partial", "unassessed"))).order_by(stage.id))).all()
    roots = {doc.id: card for card, doc in selected.items()}
    best = dict(selected)
    for output_id, card, recovered, parent, evidence in links:
        if card not in best or not any(roots.get(source) == card for source in (recovered, parent, evidence)):
            continue
        roots[output_id] = card
        doc = storage.Document(await db.get(stage, output_id))
        if doc.result_json and preserves_scores(best[card].result_json, doc.result_json):
            best[card] = doc
    return best


async def automatic_pair_root(db, workflow, revision_id):
    identity = f"pairwise/workflow-{workflow.sequence}"
    return await storage.by_key(db, "attempt", identity, workflow_id=workflow.id, revision_id=revision_id)


async def follow_up_request(db, user, workflow, revision, attempt, portfolio):
    from . import board
    from .prompts import CARDS
    from .router import Finalize, saved_policy
    from .investor_profiles import VERSION
    from .final import available_card_weights

    root = await automatic_pair_root(db, workflow, revision.id)
    if not root or not root.result_json:
        return None
    best = (await recovered_outputs(db, workflow.id, revision.id, {"pairwise": root}))["pairwise"]
    if best.id != attempt.id:
        return None
    current = await board.read_board(db, user.id, portfolio)
    prior = await saved_policy(portfolio, db, user)
    if portfolio == "india" and not current["version"] and not prior:
        # The browser may use locally migrated formula settings for a first-ever workflow.
        return None
    use_saved = portfolio == "india" and not current["version"] and prior
    weights = {**dict.fromkeys(CARDS, 0), **(prior["weights"] if use_saved else current["weights"])}
    if not weights.get("pairwise"):
        return None
    attempts = {"pairwise": best}
    for card in current["enabled"]:
        if card == "pairwise" or not weights.get(card):
            continue
        identity = f"{card}/workflow-{workflow.sequence}"
        candidate = await storage.by_key(db, "attempt", identity, workflow_id=workflow.id, revision_id=revision.id)
        if candidate and candidate.result_json and candidate.row.status in {"completed", "partial", "unassessed"}:
            attempts[card] = candidate
    attempts = await recovered_outputs(db, workflow.id, revision.id, attempts)
    available = available_card_weights({"weights": weights}, {card: doc.result_json for card, doc in attempts.items()})
    if not available.get("pairwise"):
        return None
    profile = (prior if use_saved else current).get("investor_profile")
    formula = VERSION if portfolio == "indmoney_us" else (prior or {}).get("formula_version")
    if (profile or formula) and not any(value for card, value in available.items() if card != "pairwise"):
        from .investor_profiles import pair_evidence
        if not any(pair_evidence(row)[0] is not None for row in best.result_json["rows"]):
            return None
    return Finalize(
        sequence=workflow.sequence, attempts={card: doc.id for card, doc in attempts.items()},
        weights=weights, factors=(prior or {}).get("factors", {}), actions=(prior or {}).get("actions"),
        investor_profile=profile, formula_version=formula,
        redistribute_unavailable=True,
        pending_cards=[card for card in current["enabled"] if card not in attempts and weights.get(card)],
    )


async def refresh_pair_final(db, user, attempt, revision, *, portfolio="india"):
    """Publish an immutable descendant for the natural or explicitly pinned Pairwise lineage."""
    from .router import Finalize, finalize

    await db.flush()
    workflow = await db.scalar(select(storage.Workflow).where(
        storage.Workflow.id == attempt.row.workflow_id).with_for_update())
    if workflow.status in {"cancelled", "paused"}:
        return
    stage = storage.Stage
    newest = await db.scalar(select(stage.id).where(
        stage.workflow_id == workflow.id, storage.of_kind("revision"),
    ).order_by(stage.id.desc()).limit(1))
    if newest and newest > revision.id:
        return
    prior = await storage.latest_final(db, user.id, portfolio, workflow.sequence)
    if not prior:
        request = await follow_up_request(db, user, workflow, revision, attempt, portfolio)
        if request:
            await finalize(portfolio, revision.id, request, db, user)
        return
    if prior.data["revision_id"] != revision.id:
        return

    result = prior.result_json
    selected_id = result["attempts"].get("pairwise")
    pinned_id = selected_id or result.get("pending_pairwise_id")
    if not pinned_id and "pairwise" in result.get("pending_cards", ()):
        root = await automatic_pair_root(db, workflow, revision.id)
        pinned_id = root.id if root else None
    if not pinned_id:
        return
    pinned = await storage.lookup(db, user.id, portfolio, "attempt", pinned_id, sequence=workflow.sequence)
    if not pinned or pinned.data["revision_id"] != revision.id or not pinned.result_json:
        return
    best = (await recovered_outputs(db, workflow.id, revision.id, {"pairwise": pinned}))["pairwise"]
    if best.id != attempt.id or (selected_id and best.result_json["pair_counts"]["judged"] <=
                                  (pinned.result_json.get("pair_counts") or {}).get("judged", 0)):
        return
    pending = [card for card in result.get("pending_cards", []) if card != "pairwise"]
    request = Finalize(sequence=workflow.sequence, attempts={**result["attempts"], "pairwise":best.id},
                       pending_cards=pending, selected_cards=result.get("selected_cards"), **result["policy"])
    await finalize(portfolio, revision.id, request, db, user)
