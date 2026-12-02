"""Read-only OG Strategy basket assembled from independently saved scorecards."""
from sqlalchemy import or_, select

from . import board, storage
from .basket_screeners import final_response, row_labels
from .final import calculate_final, policy
from .investor_profiles import VERSION, remaining_weights
from .screener_library import read_library
from .threat_lineage import admitted_rows, decorate, latest_assessment
from .universe import utc


async def latest_output(db, owner, card):
    stage = storage.Stage
    result = stage.summary_json["result"]
    scored = result["scored"].as_integer()
    statuses = ["completed", "partial"]
    evidence = [scored > 0, scored.is_(None)]
    if card == "bottom":
        statuses.append("unassessed")  # Historical verified setup rejections were stored this way.
        rejected = result["assessment"]["no_setup"].as_integer()
        evidence.extend([rejected > 0, rejected.is_(None)])
    query = (select(stage, storage.Workflow.sequence).join(storage.Workflow).where(
        storage.Workflow.user_id == owner, storage.Workflow.portfolio == "india",
        storage.of_kind("attempt"), stage.summary_json["card"].as_string() == card,
        stage.status.in_(statuses), or_(*evidence),
    ).order_by(stage.id.desc()).execution_options(yield_per=5))
    stream = await db.stream(query)
    try:
        async for row, sequence in stream:
            item = storage.Document(row)
            rows = (item.result_json or {}).get("rows", [])
            if any(r.get("score") is not None or (card == "bottom" and r.get("setup_state") == "no_setup") for r in rows):
                return item, sequence
    finally:
        await stream.close()
    return None


async def latest_basket(db, owner, selected):
    current = await board.read_board(db, owner)
    weights = {card: current["weights"].get(card, 0) for card in current["enabled"]
               if card in selected and current["weights"].get(card, 0) > 0}
    sources, revisions = {}, {}
    for card in weights:
        source = await latest_output(db, owner, card)
        if source is None:
            continue
        item, _ = source
        revision_id = item.data.get("revision_id")
        if not revision_id:
            continue
        if revision_id not in revisions:
            revisions[revision_id] = await storage.lookup(db, owner, "india", "revision", revision_id)
        if revisions[revision_id]:
            sources[card] = source
    if not sources:
        return None

    latest = await storage.latest_final(db, owner, "india")
    previous = latest.result_json if latest else {}
    previous_policy = previous.get("policy", {})
    available = {card: weights[card] for card in sources}
    assigned = remaining_weights(available, ()) if set(available) != set(weights) or sum(weights.values()) != 100 else available
    cfg = policy({**dict.fromkeys(board.CARDS, 0), **assigned}, previous_policy.get("factors", {}),
                 previous_policy.get("actions"), custom_cards=set(assigned) - set(board.CARDS))
    if "bottom" in current["enabled"] or current.get("investor_profile") or previous_policy.get("formula_version"):
        cfg.update(formula_version=VERSION, investor_profile=current.get("investor_profile"))

    attempts = {card: item.id for card, (item, _) in sources.items()}
    threat = await latest_assessment(db, owner=owner) if "threats" in weights else None
    if (latest and previous.get("attempts") == attempts and previous_policy == cfg
            and (threat is None or previous.get("threats", {}).get("assessment_output_id") == threat.id)):
        return await final_response(db, latest, owner, "india")

    # Each output contributes only its own rows. Prefer the newest input revision
    # when two publications describe the same exchange-qualified listing.
    outputs = {card: item.result_json for card, (item, _) in sources.items()}
    stocks, screeners = {}, {}
    cutoffs = {key: revision.manifest.get("as_of") for key, revision in revisions.items()}
    _, library = await read_library(db, owner)
    names = {entry["id"]: entry["name"] for entry in library["custom"]}
    for card, (item, _) in sorted(sources.items(), key=lambda source: source[1][0].data["revision_id"]):
        manifest = revisions[item.data["revision_id"]].manifest
        listings = {row["listing"] for row in outputs[card]["rows"]}
        for row in manifest["stocks"]:
            listing = row["listing"]
            if listing in listings:
                stocks[listing] = row, item.data["revision_id"]
                labels = row_labels(row, set(manifest.get("swing_job_ids", [])), names)
                screeners.setdefault(listing, {}).update(dict.fromkeys(labels))
    latest_source, sequence = max(sources.values(), key=lambda source: source[0].id)
    assessment_revision = None
    if threat:
        revision_id = threat.data["revision_id"]
        assessment_revision = revisions.get(revision_id) or await storage.lookup(db, owner, "india", "revision", revision_id)
    identity_inputs = dict(stocks)
    if assessment_revision:
        manifest = assessment_revision.manifest
        cutoffs[assessment_revision.id] = manifest.get("as_of")
        for stock in manifest["stocks"]:
            key = stock["listing"]
            if key in identity_inputs and identity_inputs[key][1] < assessment_revision.id:
                identity_inputs[key] = stock, assessment_revision.id
    current_revision = max(cutoffs)
    used = sources["threats"][0] if "threats" in sources else None
    used_revision = revisions[used.data["revision_id"]] if used else None
    if used:
        outputs["threats"] = admitted_rows(used, used_revision, identity_inputs, cutoffs)
        if not any(row.get("score") is not None for row in outputs["threats"]["rows"]):
            used = None
            del outputs["threats"]
            attempts.pop("threats")
    rows = calculate_final({"market": "india", "stocks": [row for row, _ in stocks.values()]}, outputs, cfg)
    threat_sources = {}
    if "threats" in weights:
        threat_sources["threats"] = decorate(
            rows, assessment=threat, assessment_revision=assessment_revision, used=used,
            used_revision=used_revision, revision_id=current_revision, as_of=cutoffs[current_revision],
            assigned_weight=weights["threats"], available_weight=assigned["threats"] if used else 0,
            stock_inputs=identity_inputs, cutoffs=cutoffs,
        )
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": "india",
        "sequence": sequence, "revision_id": latest_source.data["revision_id"],
        "updated_at": max(utc(item.row.updated_at) for item, _ in sources.values()),
        "attempts": attempts, "source_runs": {card: sources[card][0].row.run_id for card in attempts},
        "source_sequences": {card: sources[card][1] for card in attempts}, **threat_sources,
        "policy": cfg,
        "dual_venues": {row["listing"]: {"isin": row["isin"], "listings": row["venue_listings"]}
                        for row in rows if row.get("isin") and row.get("venue_listings")},
        "rows": [{**row, "trade_eligible": False, "screeners": list(screeners[row["listing"]])} for row in rows],
    }


