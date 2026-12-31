"""Freeze all selected screener outputs in one publication and project each scorecard's inputs."""
from app.domains.bottom_fishing.actionables import screen_review_only

from . import board, csv_evidence, csv_scorecard, portfolio_csv_holdings
from .csv_scorecard_themes import THEMES
from .og_advice_sources import india_tight_base_error
from .screener_inputs import selections, swing_runs
from .screener_library import BULK_SCREENER, CSV_SCREENER
from .universe import publish_manifest
from .universe_scope import full_universe, uses_full_universe
from .screener_queries import NAMES as CSV_SCAN_NAMES


async def publish_with_screeners(db, owner, workflow, body, *, verified_workflow_outputs=None):
    installed = await board.read_board(db, owner)
    cards = [card for card in dict.fromkeys([*board.CARDS, *installed["enabled"]]) if card not in installed.get("removed", [])]
    current = None
    if body.workflow_swing_id is not None or body.workflow_screen_batch:
        from fastapi import HTTPException
        from sqlalchemy import select
        from app.domains.auth.models import ActivityLog
        from app.domains.runs.models import Run
        from .workflow_screeners import BATCH, outputs as screen_outputs
        marker = await db.scalar(select(ActivityLog.id).where(ActivityLog.action == BATCH,
            ActivityLog.user_id == owner, ActivityLog.resource_id == workflow.id))
        if not marker:
            raise HTTPException(409, "Stage 2 screener selection has not been recorded.")
        current = {}
        if body.workflow_swing_id is not None:
            swing = await db.scalar(select(Run).where(Run.id == body.workflow_swing_id, Run.user_id == owner,
                Run.auto_rebalance_sequence == workflow.sequence, Run.auto_rebalance_portfolio == "india"))
            if not swing or not await swing_runs(db, owner, {swing.id}, usable=True):
                raise HTTPException(409, "Stage 2 is waiting for this workflow's Swing output.")
            current["swing"] = swing.id
        runs = verified_workflow_outputs
        if runs is None:
            runs = await screen_outputs(db, owner, workflow.id)
        if any(row["status"] not in ("partial", "completed") for row in runs.values()):
            raise HTTPException(409, "All assigned screeners need usable results before merging.")
        if current or runs:
            current.update({key: row["id"] for key, row in runs.items()})
        elif not body.include_run_parameters:
            current = None  # Merge-only uses the saved screener selections.
    choices, outputs, _ = await selections(db, owner, body.strategy or "og", cards, workflow_outputs=current,
                                           csv_allowed=current is not None or not body.workflow_screen_batch,
                                           include_workflow_candidates=body.include_run_parameters or uses_full_universe(body))
    jobs = sorted({job for run in outputs.get("swing", {}).values() for job in run["jobs"]})
    manifest = await publish_manifest(db, owner, workflow, body.model_copy(update={"swing_job_ids": jobs}))
    stocks = {s["listing"]: s for s in manifest["stocks"]}
    active_inputs = body.include_run_parameters or body.workflow_screen_batch
    swing_evidence = {(row["run_id"], row["listing"]) for row in manifest["evidence"]} if active_inputs else set()
    refs = {}
    for screener, runs in outputs.items():
        for run_id, output in runs.items():
            key = f"{screener}:{run_id}"
            refs[key] = {name: value for name, value in output.items() if name not in {"rows", "unmatched"}}
            if coverage := output.get("csv", {}).get("tight_base_coverage") or output.get("csv", {}).get("setup_coverage"):
                refs[key]["verified_empty"] = not output["rows"] and coverage["qualified"] == 0 and not india_tight_base_error(coverage)
            if screener in CSV_SCAN_NAMES:
                manifest["unresolved"].extend(csv_evidence.unresolved(key, output))
            for row in output["rows"]:
                symbol = row["exchange"] + ":" + row["symbol"]
                symbol = manifest.get("listing_aliases", {}).get(symbol, symbol)
                if active_inputs and screener == "swing" and (run_id, symbol) not in swing_evidence:
                    continue
                if symbol not in stocks:
                    stocks[symbol] = dict(listing=symbol, identity=symbol, exchange=row["exchange"], symbol=row["symbol"],
                        name=row["name"], origin="contender", units=0, settled=0, average_cost=None, price=None,
                        value=0, weight=0, sector=None, sources=[], currency="INR", position_status="absent")
                stock = stocks[symbol]
                if row.get("isin"):
                    if stock.get("isin") and stock["isin"] != row["isin"]:
                        manifest["unresolved"].append({"exchange": row["exchange"], "symbol": row["symbol"],
                            "origin": "contender", "screener_run": key, "reason": "Conflicting listing ISIN"})
                        continue
                    stock["isin"] = row["isin"]
                if stock["origin"] == "holding":
                    stock["origin"] = "both"
                sources = stock.setdefault("screener_runs", [])
                if key not in sources:
                    sources.append(key)
                csv_evidence.attach(stock, key, row)
    if body.workflow_screen_batch:
        manifest["workflow_screen_batch"] = True
    if current is not None:
        manifest.update(workflow_swing_id=body.workflow_swing_id, workflow_screener_runs=current)
    manifest.update(stocks=[stocks[k] for k in sorted(stocks)], screener_inputs=choices, screener_runs=refs,
                    requested_swing_jobs=sorted(set(body.swing_job_ids)))
    from .rebalance_identity import merge_dual_venues
    manifest = await merge_dual_venues(manifest)
    if csv_scorecard.CARD in installed["enabled"]:
        await portfolio_csv_holdings.attach(db, owner, manifest)
    return manifest


