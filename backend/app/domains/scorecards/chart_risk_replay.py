"""Read-only OG workflow replay from saved holdings, warnings and independent forward marks."""

import asyncio
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from statistics import mean
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.domains.runs.models import AutoRebalanceWorkflowEvent as Event
from app.domains.runs.workflow_events import record

from . import market_archive, storage, technical_outcome_evidence as evidence
from .technical_outcome_models import TechnicalOutcomeBatch
from .universe import digest

VERSION = "og-chart-risk-replay-v1"
ENTRY_POLICY = "og-basket-entry-v1"
HORIZONS = ("1", "5", "20")
PILOT_RUNS = 10
REVIEW_PATH = "CREDX_CHART_RISK_REPLAY_REVIEW_PATH"
NO_EXECUTION = "Opening and closing prices are reference marks. Matched fills, spreads, depth and fees are unverified."
ENTRY_EVENT = "basket.entry_reviewed"


class EntryReviewObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing: str = Field(pattern=r"^[A-Z]{2,15}:[A-Z0-9][A-Z0-9._&-]{0,47}$")
    status: Literal["market-now", "limit-now", "deferred", "unverified"]
    reason_code: str = Field(pattern=r"^[a-z0-9-]{1,50}$")
    quote_at: AwareDatetime | None = None
    quote_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    chart_known_at: AwareDatetime | None = None
    chart_session: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class EntryReviewReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observation_id: UUID
    final_id: int = Field(gt=0)
    rows: list[EntryReviewObservation] = Field(min_length=1, max_length=100)


def mapping(value):
    return value if isinstance(value, dict) else {}


def number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def enabled():
    return os.getenv("CREDX_CHART_RISK_REPLAY_ENABLED", "1") == "1"


def pinned_cutoff(final, revision, owner, portfolio, sequence):
    """Accept only the exact published OG manifest and its pre-decision position snapshot."""
    saved = mapping(final.result_json)
    manifest = revision.manifest
    as_of = evidence.instant(manifest.get("as_of"))
    captured = evidence.instant(manifest.get("snapshot_at"))
    published = market_archive.utc_stamp(final.row.created_at)
    if (
        saved.get("revision_id") == revision.id and saved.get("sequence") == sequence
        and revision.row.workflow_id == final.row.workflow_id and revision.digest == saved.get("manifest_hash")
        and revision.digest == digest(manifest) and manifest.get("strategy") in ("og", None)
        and manifest.get("owner_id") == owner and manifest.get("portfolio") == portfolio
        and manifest.get("sequence") == sequence and captured and as_of and captured <= as_of <= published
        and type(manifest.get("snapshot_id")) is int and isinstance(manifest.get("stocks"), list)
    ):
        return published
    return None


def original_decision(row, cutoff, *, us):
    frozen = evidence.freeze(row, us=us)
    if frozen is None or frozen.listing != frozen.source_listing or frozen.observed_at > cutoff:
        return None
    # An exchanged backfill cannot become prospective simply by carrying an old
    # session date. Check the actual stored bar receipt against this decision.
    bar = frozen.bar
    received = evidence.instant(bar.get("received_at"))
    close = evidence.instant(bar.get("as_of"))
    if not close or not received or not close <= received <= cutoff:
        return None
    if market_archive.normalized_bar("us" if us else "india", frozen.source_listing, frozen.identity,
                                     frozen.day, bar) is None:
        return None
    return frozen


def outcome_marks(frozen, raw, now):
    if frozen is None or not isinstance(raw, dict):
        return {}, None
    if any(raw.get(field) != value for field, value in (
        ("decision_hash", frozen.decision_hash), ("identity", frozen.identity),
        ("listing", frozen.listing), ("decision_session", frozen.day),
    )):
        return {}, None
    entry, last = evidence.instant(raw.get("observed_at")), raw.get("exit_session")
    if entry is None or entry > now or not isinstance(last, str) or last > entry.date().isoformat():
        return {}, None
    forward = mapping(raw.get("session_marks"))
    marks = {}
    for span in HORIZONS:
        mark = mapping(forward.get(span))
        if not mark and span == "20":  # old independently verified 20-session outcome
            mark = raw
        label = mark.get("session") or raw.get("exit_session")
        if (isinstance(label, str) and frozen.day < label <= last
                and all((v := number(mark.get(field))) is not None and v > -1
                        for field in ("decision_close_return", "next_open_return"))):
            marks[span] = {"session": label, "close_return": mark["decision_close_return"],
                           "open_return": mark["next_open_return"]}
    gap = number(raw.get("overnight_gap"))
    return marks, gap if gap is not None and gap > -1 else None


