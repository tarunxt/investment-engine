"""Canonical model imports for SQLAlchemy metadata discovery."""

from app.domains.auth.models import ActivityLog, APIKey, User, UserProfile, UserSession, AuthSessionFamily, AuthRefreshIntent
from app.domains.api_usage.models import (
    ApiUsageAttemptEvent,
    LlmProviderUsageCallRecord,
    LlmProviderUsageDailySnapshot,
)
from app.domains.bullpen_run_audit.models import (
    BullpenRunAuditBlobRecord,
    BullpenRunAuditEventRecord,
    BullpenRunAuditFeedbackRecord,
    BullpenRunAuditFeedbackSubcallRecord,
    BullpenRunAuditFindingRecord,
    BullpenRunAuditFormulaRecord,
    BullpenRunAuditManualCheckRecord,
    BullpenRunAuditRemarkRecord,
    BullpenRunAuditSnapshotRecord,
    BullpenRunAuditStageRecord,
)
from app.domains.bullpen008.models import (
    Bullpen008ContingentExitActivationRecord,
    Bullpen008ContingentExitPolicyRecord,
    Bullpen008DailyEquityBaselineRecord,
    Bullpen008DrawdownEpisodeRecord,
    Bullpen008EvidencePacketRecord,
    Bullpen008JointLossScenarioRecord,
    Bullpen008LossPreventionAuditRecord,
    Bullpen008PnlAttributionRecord,
    Bullpen008QuoteObservationRecord,
    Bullpen008RegimeChangeEpisodeRecord,
    Bullpen008RiskClassificationRecord,
    Bullpen008ScenarioCooldownRecord,
    Bullpen008ScenarioExposureSnapshotRecord,
    Bullpen008ScenarioMembershipRecord,
    Bullpen008PortfolioCertificateRecord,
    Bullpen008RunRecord,
    Bullpen008SettingsRecord,
    Bullpen008StageOutputRecord,
    Bullpen008StateRecord,
)
from app.domains.bullpen_trade_analysis.models import (
    BullpenTradeAnalysisEventLogRecord,
    BullpenTradeAnalysisLlmRecord,
    BullpenTradeAnalysisRecord,
    BullpenTradeAnalysisSnapshotRecord,
)
from app.domains.dashboard.models import DashboardPnlBackfill, DashboardPortfolioDailySnapshot, DashboardUsSessionEstimate
from app.domains.bottom_fishing.evidence_models import BottomFishingIssuerInput, BottomFishingSessionInput
from app.domains.cost_drivers.models import (
    CostCollectionIntent,
    CostRecommendation,
    CostSnapshot,
    TrafficCostRollup,
)
from app.domains.fx_rates.models import FxRate
from app.domains.sports_rankings.models import SportsRankingSnapshot
from app.domains.google_sheets.models import (
    GoogleSheetsAppConfig,
    GoogleSheetsCredential,
)
from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot
from app.domains.portfolio_events.risk_models import PortfolioRiskSnapshot
from app.domains.portfolio_events.native_threat_model import NativeThreatRequest  # noqa: F401
from app.domains.portfolio_trades.models import PortfolioTrade
from app.domains.jobs.models import Job
from app.domains.polymarket.models import PolymarketRedeemAttemptRecord
from app.domains.polymarket_auto_live.models import (
    PolymarketAutoLiveDecisionRecord,
    PolymarketAutoLiveOrderAttemptRecord,
    PolymarketAutoLiveOrderIntentRecord,
    PolymarketAutoLivePositionRecord,
    PolymarketAutoLiveRunRecord,
    PolymarketAutoLiveSettingsRecord,
    PolymarketAutoLiveStateRecord,
)
from app.domains.prompts.models import Prompt
from app.domains.runs.models import (
    AutoRebalanceWorkflow,
    AutoRebalanceWorkflowEvent,
    AutoRebalanceWorkflowStage,
    FinalActionableHistory,
    Run,
    RunJob,
)
from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity
from app.domains.scorecards.technical_outcome_models import TechnicalOutcomeBatch
from app.domains.swing_playbooks.models import SwingPlaybooksRun, SwingPlaybooksSettings
from app.domains.zerodha.audit import ZerodhaAuditLog
from app.domains.zerodha.models import ZerodhaCredential, ZerodhaPortfolioSnapshot
from app.domains.trading_bots.models import UniversalScanSettingsRecord, UniversalScanStateRecord
from app.infrastructure.database.outbox.models import OutboxMessage

