"""Same-workflow, immutable, analysis-only Stage 2 recovery.

No provider calls, model dispatch, broker snapshot refresh or order admission.
Failed sources remain failed; a partial merge is not a successful workflow.
"""
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import ActivityLog
from app.domains.jobs.models import Job
from app.domains.jobs.output_contracts.normalize import normalize_output
from app.domains.runs.models import Run, RunJob, AutoRebalanceWorkflowStage
from app.domains.runs.run_identity import analysis_run_identity
from app.shared.types import JobStatus
from . import board, csv_evidence, csv_scorecard, csv_scorecard_runs, market_archive, storage
from .csv_scorecard_themes import THEMES
from .final import SCORECARD_MEAN, calculate_final, policy
from .run_parameter_coverage import assess
from .screener_library import CSV_SCREENER
from .screener_queries import NAMES as RULE_NAMES
from .universe import digest, publish_manifest, publication_snapshot, utc
from .universe_scope import FULL_UNIVERSE
from .workflow_holdings import workflow_sync_capture_at
from .workflow_screeners import BATCH, outputs

from .degraded_stage2_policy import BLOCKER, SUCCESS, TERMINAL, classify


async def swing_receipt(db, owner, workflow):
    runs = list(await db.scalars(select(Run).where(
        Run.user_id == owner, Run.auto_rebalance_sequence == workflow.sequence,
        Run.auto_rebalance_portfolio == workflow.portfolio,
    ).order_by(Run.id)))
    market = "india" if workflow.portfolio == "india" else "us"
    matching = [run for run in runs if analysis_run_identity(run).stage == "swing"
                and analysis_run_identity(run).market == market]
    if not matching:
        return None, [], None
    if len(matching) != 1:
        raise HTTPException(409, "Multiple same-run Swing executions require exact source review")
    run = matching[0]
    jobs = list(await db.scalars(select(Job).join(RunJob, RunJob.job_id == Job.id).where(
        Job.user_id == owner, RunJob.run_id == run.id,
    ).order_by(Job.id)))
    if any(job.status not in TERMINAL for job in jobs):
        raise HTTPException(409, "Same-run Swing jobs have not all reached a terminal state")
    admitted, count = [], 0
    for job in jobs:
        ident = analysis_run_identity(job)
        if job.status not in SUCCESS or not job.response or (ident.stage, ident.market) != ("swing", market):
            continue
        rows = normalize_output(job.response, "swing").rows
        if rows:
            admitted.append(job.id)
            count += len(rows)
    state = "completed" if admitted and len(admitted) == len(jobs) and all(job.status == "completed" for job in jobs) else "partial" if admitted else "failed"
    return run, admitted, {"id": run.id, "status": state, "count": count if admitted else None,
                           "error": None if admitted else "No usable same-run Swing output",
                           "job_ids": admitted, "failed_or_unusable_jobs": len(jobs) - len(admitted),
                           "partial_jobs": sum(job.id in admitted and job.status != "completed" for job in jobs)}