def match_tiers(stock, native_tiers):
    tiers = {item.get("match_tier") for item in mapping(stock.get("csv_inputs")).values()
             if isinstance(item, dict)}
    tiers.update(native_tiers.get(ref, {}).get(stock["listing"]) for ref in stock.get("screener_runs", ()))
    return sorted(tiers & {"strict", "relaxed"}) or ["not available"]


def signal_for(stock, risk):
    listing = stock["listing"]
    held = (number(stock.get("units")) or 0) > 0
    category = "held_risk" if held else "entry_timing"
    # Event coverage remains separate from chart/entry timing. No action
    # published on the order basket is used as a replay signal.
    def matching(kind):
        mark = mapping(risk.get(kind, {}).get(listing))
        return mark if (
            mark.get("identity") == (stock.get("isin") or stock.get("identity"))
            and mark.get("units") == stock.get("units")
        ) else None
    return category, matching("held_risk") if held else None, matching("overnight") if held else None


def attributed(stock, frozen, marks, gap, risk, entry, native_tiers):
    category, signal, overnight = signal_for(stock, risk)
    first = marks.get("1")
    post_open = first["open_return"] if first else None
    value = number(stock.get("units"))
    baseline = frozen.bar["close"] * value if frozen and value and value > 0 else None
    # Factor both moves onto the same pre-gap notional before comparing dollars.
    opened = baseline * (1 + gap) if baseline is not None and gap is not None else None
    risk_signal = signal or overnight
    # A pre-open or close observation from a different session cannot explain
    # the opening gap for the independently measured session.
    if first and risk_signal:
        target = first["session"] if risk_signal is overnight else frozen.day
        if risk_signal.get("session") != target:
            risk_signal = None
    if entry:
        entry = {**entry, "sourced": bool(entry.get("sourced") and frozen and entry.get("chart_session") == frozen.day)}
    loss = max(0., -opened * post_open) if opened is not None and post_open is not None else None
    upside = max(0., opened * post_open) if opened is not None and post_open is not None else None
    return {
        "listing": stock["listing"], "category": category, "tiers": match_tiers(stock, native_tiers),
        "snapshot_units": value, "decision_session": frozen.day if frozen else None,
        "decision_evidence": frozen.decision_hash if frozen else None,
        "signal": signal, "overnight_signal": overnight, "attribution_signal": risk_signal, "entry_observation": entry,
        "gap_fraction": gap, "marks": marks,
        "gap_amount": baseline * gap if baseline is not None and gap is not None else None,
        # Fill feasibility, spread, fees, slippage and net are unknown without
        # independent intraday evidence. A reference comparison never fills them.
        "keep_exposure_1s": (opened * post_open if opened is not None and post_open is not None else None),
        "reduced_exposure_half_1s": (opened * post_open / 2 if opened is not None and post_open is not None and risk_signal else None),
        "gross_loss_after_open": loss if risk_signal else None,
        "gross_upside_after_open": upside if risk_signal else None,
        "reference_turnover": opened if risk_signal else None,
        "execution_status": "unverified",
    }


def summarized(rows):
    groups = defaultdict(list)
    for row in rows:
        for bucket in ({row["category"], "overnight"} if row["overnight_signal"] else {row["category"]}):
            for tier in row["tiers"]:
                groups[(bucket, tier)].append(row)
    output = []
    for (category, tier), items in sorted(groups.items()):
        signals = [row for row in items if row["attribution_signal"] and
                   ((row["attribution_signal"] is row["overnight_signal"]) == (category == "overnight"))]
        measured = [row for row in signals if row["gross_upside_after_open"] is not None]
        output.append({
            "category": category, "tier": tier, "listings": len(items),
            "sourced": sum(bool(row["decision_evidence"]) for row in items),
            "marked": {span: sum(span in row["marks"] for row in items) for span in HORIZONS},
            "signals_with_outcomes": len(measured),
            "positive_after_open": sum(row["gross_upside_after_open"] > 0 for row in measured),
            "mean_forward": {span: mean(values) if (values := [
                row["marks"][span]["open_return"] for row in items if span in row["marks"]
            ]) else None for span in HORIZONS},
        })
    return output


