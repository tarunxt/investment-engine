"""Exact-listing workflow scores and recorded delivery buys for the chart."""
from calendar import monthrange
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import case, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH

from app.domains.zerodha.models import ZerodhaPortfolioSnapshot as Snapshot
from .workflow_score_replay import load_inputs, replay
from .models import AutoRebalanceWorkflowStage as Stage
from .workflow_final_history import candidates, entries, numeric

IST = ZoneInfo("Asia/Kolkata")


def chart_start(end, period):
    if period == "5d":
        return end - timedelta(days=4)
    months = {"1m": 1, "3m": 3, "6m": 6, "1y": 12}[period]
    year, month = divmod(end.year * 12 + end.month - 1 - months, 12)
    return end.replace(year=year, month=month + 1, day=min(end.day, monthrange(year, month + 1)[1]))


def chart_scores(session, owner, symbol, exchange, start, end, current=None, portfolio="india"):
    listing = f"{exchange}:{symbol}"
    source = candidates(session, owner, start - timedelta(microseconds=1), end, portfolio)
    result = Stage.summary_json["result"]
    original, corrected = Stage.summary_json["frozen_final"], Stage.summary_json["corrected_final_v2"]
    rows = result["rows"]
    if session.get_bind().dialect.name == "postgresql":
        # Project only the requested listing before transferring large frozen documents.
        criteria = func.jsonb_build_object("listing", listing, "symbol", symbol, "exchange", exchange)

        def matches(doc, expr):
            return func.jsonb_path_query_array(cast(doc, JSONB), cast(expr, JSONPATH), criteria, type_=JSONB)

        def frozen(doc):
            subset = matches(doc, "$.rows[*] ? (@.symbol == $symbol && @.exchange == $exchange)")
            ranked = matches(doc, "$.actionable_ranking.rows[*] ? (@.listing == $listing)")
            ranking = case((doc["actionable_ranking"]["rows"].is_not(None), func.jsonb_build_object("rows", ranked)))
            return func.jsonb_build_object(
                "schema", doc["schema"], "captured_at", doc["captured_at"],
                "rows", subset, "actionable_ranking", ranking, type_=JSONB,
            )

        rows = matches(result, "$.rows[*] ? (@.listing == $listing)")
        original, corrected = frozen(original), frozen(corrected)
    query = select(source.c.sequence, source.c.stamp, source.c.kind, Stage.workflow_id, result["revision_id"].as_integer(), result["attempts"], Stage.status, rows, result["policy"], original, corrected).join(
        Stage, Stage.id == source.c.id).order_by(source.c.stamp.desc(), source.c.sequence.desc())
    points = []
    for batch in session.execute(query.execution_options(yield_per=32)).partitions(32):
        inputs = load_inputs(session, [r[3:6] for r in batch], listing) if current else {}
        for sequence, stamp, kind, workflow, revision, pins, status, independent, policy, orig, corr in batch:
            if current and kind == "independent":
                independent = replay(independent, current, workflow, revision, pins, inputs, policy, portfolio)
            scores = [(score, detail) for key, score, detail in entries(kind, independent, policy, status, orig, corr, end, current, portfolio)
                      if isinstance(key, str) and key.upper() == listing]
            if len(scores) == 1 and numeric(scores[0][0]) and 0 <= scores[0][0] <= 100:
                points.append(dict(sequence=sequence, covered_at=stamp.replace(tzinfo=timezone.utc).isoformat(), score=scores[0][0],
                                   symbol=symbol, exchange=exchange, calculation=scores[0][1]))
    return points


def workflow_chart(session, owner, symbol, exchange, period, as_of, peer_listings=(), current=None, portfolio="india"):
    if not as_of.tzinfo or as_of > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise ValueError("A valid offset-aware chart timestamp is required")
    end = as_of.astimezone(timezone.utc)
    first = chart_start(end.astimezone(IST).date(), period)
    start = datetime.combine(first, time.min, IST).astimezone(timezone.utc)
    points = chart_scores(session, owner, symbol, exchange, start, end, current, portfolio)
    if portfolio == "indmoney_us":
        return dict(start=first.isoformat(), end=end.astimezone(IST).date().isoformat(), scores=points, purchases=[])
    listings = {f"{exchange}:{symbol}", *peer_listings}
    purchases = []
    snapshots = select(Snapshot.snapshot_date, Snapshot.day_positions, Snapshot.captured_at).where(
        Snapshot.user_id == owner, Snapshot.snapshot_date.between(first, end.astimezone(IST).date()),
        Snapshot.captured_at <= end,
    ).order_by(Snapshot.snapshot_date.desc())
    for date, positions, captured in session.execute(snapshots):
        for pos in positions or []:
            if not isinstance(pos, dict):
                continue
            listing = f"{pos.get('exchange')}:{pos.get('tradingsymbol')}".upper()
            quantity = pos.get("day_buy_quantity")
            if quantity is None:
                quantity = pos.get("buy_quantity")
            if listing in listings and pos.get("product") == "CNC" and numeric(quantity) and quantity > 0:
                prefix = "day_buy_" if pos.get("day_buy_quantity") is not None else "buy_"
                price, amount = (pos.get(prefix + field) for field in ("price", "value"))
                price = price if numeric(price) and price > 0 else None
                amount = amount if numeric(amount) and amount > 0 else None
                purchases.append(dict(date=date.isoformat(), listing=listing, quantity=quantity,
                                      captured_at=captured.replace(tzinfo=captured.tzinfo or timezone.utc).isoformat(),
                                      price=price or (amount / quantity if amount else None),
                                      amount=amount or (quantity * price if price else None)))
    return dict(start=first.isoformat(), end=end.astimezone(IST).date().isoformat(), scores=points, purchases=purchases)