def admit_identities(manifest, expected_holdings):
    market = manifest["market"]
    held = [row for row in manifest["stocks"] if row["origin"] in ("holding", "both")]
    if (len(held) != expected_holdings or manifest.get("holdings_reconciliation") == "valuation_only_partial"
            or any(row.get("origin") in ("holding", "both") for row in manifest["unresolved"])):
        raise ValueError("Stage 1 holdings or quantities did not reconcile to the same-run snapshot")
    def identity(stock):
        return stock.get("isin") if market == "india" else stock.get("identity")
    if any(not market_archive.identity_matches(market, stock["listing"], identity(stock))
           or stock.get("units") is None or stock.get("settled") is None for stock in held):
        raise ValueError("Same-run held listing identity or settled quantity is unverified")
    seen = {identity(stock) for stock in held}
    if len(seen) != len(held):
        raise ValueError("Duplicate held security identities require quantity reconciliation before partial publication")
    accepted, excluded = list(held), []
    for row in sorted(manifest["stocks"], key=lambda r: r["listing"]):
        if row["origin"] in ("holding", "both"):
            continue
        key = identity(row)
        reason = None
        if not market_archive.identity_matches(market, row["listing"], key):
            reason = "Exact listing identity unverified"
        elif key in seen:
            reason = "Duplicate verified security identity already represented"
        if reason:
            excluded.append({"listing": row["listing"], "symbol": row["symbol"], "exchange": row["exchange"],
                             "origin": "contender", "reason": reason, "job_ids": row.get("sources", []),
                             "screener_runs": row.get("screener_runs", [])})
        else:
            seen.add(key)
            accepted.append(row)
    accepted.sort(key=lambda row: row["listing"])
    admitted = {row["listing"] for row in accepted}
    manifest["stocks"] = accepted
    manifest["unresolved"].extend(excluded)
    # Preserve the original evidence for exclusions, separated from admitted inputs.
    evidence = manifest.get("evidence", [])
    manifest["excluded_swing_evidence"] = [item for item in evidence if item["listing"] not in admitted]
    manifest["evidence"] = [item for item in evidence if item["listing"] in admitted]
    return {"holdings": len(held), "contenders": len(accepted) - len(held),
            "admitted": len(accepted), "exclusions": len(manifest["unresolved"]),
            "duplicate_held_identities": len(held) - len({identity(stock) for stock in held})}


def add_india_rows(manifest, source_rows, refs):
    stocks = {row["listing"]: row for row in manifest["stocks"]}
    for reference, rows in source_rows:
        for row in rows:
            venue, symbol = row.get("exchange"), row.get("symbol")
            listing = f"{venue}:{symbol}"
            if venue not in ("NSE", "BSE") or not isinstance(symbol, str) or not symbol:
                manifest["unresolved"].append({"origin": "contender", "screener_run": reference,
                                               "reason": "Invalid exchange-qualified listing"})
                continue
            stock = stocks.setdefault(listing, {"listing": listing, "identity": listing, "exchange": venue,
                "symbol": symbol, "name": row.get("name") or symbol, "origin": "contender",
                "units": 0, "settled": 0, "average_cost": None, "price": None, "value": 0, "weight": 0,
                "sector": None, "sources": [], "currency": "INR", "position_status": "absent"})
            if row.get("isin"):
                if stock.get("isin") and stock["isin"] != row["isin"]:
                    manifest["unresolved"].append({"origin": "contender", "listing": listing, "screener_run": reference,
                                                   "reason": "Conflicting same-listing identity"})
                    continue
                stock["isin"] = row["isin"]
            if stock["origin"] == "holding":
                stock["origin"] = "both"
            if reference not in stock.setdefault("screener_runs", []):
                stock["screener_runs"].append(reference)
            csv_evidence.attach(stock, reference, row)
    manifest["stocks"] = list(stocks.values())


