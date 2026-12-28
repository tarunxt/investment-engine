"""Read-only current saved holdings coverage; never refresh a provider or order."""
import asyncio
import json
import logging

from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy import select

from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from app.domains.scorecards import market_archive, storage
from app.domains.runs.final_us_positions import utc

from .exit_projection import project_exit_coverage
from .protective_read import add_technical_runtime
from .technical_reference_read import add_technical_references
from .risk_evidence import snapshot_holdings_with_gaps
from .risk_models import PortfolioRiskSnapshot
from .risk_service import CAPTURE_MODELS, capture_key, valid_capture
from .protective_research import VERSION as RESEARCH_VERSION, TICK_MAX_AGE, research_grid

log = logging.getLogger(__name__)


async def saved_us_registry(db, owner, snapshot, records):
    """Reuse exact-snapshot stored identity evidence, not a live directory call.

    Conflicting mappings remain multiple candidates and therefore fail the
    existing resolver's uniqueness check. No contender can establish ownership.
    """
    registry = read_verified_listings(owner)["listings"]
    candidates = [row for record in records for row in record.payload.get("holdings", [])]
    # The Stage 2 manifest can close directory gaps without another paid or
    # external request, but only when bound to this exact broker capture.
    documents = (await db.scalars(select(Stage).join(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == "indmoney_us", storage.of_kind("revision"),
        Stage.summary_json["manifest"]["snapshot_id"].as_integer() == snapshot.id,
    ).order_by(Stage.id.desc()).limit(10))).all()
    for document in documents:
        manifest = (document.summary_json or {}).get("manifest", {})
        if (manifest.get("owner_id") != owner or manifest.get("market") != "us"
                or market_archive.timestamp(manifest.get("snapshot_at")) != utc(snapshot.captured_at)):
            continue
        candidates.extend(row for row in manifest.get("stocks", [])
                          if row.get("origin") in ("holding", "both"))
    for row in candidates:
        listing, identity = row.get("listing"), row.get("identity")
        if not market_archive.identity_matches("us", listing, identity) or not identity.startswith("us:"):
            continue
        security, mic, share_class = json.loads(identity[3:])
        entry = {"instrument": listing, "symbol": listing.split(":", 1)[1],
                 "security_id": security, "listing_mic": mic, "share_class": share_class}
        if not any(all(existing.get(key) == value for key, value in entry.items()) for existing in registry):
            registry.append(entry)
    return registry


async def matching_current_manifest(db, owner, market, snapshot):
    portfolio = "india" if market == "india" else "indmoney_us"
    documents = (await db.scalars(select(Stage).join(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, storage.of_kind("revision"),
        Stage.summary_json["manifest"]["snapshot_id"].as_integer() == snapshot.id,
    ).order_by(Stage.id.desc()).limit(10))).all()
    for document in documents:
        manifest = (document.summary_json or {}).get("manifest", {})
        if (manifest.get("owner_id") == owner and manifest.get("market") == market
                and market_archive.timestamp(manifest.get("snapshot_at")) == utc(snapshot.captured_at)):
            return document, manifest
    return None, None


