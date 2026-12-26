"""Read-only OG Strategy basket assembled from independently saved scorecards."""
from sqlalchemy import or_, select

from . import board, storage
from .basket_screeners import final_response, row_labels
from .discovery_provenance import row_provenance, saved_native_tiers
from .final import (
    SCORECARD_MEAN, available_card_weights, calculate_final, compare_rebalance_sizing, pin_rebalance_policy,
    policy, published_score, technical_stage4_score, usable_card_row, uses_scorecard_mean,
)
from .investor_profiles import VERSION, remaining_weights
from .market_policy import ThreatStage4Policy, threat_stage4
from .screener_library import read_library
from .screener_queries import NAMES as CSV_SCAN_NAMES
from .threat_lineage import admitted_rows, decorate, final_source, latest_assessment
from .universe import utc


async def latest_output(db, owner, card):
    stage = storage.Stage
    result = stage.summary_json["result"]
    scored = result["scored"].as_integer()
    statuses = ["completed", "partial"]
    evidence = [scored > 0, scored.is_(None)]
    if card == "technical":
        statuses.append("unassessed")
        evidence.append(result["technical_counts"]["stage4_scored"].as_integer() > 0)
        # Older saved shadow outputs have no method-ready aggregate.
        evidence.append(result["stage4_method"].as_string() == "legacy")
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
            result = item.result_json or {}
            if result.get("analysis_only"):
                continue
            if any(usable_card_row(card, row, result) for row in result.get("rows", ())):
                return item, sequence
    finally:
        await stream.close()
    return None