async def build_sources(db, owner, workflow, batch, states, sync_at):
    """Only load IDs from the workflow's own batch/attempt records."""
    from .csv_imports import output as csv_output
    from .screener_runs import WORKFLOW_ACTIONS, bulk_candidates_ready
    from .screener_inputs import source_outputs
    from .us_rule_screeners import RESOURCE
    from app.domains.bottom_fishing.actionables import screen_review_only

    market = "india" if workflow.portfolio == "india" else "us"
    logs = list(await db.scalars(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow.id,
        ActivityLog.action.in_(WORKFLOW_ACTIONS),
    ).order_by(ActivityLog.id)))
    by_id = {log.id: log for log in logs}
    sources, refs, exclusions = [], {}, []
    frozen_roster = ()
    for source in batch.get("screen_ids", []):
        state = states.get(source) or {}
        if state.get("status") not in SUCCESS:
            continue
        capture_id = state["id"]
        reference = f"{source}:{capture_id}"
        if market == "india" and source in RULE_NAMES:
            pinned = batch.get("csv_import") if source == CSV_SCREENER else batch.get("csv_scans", {}).get(source)
            started = market_archive.timestamp((pinned or {}).get("started_at"))
            if not pinned or pinned["id"] != capture_id or not started or started < sync_at:
                state.update(status="failed", error="No fresh same-run Screener.in receipt", count=None)
                continue
            result = await csv_output(db, owner, market, source if source != CSV_SCREENER else "og", capture_id)
            sources.append((reference, result["rows"]))
            refs[reference] = {key: value for key, value in result.items() if key not in {"rows", "unmatched"}}
            exclusions.extend(csv_evidence.unresolved(reference, result))
        else:
            record = by_id.get(capture_id)
            if not record:
                state.update(status="failed", error="Missing same-run source record", count=None)
                continue
            data = json.loads(record.details)
            if record.resource_type == RESOURCE:
                directory = data.get("directory_provenance") or {}
                captured = (data.get("report") or {}).get("scans", {}).get(source)
                if (not captured or directory.get("status") not in {"live", "cached-current", "last-known-good"}
                        or not directory.get("observed_at") or not directory.get("sha256") or data.get("unavailable_venues")):
                    state.update(status="failed", error="Unverified directory or missing native capture", count=None)
                    continue
                frozen_roster = data.get("universe", ())
                rows = captured["rows"]
                refs[reference] = {"jobs": [], "csv": captured["csv"], "native_capture": True,
                                   "source": captured["csv"]["source"], "total": len(rows)}
            else:
                report = data.get("report") or {}
                if report.get("stale") or screen_review_only(report) or (
                        source == "bottom-bulk" and not bulk_candidates_ready(state["status"], report)):
                    state.update(status="failed", error="Saved report is stale or review-only", count=None)
                    continue
                if market == "us":
                    rows = [row for row in report.get("rows", []) if isinstance(row.get("identity"), dict)]
                    if len(rows) != len(report.get("rows", [])):
                        exclusions.append({"origin": "contender", "screener_run": reference,
                                           "reason": "US source rows lack verified listing identity",
                                           "count": len(report.get("rows", [])) - len(rows)})
                else:
                    output = await source_outputs(db, owner, source, {capture_id})
                    if capture_id not in output:
                        state.update(status="failed", error="Saved source output is unavailable", count=None)
                        continue
                    rows = output[capture_id]["rows"]
                refs[reference] = {"jobs": [], "source": report.get("source"), "total": len(rows)}
            sources.append((reference, rows))
    return sources, refs, exclusions, frozen_roster


async def exact_sync_receipt(db, workflow):
    """Read the completed same-run capture, including INDmoney's historical receipt.
    
    INDmoney imports can precede the workflow; the exact timestamp is the
    recorded Stage 1 selection, never a lookup of today's latest snapshot.
    """
    sync_at = await workflow_sync_capture_at(db, workflow)
    stage = await db.scalar(select(AutoRebalanceWorkflowStage).where(
        AutoRebalanceWorkflowStage.workflow_id == workflow.id,
        AutoRebalanceWorkflowStage.stage == "sync",
        AutoRebalanceWorkflowStage.status == "completed",
    ))
    if stage is None:
        return None, None, None
    summary = stage.summary_json or {}
    count = summary.get("portfolio_stock_count")
    if sync_at is None and workflow.portfolio == "indmoney_us":
        sync_at = market_archive.timestamp(summary.get("portfolio_snapshot_at"))
        # Legacy US sync receipt must prove how many holdings it selected.
        if type(count) is not int or count < 0:
            return None, None, None
    if sync_at is None or (stage.completed_at and sync_at > utc(stage.completed_at)):
        return None, None, None
    return sync_at, count if type(count) is int else None, stage.completed_at