async def add_current_shadow(db, owner, market, snapshot, projection, *, include_reference_candidates=False):
    """Only publish shadow scorecard provenance matching the exact current capture."""
    document, manifest = await matching_current_manifest(db, owner, market, snapshot)
    if not document:
        return projection
    from app.domains.scorecards.og_advice_sources import manifest_identity

    projection["shadow_input_revision"] = document.id
    published = None
    inline_published = any(stock.get("protective_setup_proposals") for stock in manifest.get("stocks", []))
    if not inline_published:
        from app.domains.portfolio_events.protective_setups import VERSION

        receipt = await storage.by_key(db, "protective_shadow", VERSION,
                                       workflow_id=document.workflow_id, revision_id=document.id)
        published = receipt if receipt else None
        if published:
            manifest = {**manifest, "stocks": published.data["stocks"]}
    stocks = {}
    for stock in manifest.get("stocks", []):
        if stock.get("origin") in ("holding", "both"):
            key = (stock["listing"], manifest_identity(stock, market))
            if key in stocks:
                stocks[key] = None
            else:
                stocks[key] = stock.get("protective_setup_proposals")
    # Published input shadows never imply verified evidence for a different venue,
    # or for a holding absent from the saved input. Project explicit unverified
    # card gaps rather than mutate the original immutable receipt.
    if not (inline_published or published):
        return projection
    from .protective_setups import CARDS, VERSION, missing
    exact, gaps = 0, 0
    for row in projection["rows"]:
        key = (row["listing"], row["identity"])
        proposal = stocks.get(key) if row["identity"] else None
        if proposal:
            exact += 1
            row["shadow_proposals"] = {**proposal, "input_revision": document.id,
                                       "receipt_id": published.id if published else document.id}
            if include_reference_candidates:
                row["saved_reference_candidates"] = [row["shadow_proposals"]]
            continue
        gaps += 1
        alternatives = sorted({listing for listing, identity in stocks
                               if row["identity"] and identity == row["identity"] and listing != row["listing"]})
        reason = ("Exact held listing/identity has no unique shadow evidence in the saved input. "
                  "No other venue or listing's prices have been inherited.")
        if alternatives:
            reason += " Same security identifier in other input listing(s): " + ", ".join(alternatives) + "."
        proposals = {card: missing(card, row["listing"], row["identity"], reason) for card in CARDS}
        for card in proposals.values():
            card.update(market=market, currency="INR" if market == "india" else "USD",
                        holding_status="Held", input_cutoff=manifest.get("as_of"))
        row["shadow_proposals"] = {
            "policy": VERSION, "review_only": True, "status": "Evidence Pending",
            "active_level": None, "initial_level": None, "previous_level": None,
            "input_revision": document.id, "receipt_id": None,
            "source_receipt_id": published.id if published else document.id,
            "projection_only": True, "reason": reason, "proposals": proposals,
        }
    projection["shadow_coverage"] = {"exact_matches": exact, "evidence_gaps": gaps,
                                     "total_rows": len(projection["rows"])}
    research = await storage.by_key(db, "protective_shadow", RESEARCH_VERSION,
                                    workflow_id=document.workflow_id, revision_id=document.id)
    if research and research.data.get("capture_key") == projection["capture_key"]:
        rows = research.data.get("rows", [])
        for row in projection["rows"]:
            matches = [item for item in rows if (item["listing"], item["identity"], item["units"])
                       == (row["listing"], row["identity"], row["units"])]
            if len(matches) == 1 and row.get("shadow_proposals"):
                row["shadow_proposals"] = {**row["shadow_proposals"], "proposals": matches[0]["proposals"],
                                           "research_receipt_id": research.id}
                if include_reference_candidates:
                    row.setdefault("saved_reference_candidates", []).append(row["shadow_proposals"])
        projection["shadow_research"] = {"receipt_id": research.id, **research.data["coverage"]}
    from app.domains.scorecards.protective_recovery import latest
    recovered = await latest(db, document.workflow_id, document.id)
    if recovered and (recovered.data.get("snapshot_id"), recovered.data.get("snapshot_at")) == (
            manifest.get("snapshot_id"), manifest.get("snapshot_at")):
        exact = {(stock["listing"], manifest_identity(stock, market)): stock
                 for stock in recovered.data["stocks"] if stock.get("origin") in ("holding", "both")}
        matched = 0
        for row in projection["rows"]:
            stock = exact.get((row["listing"], row["identity"]))
            if stock and row.get("shadow_proposals"):
                row["shadow_proposals"] = {**row["shadow_proposals"],
                    "proposals": stock["protective_setup_proposals"]["proposals"],
                    "research_receipt_id": recovered.id}
                if include_reference_candidates:
                    row.setdefault("saved_reference_candidates", []).append(row["shadow_proposals"])
                matched += 1
        projection["shadow_history_research"] = {"receipt_id": recovered.id, "matched_holdings": matched,
            "observed_at": recovered.data["observed_at"], "input_cutoff": recovered.data["input_cutoff"],
            "coverage": recovered.data["coverage"], "review_only": True}
    return projection