async def publish_us_with_screeners(db, owner, workflow, body):
    import json

    from fastapi import HTTPException
    from sqlalchemy import select
    from app.domains.auth.models import ActivityLog
    from .screener_runs import WORKFLOW_ACTIONS, bulk_candidates_ready
    from .us_rule_screeners import RESOURCE
    from .workflow_screeners import BATCH

    records = await db.scalars(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow.id,
        ActivityLog.action.in_((BATCH, *WORKFLOW_ACTIONS))).order_by(ActivityLog.id))
    batch = None
    csv_import = None
    og_capture = False
    results = {}
    us_capture = None
    for record in records:
        if record.action == BATCH:
            saved = json.loads(record.details)
            batch, csv_import = saved["screen_ids"], saved.get("csv_import")
            og_capture = saved.get("us_og_rule_capture", False)
        elif record.resource_type in ("bottom", BULK_SCREENER):
            results[record.resource_type] = (record.id, json.loads(record.details))
        elif record.resource_type == RESOURCE:
            us_capture = (record.id, json.loads(record.details))
    if batch is None:
        raise HTTPException(409, "IndMoney US Stage 2 screener selection has not been recorded.")
    screeners, refs, states = [], {}, {}
    if us_capture:
        record_id, data = us_capture
        if data["status"] in ("queued", "running"):
            raise HTTPException(409, "Stage 2 is waiting for verified US closing prices.")
        if data.get("unavailable_venues") or data.get("directory_provenance", {}).get("status") == "failed":
            raise HTTPException(409, data.get("error") or "US listing universe has unverified exchange coverage.")
        captures = (data.get("report") or {}).get("scans", {})
        for source in batch:
            if source not in CSV_SCAN_NAMES or source == CSV_SCREENER and not og_capture:
                continue
            captured = captures.get(source)
            if not captured or captured["status"] not in ("completed", "partial"):
                raise HTTPException(409, (captured or {}).get("error") or data.get("error")
                                    or f"Stage 2 is waiting for {CSV_SCAN_NAMES[source]}.")
            ref = f"{source}:{record_id}"
            screeners.append((ref, captured["rows"]))
            refs[ref] = {"jobs": [], "source": captured["csv"]["source"], "csv": captured["csv"], "native_capture": True,
                         "query": captured["query"], "coverage": captured["missing_counts"],
                         "universe_size": captured["universe_size"], "total": captured["total"]}
            if directory := data.get("directory_provenance"):
                refs[ref]["directory_provenance"] = directory
            if recovery := data.get("recovery"):
                refs[ref]["price_coverage"] = {key: recovery[key] for key in ("attempt", "pending", "latest_close_missing")}
            if policy := captured.get("tight_base_policy"):
                refs[ref]["tight_base_policy"] = policy
                refs[ref]["verified_empty"] = captured["status"] == "completed" and captured["total"] == 0
            if captured.get("setup_policy"):
                refs[ref].update(setup_policy=captured["setup_policy"], setup_coverage=captured.get("setup_coverage"),
                                 verified_empty=captured["status"] == "completed" and captured["total"] == 0)
            states[source] = {"id": record_id, "status": captured["status"], "error": captured["error"]}
    for source in ("bottom", BULK_SCREENER):
        if source not in batch:
            continue
        result = results.get(source)
        if result is None or result[1]["status"] in ("queued", "running"):
            raise HTTPException(409, "IndMoney US Stage 2 is waiting for Bottom Fishing results.")
        run_id, output = result
        key = f"{source}:{run_id}"
        states[source] = {"id": run_id, "status": output["status"], "error": output.get("error")}
        if output["status"] in ("completed", "partial"):
            report = output["report"]
            review_only = report.get("stale") or screen_review_only(report)
            if source == BULK_SCREENER:
                review_only = not bulk_candidates_ready(output["status"], report)
            rows = [] if review_only else report.get("rows", [])
            screeners.append((key, rows))
            default_source = "Cred-X US bulk closing screen" if source == BULK_SCREENER else "Cred-X US closing screen"
            refs[key] = {"jobs": [], "market_as_of": output.get("market_as_of"),
                         "total": len(rows), "source": report.get("source", default_source),
                         **({"stale": True} if report.get("stale") else {}),
                         **({"review_only": True} if review_only else {}),
                         **({"edition": report["edition"]} if source == BULK_SCREENER and "edition" in report else {})}
        elif source == "bottom" and not body.swing_job_ids and not csv_import:
            raise HTTPException(409, output.get("error") or "Bottom Fishing did not return usable results.")
    if csv_import:
        reference, csv = await us_csv_inputs(db, owner, body.strategy or "og", csv_import)
        screeners.append((reference, csv["rows"]))
        refs[reference] = {"jobs": [], "csv": csv["csv"]}
        states[CSV_SCREENER] = {"id": csv_import["id"],
                                "status": "partial" if csv_import["unmatched"] else "completed", "error": None}
    native_og = og_capture and (body.strategy or "og") == "og"
    # The capture roster is server-frozen verified identity evidence, independent
    # of whether a rule query qualified any rows. Never substitute candidates.
    roster = (us_capture[1].get("universe", ()) if native_og and us_capture
              and not us_capture[1].get("unavailable_venues") else ())
    manifest = await publish_manifest(db, owner, workflow, body, us_screeners=screeners,
                                      verify_us_holdings=native_og, us_identity_roster=roster)
    if og_capture and body.workflow_swing_id is not None:
        swing_jobs = sorted({item["job_id"] for item in [*manifest["evidence"], *manifest["unresolved"]]
                             if item.get("run_id") == body.workflow_swing_id and item.get("job_id")})
        refs[f"swing:{body.workflow_swing_id}"] = {"jobs": swing_jobs}
    if csv_import:
        manifest["unresolved"].extend(csv_evidence.unresolved(reference, csv))
    manifest.update(workflow_screen_batch=True, workflow_swing_id=body.workflow_swing_id,
                    workflow_screener_runs=states, screener_runs=refs)
    if native_og:
        manifest["us_og_rule_capture"] = True
        if us_capture and us_capture[1].get("decision_at"):
            manifest.update(us_rule_market_as_of=us_capture[1]["market_as_of"],
                            us_rule_decision_at=us_capture[1]["decision_at"])
    if csv_scorecard.CARD in (await board.read_board(db, owner, "indmoney_us"))["enabled"]:
        await portfolio_csv_holdings.attach(db, owner, manifest)
    return manifest


