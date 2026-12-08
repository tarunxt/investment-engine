"""Read a user's published finals, once per workflow and exact listing."""
from datetime import datetime, timezone
import math

from sqlalchemy import DateTime, func, literal, select, union_all

from app.domains.scorecards.storage import of_kind
from app.domains.scorecards.final import SCORECARD_MEAN
from .workflow_score_replay import load_inputs, replay, replay_signed
from .models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage

US_VENUES = frozenset({"NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN"})


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def frozen_entries(record):
    items = [(f"{r.get('exchange')}:{r.get('symbol')}", r) for r in record.get("rows", []) if isinstance(r, dict)]
    raw = dict(items)
    ranking = (record.get("actionable_ranking") or {}).get("rows")
    for item in ranking if isinstance(ranking, list) else [{"listing": key} for key, _ in items]:
        if not isinstance(item, dict):
            continue
        key = item.get("listing")
        row = raw.get(key, {})
        signed = row.get("effectiveScore") if record["schema"] == "workflow-final-v2" else row.get("score")
        score = item.get("score") if isinstance(ranking, list) else (
            (max(-3, min(3, signed)) + 3) * 100 / 6 if numeric(signed) else None)
        inputs = row.get("formula_inputs") or {}
        terms = [{"name": t.get("id"), "score": t.get("score"), "weight": t.get("multiplier")}
                 for t in inputs.get("detailedRationaleRows") or [] if isinstance(t, dict)]
        yield key, score, dict(kind="signed", signed=signed, terms=terms,
                               divisor=inputs.get("detailedRationaleDenominator"),
                               rationale=inputs.get("detailedRationaleFinalScore"), mean_action=inputs.get("meanScore"),
                               mode_action=inputs.get("modeAction"), pairwise=item.get("pairwise"), threat=item.get("stock_threat"))


def entries(kind, rows, policy, status, original, corrected, end, current=None, portfolio="india"):
    if kind == "independent":
        weights = (policy or {}).get("weights", {})
        for row in rows or []:
            if isinstance(row, dict):
                scores = row.get("scores") or {}
                if row.get("aggregation") == SCORECARD_MEAN:
                    covered = {card: score for card, score in scores.items() if numeric(score)}
                    yield row.get("listing"), row.get("final"), dict(kind="mean", divisor=len(covered), terms=[
                        dict(name=card, score=score, weight=100 / len(covered)) for card, score in covered.items()])
                    continue
                if row.get("score_details") is not None:
                    yield row.get("listing"), row.get("final"), dict(kind="coverage",
                        formula_version=row.get("formula_version"), investor_profile=row.get("investor_profile"),
                        divisor=row.get("available_weight"), terms=[dict(name=k, score=d["used"], weight=d["effective"],
                        **d) for k, d in row["score_details"].items()])
                    continue
                yield row.get("listing"), row.get("final"), dict(kind="weighted", terms=[
                    dict(name=k, score=scores.get(k), weight=weights.get(k)) for k in dict.fromkeys([*weights, *scores])],
                    divisor=row.get("available_weight"))
        return
    record = original if status == "completed" else None
    if isinstance(corrected, dict):
        try:
            captured = datetime.fromisoformat(corrected["captured_at"])
            if captured.tzinfo and captured <= end:
                record = corrected
        except (KeyError, TypeError, ValueError):
            pass
    if isinstance(record, dict) and record.get("schema") in {"workflow-final-v1", "workflow-final-v2"}:
        for listing, score, detail in frozen_entries(record):
            if current is None:
                yield listing, score, detail
            else:
                row = replay_signed(listing, detail, current, portfolio)
                yield from entries("independent", [row], current, status, None, None, end)


def candidates(session, user_id, start, end, portfolio="india"):
    owner = (Workflow.user_id == user_id, Workflow.portfolio == portfolio)
    latest = select(func.max(Stage.id).label("id"), Stage.workflow_id).join(Workflow).where(
        *owner, of_kind("final"), Stage.status == "completed", Stage.created_at <= end.replace(tzinfo=None))
    # Use naive UTC for both arms of the UNION. PostgreSQL would otherwise
    # coerce a naive created_at using its session time zone.
    legacy_stamp = (func.timezone("UTC", Stage.completed_at, type_=DateTime())
                    if session.get_bind().dialect.name == "postgresql" else Stage.completed_at)
    legacy = select(Stage.id, Workflow.sequence, legacy_stamp.label("stamp"), literal("legacy").label("kind")).join(Workflow).where(
        *owner, Stage.stage == "actionables", Stage.completed_at <= end)
    if start:
        latest = latest.where(Stage.created_at > start.replace(tzinfo=None))
        legacy = legacy.where(Stage.completed_at > start)
    newest = latest.group_by(Stage.workflow_id).subquery()
    independent = select(Stage.id, Workflow.sequence, Stage.created_at.label("stamp"), literal("independent").label("kind")).join(Workflow).where(
        Stage.id.in_(select(newest.c.id)))
    return union_all(independent, legacy.where(Stage.workflow_id.not_in(select(newest.c.workflow_id)))).subquery()


