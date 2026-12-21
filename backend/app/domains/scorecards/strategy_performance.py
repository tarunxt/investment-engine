"""Owner-scoped read-only review of existing immutable workflow records."""
from datetime import datetime, time, timedelta, timezone
import logging
from time import perf_counter

from sqlalchemy import select

from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.portfolio_trades.provenance import linked_buy_contexts, utc, buy_screener_evidence
from app.domains.portfolio_trades.basket_receipts import approved_buy_evidence
from .storage import Stage, Workflow, of_kind
from .evaluation import archived_market_data
from .strategy_performance_metrics import actual_report, recommendation_report
from .strategy_archive_outcomes import load_outcomes


logger = logging.getLogger(__name__)


def archive_coverage_label(diagnostics):
    counts = diagnostics.get("window_status_counts") or {}
    labels = {"immature_or_calendar": "immature/calendar", "benchmark_signal_excluded": "benchmark-only",
              "return_continuity": "return continuity"}
    details = [f"{labels.get(key, key.replace('_', ' '))}: {count}"
               for key, count in counts.items() if key != "complete" and count]
    return (f"; archive window exclusions ({diagnostics.get('requested_windows', 0)} unique listing/session/identity requests): "
            + ", ".join(details)) if details else ""


def execution_data(db, owner, portfolio, start, end):
    market = "india" if portfolio == "india" else "us"
    trades = list(db.scalars(select(PortfolioTrade).where(
        PortfolioTrade.user_id == owner, PortfolioTrade.market == market, PortfolioTrade.trade_date <= end
    ).order_by(PortfolioTrade.trade_date.desc()).limit(20001)))
    if len(trades) > 20000:
        return {"groups": [], "error": "Trade history exceeds the safe review bound; no partial FIFO report."}, set()
    linked, evidence = linked_buy_contexts(db, owner, trades)
    evidence.update(approved_buy_evidence(db, owner, portfolio, trades))
    manifests = {}
    for trade in trades:
        if trade.trade_key in linked and trade.trade_key not in evidence:
            context = linked[trade.trade_key]
            evidence[trade.trade_key] = {
                **buy_screener_evidence(db, context, [], manifests),
                "purchase_workflow_final_id": context.get("purchase_workflow_final_id"),
            }
    fills = []
    executed = set()
    for f in trades:
        listing = f"{f.exchange}:{f.symbol}"
        row = evidence.get(f.trade_key, {})
        if f.side == "BUY" and row.get("purchase_workflow_final_id"):
            executed.add((row["purchase_workflow_final_id"], listing))
        fills.append({"id": f.trade_key, "listing": listing, "identity": f.isin if market == "india" else None,
                      "day": f.trade_date.isoformat(), "at": utc(f.executed_at).isoformat() if f.executed_at else None,
                      "side": f.side, "qty": float(f.quantity), "price": float(f.price)})
    report = actual_report(fills, evidence, start.isoformat(), end.isoformat())
    report["verified_buy_fill_count"] = sum(f.side == "BUY" and start <= f.trade_date <= end for f in trades)
    report["verified_sell_fill_count"] = sum(f.side == "SELL" and start <= f.trade_date <= end for f in trades)
    report["explicitly_attributed_buy_fill_count"] = sum(f.side == "BUY" and start <= f.trade_date <= end
        and bool(evidence.get(f.trade_key, {}).get("purchase_workflow_final_id")) for f in trades)
    return report, executed