async def us_csv_inputs(db, owner, strategy, selected):
    from .csv_imports import output

    csv = await output(db, owner, "us", strategy, selected["id"])
    return f"{CSV_SCREENER}:{selected['id']}", csv


async def publish_us_standalone(db, owner, workflow, body):
    from .csv_imports import current

    strategy = body.strategy or "og"
    selected = await current(db, owner, "us", strategy)
    if selected:
        reference, csv = await us_csv_inputs(db, owner, strategy, selected)
        manifest = await publish_manifest(db, owner, workflow, body, us_screeners=[(reference, csv["rows"])])
        manifest["screener_runs"] = {reference: {"jobs": [], "csv": csv["csv"]}}
        manifest["unresolved"].extend(csv_evidence.unresolved(reference, csv))
    else:
        manifest = await publish_manifest(db, owner, workflow, body)
    if csv_scorecard.CARD in (await board.read_board(db, owner, "indmoney_us"))["enabled"]:
        await portfolio_csv_holdings.attach(db, owner, manifest)
    return manifest


def project(manifest, card):
    if card is not None and full_universe(manifest):
        # Every enabled card gets the same canonical Stage 1 + Stage 2 listings,
        # evidence, and references. The card selects a formula, not a universe.
        plan = {}
        for ref in manifest.get("screener_runs", {}):
            source, _, run_id = ref.partition(":")
            if run_id.isdigit():
                plan.setdefault(source, []).append(int(run_id))
        result = {**manifest, "screener_inputs": {card: plan}}
        if (card == csv_scorecard.CARD or card in THEMES) and "run_parameters" not in result:
            from .screener_parameters import seed_rows, selected_sources

            sources = selected_sources(result)
            result["run_parameters"] = {"sources": sources, "eligible": len(result["stocks"]),
                                        "rows": seed_rows(result, sources, allow_pinned=True)}
        return result
    if theme := THEMES.get(card):
        return project_theme(manifest, card, theme.screener)
    plans = manifest.get("screener_inputs")
    if plans is None or card is None:
        return manifest
    if card == csv_scorecard.CARD and "run_parameters" in manifest:
        return manifest
    plan = plans.get(card, {})
    selected = {f"{source}:{run_id}" for source, ids in plan.items() for run_id in ids}
    jobs = {j for ref in selected for j in manifest["screener_runs"].get(ref, {}).get("jobs", [])}
    stocks = []
    for row in manifest["stocks"]:
        matches = [ref for ref in row.get("screener_runs", []) if ref in selected]
        held = row["origin"] in ("holding", "both")
        if matches or (held and (card != csv_scorecard.CARD or (row.get("units") or 0) > 0
                                and "portfolio_csv_holdings" in manifest)):
            stock = {**row, "screener_runs": matches, "sources": [j for j in row["sources"] if j in jobs],
                     "origin": "holding" if row["origin"] == "both" and not matches else row["origin"]}
            if "csv_inputs" in stock:
                stock["csv_inputs"] = {ref: data for ref, data in row["csv_inputs"].items() if ref in selected}
            stocks.append(stock)
    result = {**manifest, "stocks": stocks, "swing_job_ids": sorted(jobs), "screener_inputs": {card: plan},
            "screener_runs": {k:v for k,v in manifest["screener_runs"].items() if k in selected},
            "evidence": [r for r in manifest["evidence"] if r["job_id"] in jobs]}
    if parameters := manifest.get("run_parameters"):
        keys = {row["listing"] for row in stocks}
        result["run_parameters"] = {**parameters, "rows": {key: row for key, row in parameters["rows"].items() if key in keys}}
    return result