def stable_inputs(final, revision, rows):
    saved = final.result_json
    return digest([VERSION, ENTRY_POLICY, final.id, revision.digest, saved.get("policy"), saved.get("attempts"),
                   [(row["listing"], row["decision_evidence"], row["signal"], row["overnight_signal"], row["entry_observation"])
                    for row in rows]])


async def save_entry_review(db, owner, portfolio, sequence, body: EntryReviewReceipt):
    if not enabled():
        return {"recorded": False}
    workflow = await db.scalar(select(storage.Workflow).where(
        storage.Workflow.user_id == owner, storage.Workflow.portfolio == portfolio,
        storage.Workflow.sequence == sequence, storage.Workflow.status == "completed",
    ).with_for_update())
    if workflow is None:
        raise HTTPException(404, "Completed workflow not found")
    final = await storage.latest_final(db, owner, portfolio, sequence)
    if final is None or body.final_id != final.id or final.result_json.get("pending_cards"):
        raise HTTPException(409, "The estimate review references an older basket.")
    revision = await storage.lookup(db, owner, portfolio, "revision", final.result_json.get("revision_id"), sequence=sequence)
    if revision is None or revision.manifest.get("strategy") != "og":
        raise HTTPException(409, "The estimate review requires an OG basket.")
    expected = {row["listing"] for row in final.result_json["rows"]}
    rows = [row.model_dump(mode="json") for row in body.rows if row.listing in expected]
    if not rows or len({row["listing"] for row in rows}) != len(rows):
        return {"recorded": False}
    identifier = str(body.observation_id)
    facts = {"final_id": final.id, "policy_version": ENTRY_POLICY, "rows": rows}
    existing = await db.scalar(select(Event).where(Event.workflow_id == workflow.id, Event.observation_id == identifier))
    if existing is not None:
        if existing.event_type != ENTRY_EVENT or existing.details != facts:
            raise HTTPException(409, "The observation identifier belongs to another review.")
    else:
        record(db, workflow.id, ENTRY_EVENT, "basket", observation_id=identifier, **facts)
    await db.commit()
    return {"recorded": True}


async def entry_reviews(db, final):
    """Replay the first estimate-review observation per listing as browser evidence."""
    events = await db.scalars(select(Event).where(
        Event.workflow_id == final.row.workflow_id, Event.event_type == ENTRY_EVENT,
        Event.details["final_id"].as_integer() == final.id,
    ).order_by(Event.recorded_at, Event.id).limit(10))
    result = {}
    for event in events:
        recorded = market_archive.utc_stamp(event.recorded_at)
        if event.details.get("policy_version") != ENTRY_POLICY or recorded < market_archive.utc_stamp(final.row.created_at):
            continue
        for row in event.details.get("rows", ()):
            quote = evidence.instant(row.get("quote_at"))
            known = evidence.instant(row.get("chart_known_at"))
            ready_source = bool(quote and known and known <= recorded and quote <= recorded
                                and timedelta() <= recorded - quote <= timedelta(minutes=5)
                                and row.get("chart_session") and number(row.get("quote_price")))
            result.setdefault(row["listing"], {**row, "known_at": recorded.isoformat(), "sourced": ready_source})
    return result


async def risk_signals(db, owner, market, cutoff, as_of, snapshot_at, snapshot_id):
    """Load the most recent saved receipt of each kind in the decision window."""
    from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot as Snapshot

    recent = await db.scalars(select(Snapshot).where(
        Snapshot.user_id == owner, Snapshot.market == market, Snapshot.cutoff <= cutoff,
        Snapshot.captured_at == snapshot_at, Snapshot.cutoff >= as_of - timedelta(days=5),
        *((Snapshot.capture_key == str(snapshot_id),) if market == "us" else ()),
    ).order_by(Snapshot.cutoff.desc(), Snapshot.version).limit(12))
    sets = {}
    for receipt in recent:
        if receipt.kind in sets:
            continue
        sets[receipt.kind] = receipt
    result = {}
    for kind, receipt in sets.items():
        fields = ("overnight", "overnight") if kind == "preopen" else ("held", "held_risk")
        verified_holdings = {row["listing"]: row for row in mapping(receipt.payload).get("holdings", ())
                             if isinstance(row, dict) and row.get("identity") and row.get("listing")}
        day = receipt.session_date.isoformat()
        target = result.setdefault(fields[1], {})
        for record in mapping(receipt.payload).get(fields[0], ()):
            holding = verified_holdings.get(record.get("listing")) if isinstance(record, dict) else None
            known = market_archive.utc_stamp(receipt.cutoff)
            earliest = evidence.instant(record.get("earliest_execution_at")) if holding and kind == "preopen" else None
            received = evidence.instant(record.get("received_at")) if holding else None
            timed = received and received <= known and (kind != "preopen" or earliest and known < earliest)
            if holding and timed and record.get("status") not in ("Unverified", "No alert"):
                target[record["listing"]] = {
                    "snapshot_id": receipt.version, "known_at": known.isoformat(),
                    "session": day, "label": record.get("label") or record.get("status") or record.get("title"),
                    "identity": holding["identity"], "units": holding["units"],
                }
    return result