async def ensure_terminal_replay_drained(db, workflow):
    """Use the same owner/run-scoped active receipt checks as interruption (#2002)."""
    from .screener_runs import ACTIVE_ACTIONS

    owner, portfolio, sequence = workflow.user_id, workflow.portfolio, workflow.sequence
    run_scope = (Run.user_id == owner, Run.auto_rebalance_portfolio == portfolio,
                 Run.auto_rebalance_sequence == sequence)
    screen = await db.scalar(select(ActivityLog.id).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow.id,
        ActivityLog.action.in_(ACTIVE_ACTIONS)).limit(1))
    run = await db.scalar(select(Run.id).where(*run_scope, Run.status.in_(JobStatus.active())).limit(1))
    job = await db.scalar(select(Job.id).where(Job.user_id == owner, Job.status.in_(JobStatus.active()),
        ((Job.auto_rebalance_portfolio == portfolio) & (Job.auto_rebalance_sequence == sequence))
        | Job.id.in_(select(RunJob.job_id).join(Run, Run.id == RunJob.run_id).where(*run_scope))).limit(1))
    if any(item is not None for item in (screen, run, job)):
        raise HTTPException(409, "Workflow has active worker receipts; wait for terminal same-run evidence")


async def resume_existing_native(db, user, workflow, revision_id):
    """Resume exactly one missing native receipt; never re-merge or re-score a saved revision."""
    from app.domains.portfolio_events import native_threat

    if workflow.status not in {"failed", "interrupted"} or workflow.completed_at is None:
        raise HTTPException(409, "Native saved recovery requires a terminal failed or interrupted workflow")
    await ensure_terminal_replay_drained(db, workflow)
    revision = await storage.lookup(db, user.id, workflow.portfolio, "revision", revision_id,
                                    sequence=workflow.sequence, lock=True)
    if not revision or revision.row.workflow_id != workflow.id:
        raise HTTPException(404, "Exact saved partial revision not found")
    manifest = revision.manifest
    coverage = manifest.get("stage2_coverage") or {}
    market = native_threat.MARKETS[workflow.portfolio]
    if (manifest.get("owner_id") != user.id or manifest.get("market") != market
            or manifest.get("sequence") != workflow.sequence or manifest.get("analysis_only") is not True
            or coverage.get("status") != "partial" or coverage.get("analysis_only") is not True
            or digest(manifest) != revision.digest):
        raise HTTPException(409, "Saved revision is not verified immutable partial analysis")
    final = await storage.by_key(db, "final", revision.data["identity"],
                                 workflow_id=workflow.id, revision_id=revision.id)
    result = final.result_json if final else None
    if (not final or final.row.status != "partial" or not isinstance(result, dict)
            or result.get("revision_id") != revision.id or result.get("manifest_hash") != revision.digest
            or result.get("analysis_only") is not True or result.get("stage2_coverage") != coverage
            or not isinstance(result.get("rows"), list)
            or any(not isinstance(row, dict) or row.get("analysis_only") is not True or row.get("trade_eligible") is not False
                   or row.get("action") is not None or row.get("suggested_units") is not None
                   for row in result["rows"])):
        raise HTTPException(409, "Exact immutable analysis-only final receipt or order fence is unavailable")
    key = f"stage2:{workflow.id}:{revision.id}"
    query = select(native_threat.Request).where(
        native_threat.Request.user_id == user.id, native_threat.Request.market == market,
        native_threat.Request.request_key == key, native_threat.Request.trigger == "stage2",
        native_threat.Request.workflow_id == workflow.id, native_threat.Request.revision_id == revision.id,
        native_threat.Request.sequence == workflow.sequence)
    receipt = await db.scalar(query)
    if not receipt:
        if reason := native_threat.admission(user.id):
            raise HTTPException(409, reason)
        await native_threat.enqueue_stage(db, workflow, revision)
        receipt = await db.scalar(query)
        if not receipt:
            raise HTTPException(409, "Native Threat request could not be recorded for this exact saved revision")
        await db.commit()
    return {"revision_id": revision.id, "final_id": final.id, "coverage": coverage,
            "native_request_id": str(receipt.id), "native_status": receipt.status}