def project_theme(manifest, card, screener):
    from .screener_parameters import seed_rows

    # Use the workflow's exact captures rather than preferences or the latest scans.
    sources = {"swing": "Swing Scan", screener: CSV_SCAN_NAMES[screener]}
    current = manifest.get("workflow_screener_runs")
    active = ({**{source: value.get("id") if isinstance(value, dict) else value for source, value in current.items()},
               "swing": manifest.get("workflow_swing_id")} if current is not None else None)
    refs = {}
    plan = {}
    for ref, receipt in manifest.get("screener_runs", {}).items():
        source, _, run_id = ref.partition(":")
        if source in sources and (active is None or str(active.get(source)) == run_id):
            refs[ref] = receipt
            plan.setdefault(source, []).append(int(run_id))
    jobs = {job for ref, receipt in refs.items() if ref.startswith("swing:") for job in receipt.get("jobs", [])}
    if active is None and "swing" not in plan:
        jobs = set(manifest.get("swing_job_ids", []))

    stocks = []
    channel = csv_scorecard.channel_scoring(manifest.get("market"), card, refs)
    for stock in manifest["stocks"]:
        matches = [ref for ref in stock.get("screener_runs", []) if ref in refs]
        swing_jobs = [job for job in stock.get("sources", []) if job in jobs]
        if channel and not csv_scorecard.channel_chart(stock, refs):
            continue
        if matches or swing_jobs:
            stocks.append({**stock, "screener_runs": matches, "sources": swing_jobs,
                           "csv_inputs": {ref: row for ref, row in stock.get("csv_inputs", {}).items() if ref in refs}})
    result = {**manifest, "stocks": stocks, "screener_runs": refs, "screener_inputs": {card: plan},
              "swing_job_ids": sorted(jobs),
              "evidence": [row for row in manifest.get("evidence", []) if row["job_id"] in jobs],
              "unresolved": [row for row in manifest.get("unresolved", [])
                             if row.get("job_id") in jobs or row.get("screener_run") in refs]}
    result.pop("portfolio_csv_holdings", None)
    if (parameters := manifest.get("run_parameters")) is not None:
        listings = {stock["listing"] for stock in stocks}
        rows = ({key: row for key, row in parameters["rows"].items() if key in listings}
                if parameters.get("csv") else seed_rows(result, sources))
        result["run_parameters"] = {**parameters, "sources": sources, "eligible": len(stocks), "rows": rows}
    return result


