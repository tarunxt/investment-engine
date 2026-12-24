"""Read-only current saved holdings coverage; never refresh a provider or order."""
import json

from sqlalchemy import select

from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from app.domains.scorecards import market_archive, storage
from app.domains.runs.final_us_positions import utc

from .exit_projection import project_exit_coverage
from .protective_read import add_technical_runtime
from .risk_evidence import snapshot_holdings_with_gaps
from .risk_models import PortfolioRiskSnapshot
from .risk_service import CAPTURE_MODELS, capture_key, valid_capture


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


async def add_current_shadow(db, owner, market, snapshot, projection):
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
    return projection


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
    if any(stock.get("protective_setup_proposals") for stock in manifest.get("stocks", [])):
        return {"receipt_id": document.id, "revision_id": document.id, "reused": True}
    receipt = await storage.by_key(db, "protective_shadow", VERSION,
                                   workflow_id=parent.id, revision_id=document.id)
    if receipt:
        return {"receipt_id": receipt.id, "revision_id": document.id, "reused": True}
    stocks = await freeze_shadow(db, manifest)
    receipt = await storage.append(db, parent.id, "protective_shadow", VERSION,
                                   {"stocks": stocks, "review_only": True}, revision_id=document.id)
    await db.commit()
    return {"receipt_id": receipt.id, "revision_id": document.id, "reused": False}


async def current_exit_coverage(db, owner, market):
    model = CAPTURE_MODELS[market]
    snapshot = await db.scalar(select(model).where(model.user_id == owner)
                               .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if snapshot is None:
        projection = project_exit_coverage(market=market, capture_key=None, captured_at=None,
                                     holdings=[], gaps=[], expected=0, records=[], capture_valid=False)
        return await add_technical_runtime(db, owner=owner, market=market, projection=projection)
    key = capture_key(snapshot, market)
    valid = valid_capture(snapshot, market)
    records = (await db.scalars(select(PortfolioRiskSnapshot).where(
        PortfolioRiskSnapshot.user_id == owner, PortfolioRiskSnapshot.market == market,
        PortfolioRiskSnapshot.capture_key == key, PortfolioRiskSnapshot.captured_at == snapshot.captured_at,
    ).order_by(PortfolioRiskSnapshot.cutoff.desc(), PortfolioRiskSnapshot.version).limit(10))).all() if valid else []
    directory = await saved_us_registry(db, owner, snapshot, records) if valid and market == "us" else None
    holdings, gaps = snapshot_holdings_with_gaps(snapshot, market, directory) if valid else ([], [])
    projection = project_exit_coverage(market=market, capture_key=key, captured_at=snapshot.captured_at,
                                       holdings=holdings, gaps=gaps, expected=snapshot.holdings_count,
                                       records=records, capture_valid=valid)
    if valid:
        projection = await add_current_shadow(db, owner, market, snapshot, projection)
    return await add_technical_runtime(db, owner=owner, market=market, projection=projection)
