"""Append-only, exact-input protection research; never rescore or activate."""
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import select

from app.domains.portfolio_events.protective_research import TICK_MAX_AGE, research_grid
from app.domains.portfolio_events.protective_setups import CARDS
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from . import market_archive, storage
from .og_advice_sources import manifest_identity
from .protective_shadow import freeze_shadow

VERSION = "protective-history-recovery-v1"


async def capture_witnesses(db, revision):
    from .protective_history_us import CAPTURE_POLICY
    documents = (await db.scalars(select(Stage).where(
        Stage.workflow_id == revision.row.workflow_id, storage.of_kind("protective_shadow",revision.id),
        Stage.summary_json["policy"].as_string() == CAPTURE_POLICY,
    ).order_by(Stage.id.desc()).limit(8))).all()
    return [witness for row in documents if row.summary_json.get("input_digest") == revision.digest
            for witness in row.summary_json.get("witnesses", [])]


async def retain_capture_witnesses(db, revision, witnesses):
    from .protective_history_us import CAPTURE_POLICY
    if not witnesses:
        return None
    key = CAPTURE_POLICY+":"+market_archive.version([revision.digest,witnesses])
    existing = await storage.by_key(db,"protective_shadow",key,
                                    workflow_id=revision.row.workflow_id,revision_id=revision.id)
    return existing or await storage.append(db,revision.row.workflow_id,"protective_shadow",key,
        {"policy":CAPTURE_POLICY,"input_digest":revision.digest,"witnesses":witnesses,"review_only":True},
        revision_id=revision.id)


async def latest(db, workflow_id, revision_id):
    row = await db.scalar(select(Stage).where(
        Stage.workflow_id == workflow_id, storage.of_kind("protective_shadow", revision_id),
        Stage.summary_json["policy"].as_string() == VERSION,
    ).order_by(Stage.id.desc()).limit(1))
    return storage.Document(row) if row else None


def coverage(stocks):
    result = {}
    for card in CARDS:
        rows = [stock["protective_setup_proposals"]["proposals"][card] for stock in stocks]
        total = Counter(row["status"] for row in rows)
        held = Counter(row["status"] for row in rows if row["holding_status"] == "Held")
        result[card] = {"total": len(rows), "held": sum(held.values()), "contenders": len(rows)-sum(held.values()),
                        "statuses": dict(total), "held_statuses": dict(held),
                        "contender_statuses": dict(total-held)}
    return result


async def recover(db, *, owner, portfolio, revision_id, known_at=None):
    """Explicit operator operation over saved archives. No external dispatch.

    New normalized source versions are appended separately by the bounded
    exchange recovery service. Receipts deduplicate by complete result digest,
    retaining original attempts, manifest and input cutoff without updates.
    """
    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id)
    if not revision:
        raise ValueError("Owned immutable input revision unavailable")
    manifest = revision.manifest
    expected_market = "india" if portfolio == "india" else "us"
    if manifest.get("market") != expected_market or manifest.get("owner_id") != owner:
        raise ValueError("Owned market and input revision mismatch")
    stocks = manifest.get("stocks", [])
    roster = [(row["listing"], manifest_identity(row, expected_market)) for row in stocks]
    if not roster or len({key for key, _ in roster}) != len(roster):
        raise ValueError("Unique complete frozen listing roster required")
    at = market_archive.timestamp(known_at or datetime.now(timezone.utc))
    cutoff = market_archive.timestamp(manifest.get("as_of"))
    if not at or not cutoff or at < cutoff:
        raise ValueError("Aware research boundary must follow original input cutoff")
    # Prioritize held rows while retaining every candidate and the frozen order.
    ordered = sorted(stocks, key=lambda row: row.get("origin") not in ("holding", "both"))
    witnesses = await capture_witnesses(db,revision) if expected_market == "us" else []
    derived = await freeze_shadow(db, {**manifest, "stocks": ordered}, known_at=at, us_witnesses=witnesses)
    masters = (await market_archive.read_india_identities(db, set(dict(roster)), at,
                  int(TICK_MAX_AGE.total_seconds())) if expected_market == "india" else {})
    for stock in derived:
        listing = stock["listing"]
        for proposal in stock["protective_setup_proposals"]["proposals"].values():
            proposal["research_baseline"] = ("Recovered at the saved input cutoff; later receipts are research-only. "
                                             "Original scorecard and entry thesis are unchanged.")
            proposal["research"] = research_grid(proposal, market=expected_market, listing=listing,
                identity=manifest_identity(stock, expected_market), cutoff=at.isoformat(),
                master=masters.get(listing), master_source=market_archive.INDIA_MASTER)
    by_listing = {stock["listing"]: stock for stock in derived}
    frozen = [{key: row[key] for key in ("listing", "isin", "identity", "origin", "name", "protective_setup_proposals")
               if key in row} for listing, _ in roster for row in [by_listing[listing]]]
    attempts = (await db.scalars(select(Stage).where(Stage.workflow_id == revision.row.workflow_id,
        storage.of_kind("attempt", revision_id), Stage.summary_json["card"].as_string().in_(CARDS)))).all()
    baseline = {str(row.id): market_archive.version(row.summary_json) for row in attempts}
    payload = {"policy": VERSION, "review_only": True, "activation_eligible": False,
               "market": expected_market, "input_revision": revision.id, "input_digest": revision.digest,
               "input_cutoff": manifest["as_of"], "snapshot_id": manifest.get("snapshot_id"),
               "snapshot_at": manifest.get("snapshot_at"), "source_attempt_digests": baseline,
               "stocks": frozen, "coverage": coverage(frozen)}
    # Observation time itself must not generate duplicate receipts when all
    # underlying evidence and computed research are identical.
    signature_rows = [{**row, "protective_setup_proposals": {**row["protective_setup_proposals"],
        "proposals": {card: {key: value for key, value in proposal.items()
                             if key not in ("observation_cutoff", "history_diagnostic")}
                      for card, proposal in row["protective_setup_proposals"]["proposals"].items()}}}
                      for row in frozen]
    identity = VERSION + ":" + market_archive.version([revision.digest, signature_rows, baseline])
    parent = await db.scalar(select(Workflow).where(Workflow.id == revision.row.workflow_id,
                                                   Workflow.user_id == owner).with_for_update())
    if not parent:
        raise ValueError("Owned workflow unavailable")
    existing = await storage.by_key(db, "protective_shadow", identity,
                                    workflow_id=parent.id, revision_id=revision.id)
    if existing:
        return existing, True
    receipt = await storage.append(db, parent.id, "protective_shadow", identity,
                                   {**payload, "observed_at": at.isoformat()}, revision_id=revision.id)
    return receipt, False


def card_result(receipt, card):
    rows = [stock["protective_setup_proposals"]["proposals"][card] for stock in receipt.data["stocks"]]
    return {"receipt_id": receipt.id, "policy": VERSION, "review_only": True,
            "input_revision": receipt.data["input_revision"], "input_cutoff": receipt.data["input_cutoff"],
            "observed_at": receipt.data["observed_at"], "rows": rows,
            "coverage": receipt.data["coverage"][card]}
