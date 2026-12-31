"""Read original scores for a pinned analysis-only basket."""
from datetime import timezone

from sqlalchemy import func, select

from app.domains.scorecards.storage import of_kind, prefix
from .models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
from .workflow_final_history import US_VENUES, entries, numeric, workflow_final_history


def partial_result(stage, sequence, portfolio):
    document = stage.summary_json
    result = document.get("result") if isinstance(document, dict) else None
    if not isinstance(result, dict):
        return None
    coverage = result.get("stage2_coverage")
    revision = result.get("revision_id")
    if (result.get("schema") == "independent-scorecards-v1" and result.get("portfolio") == portfolio
            and result.get("sequence") == sequence and result.get("analysis_only") is True
            and isinstance(coverage, dict) and coverage.get("status") == "partial" and coverage.get("analysis_only") is True
            and type(revision) is int and revision > 0 and document.get("revision_id") == revision
            and stage.stage.startswith(prefix("final", revision)) and isinstance(result.get("rows"), list)):
        return result
    return None


def partial_observations(stage, result, sequence, portfolio, symbols, end):
    venues = {"NSE", "BSE"} if portfolio == "india" else US_VENUES
    by_listing = {}
    for row in result["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("listing"), str):
            continue
        listing = row["listing"]
        exchange, _, symbol = listing.partition(":")
        if exchange in venues and symbol in symbols:
            by_listing[listing] = None if listing in by_listing else row

    rows = [row for listing, row in by_listing.items()
            if row is not None and listing == f"{row.get('exchange')}:{row.get('symbol')}"
            and row.get("analysis_only") is True and row.get("trade_eligible") is False
            and row.get("action") is None and row.get("suggested_units") is None and row.get("sizing_plan") is None
            and numeric(row.get("final")) and 0 <= row["final"] <= 100]
    for listing, score, calculation in entries("independent", rows, result.get("policy"), None, None, None, end):
        exchange, symbol = listing.split(":", 1)
        yield {"sequence": sequence, "exchange": exchange, "symbol": symbol,
               "covered_at": stage.created_at.replace(tzinfo=timezone.utc).isoformat(), "score": score,
               "calculation": calculation, "source": "analysis_only", "final_id": stage.id}


def analysis_basket_history(session, user_id, symbols, start, end, final_id, portfolio):
    scope = (Workflow.user_id == user_id, Workflow.portfolio == portfolio, of_kind("final"), Stage.status == "partial")
    anchor = session.execute(select(Stage, Workflow.sequence).join(Workflow).where(
        *scope, Stage.id == final_id, Stage.created_at == end.replace(tzinfo=None))).one_or_none()
    pinned = partial_result(*anchor, portfolio) if anchor else None
    if pinned is None:
        raise ValueError("The saved analysis-only final does not match this score window")
    stage, sequence = anchor

    published, truncated = workflow_final_history(session, user_id, symbols, start, end, portfolio=portfolio)
    # Use original captured values. Each prior workflow uses its latest saved
    # partial revision as of the cutoff, with a published observation preferred.
    prior_ids = session.scalars(select(func.max(Stage.id)).select_from(Stage).join(Workflow).where(
        *scope, Stage.workflow_id != stage.workflow_id,
        Stage.created_at > start.replace(tzinfo=None), Stage.created_at <= end.replace(tzinfo=None),
    ).group_by(Stage.workflow_id).limit(1001)).all()
    if truncated or len(prior_ids) > 1000:
        return [], True

    def key(row):
        return row["sequence"], row["exchange"], row["symbol"]

    found = {key(row): {**row, "source": "published"} for row in published if row["sequence"] != sequence}
    for offset in range(0, len(prior_ids), 32):
        prior = session.execute(select(Stage, Workflow.sequence).join(Workflow).where(Stage.id.in_(prior_ids[offset:offset+32])))
        for previous, number in prior:
            result = partial_result(previous, number, portfolio)
            if result is not None:
                for row in partial_observations(previous, result, number, portfolio, symbols, end):
                    found.setdefault(key(row), row)
    for row in partial_observations(stage, pinned, sequence, portfolio, symbols, end):
        found[key(row)] = row
    return sorted(found.values(), key=lambda row: (row["covered_at"], *key(row))), False