async def frozen_report(db, owner, portfolio, sequence, final, revision, cutoff):
    manifest = revision.manifest
    now = datetime.now(timezone.utc)
    market = "india" if portfolio == "india" else "us"
    saved = final.result_json
    attempt_id = mapping(saved.get("attempts")).get("technical")
    attempt = await storage.lookup(db, owner, portfolio, "attempt", attempt_id, sequence=sequence) if type(attempt_id) is int else None
    if attempt and (attempt.data.get("revision_id") != revision.id or attempt.data.get("card") != "technical"):
        attempt = None
    technical = {row["listing"]: row for row in mapping(attempt.result_json if attempt else None).get("rows", ())
                 if isinstance(row, dict) and isinstance(row.get("listing"), str)}
    observations = await db.get(TechnicalOutcomeBatch, attempt.id) if attempt else None
    labels = mapping(observations.observations if observations else None)
    from .discovery_provenance import saved_native_tiers

    refs = manifest.get("screener_runs") or {}
    native_tiers = await saved_native_tiers(db, owner, portfolio, manifest["stocks"], refs)
    risk = await risk_signals(db, owner, market, cutoff, evidence.instant(manifest["as_of"]),
                              evidence.instant(manifest["snapshot_at"]), manifest["snapshot_id"])
    entries = await entry_reviews(db, final)
    rows = []
    for stock in manifest["stocks"]:
        listing = stock["listing"]
        frozen = original_decision(technical.get(listing), cutoff, us=market == "us")
        if frozen and frozen.identity != stock.get("isin" if market == "india" else "identity"):
            frozen = None
        marks, gap = outcome_marks(frozen, labels.get(listing), now)
        rows.append(attributed(stock, frozen, marks, gap, risk, entries.get(listing), native_tiers))

    ready = [row["entry_observation"] for row in rows
             if mapping(row["entry_observation"]).get("status") in ("market-now", "limit-now")]
    return {
        "status": "shadow", "sequence": sequence, "portfolio": portfolio, "version": VERSION,
        "final_id": final.id, "revision_id": revision.id,
        "cutoff": cutoff.isoformat(), "snapshot_at": manifest["snapshot_at"],
        "currency": manifest.get("currency"), "input_hash": stable_inputs(final, revision, rows),
        "outcome_hash": digest([(row["listing"], row["marks"], row["gap_fraction"]) for row in rows]),
        "coverage": {
            "listings": len(rows), "sourced": sum(bool(row["decision_evidence"]) for row in rows),
            "outcomes": {span: sum(span in row["marks"] for row in rows) for span in HORIZONS},
            "overnight": sum(bool(row["overnight_signal"]) for row in rows),
            "held_risk": sum(bool(row["signal"]) and row["category"] == "held_risk" for row in rows),
            "entry_timing": len(entries),
            "ready": len(ready), "sourced_ready": sum(row["sourced"] for row in ready),
            "ready_with_outcomes": sum(
                mapping(row["entry_observation"]).get("status") in ("market-now", "limit-now")
                and all(span in row["marks"] for span in HORIZONS) for row in rows
            ),
            "wait": sum(mapping(row["entry_observation"]).get("status") in ("deferred", "unverified") for row in rows),
        },
        "groups": summarized(rows), "rows": rows, "execution": NO_EXECUTION,
        "reconstruction_note": "Retrospective examples belong to the technical audit and are excluded from prospective replay.",
        "pilot_required": PILOT_RUNS,
    }