async def recover(db, user, workflow):
    from .router import Publication
    from .screener_parameters import seed_rows, selected_sources

    if workflow.status == "cancelled":
        raise HTTPException(409, "Cancelled workflow cannot be recovered automatically")
    owner, portfolio = user.id, workflow.portfolio
    terminal_replay = workflow.status in {"failed", "interrupted"} and workflow.completed_at is not None
    if terminal_replay:
        await ensure_terminal_replay_drained(db, workflow)
    existing_revisions = list(await db.scalars(select(storage.Stage).where(
        storage.Stage.workflow_id == workflow.id, storage.of_kind("revision"),
    )))
    if any(not storage.Document(row).manifest.get("analysis_only") for row in existing_revisions):
        raise HTTPException(409, "A verified Stage 2 revision already exists for this workflow.")
    market = "india" if portfolio == "india" else "us"
    sync_at, sync_count, sync_completed = await exact_sync_receipt(db, workflow)
    if not sync_at and not terminal_replay:
        raise HTTPException(409, "Exact completed same-run Stage 1 snapshot unavailable")
    marker = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.resource_id == workflow.id, ActivityLog.action == BATCH,
    ))
    if not marker:
        raise HTTPException(409, "Same-run Stage 2 selection was not durably frozen")
    batch = json.loads(marker.details)
    states = await outputs(db, owner, workflow.id)
    run, jobs, swing = await swing_receipt(db, owner, workflow)
    # A terminal stage without a saved Swing execution is missing evidence,
    # not an empty successful scan. Never start a model to fill that gap.
    if terminal_replay and swing is None:
        stage = await db.scalar(select(AutoRebalanceWorkflowStage).where(
            AutoRebalanceWorkflowStage.workflow_id == workflow.id,
            AutoRebalanceWorkflowStage.stage == "swing"))
        if stage is not None and stage.status != "skipped":
            swing = {"id": None, "status": "missing", "count": None,
                     "error": "No saved same-run Swing execution"}
    body = Publication(sequence=workflow.sequence, request_key="degraded-analysis", strategy="og",
                       captured_at=sync_at, swing_job_ids=jobs, workflow_swing_id=run.id if run else None,
                       workflow_screen_batch=True, include_run_parameters=True, use_screeners=True)
    snapshot = None
    holdings_reason = None
    if sync_at is None:
        holdings_reason = "Exact completed same-run Stage 1 snapshot unavailable"
    else:
        try:
            snapshot = await publication_snapshot(db, owner, workflow, body, latest=False)
            if utc(snapshot.captured_at) != sync_at:
                raise HTTPException(409, "Portfolio capture does not match the completed same-run sync")
            if sync_count is not None and snapshot.holdings_count != sync_count:
                raise HTTPException(409, "Holdings count does not match the completed same-run sync receipt")
            if not isinstance(snapshot.holdings, list) or len(snapshot.holdings) != snapshot.holdings_count:
                raise HTTPException(409, "Incomplete same-run holdings snapshot")
            if market == "us" and (getattr(snapshot, "parse_status", "parsed") != "parsed" or
                    getattr(snapshot, "reported_holdings_count", None) not in (None, snapshot.holdings_count)):
                raise HTTPException(409, "INDmoney import count or parsing evidence cannot be admitted")
        except HTTPException as exc:
            if not terminal_replay or exc.status_code not in (409, 422):
                raise
            snapshot = None
            holdings_reason = str(exc.detail)
    source_only = snapshot is None
    admission = {"terminal_replay": terminal_replay,
                 "verified_holdings": snapshot.holdings_count if snapshot is not None else 0,
                 "holdings_unavailable": source_only}
    # First validate source receipts without treating a complete screen set
    # as proof that the holdings identity/quantity reconciliation passed.
    provisional_admission = {**admission, "holdings_unavailable": source_only or terminal_replay}
    try:
        classify(batch["screen_ids"], states, swing, **provisional_admission)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    # For a candidate-only replay the workflow start, not a later broker
    # import, is the lower bound for a same-run India Screener.in capture.
    receipt_floor = sync_at if not source_only else utc(workflow.created_at)
    source_rows, refs, exclusions, roster = await build_sources(db, owner, workflow, batch, states, receipt_floor)
    try:
        receipt = classify(batch["screen_ids"], states, swing, **provisional_admission)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    async def existing_result(key):
        existing = await storage.by_key(db, "revision", key, workflow_id=workflow.id)
        if not existing:
            return None
        final = await storage.by_key(db, "final", key, workflow_id=workflow.id, revision_id=existing.id)
        if not final:
            raise HTTPException(409, "Partial recovery is missing its immutable final receipt")
        if terminal_replay:
            from app.domains.portfolio_events.native_threat import enqueue_stage

            await enqueue_stage(db, workflow, existing)
            from .partial_parameter_handoff import request

            await request(db, user, workflow, existing)
            await db.commit()
        return {"revision_id": existing.id, "final_id": final.id, "coverage": existing.manifest["stage2_coverage"]}

    def recovery_key(saved_receipt, selected_snapshot):
        return "degraded-" + digest([saved_receipt, selected_snapshot.id if selected_snapshot is not None else None, refs, jobs])

    async def build_manifest(selected_snapshot):
        candidate_only = selected_snapshot is None
        selected_body = body.model_copy(update={"snapshot_id": selected_snapshot.id if selected_snapshot is not None else None,
                                                "captured_at": sync_at if selected_snapshot is not None else None})
        result = await publish_manifest(db, owner, workflow, selected_body, frozen_only=True,
                                        us_screeners=source_rows if market == "us" else (),
                                        us_identity_roster=roster, allow_retrospective_identity=market == "us",
                                        source_only=candidate_only)
        if not candidate_only and (result["snapshot_id"] != selected_snapshot.id or market_archive.timestamp(result["snapshot_at"]) != sync_at):
            raise HTTPException(409, "Publication snapshot changed")
        if market == "india":
            add_india_rows(result, source_rows, refs)
            identity_cutoff = utc(workflow.completed_at) if workflow.completed_at else datetime.now(timezone.utc)
            missing = [row["listing"] for row in result["stocks"] if not row.get("isin")]
            identities = await market_archive.read_india_identities(db, missing, identity_cutoff, 86400) if missing else {}
            for row in result["stocks"]:
                if not row.get("isin") and (identity := identities.get(row["listing"])):
                    row.update(isin=identity["isin"], listing_identity_source="Dated archived instrument master",
                               listing_identity_observed_at=identity["observed_at"])
        result["unresolved"].extend(exclusions)
        return result

    key = recovery_key(receipt, snapshot)
    if prior := await existing_result(key):
        return prior
    manifest = await build_manifest(snapshot)
    rejected_holdings = None
    try:
        counts = admit_identities(manifest, snapshot.holdings_count if snapshot is not None else 0)
    except ValueError as exc:
        # A corrupt or unreconciled portfolio is not an empty portfolio. If a
        # terminal run has verified candidate receipts, discard the whole
        # holdings input and re-build solely from those same saved sources.
        if source_only or not terminal_replay:
            raise HTTPException(409, str(exc)) from exc
        holdings_reason = str(exc)
        rejected_holdings = {"snapshot_id": snapshot.id, "snapshot_at": sync_at.isoformat(),
                             "expected": snapshot.holdings_count, "reason": holdings_reason}
        identity_coverage = manifest.get("identity_coverage")
        if identity_coverage and identity_coverage["holdings_expected"] == snapshot.holdings_count:
            rejected_holdings["identity_coverage"] = identity_coverage
        source_only, snapshot = True, None
        admission = {"terminal_replay": True, "verified_holdings": 0, "holdings_unavailable": True}
        try:
            receipt = classify(batch["screen_ids"], states, swing, **admission)
        except ValueError as invalid_sources:
            raise HTTPException(409, f"{holdings_reason}; {invalid_sources}") from invalid_sources
        key = recovery_key(receipt, None)
        if prior := await existing_result(key):
            return prior
        manifest = await build_manifest(None)
        try:
            counts = admit_identities(manifest, 0)
        except ValueError as invalid_candidates:
            raise HTTPException(409, str(invalid_candidates)) from invalid_candidates
    # Only actual missing holdings or incomplete selected sources may publish
    # here; successful complete inputs belong to the standard verified merge.
    try:
        receipt = classify(batch["screen_ids"], states, swing, **admission)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if run and jobs:
        refs[f"swing:{run.id}"] = {"jobs": jobs}
    if source_only:
        counts["holdings"] = None
        # India CSV rows are attached after the base manifest is constructed.
        for stock in manifest["stocks"]:
            stock.update(units=None, settled=None, average_cost=None, price=None,
                         value=None, weight=None, position_status="unknown")
    if not counts["admitted"]:
        raise HTTPException(409, "No verified listings to analyse from same-run holdings or saved sources")
    for source, state in receipt.items():
        # Add provenance after computing the existing immutable idempotency key.
        for field in ("started_at", "finished_at", "market_as_of", "last_run_at"):
            if (value := states.get(source, {}).get(field)) is not None:
                state[field] = value
        if source == "swing" and run is not None:
            state["last_run_at"] = utc(run.updated_at).isoformat()
        if state["status"] not in SUCCESS:
            continue
        if source == "swing":
            state["admitted_listings"] = sum(bool(row.get("sources")) for row in manifest["stocks"])
        else:
            reference = f"{source}:{state['id']}"
            state["source_rows"] = sum(len(rows) for ref, rows in source_rows if ref == reference)
            state["admitted_listings"] = sum(reference in row.get("screener_runs", []) for row in manifest["stocks"])
    # The analysis calculation is a separate replay. No price, fund or
    # parameter capture from a different run is imported.
    now = datetime.now(timezone.utc)
    # Explicitly a new research observation, not the original run completion.
    # All stock/parameter sources remain fixed by the source receipts above.
    cutoff = now
    prior_identity = manifest.get("pre_run_identity")
    replay = manifest.get("retrospective_identity")
    reason = BLOCKER
    missing_count = sum(row["status"] == "missing" for row in receipt.values())
    cancelled_count = sum(row["status"] == "cancelled" for row in receipt.values())
    if missing_count or cancelled_count:
        reason += f" · {missing_count} missing, {cancelled_count} cancelled source receipts"
    if not any(row["status"] in SUCCESS for row in receipt.values()):
        reason += " · Holdings-only saved-input review; no usable screener output"
    if source_only:
        reason += f" · Candidate-only saved-source review; holdings and cash unknown: {holdings_reason}"
    if prior_identity:
        reason += (f" · {len(prior_identity['receipts'])} held identities corroborated by official identity-only "
                   "evidence available at Stage 1 capture")
    if replay:
        observations = sorted({proof["observed_at"] for proof in replay["receipts"].values()})
        reason += (f" · {len(replay['receipts'])} held identities corroborated by a separate "
                   f"official identity-only cache observed {', '.join(observations)}; "
                   "not original-run evidence or market-cap data")
    manifest.update(strategy="og", workflow_screen_batch=True,
                    workflow_swing_id=run.id if run else None, workflow_screener_runs=receipt,
                    screener_runs=refs, scorecard_candidate_scope=FULL_UNIVERSE, as_of=cutoff.isoformat(),
                    analysis_only=True, stage2_coverage={"status": "partial", "analysis_only": True,
                        "reason": reason, "selected": len(receipt), "sources": receipt,
                        "snapshot_at": sync_at.isoformat() if not source_only else None,
                        "snapshot_age_at_sync_seconds":
                            round((utc(sync_completed)-sync_at).total_seconds()) if sync_completed and not source_only else None,
                        "snapshot_provenance": holdings_reason if source_only else "Exact completed Stage 1 receipt; not a new broker import",
                        "holdings_available": not source_only,
                        **({"rejected_holdings_receipt": rejected_holdings} if rejected_holdings else {}),
                        **({"pre_run_identity": prior_identity} if prior_identity else {}),
                        **({"retrospective_identity": replay} if replay else {}),
                        "successful": sum(row["status"] in SUCCESS for row in receipt.values()),
                        "failed": sum(row["status"] == "failed" for row in receipt.values()),
                        "missing": missing_count, "cancelled": cancelled_count, **counts})
    if portfolio == "indmoney_us":
        manifest["us_og_rule_capture"] = True
    sources = selected_sources(manifest)
    rows = seed_rows(manifest, sources)
    from .held_parameter_recovery import recover as recover_held
    held_evidence = await recover_held(db, owner, manifest, rows)
    rows.update(held_evidence)
    manifest["run_parameters"] = {"sources": sources, "eligible": len(manifest["stocks"]), "rows": rows,
                                  "input_coverage": assess(manifest, rows)}
    configured = await board.read_board(db, owner, portfolio)
    rule_cards = [card for card in configured["enabled"] if card == csv_scorecard.CARD or card in THEMES]
    preferences = {card: await csv_scorecard_runs.settings(db, owner, portfolio, card) for card in rule_cards}
    manifest["analysis_scoring"] = {"board_version": configured["version"], "cards": rule_cards,
                                    "settings_vintage": "analysis replay settings; not original scorecard evidence",
                                    "no_model_dispatch": True}
    revision = await storage.append(db, workflow.id, "revision", key, {"digest": digest(manifest), "manifest": manifest})
    # Native Threat Analysis is a separate, existing owner-admitted branch.
    # Do not route to paid threat_workflow or wait for a scorecard to finish.
    if terminal_replay:
        from app.domains.portfolio_events.native_threat import enqueue_stage

        await enqueue_stage(db, workflow, revision)
    attempts, results = {}, {}
    for card in rule_cards:
        result = await csv_scorecard_runs.save_attempt(db, workflow, revision, card, preferences[card])
        attempts[card], results[card] = result["id"], result
    weights = {**dict.fromkeys(board.CARDS, 0), **dict.fromkeys(rule_cards, 100 / len(rule_cards) if rule_cards else 0)}
    if not rule_cards:
        weights["rebalance"] = 100
    config = {**policy(weights, {}, custom_cards=rule_cards), "aggregation": SCORECARD_MEAN}
    final_rows = calculate_final(manifest, results, config)
    result = {"schema": "independent-scorecards-v1", "portfolio": portfolio, "sequence": workflow.sequence,
              "revision_id": revision.id, "manifest_hash": revision.digest, "attempts": attempts,
              "source_runs": dict.fromkeys(attempts), "policy": config, "selected_cards": rule_cards,
              "analysis_only": True, "stage2_coverage": manifest["stage2_coverage"], "rows": final_rows}
    final = await storage.append(db, workflow.id, "final", key, {"digest": digest([revision.digest, attempts, config]),
                                 "result": result}, revision_id=revision.id)
    final.row.status = "partial"
    if terminal_replay:
        from .partial_parameter_handoff import request

        await request(db, user, workflow, revision)
    await db.commit()
    return {"revision_id": revision.id, "final_id": final.id, "coverage": manifest["stage2_coverage"]}