__all__ = [
    "BottomFishingIssuerInput",
    "BottomFishingSessionInput",
    "SportsRankingSnapshot",
    "UniversalScanSettingsRecord",
    "UniversalScanStateRecord",
    "Bullpen008ContingentExitActivationRecord",
    "Bullpen008ContingentExitPolicyRecord",
    "Bullpen008DailyEquityBaselineRecord",
    "Bullpen008DrawdownEpisodeRecord",
    "Bullpen008EvidencePacketRecord",
    "Bullpen008JointLossScenarioRecord",
    "Bullpen008LossPreventionAuditRecord",
    "Bullpen008PnlAttributionRecord",
    "Bullpen008QuoteObservationRecord",
    "Bullpen008RegimeChangeEpisodeRecord",
    "Bullpen008RiskClassificationRecord",
    "Bullpen008ScenarioCooldownRecord",
    "Bullpen008ScenarioExposureSnapshotRecord",
    "Bullpen008ScenarioMembershipRecord",
    "ActivityLog",
    "APIKey",
    "AutoRebalanceWorkflow",
    "AutoRebalanceWorkflowEvent",
    "AutoRebalanceWorkflowStage",
    "FinalActionableHistory",
    "BullpenRunAuditBlobRecord",
    "BullpenRunAuditEventRecord",
    "BullpenRunAuditFeedbackRecord",
    "BullpenRunAuditFeedbackSubcallRecord",
    "BullpenRunAuditFindingRecord",
    "BullpenRunAuditFormulaRecord",
    "BullpenRunAuditManualCheckRecord",
    "BullpenRunAuditRemarkRecord",
    "BullpenRunAuditSnapshotRecord",
    "BullpenRunAuditStageRecord",
    "Bullpen008PortfolioCertificateRecord",
    "Bullpen008RunRecord",
    "Bullpen008SettingsRecord",
    "Bullpen008StageOutputRecord",
    "Bullpen008StateRecord",
    "BullpenTradeAnalysisEventLogRecord",
    "BullpenTradeAnalysisLlmRecord",
    "BullpenTradeAnalysisRecord",
    "BullpenTradeAnalysisSnapshotRecord",
    "CostCollectionIntent",
    "CostRecommendation",
    "DashboardPortfolioDailySnapshot",
    "DashboardPnlBackfill",
    "DashboardUsSessionEstimate",
    "CostSnapshot",
    "FxRate",
    "GoogleSheetsAppConfig",
    "GoogleSheetsCredential",
    "IndMoneyUsPortfolioSnapshot",
    "PortfolioTrade",
    "Job",
    "ApiUsageAttemptEvent",
    "LlmProviderUsageCallRecord",
    "LlmProviderUsageDailySnapshot",
    "MarketActionWindow",
    "MarketDailyBar",
    "MarketInstrumentIdentity",
    "TechnicalOutcomeBatch",
    "SwingPlaybooksRun",
    "SwingPlaybooksSettings",
    "OutboxMessage",
    "PolymarketAutoLiveDecisionRecord",
    "PolymarketAutoLiveOrderAttemptRecord",
    "PolymarketAutoLiveOrderIntentRecord",
    "PolymarketAutoLivePositionRecord",
    "PolymarketAutoLiveRunRecord",
    "PolymarketAutoLiveSettingsRecord",
    "PolymarketAutoLiveStateRecord",
    "PolymarketRedeemAttemptRecord",
    "Prompt",
    "Run",
    "RunJob",
    "TrafficCostRollup",
    "User",
    "UserProfile",
    "UserSession",
    "AuthSessionFamily",
    "AuthRefreshIntent",
    "ZerodhaAuditLog",
    "ZerodhaCredential",
    "ZerodhaPortfolioSnapshot",
]

from app.domains.recommendation_audit.models import (  # noqa: F401
    EvidenceRecord, DecisionRecord, VerificationRecord, SpendAccount, SpendAttempt,
)

from app.domains.jobs.admission import JobAdmission  # noqa: F401

from app.domains.portfolio_events.protective_models import (  # noqa: F401
    ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail, ProtectiveMailTest,
)