async def report(db, owner, portfolio, sequence):
    workflow = await db.scalar(select(storage.Workflow).where(
        storage.Workflow.user_id == owner, storage.Workflow.portfolio == portfolio, storage.Workflow.sequence == sequence,
    ))
    if workflow is None:
        raise HTTPException(404, "Workflow not found")
    if not enabled():
        return {"status": "disabled", "reason": "Chart & Risk Replay is disabled."}
    incomplete = {"status": "unavailable", "reason": "A completed frozen workflow, exact manifest and auditable inputs are required."}
    if workflow.status != "completed":
        return incomplete
    final = await storage.latest_final(db, owner, portfolio, sequence)
    if final is None or final.result_json.get("pending_cards"):
        return incomplete
    revision = await storage.lookup(db, owner, portfolio, "revision", final.result_json.get("revision_id"), sequence=sequence)
    if revision is None or not (cutoff := pinned_cutoff(final, revision, owner, portfolio, sequence)):
        return incomplete
    return await frozen_report(db, owner, portfolio, sequence, final, revision, cutoff)


def reviewed_receipt(owner, portfolio):
    """Read an owner/market-specific fixture reviewed by the deployer after evidence collection."""
    path = os.environ.get(REVIEW_PATH)
    if not path:
        return {}
    try:
        with Path(path).open(encoding="utf-8") as file:
            stamp = file.read(256_001)
        if len(stamp) > 256_000:
            return {}
        reviews = mapping(json.loads(stamp))
        return mapping(reviews.get(f"{owner}:{portfolio}"))
    except (OSError, ValueError):
        return {}


def hex_hash(value):
    return isinstance(value, str) and len(value) == 64 and all(letter in "0123456789abcdef" for letter in value)


def verified_sample(proof, run):
    """Require complete independent returns and exact reviewed prospective preview proof."""
    coverage = mapping(run.get("coverage"))
    outcomes = mapping(coverage.get("outcomes"))
    size = coverage.get("listings")
    ready = proof.get("ready_rows")
    blocked = proof.get("wait_rows")
    before, after = proof.get("before_fingerprint"), proof.get("after_fingerprint")
    return (
        run.get("status") == "shadow" and type(size) is int and size > 0 and type(ready) is int
        and coverage.get("sourced", 0) > 0 and all(outcomes.get(span, 0) >= ready for span in HORIZONS)
        and proof.get("input_hash") == run.get("input_hash") and proof.get("outcome_hash") == run.get("outcome_hash")
        and proof.get("final_id") == run.get("final_id")
        and 0 < ready <= size
        and ready == coverage.get("ready") == coverage.get("sourced_ready") == proof.get("sourced_ready_rows")
        and ready == coverage.get("ready_with_outcomes")
        and type(blocked) is int and 0 <= blocked <= size - ready and blocked == coverage.get("wait")
        and coverage.get("entry_timing") == ready + blocked
        and proof.get("unexplained_order_edits") == 0 and hex_hash(before) and before == after
        and hex_hash(proof.get("review_artifact_hash")) and proof.get("execution_evidence_verified") is True
    )


async def verified_basket_pilot_gate(db, owner: int, market: str) -> bool:
    if not enabled() or market not in ("india", "indmoney_us"):
        return False
    review = await asyncio.to_thread(reviewed_receipt, owner, market)
    holdout = evidence.instant(review.get("holdout_started_at"))
    samples = review.get("samples")
    if (review.get("version") != VERSION or review.get("entry_policy") != ENTRY_POLICY or holdout is None
            or not isinstance(samples, list) or not PILOT_RUNS <= len(samples) <= 15):
        return False
    sequences = [mapping(sample).get("sequence") for sample in samples]
    if not all(type(sequence) is int and sequence > 0 for sequence in sequences) or len(set(sequences)) != len(samples):
        return False
    sessions = set()
    saw_wait = False
    zone = evidence.INDIA if market == "india" else evidence.NEW_YORK
    for sequence, proof in zip(sequences, samples, strict=True):
        try:
            result = await report(db, owner, market, sequence)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            return False
        decision = evidence.instant(result.get("cutoff"))
        if not (decision and decision >= holdout and verified_sample(proof, result)):
            return False
        sessions.add(decision.astimezone(zone).date())
        saw_wait |= proof["wait_rows"] > 0
    return len(sessions) >= PILOT_RUNS and saw_wait