async def refresh(db, user, revision_id):
    from datetime import datetime
    from . import storage
    from .router import Publication, owned, workflow
    from .universe import digest

    original = await owned(db, user.id, "india", "revision", revision_id)
    previous = original.manifest
    from .screener_parameters_routes import latest_for_source

    enriched = await latest_for_source(db, original)
    if enriched.id != original.id or "run_parameters" in previous:
        return enriched.id
    parent = await workflow(db, user.id, "india", previous["sequence"])
    body = Publication(use_screeners=True, sequence=parent.sequence, request_key="refresh-inputs",
                       snapshot_id=previous["snapshot_id"], captured_at=datetime.fromisoformat(previous["snapshot_at"]),
                       swing_job_ids=[], strategy=previous.get("strategy"))
    manifest = await publish_with_screeners(db, user.id, parent, body)
    if body.strategy:
        manifest["strategy"] = body.strategy
    if full_universe(previous):
        manifest["scorecard_candidate_scope"] = previous["scorecard_candidate_scope"]
    fields = ("screener_inputs", "screener_runs", "portfolio_csv_holdings")
    if all(previous.get(field) == manifest.get(field) for field in fields):
        return original.id
    key = "inputs-" + digest([previous["snapshot_id"], *(manifest.get(field) for field in fields)])
    found = await storage.by_key(db, "revision", key, workflow_id=parent.id)
    if found:
        return found.id
    revision = await storage.append(db, parent.id, "revision", key, {"manifest":manifest, "digest":digest(manifest)})
    record_id = revision.id
    await db.commit()
    return record_id
