from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.runs.workflow_final_history import saved_buy_context, workflow_final_history
from app.domains.scorecards.basket_screeners import row_labels
from app.domains.scorecards.storage import Stage, Workflow, of_kind
from app.domains.zerodha.audit import ZerodhaAuditLog

from .imports import MARKET_TIME
from .models import PortfolioTrade
from .schemas import PurchaseEvidence

BUY_ACTIONS = {"buy", "buy new", "add more"}
ORDER_RECEIPTS = {"place_protected_market_orders", "place_protected_market_buy_phase"}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def purchase_cutoff(trade: PortfolioTrade) -> datetime:
    if trade.executed_at is not None:
        return utc(trade.executed_at)
    # A date-only statement cannot establish which same-day scores preceded its fill.
    return datetime.combine(trade.trade_date, time.min, MARKET_TIME[trade.market]).astimezone(timezone.utc)


def _preceded_purchase(timestamp: datetime, trade: PortfolioTrade) -> bool:
    timestamp = utc(timestamp)
    # A broker order ID links the receipt even for a fill with only a trade date.
    if trade.executed_at is not None:
        # Kite often records the fill only to the second.
        return timestamp.replace(microsecond=0) <= purchase_cutoff(trade)
    return timestamp.astimezone(MARKET_TIME["india"]).date() <= trade.trade_date


def _finals(db: Session, user_id: int, ids: set[int]) -> dict:
    if not ids:
        return {}
    result = Stage.summary_json["result"]
    return {row.id: row for row in db.execute(
        select(Stage.id, Stage.workflow_id, Stage.created_at, Workflow.sequence,
               result["revision_id"].as_integer().label("revision_id"), result["rows"].label("rows"))
        .join(Workflow).where(
            Stage.id.in_(ids), of_kind("final"), Stage.status == "completed",
            Workflow.user_id == user_id, Workflow.portfolio == "india",
        )
    )}


def _final_listing(final, listing: str) -> tuple[dict, list[str]] | None:
    if final is None or not isinstance(final.rows, list):
        return None
    rows = [row for row in final.rows if isinstance(row, dict)]
    matched = [row for row in rows if row.get("listing") == listing] or [
        row for row in rows if isinstance(row.get("venue_listings"), list) and listing in row["venue_listings"]
    ]
    if len(matched) != 1:
        return None
    row = matched[0]
    venues = row.get("venue_listings")
    identities = [listing, row.get("listing"), *(venues if isinstance(venues, list) else [])]
    context = saved_buy_context(
        row, workflow_id=final.workflow_id, revision_id=final.revision_id, sequence=final.sequence,
        timestamp=utc(final.created_at),
    )
    score = row.get("final")
    context["purchase_workflow_final_id"] = final.id
    context["purchase_final_score"] = score if type(score) in (int, float) and 0 <= score <= 100 else None
    return context, list(dict.fromkeys(key for key in identities if isinstance(key, str) and ":" in key))


def _linked_workflow(context: dict | None) -> dict:
    if not context or "purchase_workflow_final_id" not in context:
        return {}
    return {"purchase_workflow_final_id": context["purchase_workflow_final_id"],
            "purchase_workflow_sequence": context["sequence"], "purchase_final_score": context["purchase_final_score"]}


def linked_buy_contexts(db: Session, user_id: int, trades: list[PortfolioTrade]) -> tuple[dict, dict]:
    buys = defaultdict(list)
    for trade in trades:
        if trade.market == "india" and trade.side == "BUY" and trade.broker_order_id:
            buys[(trade.trade_date, f"{trade.exchange}:{trade.symbol}", trade.broker_order_id)].append(trade)
    if not buys:
        return {}, {}

    receipts = defaultdict(list)
    first_date = min(key[0] for key in buys)
    first_at = datetime.combine(first_date, time.min, MARKET_TIME["india"]).astimezone(timezone.utc)
    for details, created_at in db.execute(select(ZerodhaAuditLog.details, ZerodhaAuditLog.created_at).where(
        ZerodhaAuditLog.user_id == user_id, ZerodhaAuditLog.action.in_(ORDER_RECEIPTS),
        ZerodhaAuditLog.created_at >= first_at,
        ZerodhaAuditLog.details["buy_history"]["orders"].as_string().is_not(None),
    )):
        day = utc(created_at).astimezone(MARKET_TIME["india"]).date()
        receipt = details.get("buy_history") if isinstance(details, dict) else None
        if not isinstance(receipt, dict):
            continue
        final_id = receipt.get("final_id")
        orders = receipt.get("orders")
        if not isinstance(orders, list):
            continue
        for order in orders:
            if not isinstance(order, dict) or not all(isinstance(order.get(field), str) for field in ("listing", "order_id")):
                continue
            key = (day, order.get("listing"), order.get("order_id"))
            if key in buys:
                receipts[key].append((final_id if type(final_id) is int else None, order.get("snapshot")))
    finals = _finals(db, user_id, {final_id for orders in receipts.values() for final_id, _ in orders if final_id})
    contexts = {}
    snapshots = {}
    for key, orders in receipts.items():
        final_id, stored = orders[0]
        if any(order != orders[0] for order in orders):
            continue
        matched = _final_listing(finals.get(final_id), key[1])
        try:
            snapshot = PurchaseEvidence.model_validate(stored) if stored is not None else None
        except ValidationError:
            snapshot = None
        for trade in buys[key]:
            context = matched[0] if matched and _preceded_purchase(matched[0]["at"], trade) else None
            if snapshot and snapshot.purchase_score_at and _preceded_purchase(snapshot.purchase_score_at, trade):
                snapshots[trade.trade_key] = {**snapshot.model_dump(), **_linked_workflow(context)}
            elif context:
                contexts[trade.trade_key] = context
    return contexts, snapshots