def saved_buy_context(row, *, workflow_id, revision_id, sequence, timestamp):
    sources, screeners = row.get("sources"), row.get("screener_runs")
    return {
        "workflow_id": workflow_id, "revision_id": revision_id, "sequence": sequence,
        "at": timestamp, "action": row.get("action"),
        "sources": [value for value in sources if type(value) is int] if isinstance(sources, list) else [],
        "screener_runs": [value for value in screeners if isinstance(value, str)] if isinstance(screeners, list) else [],
    }


def observations(session, refs, symbols, end, current=None, portfolio="india", *,
                 include_buy_context=False, payload_cache=None):
    ids = [ref.id for ref in refs]
    result = Stage.summary_json["result"]
    payloads = {key: payload_cache[key] for key in ids if payload_cache is not None and key in payload_cache}
    missing = [key for key in ids if key not in payloads]
    if missing:
        payloads.update((r.id, r) for r in session.execute(select(
            Stage.id, Stage.workflow_id, result["revision_id"].as_integer(), result["attempts"], result["rows"], result["policy"], Stage.status,
            Stage.summary_json["frozen_final"], Stage.summary_json["corrected_final_v2"]).where(Stage.id.in_(missing))))
    if payload_cache is not None:
        for key, payload in payloads.items():
            payload_cache.pop(key, None)
            payload_cache[key] = payload
        while len(payload_cache) > 48:
            del payload_cache[next(iter(payload_cache))]
    inputs = load_inputs(session, [r[1:4] for r in payloads.values()]) if current else {}
    for ref in refs:
        _, workflow, revision, pins, rows, policy, status, original, corrected = payloads[ref.id]
        if current and ref.kind == "independent":
            rows = replay(rows, current, workflow, revision, pins, inputs, policy, portfolio)
        found = {}
        for listing, score, details in entries(ref.kind, rows, policy, status, original, corrected, end, current, portfolio):
            if not isinstance(listing, str) or ":" not in listing:
                continue
            exchange, symbol = listing.upper().split(":", 1)
            if exchange in ({"NSE", "BSE"} if portfolio == "india" else US_VENUES) and symbol in symbols:
                key = (exchange, symbol)
                found[key] = None if key in found else (score, details)
        when = ref.stamp if ref.stamp.tzinfo else ref.stamp.replace(tzinfo=timezone.utc)
        recorded = {
            row["listing"].upper(): row for row in rows or []
            if isinstance(row, dict) and isinstance(row.get("listing"), str)
        } if include_buy_context and ref.kind == "independent" else {}
        for (exchange, symbol), entry in found.items():
            if entry and ((numeric(entry[0]) and 0 <= entry[0] <= 100) or (current and entry[0] is None)):
                item = dict(sequence=ref.sequence, exchange=exchange, symbol=symbol,
                            covered_at=when.astimezone(timezone.utc).isoformat(), score=entry[0], calculation=entry[1])
                stock = recorded.get(f"{exchange}:{symbol}")
                if stock is not None:
                    item["buy_context"] = saved_buy_context(stock, workflow_id=workflow, revision_id=revision,
                                                             sequence=ref.sequence, timestamp=when)
                yield item


def workflow_final_history(session, user_id, symbols, start, end, current=None, portfolio="india", *,
                           include_buy_context=False, payload_cache=None):
    source = candidates(session, user_id, start, end, portfolio)
    refs = session.execute(select(source).limit(2001)).all()
    if len(refs) > 2000 or any(sum(r.kind == kind for r in refs) > 1000 for kind in ("independent", "legacy")):
        return [], True
    rows = [
        row for i in range(0, len(refs), 32)
        for row in observations(session, refs[i:i+32], symbols, end, current, portfolio,
                                include_buy_context=include_buy_context, payload_cache=payload_cache)
    ]
    return sorted(rows, key=lambda r: (r["covered_at"], r["sequence"], r["exchange"], r["symbol"])), False


def older_workflow_scores(session, user_id, symbol, exchange, before, as_of, current=None, portfolio="india"):
    if not before.tzinfo or not as_of.tzinfo or before >= as_of or as_of > datetime.now(timezone.utc):
        raise ValueError("Choose a valid historical window with offset-aware timestamps")
    source = candidates(session, user_id, None, as_of.astimezone(timezone.utc), portfolio)
    # Only metadata is sorted. Load immutable documents in small batches and stop at 20 exact matches.
    query = select(source).where(source.c.stamp <= before.astimezone(timezone.utc).replace(tzinfo=None)).order_by(
        source.c.stamp.desc(), source.c.sequence.desc(), source.c.id.desc())
    rows = []
    for refs in session.execute(query.execution_options(yield_per=32)).partitions(32):
        rows.extend(r for r in observations(session, refs, {symbol}, as_of, current, portfolio) if r["exchange"] == exchange)
        if len(rows) >= 20:
            break
    return rows[:20]