async def us_basket_preview(db, owner, sequence):
    """Preview eligible saved outputs pinned to one US Stage 2 publication."""
    stage, workflow = storage.Stage, storage.Workflow
    scope = (workflow.user_id == owner, workflow.portfolio == "indmoney_us", workflow.sequence == sequence)
    latest = await db.scalar(select(stage).join(workflow).where(
        *scope, storage.of_kind("revision"),
    ).order_by(stage.id.desc()).limit(1))
    if latest is None:
        return None
    revision = storage.Document(latest)
    current = await board.read_board(db, owner, "indmoney_us")
    saved_weights = {card: weight for card, weight in current["weights"].items() if weight > 0}
    documents = await db.scalars(select(stage).join(workflow).where(
        *scope, storage.of_kind("attempt", revision.id), stage.status.in_(("completed", "partial")),
        stage.summary_json["card"].as_string().in_(saved_weights),
    ).order_by(stage.id.desc()))
    sources = {}
    for row in documents:
        item = storage.Document(row)
        card = item.data["card"]
        if card not in sources and any(
            r.get("score") is not None or (card == "bottom" and r.get("setup_state") == "no_setup")
            for r in (item.result_json or {}).get("rows", [])
        ):
            sources[card] = item
    if not sources:
        return None

    final = await storage.latest_final(db, owner, "indmoney_us")
    previous = final.result_json.get("policy", {}) if final else {}
    weights = remaining_weights({card: saved_weights[card] for card in sources}, ())
    config = policy({**dict.fromkeys(board.CARDS, 0), **weights}, previous.get("factors", {}),
                    previous.get("actions"), custom_cards=set(weights) - set(board.CARDS))
    config.update(formula_version=VERSION, investor_profile=current.get("investor_profile"))
    manifest = revision.manifest
    rows = calculate_final(manifest, {card: item.result_json for card, item in sources.items()}, config)
    threat_sources = {}
    if "threats" in saved_weights:
        threat = await latest_assessment(db, workflow_id=latest.workflow_id, revision_id=revision.id)
        threat_sources["threats"] = decorate(
            rows, assessment=threat, assessment_revision=revision, used=sources.get("threats"),
            used_revision=revision, revision_id=revision.id, as_of=manifest.get("as_of"),
            assigned_weight=saved_weights["threats"], available_weight=weights.get("threats", 0),
        )
    jobs = set(manifest.get("swing_job_ids", []))
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": "indmoney_us",
        "sequence": sequence, "revision_id": revision.id, "snapshot_id": manifest["snapshot_id"],
        "snapshot_at": manifest["snapshot_at"],
        "updated_at": max(utc(item.row.updated_at) for item in sources.values()),
        "attempts": {card: item.id for card, item in sources.items()},
        "source_runs": {card: item.row.run_id for card, item in sources.items()}, "policy": config, **threat_sources,
        "rows": [{**row, "trade_eligible": False, "screeners": row_labels(row, jobs, {})} for row in rows],
    }