async def latest_basket(db, owner, selected, *, reuse_final=True):
    latest = await storage.latest_final(db, owner, "india")
    if latest and (latest.result_json or {}).get("analysis_only"):
        # Do not silently replace the latest degraded result with old full-run scorecards.
        return await final_response(db, latest, owner, "india")
    current = await board.read_board(db, owner)
    rollout = threat_stage4("india", owner)
    assigned_weights = {card: current["weights"].get(card, 0) for card in current["enabled"] if card in selected}
    threat = await latest_assessment(db, owner=owner) if "threats" in assigned_weights else None
    sources, revisions = {}, {}
    for card in assigned_weights:
        if card == "threats" and not rollout.consume:
            continue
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
    assessment_revision = None
    if threat:
        revision_id = threat.data["revision_id"]
        assessment_revision = revisions.get(revision_id) or await storage.lookup(db, owner, "india", "revision", revision_id)
    scorecard_mean = any(uses_scorecard_mean("india", revision.manifest) for revision in revisions.values() if revision)
    weights = {card: weight for card, weight in assigned_weights.items() if scorecard_mean or weight > 0}
    sources = {card: source for card, source in sources.items() if card in weights}
    revisions = {key: revision for key, revision in revisions.items()
                 if any(item.data["revision_id"] == key for item, _ in sources.values())}
    if "threats" not in weights:
        threat = assessment_revision = None
    if not sources and not assessment_revision:
        return None

    latest = await storage.latest_final(db, owner, "india")
    previous = latest.result_json if latest else {}
    previous_policy = previous.get("policy", {})
    available = {card: weights[card] for card in sources}
    assigned = remaining_weights(available or weights, ()) if set(available) != set(weights) or sum(weights.values()) != 100 else available
    cfg = policy({**dict.fromkeys(board.CARDS, 0), **assigned}, previous_policy.get("factors", {}),
                 previous_policy.get("actions"), custom_cards=set(assigned) - set(board.CARDS))
    if "bottom" in current["enabled"] or current.get("investor_profile") or previous_policy.get("formula_version"):
        cfg.update(formula_version=VERSION, investor_profile=current.get("investor_profile"))
    if scorecard_mean:
        cfg["aggregation"] = SCORECARD_MEAN

    attempts = {card: item.id for card, (item, _) in sources.items()}
    outputs = {card: item.result_json for card, (item, _) in sources.items()}
    cfg = pin_rebalance_policy(cfg, outputs)
    receipt = previous.get("threats") or {}
    previous_cards = previous.get("selected_cards", [*(previous.get("attempts") or {}), *previous.get("pending_cards", [])])
    if (reuse_final and latest and set(previous_cards) == set(assigned_weights)
            and previous.get("attempts") == attempts and previous_policy == cfg
            and (threat is None or receipt.get("assessment_output_id") == threat.id
                 and receipt.get("consumption_enabled", True) == rollout.consume
                 and receipt.get("shadow_review", False) == rollout.shadow_review and not rollout.enforce_carry)):
        return await final_response(db, latest, owner, "india")

    # Each output contributes only its own rows. Prefer the newest input revision
    # when two publications describe the same exchange-qualified listing.
    stocks, screeners, discovery = {}, {}, {}
    input_listings = set()
    cutoffs = {key: revision.manifest.get("as_of") for key, revision in revisions.items()}
    _, library = await read_library(db, owner)
    names = {entry["id"]: entry["name"] for entry in library["custom"]}
    for card, (item, _) in sorted(sources.items(), key=lambda source: source[1][0].data["revision_id"]):
        manifest = revisions[item.data["revision_id"]].manifest
        listings = {row["listing"] for row in outputs[card]["rows"]}
        for row in manifest["stocks"]:
            listing = row["listing"]
            input_listings.add(listing)
            if listing in listings:
                stocks[listing] = row, item.data["revision_id"]
                labels = row_labels(row, set(manifest.get("swing_job_ids", [])), names)
                screeners.setdefault(listing, {}).update(dict.fromkeys(labels))
                for source in row_provenance(row, manifest.get("screener_runs", {}), names, "india"):
                    discovery.setdefault(listing, {})[source["scan"], source["capture_id"], source["listing"]] = source
    if sources:
        latest_source, sequence = max(sources.values(), key=lambda source: source[0].id)
    else:
        latest_source = threat
        sequence = (await db.get(storage.Workflow, threat.row.workflow_id)).sequence
    identity_inputs = dict(stocks)
    if assessment_revision:
        manifest = assessment_revision.manifest
        cutoffs[assessment_revision.id] = manifest.get("as_of")
        for stock in manifest["stocks"]:
            key = stock["listing"]
            if not sources:
                input_listings.add(key)
                stocks[key] = stock, assessment_revision.id
                identity_inputs[key] = stocks[key]
                screeners[key] = dict.fromkeys(row_labels(stock, set(manifest.get("swing_job_ids", [])), names))
                discovery[key] = {(source["scan"], source["capture_id"], source["listing"]): source
                                  for source in row_provenance(stock, manifest.get("screener_runs", {}), names, "india")}
            if key in identity_inputs and identity_inputs[key][1] < assessment_revision.id:
                identity_inputs[key] = stock, assessment_revision.id
    current_revision = max(cutoffs)
    used = sources["threats"][0] if "threats" in sources else None
    used_revision = revisions[used.data["revision_id"]] if used else None
    exclusion = "stage4_consumption_disabled" if not rollout.consume else None
    if used:
        outputs["threats"] = admitted_rows(
            used, used_revision, identity_inputs, cutoffs, rollout=rollout,
            current_result=threat.result_json if assessment_revision and assessment_revision.id == current_revision else None,
        )
        if not any(row.get("score") is not None for row in outputs["threats"]["rows"]):
            used = None
            del outputs["threats"]
            attempts.pop("threats")
            exclusion = "no_eligible_scoring_rows"
    source_revisions = {item.data["revision_id"] for item, _ in sources.values()}
    frozen = revisions[latest_source.data["revision_id"]].manifest if len(source_revisions) == 1 else {}
    inputs = {**frozen, "market": "india", "stocks": [row for row, _ in stocks.values()]}
    rows = calculate_final(inputs, outputs, cfg)
    sizing_shadow = compare_rebalance_sizing(inputs, outputs, cfg) if frozen else None
    if parameters := frozen.get("run_parameters"):
        from .basket_screeners import basket_price_references

        basket_price_references(rows, parameters.get("rows", {}))
    threat_sources = {}
    if "threats" in weights:
        threat_sources["threats"] = decorate(
            rows, assessment=threat, assessment_revision=assessment_revision, used=used,
            used_revision=used_revision, revision_id=current_revision, as_of=cutoffs[current_revision],
            assigned_weight=weights["threats"],
            available_weight=available_card_weights(cfg, outputs)["threats"] if used and scorecard_mean else assigned["threats"] if used else 0,
            stock_inputs=identity_inputs, cutoffs=cutoffs, rollout=rollout, exclusion_reason=exclusion,
        )
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": "india",
        "sequence": sequence, "revision_id": latest_source.data["revision_id"],
        "updated_at": max((utc(item.row.updated_at) for item, _ in sources.values()),
                          default=utc(latest_source.row.updated_at)),
        "attempts": attempts, "source_runs": {card: sources[card][0].row.run_id for card in attempts},
        "source_sequences": {card: sources[card][1] for card in attempts}, **threat_sources,
        "selected_cards": list(assigned_weights), "assigned_weights": assigned_weights,
        "scorecard_input_count": len(input_listings),
        "policy": cfg,
        **({"rebalance_sizing_shadow": sizing_shadow} if sizing_shadow else {}),
        "dual_venues": {row["listing"]: {"isin": row["isin"], "listings": row["venue_listings"]}
                        for row in rows if row.get("isin") and row.get("venue_listings")},
        "rows": [{**row, "trade_eligible": False, "screeners": list(screeners[row["listing"]]),
                 "screener_provenance": list(discovery.get(row["listing"], {}).values())} for row in rows],
    }