async def evaluate_strategy(db, owner, portfolio, start, end, horizon, zone):
    phase_start = perf_counter()
    phase_ms = {}
    def phase(name):
        nonlocal phase_start
        now_tick = perf_counter()
        phase_ms[name] = round((now_tick - phase_start) * 1000)
        phase_start = now_tick
        logger.info("strategy analytics phase market=%s phase=%s duration_ms=%d", portfolio, name, phase_ms[name])
    begin = datetime.combine(start, time.min, zone).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    now = min(until, datetime.now(timezone.utc))
    # Workflow TimestampMixin stores naive UTC (PostgreSQL timestamp without time zone).
    # asyncpg cannot encode aware datetimes for that column type. Keep aware values
    # for market-date conversions but bind naive UTC at the database boundary.
    begin_db, now_db = begin.replace(tzinfo=None), now.replace(tzinfo=None)
    def scope(*fields):
        return select(*fields).select_from(Stage).join(Workflow).where(
            Workflow.user_id == owner, Workflow.portfolio == portfolio, Stage.created_at >= begin_db, Stage.created_at < now_db)
    data = Stage.summary_json
    finals = (await db.execute(scope(Stage.id, Stage.workflow_id, Stage.created_at, data["result"])
        .where(of_kind("final"), Stage.status == "completed").order_by(Stage.id.desc()).limit(501))).all()
    revisions = (await db.execute(scope(Stage.id, Stage.workflow_id, Stage.created_at, data["manifest"])
        .where(of_kind("revision"), Stage.status == "completed").order_by(Stage.id.desc()).limit(501))).all()
    if len(finals) > 500 or len(revisions) > 500:
        return {"error": "Too many saved runs; choose a shorter date range.", "screeners": [], "scorecards": []}
    revs = {r.id: r for r in revisions}
    latest = {}
    for f in finals:
        if isinstance(f[3], dict):
            latest.setdefault(f.workflow_id, f)
    missing_ids = {f[3].get("revision_id") for f in latest.values()} - set(revs) - {None}
    if missing_ids:
        pinned = (await db.execute(select(Stage.id, Stage.workflow_id, Stage.created_at, data["manifest"])
            .select_from(Stage).join(Workflow).where(Workflow.user_id == owner, Workflow.portfolio == portfolio,
                Stage.id.in_(missing_ids), Stage.created_at < now_db, of_kind("revision"), Stage.status == "completed"))).all()
        revs.update({r.id: r for r in pinned})
    rev_by_workflow = {}
    for r in revisions:
        if isinstance(r[3], dict):
            rev_by_workflow.setdefault(r.workflow_id, r)
    # A final must use its pinned revision, not a later regenerated publication.
    cohorts = []
    for workflow_id in set(latest) | set(rev_by_workflow):
        f = latest.get(workflow_id)
        r = revs.get(f[3].get("revision_id")) if f else rev_by_workflow.get(workflow_id)
        if not r or r.workflow_id != workflow_id:
            continue
        cohorts.append({"manifest": r[3], "screen_day": utc(r.created_at).astimezone(zone).date().isoformat(),
                        "final_id": f.id if f else None, "final": f[3] if f else None,
                        "final_day": utc(f.created_at).astimezone(zone).date().isoformat() if f else None,
                        "screen_in_range": utc(r.created_at) >= begin})
    listings = {
        row["listing"]
        for cohort in cohorts
        for rows in ((cohort["manifest"] or {}).get("stocks", []), (cohort["final"] or {}).get("rows", []))
        for row in rows
        if isinstance(row.get("listing"), str) and row["listing"]
    }
    phase("frozen_cohorts")
    benchmark, _, prices, calendar = await archived_market_data(db, owner, portfolio, listings=listings)
    phase("legacy_market_packets")
    sessions = sorted(set(calendar) | prices.get(benchmark, {}).keys())
    sessions = [d for d in sessions if d <= end.isoformat()]
    # An absent benchmark bar remains missing rather than shrinking the window.
    latest_bar = max((d for d in prices.get(benchmark, {}) if d <= end.isoformat()), default=None)
    diagnostics = {}
    archive_outcomes, archive_latest, archive_status = await load_outcomes(
        db, portfolio, cohorts, benchmark, now, datetime.now(timezone.utc), horizon, diagnostics=diagnostics)
    phase("verified_market_archive")
    fills, links = await db.run_sync(execution_data, owner, portfolio, start, end)
    phase("execution_attribution")
    result = recommendation_report(cohorts, prices, benchmark, sessions, horizon, latest_bar or "", links,
                                   archive_outcomes=archive_outcomes)
    phase("recommendation_report")
    return {**result, "phase_ms": phase_ms, "start": start.isoformat(), "end": end.isoformat(), "horizon_sessions": horizon,
            "benchmark": benchmark, "latest_archived_benchmark_session": max(filter(None, (latest_bar, archive_latest)), default=None),
            "verified_archive_outcome_windows": len(archive_outcomes), "verified_archive_status": archive_status,
            "verified_archive_diagnostics": diagnostics,
            "workflow_cohorts": len(cohorts), "final_workflows": len(latest),
            "missing_pinned_revisions": sum(f[3].get("revision_id") not in revs for f in latest.values()),
            "execution": fills, "price_basis": (f"Verified archive: {len(archive_outcomes)} complete windows ({archive_status.replace('_', ' ')}); "
                                           "or separate saved version-2 normalized research packets; incomplete windows excluded"
                                           + archive_coverage_label(diagnostics)),
            "recommendation_basis": "Next regular session open to selected horizon close; gross, no assumed execution",
            "execution_basis": "Gross FIFO matched sell fragments only. No open marks, fees or corporate-action adjustments."}