async def saved_roster(db, owner, market, snapshot):
    key = capture_key(snapshot, market)
    records = (await db.scalars(select(PortfolioRiskSnapshot).where(
        PortfolioRiskSnapshot.user_id == owner, PortfolioRiskSnapshot.market == market,
        PortfolioRiskSnapshot.capture_key == key, PortfolioRiskSnapshot.captured_at == snapshot.captured_at,
    ).order_by(PortfolioRiskSnapshot.cutoff.desc(), PortfolioRiskSnapshot.version).limit(10))).all()
    directory = await saved_us_registry(db, owner, snapshot, records) if market == "us" else None
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, market, directory)
    return holdings, gaps, records


async def build_research(db, owner, market, snapshot, document, manifest):
    """Separate receipt, exact saved roster, bounded archive-only tick lookup."""
    from .protective_setups import CARDS, missing
    existing = await storage.by_key(db, "protective_shadow", RESEARCH_VERSION,
                                     workflow_id=document.workflow_id, revision_id=document.id)
    if existing:
        return existing, True
    holdings, gaps, records = await saved_roster(db, owner, market, snapshot)
    projection = project_exit_coverage(market=market, capture_key=capture_key(snapshot, market),
        captured_at=snapshot.captured_at, holdings=holdings, gaps=gaps,
        expected=snapshot.holdings_count, records=records, capture_valid=True)
    projection = await add_current_shadow(db, owner, market, snapshot, projection)
    cutoff = manifest.get("as_of")
    master = {}
    if market == "india" and market_archive.timestamp(cutoff):
        try:
            async with db.begin_nested():
                async with asyncio.timeout(3):
                    master = await market_archive.read_india_identities(
                        db, {row["listing"] for row in projection["rows"] if row["identity"]},
                        cutoff, int(TICK_MAX_AGE.total_seconds()))
        except (SQLAlchemyError, TimeoutError, OSError, ValueError, TypeError, KeyError):
            log.warning("Protective research tick archive unavailable", exc_info=True)
    # Only recover exact held listings missing from the original input. This
    # is a current saved-baseline hypothesis, not a reconstruction of entry.
    from app.domains.scorecards.protective_shadow import freeze_shadow
    recovered = {}
    missing_stocks = [{"listing": row["listing"], "isin" if market == "india" else "identity": row["identity"]}
                      for row in projection["rows"] if row["identity"]
                      and (row.get("shadow_proposals") or {}).get("projection_only")]
    if missing_stocks:
        for stock in await freeze_shadow(db, {**manifest, "stocks": missing_stocks}):
            recovered[stock["listing"]] = stock["protective_setup_proposals"]["proposals"]
    rows = []
    for row in projection["rows"]:
        original = recovered.get(row["listing"]) or (row.get("shadow_proposals") or {}).get("proposals", {})
        proposals = {}
        for card in CARDS:
            proposal = original.get(card) or missing(card, row["listing"], row["identity"],
                                                     "No exact saved scorecard setup.")
            research = research_grid(proposal, market=market, listing=row["listing"], identity=row["identity"],
                                     cutoff=cutoff, master=master.get(row["listing"]),
                                     master_source=market_archive.INDIA_MASTER if market == "india" else None)
            proposals[card] = {**proposal, "research": research,
                               **({"research_baseline": "Exact held-listing archive recovery at saved cutoff; not entry thesis."}
                                  if row["listing"] in recovered else {})}
        rows.append({"listing": row["listing"], "identity": row["identity"], "units": row["units"],
                     "proposals": proposals})
    coverage = {"total_rows": len(rows), "expected_holdings": projection["expected_holdings"],
                "reconciled_holdings": projection["reconciled_holdings"],
                "rounded_holdings": sum(any(card["research"]["status"] == "Shadow scenarios"
                                            for card in row["proposals"].values()) for row in rows),
                "arithmetic_holdings": sum(any(card["research"]["scenarios"]
                                                for card in row["proposals"].values()) for row in rows)}
    receipt = await storage.append(db, document.workflow_id, "protective_shadow", RESEARCH_VERSION,
        {"capture_key": projection["capture_key"], "review_only": True, "rows": rows,
         "coverage": coverage, "input_cutoff": cutoff}, revision_id=document.id)
    return receipt, False


