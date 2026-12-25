"""Promote reviewed additive schema changes in the contained release."""
from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy import select, text

from app.domains.auth.models import AuthRefreshIntent
from app.domains.bottom_fishing.evidence_models import BottomFishingIssuerInput, BottomFishingSessionInput
from app.domains.dashboard.models import DashboardPnlBackfill, DashboardUsSessionEstimate
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest
from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.portfolio_events.protective_models import (
    ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail, ProtectiveMailTest,
)
from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.runs.models import AutoRebalanceWorkflowEvent
from app.domains.swing_playbooks.models import SwingPlaybooksRun, SwingPlaybooksSettings
from app.domains.zerodha.models import ZerodhaPortfolioSnapshot

from .market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity
from .technical_outcome_models import TechnicalOutcomeBatch

ARCHIVE = "market_evidence_archive_001"
OUTCOMES = "technical_outcome_labels_001"
BOTTOM_FISHING = "bottom_fishing_inputs_001"
PORTFOLIO_TRADES = "portfolio_trades_001"
BUY_HISTORY = "portfolio_trade_order_ref_001"
PORTFOLIO_SESSION = "portfolio_market_session_001"
SWING_PLAYBOOKS = "swing_playbooks_001"
REBALANCE_EVENTS = "rebalance_events_001"
PORTFOLIO_PNL = "dashboard_us_pnl_001"
PNL_BACKFILL = "dashboard_pnl_backfill_001"
PORTFOLIO_RISK = "portfolio_risk_001"
BROWSER_SESSION_REFRESH = "browser_session_refresh_001"
PROTECTIVE_RUNTIME = "protective_runtime_001"
PROTECTIVE_MAIL_TEST = "protective_mail_test_001"
NATIVE_THREAT = "native_threat_relay_001"
REVIEWED_LATEST_REVISIONS = (
    NATIVE_THREAT, PROTECTIVE_MAIL_TEST, PROTECTIVE_RUNTIME, BROWSER_SESSION_REFRESH, PORTFOLIO_RISK,
    PNL_BACKFILL, PORTFOLIO_PNL, REBALANCE_EVENTS,
)
APPROVED_UPGRADES = {
    "jobs_admission_dispatch_001": (
        REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION, BUY_HISTORY,
        PORTFOLIO_TRADES, BOTTOM_FISHING, OUTCOMES, ARCHIVE,
    ),
    ARCHIVE: (
        REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION, BUY_HISTORY,
        PORTFOLIO_TRADES, BOTTOM_FISHING, OUTCOMES,
    ),
    OUTCOMES: (REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION, BUY_HISTORY, PORTFOLIO_TRADES, BOTTOM_FISHING),
    BOTTOM_FISHING: (REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION, BUY_HISTORY, PORTFOLIO_TRADES),
    PORTFOLIO_TRADES: (REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION, BUY_HISTORY),
    BUY_HISTORY: (REBALANCE_EVENTS, SWING_PLAYBOOKS, PORTFOLIO_SESSION),
    PORTFOLIO_SESSION: (REBALANCE_EVENTS, SWING_PLAYBOOKS),
    SWING_PLAYBOOKS: (REBALANCE_EVENTS,),
}


def verify_tables(connection):
    for model in (MarketDailyBar, MarketActionWindow, MarketInstrumentIdentity, TechnicalOutcomeBatch,
                  BottomFishingSessionInput, BottomFishingIssuerInput, PortfolioTrade,
                  ZerodhaPortfolioSnapshot, IndMoneyUsPortfolioSnapshot, SwingPlaybooksRun, SwingPlaybooksSettings,
                  AutoRebalanceWorkflowEvent, DashboardUsSessionEstimate, DashboardPnlBackfill, PortfolioRiskSnapshot,
                  AuthRefreshIntent, ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent,
                  ProtectiveEventUpdate, ProtectiveMail, ProtectiveMailTest, NativeThreatRequest):
        connection.execute(select(model.__table__).limit(0))


def apply(connection, config):
    """Apply reviewed revisions on the release transaction and check their schema."""
    if connection.dialect.name != "postgresql" or not connection.in_transaction():
        raise RuntimeError("A PostgreSQL release transaction is required")
    context = MigrationContext.configure(connection)
    heads = context.get_current_heads()
    if len(heads) != 1:
        raise RuntimeError("Contained schema promotion requires one existing database revision")
    current = heads[0]
    graph = ScriptDirectory.from_config(config)
    if current in REVIEWED_LATEST_REVISIONS[1:]:
        expected = REVIEWED_LATEST_REVISIONS[:REVIEWED_LATEST_REVISIONS.index(current)]
    elif current in APPROVED_UPGRADES:
        expected = (*REVIEWED_LATEST_REVISIONS[:-1], *APPROVED_UPGRADES[current])
    else:
        expected = ()
    if expected:
        path = tuple(revision.revision for revision in graph.iterate_revisions(NATIVE_THREAT, current))
        if path != expected:
            raise RuntimeError("Unexpected revision in the contained schema promotion path")
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL statement_timeout = '45s'"))
        config.attributes["connection"] = connection
        try:
            command.upgrade(config, NATIVE_THREAT)
        finally:
            config.attributes.pop("connection", None)
        if context.get_current_heads() != (NATIVE_THREAT,):
            raise RuntimeError("Contained schema revision was not recorded")
    elif current != NATIVE_THREAT:
        # A later compatible release can use these tables without changing its schema.
        try:
            list(graph.iterate_revisions(current, NATIVE_THREAT))
        except (CommandError, RevisionError) as exc:
            raise RuntimeError("Database revision is outside the approved contained schema upgrade path") from exc
    verify_tables(connection)
