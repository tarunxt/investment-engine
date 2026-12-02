"""Compare the unpaid India five-candle grade against frozen Stage 4 decisions."""
import asyncio
from collections import Counter
from math import ceil, isclose
from statistics import mean

from sqlalchemy import func, select

from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from . import storage
from .final import calculate_final, technical_stage4_score, technical_uses_legacy
from .storage import Stage
from .technical_shadow import VERSION, candidate
from .technical_validation import correlation

LIMIT = 10
FINAL_FIELDS = ("final", "rank", "status", "action", "suggested_units", "trade_eligible")


def _score(value):
    return value if type(value) in (int, float) and 0 <= value <= 100 else None


def baseline_difference(saved, replayed):
    if len(saved) != len(replayed):
        return {"reason": "Row count differs", "saved_rows": len(saved), "replayed_rows": len(replayed)}
    for original, current in zip(saved, replayed):
        if original.get("listing") != current["listing"]:
            return {"reason": "Listing order differs", "saved_listing": original.get("listing"), "replayed_listing": current["listing"]}
        for field in FINAL_FIELDS:
            if field not in original:
                return {"reason": "Field absent from historical baseline", "listing": current["listing"], "field": field}
            left, right = original[field], current[field]
            if left == right:
                continue
            if field not in ("final", "suggested_units") or not all(
                type(value) in (int, float) for value in (left, right)
            ) or not isclose(left, right, rel_tol=0, abs_tol=1e-9):
                return {"reason": "Saved value differs", "listing": current["listing"], "field": field, "saved": left, "replayed": right}
    return None


def _shadow(research, row):
    ledger = row.get("technical_v3") or {}
    frozen = (research.get("technical") or {}).get(row["listing"]) or {}
    if not ledger.get("input_hash") or ledger["input_hash"] != frozen.get("input_hash"):
        return {"reason": "Original evidence packet unavailable or input hash changed"}
    return candidate(research, row["listing"], frozen)


def _agreement(incumbent, scores):
    pairs = {key: (incumbent[key], scores[key]) for key in sorted(incumbent.keys() & scores.keys())
             if incumbent[key] is not None and scores[key] is not None}
    top = min(10, ceil(len(pairs) / 5))
    by_score = [set(sorted(pairs, key=lambda key: (-pairs[key][i], key))[:top]) for i in (0, 1)]
    return {"paired": len(pairs), "exact_grade": sum(old == new for old, new in pairs.values()),
            "mean_absolute_change": mean(abs(old - new) for old, new in pairs.values()) if pairs else None,
            "spearman": correlation([v[0] for v in pairs.values()], [v[1] for v in pairs.values()]),
            "top_listings_compared": top, "top_listings_in_common": len(by_score[0] & by_score[1])}


def compare_basket(saved, manifest, outputs, research):
    """Use the exact published policy and change only the India Technical legacy grade."""
    tech = outputs.get("technical", {})
    policy = saved.get("policy", {})
    if not policy.get("weights", {}).get("technical") or tech.get("stage4_method") == "v3":
        return {"status": "No incumbent Technical weight"}
    keys = {stock["listing"] for stock in manifest["stocks"]}
    tech_rows = {row["listing"]: row for row in tech.get("rows", []) if row["listing"] in keys}
    if not tech_rows or not all(technical_uses_legacy(row, tech) for row in tech_rows.values()):
        return {"status": "Legacy model baseline unavailable"}
    shadows = {key: _shadow(research, row) for key, row in tech_rows.items()}
    scores = {key: _score(shadows.get(key, {}).get("score")) for key in keys}
    incumbent = {key: _score(technical_stage4_score(tech_rows[key], tech)) if key in tech_rows else None for key in keys}
    prospective = {key: score for key, score in scores.items() if shadows.get(key, {}).get("vintage") == "prospective"}
    comparison = {"expected": len(keys), "incumbent_scored": sum(value is not None for value in incumbent.values()),
                  "shadow_scored": sum(value is not None for value in scores.values()),
                  "prospective_scored": sum(value is not None for value in prospective.values()),
                  "unavailable": dict(Counter(shadows.get(key, {}).get("reason", "Frozen Technical row unavailable")
                                              for key in sorted(keys) if scores[key] is None)),
                  **_agreement(incumbent, scores), "prospective_agreement": _agreement(incumbent, prospective)}
    if any(not shadows.get(key, {}).get("input_hash") for key in keys):
        return {**comparison, "status": "Original evidence incomplete for full basket comparison"}
    try:
        old = calculate_final(manifest, outputs, policy)
        difference = baseline_difference(saved.get("rows", []), old)
        if difference:
            return {**comparison, "status": "Published baseline could not be reproduced", "baseline_difference": difference}
        changed = {**tech, "rows": [{**row, "legacy_score": scores.get(row["listing"])} for row in tech["rows"]]}
        alternative = calculate_final(manifest, {**outputs, "technical": changed}, policy)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return {**comparison, "status": "Published policy could not be replayed"}

    before = {row["listing"]: row for row in old}
    pairs = [(before[row["listing"]], row) for row in alternative]
    return {**comparison, "status": "Compared", "comparison_kind": "Grades and coverage" if comparison["paired"] else "Coverage loss only",
            "action_changed": sum(a["action"] != b["action"] for a, b in pairs),
            "previously_eligible": sum(a["trade_eligible"] for a, _ in pairs),
            "shadow_eligible": sum(b["trade_eligible"] for _, b in pairs),
            "became_eligible": sum(not a["trade_eligible"] and b["trade_eligible"] for a, b in pairs),
            "lost_eligibility": sum(a["trade_eligible"] and not b["trade_eligible"] for a, b in pairs),
            "quantity_changed": sum(a["suggested_units"] != b["suggested_units"] for a, b in pairs),
            "basket_rank_changed": sum(a["rank"] != b["rank"] for a, b in pairs)}