async def build_current_shadow(db, owner, market):
    """Explicit zero-provider-call baseline for an existing immutable input.

    The saved revision is never rewritten. Lock the owning workflow to make
    simultaneous requests idempotent and leave a separate audit receipt.
    """
    from fastapi import HTTPException
    from app.domains.portfolio_events.protective_setups import VERSION
    from app.domains.scorecards.protective_shadow import freeze_shadow

    model = CAPTURE_MODELS[market]
    snapshot = await db.scalar(select(model).where(model.user_id == owner)
                               .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if snapshot is None or not valid_capture(snapshot, market):
        raise HTTPException(409, "A valid current saved holdings capture is required.")
    document, manifest = await matching_current_manifest(db, owner, market, snapshot)
    if document is None:
        raise HTTPException(409, "No immutable input revision matches the exact current holdings capture.")
    parent = await db.scalar(select(Workflow).where(Workflow.id == document.workflow_id,
                                                  Workflow.user_id == owner).with_for_update())
    if parent is None:
        raise HTTPException(404, "Owned workflow unavailable.")
    base_id = document.id
    if not any(stock.get("protective_setup_proposals") for stock in manifest.get("stocks", [])):
        base = await storage.by_key(db, "protective_shadow", VERSION,
                                    workflow_id=parent.id, revision_id=document.id)
        if not base:
            stocks = await freeze_shadow(db, manifest)
            base = await storage.append(db, parent.id, "protective_shadow", VERSION,
                                 {"stocks": stocks, "review_only": True}, revision_id=document.id)
        base_id = base.id
    receipt, reused = await build_research(db, owner, market, snapshot, document, manifest)
    if not reused:
        await db.commit()
    return {"receipt_id": base_id, "research_receipt_id": receipt.id,
            "revision_id": document.id, "reused": reused}


async def current_exit_coverage(db, owner, market, *, technical_references=False):
    from .native_threat_read import add_native_assessment

    model = CAPTURE_MODELS[market]
    snapshot = await db.scalar(select(model).where(model.user_id == owner)
                               .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if snapshot is None:
        projection = project_exit_coverage(market=market, capture_key=None, captured_at=None,
                                     holdings=[], gaps=[], expected=0, records=[], capture_valid=False)
        projection = await add_technical_runtime(db, owner=owner, market=market, projection=projection)
        return await add_native_assessment(db, owner, market, None, projection)
    key = capture_key(snapshot, market)
    valid = valid_capture(snapshot, market)
    holdings, gaps, records = await saved_roster(db, owner, market, snapshot) if valid else ([], [], [])
    projection = project_exit_coverage(market=market, capture_key=key, captured_at=snapshot.captured_at,
                                       holdings=holdings, gaps=gaps, expected=snapshot.holdings_count,
                                       records=records, capture_valid=valid)
    if valid:
        projection = await add_current_shadow(db, owner, market, snapshot, projection,
                                              include_reference_candidates=technical_references)
    projection = await add_technical_runtime(db, owner=owner, market=market, projection=projection)
    projection = await add_native_assessment(db, owner, market, snapshot, projection)
    # An async driver cancellation during optional archive enrichment can
    # invalidate the transaction even when the nested read handles the timeout.
    # Finish the required database reads first and keep the completed projection.
    if technical_references:
        projection = await add_technical_references(db, market, projection)
    return projection
