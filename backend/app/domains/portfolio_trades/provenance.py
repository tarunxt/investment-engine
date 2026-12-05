from collections import defaultdict
from datetime import datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.runs.workflow_final_history import saved_buy_context
from app.domains.scorecards.basket_screeners import row_labels
from app.domains.scorecards.storage import Stage, Workflow, of_kind
from app.domains.zerodha.audit import ZerodhaAuditLog

from .imports import MARKET_TIME
from .models import PortfolioTrade

BUY_ACTIONS = {"buy", "buy new", "add more"}
ORDER_RECEIPTS = {"place_protected_market_orders", "place_protected_market_buy_phase"}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def purchase_cutoff(trade: PortfolioTrade) -> datetime:
    if trade.executed_at is not None:
        return utc(trade.executed_at)
    # A date-only statement cannot establish which same-day scores preceded its fill.
    return datetime.combine(trade.trade_date, time.min, MARKET_TIME[trade.market]).astimezone(timezone.utc)


def linked_buy_contexts(db: Session, user_id: int, trades: list[PortfolioTrade]) -> dict[str, dict]:
    buys = defaultdict(list)
    for trade in trades:
        if trade.market == "india" and trade.side == "BUY" and trade.broker_order_id:
            buys[(trade.trade_date, f"{trade.exchange}:{trade.symbol}", trade.broker_order_id)].append(trade)
    if not buys:
        return {}

    receipts = defaultdict(set)
    first_date = min(key[0] for key in buys)
    first_at = datetime.combine(first_date, time.min, MARKET_TIME["india"]).astimezone(timezone.utc)
    for details, created_at in db.execute(select(ZerodhaAuditLog.details, ZerodhaAuditLog.created_at).where(
        ZerodhaAuditLog.user_id == user_id, ZerodhaAuditLog.action.in_(ORDER_RECEIPTS),
        ZerodhaAuditLog.created_at >= first_at,
        ZerodhaAuditLog.details["buy_history"]["final_id"].as_integer().is_not(None),
    )):
        day = utc(created_at).astimezone(MARKET_TIME["india"]).date()
        receipt = details.get("buy_history") if isinstance(details, dict) else None
        if not isinstance(receipt, dict):
            continue
        final_id = receipt.get("final_id")
        orders = receipt.get("orders")
        if type(final_id) is not int or not isinstance(orders, list):
            continue
        for order in orders:
            if not isinstance(order, dict) or not all(isinstance(order.get(field), str) for field in ("listing", "order_id")):
                continue
            key = (day, order.get("listing"), order.get("order_id"))
            if key in buys:
                receipts[key].add(final_id)
    pinned = {key: next(iter(ids)) for key, ids in receipts.items() if len(ids) == 1}

    result = Stage.summary_json["result"]
    finals = {row.id: row for row in db.execute(
        select(Stage.id, Stage.workflow_id, Stage.created_at, Workflow.sequence,
               result["revision_id"].as_integer().label("revision_id"), result["rows"].label("rows"))
        .join(Workflow).where(
            Stage.id.in_(set(pinned.values())), of_kind("final"), Stage.status == "completed",
            Workflow.user_id == user_id, Workflow.portfolio == "india",
        )
    )} if pinned else {}
    contexts = {}
    for key, final_id in pinned.items():
        final = finals.get(final_id)
        if final is None or not isinstance(final.rows, list):
            continue
        timestamp = utc(final.created_at)
        listing = key[1]
        rows = [row for row in final.rows if isinstance(row, dict)]
        matched = [row for row in rows if row.get("listing") == listing] or [
            row for row in rows if isinstance(row.get("venue_listings"), list) and listing in row["venue_listings"]
        ]
        if len(matched) != 1:
            continue
        context = saved_buy_context(
            matched[0], workflow_id=final.workflow_id, revision_id=final.revision_id,
            sequence=final.sequence, timestamp=timestamp,
        )
        for trade in buys[key]:
            # An order receipt gives a direct link even when the fill has only a date.
            before_purchase = (timestamp <= purchase_cutoff(trade) if trade.executed_at is not None
                else timestamp.astimezone(MARKET_TIME["india"]).date() <= trade.trade_date)
            if before_purchase:
                contexts[trade.trade_key] = context
    return contexts


def buy_screener_evidence(db: Session, linked: dict | None, historical: dict | None, manifests: dict) -> dict:
    historical = historical if historical and str(historical.get("action") or "").lower() in BUY_ACTIONS else None
    for context, source in ((linked, "linked_order"), (historical, "saved_buy_signal")):
        if not context:
            continue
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
        if source == "linked_order":
            break
    return {}