def _replay(finals, documents):
    results = []
    for item in finals:
        saved = item.result_json
        revision = documents.get(saved.get("revision_id"))
        attempts = {card: documents.get(doc_id) for card, doc_id in saved.get("attempts", {}).items()}
        audit = {"final_id": item.id, "sequence": saved.get("sequence")}
        if (revision is None or not saved.get("manifest_hash") or revision.data.get("digest") != saved["manifest_hash"]
                or "technical" not in attempts
                or any(doc is None or doc.data.get("revision_id") != revision.id
                       or doc.data.get("card") != card or not doc.result_json for card, doc in attempts.items())):
            results.append({**audit, "status": "Published input references unavailable"})
            continue
        tech = attempts["technical"]
        packet = documents.get(tech.data.get("settings", {}).get("packet_id"))
        research = packet.data.get("research", {}) if packet and packet.data.get("revision_id") == revision.id else {}
        outputs = {card: doc.result_json for card, doc in attempts.items()}
        results.append({**audit, "decision_at": revision.manifest.get("as_of"),
                        **compare_basket(saved, revision.manifest, outputs, research)})
    return {"status": "Shadow only", "version": VERSION, "limit": LIMIT, "baskets": results,
            "compared_baskets": sum(result["status"] == "Compared" for result in results),
            "grade_comparisons": sum(result.get("paired", 0) > 0 and result["status"] == "Compared" for result in results),
            "coverage_only_comparisons": sum(result.get("comparison_kind") == "Coverage loss only" for result in results)}


async def _read(db, owner, ids, kinds):
    if not ids:
        return {}
    query = select(Stage).join(Workflow).where(Stage.id.in_(ids), Workflow.user_id == owner,
                                              Workflow.portfolio == "india", kinds)
    return {row.id: storage.Document(row) for row in (await db.scalars(query)).all()}


async def report(db, owner):
    """Read the most recent published basket per workflow using owner-scoped frozen inputs."""
    ranked = select(Stage.id, func.row_number().over(partition_by=Workflow.sequence, order_by=Stage.id.desc()).label("position"))
    ranked = ranked.join(Workflow).where(storage.of_kind("final"), Workflow.user_id == owner, Workflow.portfolio == "india",
                                          Stage.summary_json["result"]["attempts"]["technical"].as_integer().is_not(None)).subquery()
    rows = await db.scalars(select(Stage).join(ranked, ranked.c.id == Stage.id).where(ranked.c.position == 1)
                            .order_by(Stage.id.desc()).limit(LIMIT))
    finals = [storage.Document(row) for row in rows.all()]
    ids = {doc_id for item in finals for doc_id in (item.result_json.get("revision_id"), *item.result_json.get("attempts", {}).values())}
    documents = await _read(db, owner, ids - {None}, storage.of_kind("revision") | storage.of_kind("attempt"))
    technical = [documents.get(item.result_json["attempts"]["technical"]) for item in finals]
    packets = {doc.data.get("settings", {}).get("packet_id") for doc in technical if doc is not None}
    documents.update(await _read(db, owner, packets - {None}, storage.of_kind("packet")))
    return await asyncio.to_thread(_replay, finals, documents)
