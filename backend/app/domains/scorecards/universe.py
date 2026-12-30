"""Build a Stage 2 revision from the authenticated user's portfolio and Swing sources."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.indmoney_us.repository import IndMoneyUsPortfolioSnapshotRepository
from app.domains.indmoney_us.snapshot_validation import valuation_only_partial
from app.domains.jobs.models import Job
from app.domains.jobs.output_contracts.normalize import normalize_output
from app.domains.runs.final_us_positions import resolve_listing
from app.domains.runs.models import Run, RunJob
from app.domains.runs.run_identity import analysis_run_identity
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot
from app.domains.zerodha.repository import ZerodhaPortfolioSnapshotRepository


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def utc(stamp):
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def finite(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def uses_latest_snapshot(body, portfolio):
    # Older Kite clients send a mutable Stage 1 receipt with the live merge.
    return body.captured_at is None or (portfolio == "india" and getattr(body, "workflow_screen_batch", False))


async def latest_broker_snapshot(db, owner, market):
    repository = ZerodhaPortfolioSnapshotRepository if market == "india" else IndMoneyUsPortfolioSnapshotRepository
    return await repository(db).get_latest_by_user(owner)


async def publication_snapshot(db, owner, workflow, body, *, latest):
    india = workflow.portfolio == "india"
    auto_india = india and latest and getattr(body, "workflow_screen_batch", False)
    captured_at = body.captured_at
    snapshot_id = getattr(body, "snapshot_id", None)

    if india and (auto_india or not latest):
        from .workflow_holdings import frozen_snapshot, workflow_sync_capture_at

        frozen = await frozen_snapshot(db, workflow)
        if frozen and (auto_india or (
            utc(frozen.captured_at) == utc(captured_at) and snapshot_id in (None, frozen.id)
        )):
            return frozen
        if auto_india:
            captured_at = await workflow_sync_capture_at(db, workflow)
            snapshot_id = None
            latest = captured_at is None

    if latest:
        snap = await latest_broker_snapshot(db, owner, "india" if india else "us")
        if snap is None:
            raise HTTPException(409, "Sync the portfolio before preparing Stage 2.")
        return snap

    model = ZerodhaPortfolioSnapshot if india else IndMoneyUsPortfolioSnapshot
    snap = await db.scalar(select(model).where(model.user_id == owner, model.captured_at == captured_at,
        *([model.id == snapshot_id] if snapshot_id is not None else [])))
    if not snap or utc(snap.captured_at) != utc(captured_at):
        if auto_india:
            raise HTTPException(409, "The Stage 1 snapshot for this workflow is unavailable. Sync and retry the workflow.")
        raise HTTPException(409, "Portfolio snapshot changed. Select the reviewed snapshot again.")
    return snap


def us_holding_key(holding):
    venue, separator, symbol = str(holding.get("symbol") or "").strip().upper().partition(":")
    return (venue, symbol) if separator else ("US", venue)


async def add_us_input_directory(owner, requested, registry, now, *, frozen_roster=(), holding_priority=()):
    """Recover only requested exact US listings, using already verified server evidence."""
    from .csv_import_identity import directory_for
    from .us_merge_identity import admit_verified_inputs, missing_symbols

    sources = admit_verified_inputs(registry, requested, frozen_roster,
                                    "Frozen Nasdaq and SEC rule roster")
    missing = missing_symbols(registry, requested)
    if missing:
        priority = missing & {symbol for _, symbol in holding_priority}
        ordered = sorted(priority) + sorted(missing - priority)
        directory, _ = await directory_for("us", owner, now, requested_symbols=ordered)
        sources.update(admit_verified_inputs(
            registry, requested,
            [row for row in directory if row["directory"] == "Nasdaq and SEC equity directories"],
            "Nasdaq and SEC equity directories"))
    return sources


async def add_us_holding_directory(owner, holdings, registry, now):
    """Compatibility entry point for callers that only recover holdings."""
    return await add_us_input_directory(owner, {us_holding_key(holding) for holding in holdings}, registry, now)


async def publish_manifest(db, owner, workflow, body, *, us_screeners=(), verify_us_holdings=False, us_identity_roster=(), frozen_only=False, allow_retrospective_identity=False, source_only=False):
    india = workflow.portfolio == "india"
    market = "india" if india else "us"
    if source_only and (not frozen_only or body.snapshot_id is not None
                        or body.captured_at is not None or body.verified_listings
                        or workflow.status not in {"failed", "interrupted"} or workflow.completed_at is None):
        raise HTTPException(409, "Candidate-only publication requires a terminal saved-source replay")
    latest = not source_only and uses_latest_snapshot(body, workflow.portfolio)
    snap = None if source_only else await publication_snapshot(db, owner, workflow, body, latest=latest)
    research_only = snap is not None and not india and valuation_only_partial(snap)
    if snap is not None and (not isinstance(snap.holdings, list) or len(snap.holdings) != snap.holdings_count or (not india and not research_only and (snap.parse_status != "parsed" or snap.reported_holdings_count not in (None, len(snap.holdings))))):
        raise HTTPException(422, "Incomplete holdings snapshot")
    holdings = [] if source_only else snap.holdings
    selected = sorted(set(body.swing_job_ids))
    jobs = (await db.execute(select(Run, Job).join(RunJob, RunJob.run_id == Run.id).join(Job, Job.id == RunJob.job_id)
        .where(Run.user_id == owner, Job.user_id == owner, Job.id.in_(selected)).order_by(Job.id))).all()
    if len(jobs) != len(selected):
        raise HTTPException(422, "A selected Swing job is unavailable")
    registry = [] if india else read_verified_listings(owner)["listings"]
    corrections = [v.model_dump() for v in body.verified_listings]
    if india and corrections:
        raise HTTPException(422, "Listing confirmations apply to US equities")
    for item in corrections:
        venue, symbol = item["venue"], item["symbol"]
        match = {"instrument": f"{venue}:{symbol}", "symbol":symbol, "share_class":item["share_class"].strip(),
                 "security_id":item["security_id"].strip(), "listing_mic":{"NASDAQ":"XNAS","NYSE":"XNYS","NYSEARCA":"ARCX","NYSEAMERICAN":"XASE"}[venue]}
        if not match["share_class"] or not match["security_id"]:
            raise HTTPException(422, "A listing confirmation requires a security ID and share class")
        existing = [r for r in registry if r["instrument"] == match["instrument"]]
        if existing and any(any(r[k] != val for k,val in match.items()) for r in existing):
            raise HTTPException(422, f"Conflicting listing identity for {venue}:{symbol}")
        if not existing:
            registry.append(match)
    listings, evidence, unresolved = {}, [], []
    verified_candidates = []
    registered = {row["instrument"] for row in registry}
    screener_identities = {}
    for reference, matches in us_screeners:
        for candidate in matches:
            identity = candidate["identity"]
            instrument = identity["instrument"]
            if screener_identities.setdefault(instrument, identity) != identity:
                unresolved.append({"exchange": candidate["exchange"], "symbol": candidate["symbol"],
                                   "origin": "contender", "screener_run": reference,
                                   "reason": "Selected screener runs disagree on listing identity"})
                continue
            if instrument not in registered:
                registry.append(identity)
                registered.add(instrument)
            verified_candidates.append((reference, candidate))

    # Parse the saved jobs before resolution: the recovery set must include Swing
    # candidates, even when every rule-based screener returned zero matches.
    swing_sources = []
    for run, job in jobs:
        if any((i.stage, i.market) != ("swing", market) for i in (analysis_run_identity(run), analysis_run_identity(job))) or not job.response or job.status not in ("partial", "completed"):
            raise HTTPException(422, f"Job {job.id} is not a usable selected Swing source")
        source = normalize_output(job.response, "swing")
        if not source.rows:
            raise HTTPException(422, f"Swing job {job.id} has no readable recommendations")
        swing_sources.append((run, job, source))

    identity_sources, prior_receipts, replay_receipts = {}, {}, {}
    if not india:
        from .us_merge_identity import normalized_key

        held = {us_holding_key(holding) for holding in holdings}
        requested = set(held)
        requested.update(normalized_key(dict(obs.source_values).get("exchange_symbol"),
                                        dict(obs.source_values).get("stock_symbol"))
                         for _, _, source in swing_sources for obs in source.rows)
        if frozen_only:
            from .us_merge_identity import admit_verified_inputs

            identity_sources = admit_verified_inputs(registry, requested, us_identity_roster,
                                                     "Frozen same-run verified roster")
            # Only the owner-scoped, analysis-only saved-source replay enables
            # this identity-only corroboration. Never admit new candidates,
            # override known identities, or refresh providers from this path.
            missing_held = {key for key in held if resolve_listing(key, registry)[1].startswith("unresolved:")}
            if allow_retrospective_identity and missing_held and workflow.completed_at:
                from .us_official_identity import pre_run_identity_rows, retrospective_identity_rows

                now, completed_at = datetime.now(timezone.utc), utc(workflow.completed_at)
                prior_rows = await pre_run_identity_rows(now, utc(snap.captured_at), completed_at,
                                                         {symbol for _, symbol in missing_held})
                prior_sources = admit_verified_inputs(registry, missing_held, prior_rows,
                                                      "Official identity cache observed before Stage 1 capture")
                identity_sources.update(prior_sources)
                prior_receipts = {row["identity"]["instrument"]: row["identity_proof"]
                                  for row in prior_rows if row["identity"]["instrument"] in prior_sources}
                missing_held = {key for key in missing_held if resolve_listing(key, registry)[1].startswith("unresolved:")}
                replay_rows = await retrospective_identity_rows(now, completed_at, {symbol for _, symbol in missing_held})
                replay_sources = admit_verified_inputs(registry, missing_held, replay_rows,
                    "Retrospective official cached identity (not original-run proof)")
                identity_sources.update(replay_sources)
                replay_receipts = {row["identity"]["instrument"]: row["identity_proof"]
                    for row in replay_rows if row["identity"]["instrument"] in replay_sources}
        else:
            identity_sources = await add_us_input_directory(owner, requested, registry, datetime.now(timezone.utc),
                                                           frozen_roster=us_identity_roster, holding_priority=held)

    def listing(venue, ticker, name, origin, *, job_id=None, screener_run=None):
        venue, ticker = str(venue or "").strip().upper(), str(ticker or "").strip().upper()
        identity = f"{venue}:{ticker}"
        if not india:
            (venue, ticker), identity, _ = resolve_listing((venue, ticker), registry)
        valid = (venue in {"NSE", "BSE"} if india else not identity.startswith("unresolved:"))
        if not valid or not re.fullmatch(r"[A-Z0-9&_.-]{1,64}", ticker):
            unresolved.append({"exchange": venue, "symbol": ticker, "origin": origin,
                               "reason": "Listing identity requires verification",
                               **({"job_id": job_id} if job_id else {}),
                               **({"screener_run": screener_run} if screener_run else {})})
            return None
        key = f"{venue}:{ticker}"
        row = listings.setdefault(key, {"listing": key, "identity": identity, "exchange": venue, "symbol": ticker,
            "name": name or ticker, "origin": "contender", "units": 0, "settled": 0, "average_cost": None,
            "price": None, "value": 0, "weight": 0, "sector": None, "sources": []})
        if key in identity_sources:
            row["listing_identity_source"] = identity_sources[key]
        return row
    for holding in holdings:
        if india:
            venue, symbol = holding.get("exchange"), (holding.get("tradingsymbol") or "").split(":")[-1]
        else:
            venue, symbol = us_holding_key(holding)
        row = listing(venue, symbol, holding.get("company_name") or holding.get("name"), "holding")
        if not row:
            continue
        isin = holding.get("isin") if india else None
        if isinstance(isin,str) and re.fullmatch(r"IN[A-Z0-9]{10}",isin):
            row["isin"] = isin
        if row["origin"] == "holding":
            raise HTTPException(422, f"Ambiguous duplicate holding {row['listing']}")
        settled = finite(holding.get("quantity"))
        t1 = finite(holding.get("t1_quantity", 0)) if india else 0
        units = None if settled is None or t1 is None else settled + t1
        price = finite(holding.get("last_price" if india else "market_price"))
        value = units * price if india and units is not None and price is not None else finite(holding.get("current_value"))
        row.update(origin="holding", units=units, settled=settled, price=price, value=None if research_only else value, sector=holding.get("sector"),
                   average_cost=finite(holding.get("average_price")), weight=None if research_only else holding.get("portfolio_weight_percent"))
    total = sum(row["value"] or 0 for row in listings.values())
    if india:
        for row in listings.values():
            row["weight"] = 100 * row["value"] / total if total and row["value"] is not None else None
    for run, job, source in swing_sources:
        blocks = {block.index:block for block in source.blocks}
        for observation in source.rows:
            raw = dict(observation.source_values)
            block = blocks[observation.source.fragment]
            original = dict(zip(block.headers, block.rows[observation.source.row-1]))
            row = listing(raw.get("exchange_symbol"), raw.get("stock_symbol"), raw.get("stock_name"), "swing", job_id=job.id)
            if not row:
                if not india:
                    unresolved[-1].update(run_id=run.id, name=raw.get("stock_name"),
                                          original_headers=list(block.headers), original_row=original)
                continue
            if row["origin"] == "holding":
                row["origin"] = "both"
            if job.id not in row["sources"]:
                row["sources"].append(job.id)
            evidence.append({"original_headers":list(block.headers),"original_row":original,"listing": row["listing"], "run_id": run.id, "job_id": job.id, "model": job.model,
                             "source_time": utc(job.updated_at).isoformat(), "row": {k: str(v) if v is not None else None for k,v in raw.items()}})
    for reference, match in verified_candidates:
        row = listing(match["exchange"], match["symbol"], match["name"], reference.split(":", 1)[0], screener_run=reference)
        if row:
            if row["origin"] == "holding":
                row["origin"] = "both"
            references = row.setdefault("screener_runs", [])
            if reference not in references:
                references.append(reference)
            if "csv" in match:
                from .csv_evidence import attach

                attach(row, reference, match)
    aliases = {}
    if india and not frozen_only:
        from .rebalance_identity import publication_aliases

        active_inputs = getattr(body, "include_run_parameters", False) or getattr(body, "workflow_screen_batch", False)
        aliases = await publication_aliases(listings, evidence, unresolved=unresolved if active_inputs else None)
    # A ticker-only US position with an unresolved share class cannot establish zero units for a contender.
    for row in listings.values():
        if row["origin"] == "contender" and any(h["origin"] == "holding" and h["symbol"] == row["symbol"] for h in unresolved):
            row.update(units=None, settled=None, weight=None, value=None)
    for row in listings.values():
        row.update(currency="INR" if india else "USD", position_status="unknown" if row["units"] is None else "held" if row["units"] else "absent")
    if source_only:
        # Unknown is not a zero position or a portfolio of zero holdings.
        for row in listings.values():
            row.update(units=None, settled=None, average_cost=None, price=None,
                       value=None, weight=None, position_status="unknown")
    if not india:
        from .us_merge_identity import reconciliation

        identity_coverage = reconciliation(snap.holdings_count, listings.values(), unresolved) if snap is not None else {
            "status": "blocked", "holdings_expected": None, "holdings_resolved": 0,
            "holdings_unresolved": None, "unresolved_candidate_listings": len(unresolved),
            "blocker": "Stage 1 holdings unavailable; candidate research only"}
    captured = utc(snap.captured_at) if snap is not None else None
    cash = None
    if not frozen_only and not research_only and not any(row["origin"] == "holding" for row in unresolved):
        if india:
            from app.domains.zerodha.cash_evidence import read_equity_delivery_receipt

            cash = await read_equity_delivery_receipt(db, owner, snap.id, captured, datetime.now(timezone.utc))
        else:
            from app.domains.indmoney_us.cash_evidence import read_verified_cash

            cash = await read_verified_cash(owner, snap, captured)
    return {"version": 1, **({"listing_aliases": aliases} if aliases else {}), "owner_id":owner,"research_horizon_weeks": [2,12], "portfolio": workflow.portfolio, "sequence": workflow.sequence, "market": market,
            "currency": "INR" if india else "USD", "as_of": datetime.now(timezone.utc).isoformat(),
            "verified_listings":corrections, "snapshot_id": snap.id if snap is not None else None, "snapshot_at": captured.isoformat() if captured else None, "swing_job_ids": selected,
            **({"holdings_reconciliation": "unavailable", "analysis_only": True} if source_only else {}),
            **({"snapshot_selection": "latest"} if latest else {}),
            **({"identity_coverage": identity_coverage} if not india else {}),
            **({"pre_run_identity": {"snapshot_at": captured.isoformat(),
                "mode": "analysis-only; separately dated official identity evidence",
                "receipts": prior_receipts}} if prior_receipts else {}),
            **({"retrospective_identity": {"original_completed_at": utc(workflow.completed_at).isoformat(),
                "mode": "analysis-only; current identity corroboration, not historical proof",
                "receipts": replay_receipts}} if replay_receipts else {}),
            **({"holdings_reconciliation": "valuation_only_partial", "holdings_warnings": list(snap.parse_warnings)} if research_only else {}),
            "funds": {"type": "available_margin" if india else "wallet_balance", "value": None if snap is None else snap.available_margin if india else None if research_only else snap.wallet_balance,
                      "captured_at": captured.isoformat() if captured else None},
            **({"spendable_cash": cash} if cash else {}),
            "stocks": sorted(listings.values(), key=lambda row: row["listing"]), "evidence": evidence, "unresolved": unresolved}