async def workflow_basket_preview(db, owner, sequence, portfolio, selected=None):
    """Preview eligible saved outputs pinned to one workflow's Stage 2 publication."""
    stage, workflow = storage.Stage, storage.Workflow
    scope = (workflow.user_id == owner, workflow.portfolio == portfolio, workflow.sequence == sequence)
    latest = await db.scalar(select(stage).join(workflow).where(
        *scope, storage.of_kind("revision"),
    ).order_by(stage.id.desc()).limit(1))
    if latest is None:
        return None
    revision = storage.Document(latest)
    manifest = revision.manifest
    if manifest.get("analysis_only"):
        # A read may race with the atomic recovery commit after the route first
        # checked for a saved final. Do not make a fresh mixed/provisional basket.
        final = await storage.latest_final(db, owner, portfolio, sequence)
        return await final_response(db, final, owner, portfolio) if final and (final.result_json or {}).get("analysis_only") else None
    scorecard_mean = uses_scorecard_mean(portfolio, manifest)
    current = await board.read_board(db, owner, portfolio, legacy_us=portfolio == "indmoney_us" and not scorecard_mean)
    saved_weights = {card: weight for card, weight in current["weights"].items()
                     if (scorecard_mean or weight > 0) and (selected is None or card in selected)}
    rollout = threat_stage4(portfolio, owner)
    threat = (await latest_assessment(db, workflow_id=latest.workflow_id, revision_id=revision.id)
              if "threats" in saved_weights else None)
    card_name = stage.summary_json["card"].as_string()
    documents = await db.scalars(select(stage).join(workflow).where(
        *scope, storage.of_kind("attempt", revision.id),
        or_(stage.status.in_(("completed", "partial")), (stage.status == "unassessed") & (card_name == "technical")),
        card_name.in_(saved_weights),
    ).order_by(stage.id.desc()))
    sources = {}
    for row in documents:
        item = storage.Document(row)
        card = item.data["card"]
        if card == "threats" and (not rollout.consume or not final_source(item, revision, latest.workflow_id)):
            continue
        result = item.result_json or {}
        if card not in sources and any(
            published_score(card, row, result) is not None if scorecard_mean else usable_card_row(card, row, result)
            for row in result.get("rows", ())
        ):
            sources[card] = item
    if not sources and not threat:
        return None

    final = await storage.latest_final(db, owner, portfolio, sequence)
    previous = final.result_json.get("policy", {}) if final else {}
    weights = remaining_weights({card: saved_weights[card] for card in sources} or saved_weights, ())
    config = policy({**dict.fromkeys(board.CARDS, 0), **weights}, previous.get("factors", {}),
                    previous.get("actions"), custom_cards=set(weights) - set(board.CARDS))
    config.update(formula_version=VERSION, investor_profile=current.get("investor_profile"))
    if scorecard_mean:
        config["aggregation"] = SCORECARD_MEAN
    outputs = {card: item.result_json for card, item in sources.items()}
    config = pin_rebalance_policy(config, outputs)
    rows = calculate_final(manifest, outputs, config)
    sizing_shadow = compare_rebalance_sizing(manifest, outputs, config)
    if portfolio == "india" and (parameters := manifest.get("run_parameters")):
        from .basket_screeners import basket_price_references

        basket_price_references(rows, parameters.get("rows", {}))
    threat_sources = {}
    if "threats" in saved_weights:
        threat_sources["threats"] = decorate(
            rows, assessment=threat, assessment_revision=revision, used=sources.get("threats"),
            used_revision=revision, revision_id=revision.id, as_of=manifest.get("as_of"),
            assigned_weight=saved_weights["threats"],
            available_weight=(available_card_weights(config, outputs) if scorecard_mean else weights).get("threats", 0)
            if "threats" in sources else 0,
            rollout=rollout, exclusion_reason="stage4_consumption_disabled" if not rollout.consume else None,
        )
    jobs = set(manifest.get("swing_job_ids", []))
    refs = manifest.get("screener_runs", {})
    tiers = await saved_native_tiers(db, owner, portfolio, rows, refs)
    return {
        "id": None, "preview": True, "schema": "independent-scorecards-v1", "portfolio": portfolio,
        "sequence": sequence, "revision_id": revision.id, "snapshot_id": manifest["snapshot_id"],
        "snapshot_at": manifest["snapshot_at"],
        "updated_at": max((utc(item.row.updated_at) for item in sources.values()), default=utc(latest.updated_at)),
        "attempts": {card: item.id for card, item in sources.items()},
        "source_runs": {card: item.row.run_id for card, item in sources.items()}, "policy": config, **threat_sources,
        "selected_cards": list(saved_weights), "assigned_weights": saved_weights,
        **({"rebalance_sizing_shadow": sizing_shadow} if sizing_shadow else {}),
        "rows": [{**row, "trade_eligible": False, "screeners": row_labels(row, jobs, CSV_SCAN_NAMES),
                 "screener_provenance": row_provenance(row, refs, CSV_SCAN_NAMES, portfolio, tiers)} for row in rows],
    }