def buy_screener_evidence(db: Session, linked: dict | None, histories: list[dict], manifests: dict) -> dict:
    signals = [(context, "saved_buy_signal" if str(context.get("action") or "").strip().lower() in BUY_ACTIONS else "prior_screener")
               for row in sorted(histories, key=lambda item: (item["covered_at"], item["sequence"]), reverse=True)
               if (context := row.get("buy_context"))]
    candidates = ([(linked, "linked_order")] if linked else []) + sorted(signals, key=lambda item: item[1] == "prior_screener")
    for context, source in candidates:
        key = (context["workflow_id"], context["revision_id"])
        if key not in manifests:
            manifest = Stage.summary_json["manifest"]
            manifests[key] = db.execute(select(manifest["swing_job_ids"], manifest["screener_runs"]).where(
                Stage.workflow_id == key[0], Stage.id == key[1], of_kind("revision"),
            )).first() if key[1] else None
        jobs, refs = manifests[key] or ([], {})
        names = {
            ref.split(":", 1)[0]: receipt["name"]
            for ref, receipt in (refs.items() if isinstance(refs, dict) else ())
            if isinstance(receipt, dict) and isinstance(receipt.get("name"), str) and receipt["name"].strip()
        }
        job_ids = {job for job in jobs if type(job) is int} if isinstance(jobs, list) else set()
        labels = row_labels(context, job_ids, names)
        if labels:
            return {
                "buy_screeners": labels, "buy_signal_sequence": context["sequence"],
                "buy_signal_at": context["at"], "buy_screener_source": source,
            }
    return {}


def purchase_observations(db, user_id, portfolio, symbols, end, payload_cache=None):
    observations, truncated = workflow_final_history(
        db, user_id, symbols, end - timedelta(days=5), end, portfolio=portfolio,
        include_buy_context=True, payload_cache=payload_cache,
    )
    by_listing = defaultdict(list)
    if not truncated:
        for row in observations:
            by_listing[f'{row["exchange"]}:{row["symbol"]}'].append(row)
    return by_listing


def purchase_fields(db, identities, observations, linked, manifests):
    histories = [observations.get(key, []) for key in dict.fromkeys(identities)]
    scores = next(([row["score"] for row in history if row["score"] is not None]
                   for history in histories if any(row["score"] is not None for row in history)), [])
    return dict(purchase_score=sum(scores) / len(scores) if scores else None, purchase_score_count=len(scores),
                **_linked_workflow(linked),
                **buy_screener_evidence(db, linked, [row for history in histories for row in history], manifests))


def capture_order_buy_snapshots(db, user_id, final_id, listings, as_of):
    final = _finals(db, user_id, {final_id} if final_id else set()).get(final_id)
    if final is not None and utc(final.created_at) > as_of:
        final = None
    matched = {listing: _final_listing(final, listing) for listing in listings}
    identities = {listing: match[1] if match else [listing]
                  for listing, match in matched.items()}
    symbols = {key.split(":", 1)[1] for keys in identities.values() for key in keys}
    observations = purchase_observations(db, user_id, "india", symbols, as_of)
    manifests = {}
    return {
        listing: PurchaseEvidence(
            purchase_score_at=as_of,
            **purchase_fields(db, keys, observations,
                              matched[listing][0] if matched[listing] else None, manifests),
        ).model_dump(mode="json")
        for listing, keys in identities.items()
    }
