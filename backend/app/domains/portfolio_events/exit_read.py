"""Read-only current saved holdings coverage; never refresh a provider or order."""
import json

from sqlalchemy import select

from app.domains.indmoney_us.alpaca_quotes import read_verified_listings
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from app.domains.scorecards import market_archive, storage
from app.domains.runs.final_us_positions import utc

from .exit_projection import project_exit_coverage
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


async def add_current_shadow(db, owner, market, snapshot, projection):
    """Only publish shadow scorecard provenance matching the exact current capture."""
    portfolio = "india" if market == "india" else "indmoney_us"
    documents = (await db.scalars(select(Stage).join(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, storage.of_kind("revision"),
        Stage.summary_json["manifest"]["snapshot_id"].as_integer() == snapshot.id,
    ).order_by(Stage.id.desc()).limit(10))).all()
    for document in documents:
        manifest = (document.summary_json or {}).get("manifest", {})
        if (manifest.get("owner_id") != owner or manifest.get("market") != market
                or market_archive.timestamp(manifest.get("snapshot_at")) != utc(snapshot.captured_at)):
            continue
        from app.domains.scorecards.og_advice_sources import manifest_identity

        stocks = {}
        for stock in manifest.get("stocks", []):
            if stock.get("origin") in ("holding", "both"):
                key = (stock["listing"], manifest_identity(stock, market))
                if key in stocks:
                    stocks[key] = None
                else:
                    stocks[key] = stock.get("protective_setup_proposals")
        for row in projection["rows"]:
            proposal = stocks.get((row["listing"], row["identity"])) if row["identity"] else None
            if proposal:
                row["shadow_proposals"] = {**proposal, "input_revision": document.id}
        # Never replace a newer exact capture revision with older shadow output.
        break
    return projection


async def current_exit_coverage(db, owner, market):
    model = CAPTURE_MODELS[market]
    snapshot = await db.scalar(select(model).where(model.user_id == owner)
                               .order_by(model.captured_at.desc(), model.id.desc()).limit(1))
    if snapshot is None:
        return project_exit_coverage(market=market, capture_key=None, captured_at=None,
                                     holdings=[], gaps=[], expected=0, records=[], capture_valid=False)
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
    return await add_current_shadow(db, owner, market, snapshot, projection) if valid else projection