async def us_basket_preview(db, owner, sequence):
    return await workflow_basket_preview(db, owner, sequence, "indmoney_us")


async def recovered_basket_preview(db, pinned, owner, portfolio):
    """Preview compatible Technical recovery against a final's frozen inputs and policy."""
    from .final_recovery import recovered_outputs

    result = pinned.result_json or {}
    if result.get("analysis_only"):
        return None
    attempt_ids = result.get("attempts") or {}
    revision_id = pinned.data.get("revision_id")
    technical_id = attempt_ids.get("technical")
    config = result.get("policy")
    if not (technical_id and revision_id and config):
        return None
    technical = await storage.lookup(db, owner, portfolio, "attempt", technical_id)
    if not technical or not technical.result_json:
        return None
    recovered = (await recovered_outputs(db, pinned.row.workflow_id, revision_id, {"technical": technical}))["technical"]
    if recovered.id == technical.id:
        return None

    def method_values(output):
        values = {}
        for row in output["rows"]:
            score = technical_stage4_score(row, output)
            if output.get("stage4_method") == "v3" and score is not None:
                evidence = row.get("technical_v3") or {}
                values[row["listing"]] = (score, row.get("coverage"), evidence.get("range"), evidence.get("flags"))
            else:
                values[row["listing"]] = (score,)
        return values

    if method_values(technical.result_json) == method_values(recovered.result_json):
        return None
    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id)
    if not revision:
        return None
    outputs = {"technical": recovered.result_json}
    saved_threat = None
    for card, attempt_id in attempt_ids.items():
        if card == "technical":
            continue
        item = await storage.lookup(db, owner, portfolio, "attempt", attempt_id)
        if not item or not item.result_json:
            return None
        outputs[card] = item.result_json
        if card == "threats":
            saved_threat = item
    rows = calculate_final(revision.manifest, outputs, config)
    weights = (available_card_weights(config, outputs)
               if config.get("redistribute_unavailable") or config.get("aggregation") == SCORECARD_MEAN else config["weights"])
    threat_sources = {}
    if receipt := result.get("threats"):
        assessment_id = receipt.get("assessment_output_id")
        assessment = (await storage.lookup(db, owner, portfolio, "attempt", assessment_id)) if assessment_id else None
        if assessment_id and (not assessment or assessment.data.get("card") != "threats"
                              or assessment.data.get("revision_id") != revision_id or not assessment.result_json):
            return None
        scoring_id = receipt.get("scoring_output_id")
        if scoring_id and (not saved_threat or saved_threat.id != scoring_id
                           or saved_threat.data.get("revision_id") != revision_id):
            return None
        threat_sources["threats"] = decorate(
            rows, assessment=assessment, assessment_revision=revision,
            used=saved_threat if scoring_id else None, used_revision=revision, revision_id=revision_id,
            as_of=revision.manifest.get("as_of"), assigned_weight=receipt["assigned_weight"],
            available_weight=weights.get("threats", 0) if scoring_id else 0,
            rollout=ThreatStage4Policy(
                consume=receipt.get("consumption_enabled", True), shadow_review=receipt.get("shadow_review", False),
                enforce_carry=receipt.get("strict_carry", False), carry_hours=receipt.get("carry_hours", 168),
            ), exclusion_reason=receipt.get("scoring_excluded_reason"),
        )
    if rows == result.get("rows"):
        return None
    original = await final_response(db, pinned, owner, portfolio)
    discovery = {row["listing"]: {key: row.get(key, []) for key in ("screeners", "screener_provenance")}
                 for row in original["rows"]}
    preview = {
        **original, "id": None, "preview": True, "preview_from_final_id": pinned.id,
        "recovered_technical_output_id": recovered.id, "updated_at": utc(recovered.row.updated_at),
        "attempts": {**attempt_ids, "technical": recovered.id},
        "source_runs": {**(result.get("source_runs") or {}), "technical": recovered.row.run_id},
        **threat_sources,
        "rows": [{**row, "trade_eligible": False, "screeners": [], **discovery.get(row["listing"], {})} for row in rows],
    }
    if config.get("redistribute_unavailable"):
        preview["available_weights"] = weights
    return preview
