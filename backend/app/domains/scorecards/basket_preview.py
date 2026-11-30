"""Read-only OG Strategy basket assembled from independently saved scorecards."""
from sqlalchemy import or_, select

from . import board, storage
from .basket_screeners import final_response, row_labels
from .final import calculate_final, policy
from .investor_profiles import VERSION, remaining_weights
from .screener_library import read_library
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
    if latest and previous.get("attempts") == attempts and previous_policy == cfg:
        return await final_response(db, latest, owner, "india")

    # Each output contributes only its own rows. Prefer the newest input revision
    # when two publications describe the same exchange-qualified listing.
    outputs = {card: item.result_json for card, (item, _) in sources.items()}
    stocks, screeners = {}, {}
    _, library = await read_library(db, owner)
    names = {entry["id"]: entry["name"] for entry in library["custom"]}
    for card, (item, _) in sorted(sources.items(), key=lambda source: source[1][0].data["revision_id"]):
        manifest = revisions[item.data["revision_id"]].manifest
        listings = {row["listing"] for row in outputs[card]["rows"]}
        for row in manifest["stocks"]:
            listing = row["listing"]
            if listing in listings:
                stocks[listing] = row
                labels = row_labels(row, set(manifest.get("swing_job_ids", [])), names)
                screeners.setdefault(listing, {}).update(dict.fromkeys(labels))
    rows = calculate_final({"market": "india", "stocks": list(stocks.values())}, outputs, cfg)
    latest_source, sequence = max(sources.values(), key=lambda source: source[0].id)
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": "india",
        "sequence": sequence, "revision_id": latest_source.data["revision_id"],
        "updated_at": max(utc(item.row.updated_at) for item, _ in sources.values()),
        "attempts": attempts, "source_runs": {card: item.row.run_id for card, (item, _) in sources.items()},
        "source_sequences": {card: seq for card, (_, seq) in sources.items()},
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
    jobs = set(manifest.get("swing_job_ids", []))
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": "indmoney_us",
        "sequence": sequence, "revision_id": revision.id, "snapshot_id": manifest["snapshot_id"],
        "snapshot_at": manifest["snapshot_at"],
        "updated_at": max(utc(item.row.updated_at) for item in sources.values()),
        "attempts": {card: item.id for card, item in sources.items()},
        "source_runs": {card: item.row.run_id for card, item in sources.items()}, "policy": config,
        "rows": [{**row, "trade_eligible": False, "screeners": row_labels(row, jobs, {})} for row in rows],
    }
