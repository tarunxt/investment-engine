"use client";
import { ExitRiskCell, ExitRiskBanner, useExitCoverage } from "../../_components/broker/ExitScans";
import { BasketV2Navigation, basketV2Enabled, basketV2CompactColumns, type BasketPresentation, type BasketV2Tab } from "@/components/BasketV2Presentation";
import { deliveryCostPaise, fundedZerodhaSelection, zerodhaMinimumCashPaise } from "@/lib/zerodhaCashAllocation";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { useWorkflowRunSelection } from "@/lib/useWorkflowRunSelection";
import {TileRunSelection} from "@/components/shared/TileRunSelection";
import {useScreenerLibrary} from "@/components/screeners/useScreenerLibrary";
import { screenerApi, type WorkflowScreens } from "@/lib/screenerLibrary";
import { WeightDialog, type WeightReceipt } from "@/components/scorecards/WeightDialog";
import type {PackageEdit} from "@/lib/scorecardBoard";
import { InvestorProfile, StrategyRiskHorizonDisclosure } from "@/components/scorecards/InvestorProfile";
import { StrategyRiskHorizon } from "@/components/scorecards/StrategyRiskHorizon";
import { SavedBasketScore } from "@/components/scorecards/SavedBasketScore";
import { BasketScorecardToggle, basketScorecardCells, basketScorecardColumns, basketScorecardHeaders } from "@/components/scorecards/BasketScorecardColumns";
import { technicalProtectionColumnIds, useTechnicalProtectionColumns } from "@/components/scorecards/TechnicalProtectionColumns";
import type { ProtectionPin } from "@/lib/technicalProtection";
import { basketSourceRunIds, bindIndependentBasket, includeFinalListings, indiaBasketSourceNotice, routeIndiaFinal, usableIndiaBasketScore, type BasketScorecard } from "@/lib/scorecardBasket";
import { additionalBoardCards, boardApi, boardChanged, boardEvent, boardWeights, cardLabel, isCsvScorecard, notifyWeightRefresh, type Board, type BoardRunChoices } from "@/lib/scorecardBoard";
import { useScorecardBoard } from "@/components/scorecards/useScorecardBoard";
import { useScorecardRemoval } from "@/components/scorecards/useScorecardRemoval";
import { CustomBoardTiles } from "@/components/scorecards/CustomBoardTiles";
import { cards, isCard, migratedPolicy, scorecardApi, type AvailableOutput, type FinalRow, type CardFinal, type CardKey, type CardPolicy, type CardResult, type FinalCounts } from "@/lib/independentScorecards";
import { ScorecardReview } from "./ScorecardReview";
import { useReviewDialog } from "@/hooks/useReviewDialog";
import { ZerodhaRunGate } from "@/components/shared/ZerodhaRunGate";
import { defaultStageModelKeys, getCompatibleTargets, isModelStage, usesSingleScorecardJob, previousBrowserSelection, resolveStageModelKeys, type ModelStage } from "@/lib/workflowStageModels";
import { acquireZerodhaLogin } from "@/lib/zerodhaLoginArbitration";
import { captureWorkflowOwner, isCurrentWorkflowOwner, onWorkflowOwnerInvalidated, requireWorkflowOwner, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { recordWorkflowObservation, type WorkflowRetryObservation } from "@/lib/rebalanceWorkflowEvents";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import type { WorkflowSurface } from "@/app/console/_components/WorkflowSurfaceHost";
import { IndMoneySnapshotDialog } from "./IndMoneySnapshotDialog";
import { readIndmoneySnapshotSource } from "@/lib/indmoneySnapshotSource";

import { AnalysisOnlyRunControl, RunSideEffectPolicyNotice } from "@/components/shared/AnalysisOnlyRunControl";

import { WorkflowStageLedger, WorkflowStageLedgerViews, type WorkflowLedgerView } from "@/components/shared/WorkflowStageLedger";
import { WorkflowRunBoundary } from "@/app/console/automated-rebalance/_components/WorkflowRunBoundary";

import { usePairedBasketCapture, type PairedBasketCapture } from "@/lib/pairedBasketCapture";
import { workflowRanking } from "@/lib/workflowScorecardRanking";
import { type WorkflowStageKey, type StageState, type StageErrorDetail, type StageInfo, STAGE_ORDER, STAGE_METADATA, getStageTileLabel, parseTimestampMs, formatDuration, formatInrCost, WorkflowStageTile } from "@/components/shared/WorkflowStageTile";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { scorecardHref, type ScorecardTab } from "@/lib/scorecardNavigation";
import { ScorecardScreen, ScorecardEvidenceDialog } from "./ScorecardScreen";
import { STANDARD_ACTION_ROW_CLASS, STANDARD_ACTION_ORDER, parseActionLabel } from "@/lib/actionColorScheme";
import { AutomatedRebalanceReliabilityBridge } from "@/app/console/automated-rebalance/_components/AutomatedRebalanceReliabilityBridge";
import { InputEvidenceRows, InputEvidenceSummary } from "./InputEvidenceRows";
import { threatInputRationale } from "./threatInputRationale";
import { PromptTemplateDialog } from "@/app/console/automated-rebalance/_components/PromptTemplateDialog";
import { SavedOutputDialog } from "@/components/shared/SavedOutputDialog";
import { BasketResizeHandles } from "@/components/BasketResizeHandles";
import { ZerodhaBasketLoading } from "@/components/ZerodhaBasketLoading";
import { ZerodhaBasketReceipt } from "@/components/ZerodhaBasketReceipt";
import { basketAffordabilityIssue, basketAttemptKey, basketResponseIssue, definitiveBasketRejection, kiteOrderReadNeedsConnection, kiteOrdersAreTerminal, fundedIndMoneySelection, pastKiteBasketSession, unsettledDeliveryBuy, UNSETTLED_DELIVERY_BUY } from "@/lib/basketSubmissionSafety";
import { useKiteBasketReconciliation } from "@/hooks/useKiteBasketReconciliation";
import { useBasketSubmissionSafety } from "@/hooks/useBasketSubmissionSafety";
import { chunkKitePublisherBasket as chunkZerodhaBasketOrders, getZerodhaPublisherApiKey, postKitePublisherBasket, ZERODHA_KITE_PUBLISHER_BATCH_SIZE } from "@/lib/kitePublisherBasket";
import { BasketDraftUnits } from "@/components/BasketDraftUnits";
import { BasketStrategySetups } from "@/components/BasketStrategySetups";
import { defaultStrategyAllocation, readStrategyAllocation, screenerStrategy, strategySetups, type StrategyAllocationDraft, type StrategySetup } from "@/lib/basketStrategyAllocation";
import type { DisplayParameters } from "@/lib/basketDisplayCalculations";
import { usEquitySession } from "@/lib/usEquitySession";
import { BasketModalLayer } from "@/components/BasketMetricPopup";
import { BasketMarketClosedNotice } from "@/components/BasketMarketClosedNotice";
import { draftDirection, nonTradePreviewStatus, suggestedDraftUnits, editableDraftAmount, editableDraftIssues, type BasketDraftContext } from "@/lib/basketEditableDraft";
import { useAuth } from "@/hooks/useAuth";
import { readBasketColumnLayout, writeBasketColumnLayout, emptyBasketColumnLayout, type BasketColumnLayout } from "@/lib/basketColumnPreferences";
import { useBasketDisplayQuotes, useBasketDisplayCalculations } from "@/components/BasketDisplayCalculations";
import { BasketEntryDetails, BasketEntrySummary } from "@/components/BasketEntryReview";
import { useBasketChartReview } from "@/hooks/useBasketChartReview";
import { useBasketSelectionPilot } from "@/hooks/useBasketSelectionPilot";
import { basketEntryQuoteExpires, getBasketEntryReview, type BasketEntryReview } from "@/lib/ogBasketEntry";
import { ScreenerProvenanceDetails } from "@/components/screeners/ScreenerProvenanceDetails";
import { BASKET_QUOTE_MAX_AGE_MS, basketActionGroup, indmoneyBasketHolding, kiteWeightContext, kiteHoldingQuantity, stockIdentity, validDisplayPrice, verifiedFetchedDisplayQuote, formatBasketDisplayCurrency, displayScoreAccepted, toggleVisibleSelection, verifiedDisplayQuote } from "@/lib/basketDisplayCalculations";
import { PortfolioParametersTile } from "@/components/PortfolioParametersTile";
import { portfolioParameterAssets, portfolioParameterMargin } from "@/lib/portfolioParameters";
import { checkSwingRequestBudget, collectPreflightErrors, parseWorkflowSpendLimit, type PreflightCheck } from "@/lib/rebalancePreflight";
import { activePairRecovery, pairwiseIsActive, pairwiseOutputSummary, parsePairwiseBudget } from "@/lib/pairwisePresentation";
import { resolveTechnicalPriceEvidence } from "@/lib/technicalPriceEvidence";
import { auditResponseHashes } from "@/services/recommendationAudit";
import { WholeShareTrimChoice } from "@/components/WholeShareTrimChoice";
import { BasketUnitsPopup } from "@/components/BasketUnitsPopup";
import { type ChurnPolicyDraft, useAntiChurningReview, churnColumns, churnHeaders, churnCells, directionalBlockerReason, AntiChurningRiskControls, AntiChurningReplay } from "@/components/BasketAntiChurning";
import { BasketChurnSettings } from "@/components/BasketChurnSettings";
import { reconcileRawExits } from "@/lib/basketExitReconciliation";
import { BasketColumnTable, BasketColumnPicker, BasketColumnRename } from "@/components/BasketColumnPicker";
import { BuyHistoryTools, buyHistoryCells, buyHistoryColumns, buyHistoryHeaders, buyHistoryTransactionRows, useBasketBuyHistory } from "@/components/BasketBuyHistory";
import { basketBuyHistory, basketBuyHoldings, basketBrokerBuyCoverage, recoverSavedUsBuyHoldings, selectBasketBuyHistorySnapshot, brokerReconciliationSnapshot, partialUsBuyHistoryReceipt, type PartialUsBuyHistoryReceipt } from "@/lib/basketBuyHistory";
import {PortfolioTradeReconciliation} from "@/components/PortfolioTradeReconciliation";
import {PartialUsBuyHistory} from "@/components/PartialUsBuyHistory";
import { FreezeBasketButton, type ApprovalRow } from "@/components/BasketExecutionTracker";
import type { BasketUnitsTrace } from "@/lib/basketUnitsExplanation";
import { useWorkflowConfiguration } from "@/app/console/_components/WorkflowConfiguration";
import { mergeStageEvidence, swingRecommendationCounts } from "@/lib/stockFlowEvidence";
import { classifyWorkflowLlmJob as classifyRunOutputJob } from "@/lib/workflowLlmEvidence";
import { assertWholeShareOrdersReviewed, isWholeShareOrderSelectable, needsWholeShareTrimReview, type WholeShareChoice } from "@/lib/wholeShareReview";
import {
  Fragment,
  type ComponentProps,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { formatRebalanceCost, knownCost, sumRebalanceCosts, type StageCost } from "@/lib/rebalanceCost";
import { useRebalanceCostQuote } from "@/hooks/useRebalanceCostQuote";
import {
  formatUsdAsVerifiedInr,
  isVerifiedFxRate,
} from "@/lib/fxPresentation";
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, FileSpreadsheet, History, Info, Loader2, Pause, Play, X } from "lucide-react";

import {
  FinalActionablesConsole,
  buildConsensusRows,
  buildDashboardActionRows,
  buildHistoricalDashboardActionRows,
  buildTechnicalScanMap,
  buildTechnicalScanPrompt,
  ConsensusBreakupButton,
  ScoreMatrixButton,
  ScoreMatrixModal,
  StockDetailsButton,
  getTechnicalScanForStock,
  getScoreMatrixValidationSummary,
  normalizeScoreMatrixFormulaConfig,
  type ScoreMatrixFormulaConfig,
  type ActionCategory,
  type ActionEstimate,
  extractRebalanceInputFingerprint,
  fetchAllFullRuns,
  fetchDashboardRecentFullRuns,
  isCompletedRebalanceRun,
  type DashboardActionRow,
  type HistoricalDashboardActionRow,
  type ScoreMatrixDetail,
  type StockDetailsData,
  type TechnicalScanResult,
  type StockConsensus,
} from "@/app/console/_components/FinalActionablesConsole";
import { PublishedStockFlow } from "@/components/scorecards/PublishedStockFlow";
import { workflowStartTimestamp, validWorkflowTimestamp } from "@/lib/workflowStartTimestamp";
import { claimIndiaCoordinator, claimIndmoneyCoordinator, clearIndiaCheckpoint, readIndiaCheckpoint, saveIndiaCheckpoint, clearUsRuleCheckpoint, readUsRuleCheckpoint, saveUsRuleCheckpoint, isUsRuleOnlyPlan, type IndiaWorkflowCheckpoint } from "@/lib/indiaWorkflowCheckpoint";
import { SavedWorkflowControls, activeExecution, workflowControlKey } from "@/components/scorecards/SavedWorkflowControls";
import { Button } from "@/components/ui/button";
import { TradingViewSymbolLink, tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import { TradingViewUrlListButton } from "@/components/shared/TradingViewUrlListButton";
import { LlmModelMixControls } from "@/components/shared/LlmModelMixControls";
import { StandardLlmOutputRenderer } from "@/components/shared/StandardLlmOutputRenderer";
import {
  INDMONEY_DASHBOARD_SYNC_NOW_EVENT,
  ZERODHA_DASHBOARD_SYNC_NOW_EVENT,
} from "./dashboardEvents";
import { ModelPickerDialogFrame } from "@/components/shared/ModelPickerDialogFrame";
import { LlmModelSelectionPanel } from "@/components/shared/LlmModelSelectionPanel";
import {
  assertIndmoneyHoldingsSnapshot,
  buildRebalanceInputBundle,
  buildRebalancePrompt,
  ensureRebalanceFlowMarker,
  getPreviousMarketClose,
  getRebalanceDefaultExportSheetName,
} from "@/lib/rebalance";
import {
  buildOgSwingTradePrompt,
  getSwingTradeDefaultExportSheetName,
  readSwingScanSettings,
  swingScanSettingsKey,
  type SwingTradeMarket,
} from "@/lib/swingTrade";
import {
  buildDefaultZerodhaBasketSelection,
  syncZerodhaBasketBuySelection,
  type ZerodhaBasketSelectableOrder,
} from "@/lib/zerodhaBasketSelection";
import { getAutoRebalanceRunDisplayLabel, getRunDetailPathFromPrompt } from "@/lib/runPresentation";
import { apiService as workflowApiService } from "@/services/api";
import { APIError, NetworkError, apiService } from "@/services/api";
import { getAnalysisRunIdentity, isAnalysisRunForStage } from "@/lib/rebalanceRunIdentity";
import { loadRebalanceCostRunSummaries, REBALANCE_COST_THREAT_LIMIT } from "@/lib/rebalanceCostHistory";
import { buildOutputSourceJobs } from "@/lib/outputSourceJobs";
import {
  AutoRebalanceAuditSession,
  assertAutoRebalanceRunMetadata,
  autoRebalanceAuditKey,
  actionablesActivityKey,
  announceActionablesActivity,
  restoreAutoRebalanceAuditState,
  type AutoRebalanceAuditState,
} from "@/lib/autoRebalanceAudit";
import {
  technicalInputPlanIssue,
  canRecoverSavedStage2,
  canResumeSavedPartialNative,
  deduplicateStageRunInputs,
  getSelectedStageRunIds,
  selectStageRunInputs,
  type ThreatStageInput,
} from "@/lib/rebalanceStageInputs";
import { readWorkflowSnapshot, workflowSnapshotKey } from "@/lib/workflowCompatibility";
import { URLs } from "@/lib/urls";
import { parseApiTimestamp, formatApiTimestamp, formatCompactQuoteTime, formatCompactStageTime } from "@/lib/datetime";
import { resolveUsIdentity } from "@/lib/usSecurityIdentity";
import { INDIA_TIMEZONE } from "../_context";
import { cn } from "@/lib/utils";
import type {
  IndMoneyUsPortfolioSnapshotCreateRequest,
  JobResponse,
  PortfolioAnalysisHistoryItem,
  ZerodhaPortfolioSnapshotDetail,
  ZerodhaPortfolioOverviewResponse,
  ZerodhaBasketReconciliation,
  IndMoneyUsThreatAnalysis,
  IndMoneyUsPortfolioSnapshotDetail,
  ProviderInfo,
  ProviderModelTarget,
  RunCreate,
  AutoRebalanceHistoryItemResponse,
  WorkflowSpendLimit,
  AutoRebalanceRunMetadata,
  AutoRebalanceStageKey,
  RunListItem,
  RunResponse,
  ZerodhaThreatAnalysis,
} from "@/types/api";
import { normalizeError } from "./dashboardOverviewUtils";
import {
  RebalanceStockFlowDialog,
  RebalanceStockFlowTrigger,
  fetchRebalanceStockFlowSource,
  type RebalanceStockFlowPortfolio,
} from "./StockFlowTabs";

type WorkflowPortfolio = "zerodha" | "indmoneyUs";

type InputSelectionStage =
  | "threats"
  | "swing"
  | "rebalance"
  | "technical"
  | "actionables";
type InputSelectionCandidate = {
  id: string;
  source: "next" | "threat" | "run-job";
  label: string;
  jobNo: string;
  timestamp: string | null;
  status: string;
  costUsd: number | null;
  error: string | null;
  run?: RunResponse;
  jobId?: number;
  content?: string | null;
  market?: SwingTradeMarket;
};
type RunOutputJobStatus = "completed" | "partial" | "failed" | "other";

type AutoRebalanceCostBreakdownItem = {
  id: string;
  stage: Exclude<WorkflowStageKey, "sync" | "actionables">;
  sourceType: "run" | "job";
  runId?: number | null;
  jobId?: number | null;
  runPrompt?: string | null;
  timestamp: string | null;
  provider: string;
  model: string;
  status: string;
  costUsd: number | null;
  llmCount: number;
  autoRebalancePortfolio?: string | null;
  autoRebalanceSequence?: number | null;
  autoRebalanceLabel?: string | null;
};

type AutoRebalanceScanGroup = {
  id: string;
  portfolio: WorkflowPortfolio;
  timestamp: string | null;
  totalCostUsd: number;
  label: string;
  sequence: number;
  items: AutoRebalanceCostBreakdownItem[];
};

type StageLlmHistoryEntry = {
  id: string;
  runId: number;
  jobId: number;
  timestamp: string | null;
  provider: string;
  model: string;
  runtime: string | null;
  costUsd: number | null;
  status: RunOutputJobStatus;
  rawStatus: string;
};
type HistoricalLlmCostMapInr = Record<string, number>;

type ZerodhaBasketOrderKind = "Market" | "Limit" | "After market";
type ZerodhaBasketOrderPercent = number;
type ZerodhaBasketSubmission = {
  executionMode: ZerodhaExecutionMode;
  redirected: number;
  basketCount: number;
  clipboardCopied: boolean;
  orders: ZerodhaBasketPreviewOrder[];
  placedOrderIds?: string[];
  executionPricesByOrderId?: Record<string, number>;
  brokerOutcome?: string;
  brokerOutcomeHasExceptions?: boolean;
  phase?: "sell_first" | "buy_after_sell" | "single_side";
  skippedOrderIds?: string[];
  messages?: string[];
};
function kiteBasketSubmission(receipt: ZerodhaBasketReconciliation, preview: ZerodhaBasketPreviewOrder[]): ZerodhaBasketSubmission {
  const fills = receipt.orders.filter(row => row.filled_quantity > 0);
  const matched = preview.flatMap(order => {
    const receipt = fills.find(row => row.exchange === order.exchange && row.tradingsymbol === order.symbol && row.transaction_type === order.side);
    return receipt ? [{order,receipt}] : [];
  });
  const filled = receipt.orders.filter(row => row.status === "COMPLETE").length;
  const rejected = receipt.orders.filter(row => row.status === "REJECTED").length;
  const cancelled = receipt.orders.filter(row => row.status === "CANCELLED").length;
  const partial = fills.length - filled;
  const outcomes = [
    `${filled} filled`,
    ...(partial ? [`${partial} partially filled`] : []),
    ...(rejected ? [`${rejected} rejected`] : []),
    ...(cancelled ? [`${cancelled} cancelled`] : []),
    ...(receipt.declined ? [`${receipt.declined} declined at submission`] : []),
    ...(receipt.skipped ? [`${receipt.skipped} skipped or reduced`] : []),
  ];
  return {
    executionMode: "direct_market", redirected: fills.length, basketCount: 0, clipboardCopied: false,
    orders: matched.map(({order}) => order),
    placedOrderIds: matched.map(({order}) => order.id),
    executionPricesByOrderId: Object.fromEntries(matched.flatMap(({order,receipt}) =>
      receipt.average_price > 0 ? [[order.id, receipt.average_price]] : [])),
    brokerOutcome: `Reconciled with Kite · ${outcomes.join(" · ")}`,
    brokerOutcomeHasExceptions: Boolean(rejected || cancelled || receipt.skipped || receipt.declined),
  };
}
type ZerodhaBasketPreviewOrder = {
  draftContext?: BasketDraftContext;
  id: string;
  exchange: string;
  symbol: string;
  action: ActionCategory;
  side: "BUY" | "SELL";
  units: number | null;
  baseUnits: number | null;
  currentUnits: number | null;
  price: number | null;
  lastPrice: number | null;
  amount: number | null;
  availableBalance: number | null;
  percent: ZerodhaBasketOrderPercent;
  orderKind: ZerodhaBasketOrderKind;
  stock: StockConsensus;
  detail: ScoreMatrixDetail;
  technicalScan: TechnicalScanResult | null;
  allowFractionalUnits?: boolean;
  wholeShareReview?: WholeShareChoice;
  unitsTrace?: BasketUnitsTrace;
};
type WorkflowState = Record<WorkflowStageKey, StageInfo>;
type IndMoneySyncMode = "reuse" | "paste";
type PromptPreviewStage = "threats" | "swing" | "rebalance" | "technical";

type SavedModelMix = {
  id: string;
  name: string;
  targets: string[];
};
type ZerodhaBasketRequest =
  | { sequence: number; formula: ScoreMatrixFormulaConfig }
  | { selectedCards: string[]; liveSequence?: number; workflowActive?: boolean };

const MODEL_MIX_STORAGE_KEY = "investment-engine:model-mixes:v1";
const POLL_INTERVAL_MS = 3000;
const MAX_ZERODHA_SYNC_POLLS = 30;
const ZERODHA_AUTH_STATUS_POLL_MS = 500;
const ZERODHA_AUTH_CLOSE_GRACE_MS = 15_000;
const ZERODHA_AUTH_TIMEOUT_MS = 5 * 60 * 1000;
const ZERODHA_SYNC_AUTH_RETRY_DELAY_MS = 1_000;
const workflowPortfolios = ["zerodha", "indmoneyUs"] as const;

function newWorkflowExecution() {
  return {
    executing: false,
    paused: false,
    cancelled: false,
    jobs: [] as Array<{ kind: "run" | "job"; id: number }>,
  };
}
const WORKFLOW_COMPLETION_RESET_DELAY_MS = 10000;

class RecordedWorkflowStageFailure extends Error {
  readonly originalError: unknown;

  constructor(message: string, originalError: unknown) {
    super(message);
    this.name = "RecordedWorkflowStageFailure";
    this.originalError = originalError;
  }
}

const COST_BEARING_STAGES: WorkflowStageKey[] = [
  "threats",
  "swing",
  "rebalance",
  "technical",
  "pairwise",
];

function initialWorkflowState(): WorkflowState {
  return STAGE_ORDER.reduce((acc, stage) => {
    acc[stage] = { state: "idle" };
    return acc;
  }, {} as WorkflowState);
}

type ActiveWorkflowMetadata = AutoRebalanceRunMetadata & { reservationStartedAt?: string; notificationSuppressionConfirmed?: boolean; confirmedBudget?: WorkflowSpendLimit };

type PersistedWorkflow = {
  states: Record<WorkflowPortfolio, WorkflowState>;
  runningPortfolio: WorkflowPortfolio | null;
  specificMode: Record<WorkflowPortfolio, boolean>;
  selectedStages: Record<WorkflowPortfolio, WorkflowStageKey[]>;
  selectedInputs?: Record<
    WorkflowPortfolio,
    Partial<Record<InputSelectionStage, string[]>>
  >;
  activeAutoRebalanceMetadata?: Partial<
    Record<WorkflowPortfolio, ActiveWorkflowMetadata>
  >;
  auditStates?: Partial<Record<WorkflowPortfolio, AutoRebalanceAuditState>>;
  savedAt: string;
};

function buildInitialStates() {
  return {
    zerodha: initialWorkflowState(),
    indmoneyUs: initialWorkflowState(),
  };
}

// Older tabs may have persisted history fields on upcoming/running stages.
// Keep polling identity and terminal current failures; refresh running metrics
// from that exact job instead of trusting fields inherited by older code.
function restoreCurrentWorkflowStages(stages: WorkflowState): WorkflowState {
  return STAGE_ORDER.reduce((next, stage) => {
    const info = stages[stage];
    next[stage] = info.state === "idle" || info.state === "queued"
      ? { state: info.state }
      : info.state === "running"
        ? { state: info.state, activeRunId: info.activeRunId, startedAt: info.startedAt, runStatus: info.runStatus }
        : info;
    return next;
  }, {} as WorkflowState);
}

function readPersistedWorkflow(portfolio: WorkflowPortfolio, tabOwner?: number): PersistedWorkflow | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = tabOwner === undefined
      ? readWorkflowSnapshot(window.localStorage, portfolio)
      : window.sessionStorage.getItem(workflowSnapshotKey(portfolio) + ":" + tabOwner);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PersistedWorkflow;
    if (!parsed?.states?.zerodha || !parsed?.states?.indmoneyUs) return null;
    for(const portfolio of ["zerodha","indmoneyUs"] as const) parsed.states[portfolio].pairwise ??= {state:"idle"};
    return parsed;
  } catch {
    return null;
  }
}

function persistWorkflow(portfolio: WorkflowPortfolio, snapshot: PersistedWorkflow, owner: number) {
  if (typeof window === "undefined") return;
  try {
    const key = workflowSnapshotKey(portfolio);
    const serialized = JSON.stringify(snapshot);
    window.localStorage.setItem(key, serialized);
    if (portfolio === "indmoneyUs") {
      const tabKey = key + ":" + owner;
      if (snapshot.runningPortfolio) window.sessionStorage.setItem(tabKey, serialized);
      else window.sessionStorage.removeItem(tabKey);
    }
  } catch {
    // Progress persistence is best-effort; the visible in-memory state remains authoritative.
  }
}

function hasRestorableRunningWorkflow(
  persisted: PersistedWorkflow | null,
  portfolio: WorkflowPortfolio | null | undefined,
) {
  if (!persisted || !portfolio) return false;
  return STAGE_ORDER.some((stage) => {
    const state = persisted.states?.[portfolio]?.[stage]?.state;
    return state === "queued" || state === "running";
  });
}

function getRestorableRunningPortfolio(persisted: PersistedWorkflow | null) {
  return hasRestorableRunningWorkflow(persisted, persisted?.runningPortfolio)
    ? (persisted?.runningPortfolio ?? null)
    : null;
}

function hasActiveWorkflowStage(
  portfolio: WorkflowPortfolio,
  states: Record<WorkflowPortfolio, WorkflowState>,
) {
  return STAGE_ORDER.some((stage) =>
    ["queued", "running"].includes(states[portfolio][stage].state),
  );
}

function getQueuedStages(
  portfolio: WorkflowPortfolio,
  states: Record<WorkflowPortfolio, WorkflowState>,
  runningPortfolio: WorkflowPortfolio | null,
  specificMode: Record<WorkflowPortfolio, boolean>,
  selectedStages: Record<WorkflowPortfolio, Set<WorkflowStageKey>>,
) {
  if (runningPortfolio !== portfolio) return new Set<WorkflowStageKey>();
  const runningIndex = STAGE_ORDER.findIndex(
    (stage) => states[portfolio][stage].state === "running",
  );
  const activeIndex = runningIndex >= 0 ? runningIndex : -1;
  return new Set(
    STAGE_ORDER.filter((stage, index) => {
      const info = states[portfolio][stage];
      if (info.state !== "idle" && info.state !== "queued") return false;
      if (index <= activeIndex) return false;
      return specificMode[portfolio]
        ? selectedStages[portfolio].has(stage)
        : true;
    }),
  );
}

function sleep(ms: number): Promise<void> {
  return new Promise<void>((resolve) => window.setTimeout(resolve, ms));
}

function isZerodhaAuthPropagationError(error: unknown) {
  if (error instanceof APIError && [401, 403, 409, 425].includes(error.status)) {
    return true;
  }
  return /(?:zerodha|kite).*(?:session|token|connect|login)|(?:session|token).*(?:expired|missing|not\s+found|not\s+connected)/i.test(
    normalizeError(error),
  );
}

async function confirmZerodhaConnectionReady(
  timeoutMs = ZERODHA_AUTH_CLOSE_GRACE_MS,
  owner: WorkflowOwner | null = captureWorkflowOwner(),
) {
  requireWorkflowOwner(owner);
  const ownerApi = workflowOwnedApi(apiService, owner);
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown = null;
  while (Date.now() < deadline) {
    requireWorkflowOwner(owner);
    try {
      const status = await ownerApi.zerodhaStatus();
      if (status.connected) return status;
      lastError = new Error("Kite login returned successfully, but the Zerodha session is not active yet.");
    } catch (error) {
      requireWorkflowOwner(owner);
      lastError = error;
    }
    await sleep(ZERODHA_AUTH_STATUS_POLL_MS);
    requireWorkflowOwner(owner);
  }
  throw new Error(`Kite login could not be confirmed by Cred-X within ${Math.round(timeoutMs / 1000)} seconds: ${normalizeError(lastError)}`);
}

async function queueZerodhaPortfolioSyncWithAuthRetry(owner: WorkflowOwner | null = captureWorkflowOwner()) {
  requireWorkflowOwner(owner);
  const ownerApi = workflowOwnedApi(apiService, owner);
  try {
    return await ownerApi.zerodhaSyncPortfolio();
  } catch (error) {
    requireWorkflowOwner(owner);
    if (!isZerodhaAuthPropagationError(error)) throw error;
    await confirmZerodhaConnectionReady(undefined, owner);
    requireWorkflowOwner(owner);
    await sleep(ZERODHA_SYNC_AUTH_RETRY_DELAY_MS);
    requireWorkflowOwner(owner);
    return ownerApi.zerodhaSyncPortfolio();
  }
}

function formatTimestamp(value?: string | null) {
  return formatApiTimestamp(value, {
    emptyValue: "Not available",
    locale: "en-IN",
    timeZone: INDIA_TIMEZONE,
    timeZoneName: "short",
  });
}

function getStageLabel(stage: WorkflowStageKey, state: StageState) {
  if (state === "running") return STAGE_METADATA[stage].running;
  if (state === "queued") return STAGE_METADATA[stage].idle;
  if (state === "completed") return STAGE_METADATA[stage].completed;
  return STAGE_METADATA[stage].idle;
}

function getInputStatusBadgeClass(status?: string | null) {
  const normalized = (status || "").toLowerCase();
  if (["reserved", "queued", "pending"].includes(normalized)) {
    return "bg-blue-50 text-blue-700 ring-blue-200";
  }
  if (normalized === "partial") {
    return "bg-amber-50 text-amber-700 ring-amber-200";
  }
  if (normalized === "completed" || normalized === "synced" || normalized === "parsed") {
    return "bg-emerald-50 text-emerald-700 ring-emerald-200";
  }
  if (normalized === "failed" || normalized === "error") {
    return "bg-red-50 text-red-700 ring-red-200";
  }
  return "bg-slate-100 text-slate-700 ring-slate-200";
}

function hasExceededCurrentQuotaError(error: string | null | undefined) {
  return /exceeded\s+your\s+current\s+quota/i.test(error ?? "");
}

function shouldShowQuotaLlmSwitchWarning(
  stages: Record<WorkflowStageKey, StageInfo>,
) {
  return hasExceededCurrentQuotaError(stages.threats.error);
}

function getLlmSelectorScanLabel(
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio | null,
) {
  const marketLabel =
    portfolio === "zerodha" ? "India" : portfolio === "indmoneyUs" ? "US" : "";
  return [STAGE_METADATA[stage].idle, marketLabel].filter(Boolean).join(" ");
}

function getLlmSelectorTitle(
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio | null,
  costInr?: number | null,
) {
  const scanLabel = getLlmSelectorScanLabel(stage, portfolio);
  const costLabel = formatInrCost(costInr);
  return `Select LLMs- ${scanLabel}${costLabel !== "n/a" ? ` (Cost incurred: ${costLabel})` : ""}`;
}

function readFailureDiagnostics(
  metadata: unknown,
): Partial<StageErrorDetail> {
  const metadataRecord =
    metadata && typeof metadata === "object" && !Array.isArray(metadata)
      ? (metadata as Record<string, unknown>)
      : null;
  const raw =
    metadataRecord?.failure_diagnostics &&
    typeof metadataRecord.failure_diagnostics === "object" &&
    !Array.isArray(metadataRecord.failure_diagnostics)
      ? (metadataRecord.failure_diagnostics as Record<string, unknown>)
      : null;
  if (!raw) return {};
  const stringValue = (key: string) =>
    typeof raw[key] === "string" && raw[key] ? (raw[key] as string) : null;
  const numberValue = (key: string) =>
    typeof raw[key] === "number" && Number.isFinite(raw[key])
      ? (raw[key] as number)
      : null;
  return {
    provider: stringValue("provider"),
    model: stringValue("model"),
    jobId: numberValue("job_id"),
    runId: numberValue("run_id"),
    httpStatus: numberValue("http_status"),
    providerResponseBody: stringValue("provider_response_body"),
    correlationId: stringValue("correlation_id"),
    exceptionType: stringValue("exception_type"),
    traceReference: stringValue("trace_reference"),
    retrySafe: typeof raw.retry_safe === "boolean" ? raw.retry_safe : null,
    attempt: numberValue("attempt"),
  };
}

function summarizeRun(run: RunResponse) {
  const jobs = run.run_jobs?.map((link) => link.job).filter((job): job is JobResponse => Boolean(job)) ?? [];
  const firstJob = jobs[0];
  const jobCosts = jobs.map(job => job.estimated_cost).filter(knownCost);
  const failedJobs = jobs.filter(
    (job) => classifyRunOutputJob(job) === "failed",
  );
  const failedJob = failedJobs[0];
  const errorDetails: StageErrorDetail[] = failedJobs
    .map((job): StageErrorDetail => {
      const diagnostics = readFailureDiagnostics(job.runtime_metadata_json);
      return {
        ...diagnostics,
        provider: diagnostics.provider ?? job.provider ?? null,
        model: diagnostics.model ?? job.model ?? null,
        message: job.error_message?.trim() || `LLM job #${job.id} ended with status "${job.status || "failed"}".`,
        status: job.status ?? null,
        jobId: diagnostics.jobId ?? job.id ?? null,
        runId: diagnostics.runId ?? run.id,
      };
    })
    .filter((detail) => detail.message.trim());
  if (run.export_error?.trim()) {
    errorDetails.unshift({
      provider: null,
      model: null,
      message: run.export_error.trim(),
      status: run.export_status ?? null,
      jobId: null,
    });
  }
  const primaryError =
    run.export_error?.trim() ||
    failedJob?.error_message?.trim() ||
    errorDetails[0]?.message ||
    null;
  return {
    completedAt: run.updated_at ?? firstJob?.updated_at ?? run.created_at,
    distinctModels: jobs.length && jobs.every(job => job.model?.trim())
      ? new Set(jobs.map(job => job.model.trim().toLowerCase())).size : undefined,
    provider: jobs.length > 1 ? `${jobs.length} jobs` : firstJob?.provider,
    model: jobs.length > 1 ? [...new Set(jobs.map(job => job.model).filter(Boolean))].join(", ") : firstJob?.model,
    runStatus: failedJobs.length && jobs.some(job => job.status === "completed") ? "partial" : run.status,
    exportStatus: run.export_status ?? firstJob?.export_status,
    costUsd: jobCosts.length ? jobCosts.reduce((sum, cost) => sum + cost, 0) : null,
    costIncomplete: jobCosts.length < jobs.length,
    error: primaryError,
    partialNotice: jobs.some(job => classifyRunOutputJob(job) === "partial")
      ? "LLM output is partially used: available rows and values are retained; missing or unaligned values are excluded from calculations." : null,
    errorDetails,
  };
}

function summarizeThreat(
  analysis: ZerodhaThreatAnalysis | IndMoneyUsThreatAnalysis,
) {
  const errorMessage = analysis.error_message?.trim() ?? null;
  const diagnostics = readFailureDiagnostics(analysis.runtime_metadata_json);
  const evidence = analysis.report?.tables.find(table => table.key === "threat_score_evidence");
  const evidenceCoverage = evidence?.columns.includes("Disposition")
    ? `${evidence.rows.filter(row => row.Disposition === "Accepted").length}/${evidence.rows.length} rows accepted`
    : undefined;
  const paired = analysis.report?.tables.find(table => table.key === "pairwise_scores")?.rows;
  const portfolioRisk = analysis.report?.tables.find(table => table.key === "portfolio_threat_score")?.rows[0];
  const assessed = analysis.report?.tables.find(table => table.key === "stock_threat_scores")?.rows;
  const coverage = assessed ? ` · ${assessed.filter(row => row["Stock Threat /100"] !== "Unknown").length} of ${assessed.length} listings scored` : "";
  const validPairs = paired?.reduce((n, row) => n + Number(row["Valid comparisons"]), 0);
  const expectedPairs = paired?.reduce((n, row) => n + Number(row.Expected), 0);
  return {
    evidenceCoverage,
    pairStatus: expectedPairs && Number.isFinite(expectedPairs) && validPairs != null && Number.isFinite(validPairs)
      ? validPairs === expectedPairs ? "completed" as const : "partial" as const
      : undefined,
    pairCoverage: validPairs == null || expectedPairs == null ? undefined : `${validPairs / 2} / ${expectedPairs / 2} comparisons`,
    portfolioThreat: portfolioRisk ? `${portfolioRisk["Portfolio Threat /100"]} / 100 · ${portfolioRisk["Assessed value"]} of holdings value assessed${coverage}` : undefined,
    completedAt: analysis.updated_at ?? analysis.created_at,
    provider: analysis.provider,
    model: analysis.model,
    jobId: analysis.job_id ?? null,
    runStatus: analysis.status,
    exportStatus: null,
    costUsd: analysis.estimated_cost ?? null,
    error: analysis.error_message ?? null,
    errorDetails: errorMessage
      ? [
          {
            ...diagnostics,
            provider: diagnostics.provider ?? analysis.provider ?? null,
            model: diagnostics.model ?? analysis.model ?? null,
            message: errorMessage,
            status: analysis.status ?? null,
            jobId: diagnostics.jobId ?? analysis.job_id ?? null,
          },
        ]
      : [],
  };
}

function readSavedModelMixes(): SavedModelMix[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(MODEL_MIX_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter(
          (mix) =>
            mix &&
            typeof mix.id === "string" &&
            typeof mix.name === "string" &&
            Array.isArray(mix.targets),
        )
      : [];
  } catch {
    return [];
  }
}

async function waitForRunCompletion(
  runId: number,
  onProgress?: (run: RunResponse) => void,
  shouldStop?: () => boolean,
) {
  while (true) {
    if (shouldStop?.()) throw new Error(`Run #${runId} was cancelled by user.`);
    const run = await retryWorkflowRead(
      () => apiService.getRun(runId),
      `run #${runId} status`,
      shouldStop,
    );
    onProgress?.(run);
    const status = (run.status || "").toLowerCase();
    if (status === "completed" || status === "partial" || status === "failed") return run;
    await sleep(POLL_INTERVAL_MS);
  }
}

function isTransientWorkflowReadError(error: unknown) {
  if (error instanceof NetworkError) return true;
  return error instanceof APIError && (error.status === 429 || error.status >= 500);
}

async function retryWorkflowRead<T>(
  read: () => Promise<T>,
  label: string,
  shouldStop?: () => boolean,
  onConfirmationChange?: (waiting: boolean) => void,
  onRetry?: (attempt: number, delayMs: number) => void,
): Promise<T> {
  let consecutiveFailures = 0;
  while (true) {
    if (shouldStop?.()) throw new Error("Auto-rebalance flow was cancelled by user.");
    try {
      const result = await read();
      if (consecutiveFailures) onConfirmationChange?.(false);
      return result;
    } catch (error) {
      if (!isTransientWorkflowReadError(error)) throw error;
      if (!consecutiveFailures) onConfirmationChange?.(true);
      consecutiveFailures += 1;
      const delayMs = Math.min(15_000, 1_000 * 2 ** Math.min(consecutiveFailures, 4));
      onRetry?.(consecutiveFailures, delayMs);
      console.warn(
        `Transient auto-rebalance read failed for ${label}; retrying in ${Math.round(delayMs / 1000)}s.`,
        error,
      );
      await sleep(delayMs);
    }
  }
}

async function waitForZerodhaPortfolioSync(
  previousCapturedAt?: string | null,
  shouldStop?: () => boolean,
  owner: WorkflowOwner | null = captureWorkflowOwner(),
): Promise<ZerodhaPortfolioOverviewResponse> {
  requireWorkflowOwner(owner);
  const ownerApi = workflowOwnedApi(apiService, owner);
  const stopped = () => !isCurrentWorkflowOwner(owner) || Boolean(shouldStop?.());
  let latestOverview = await retryWorkflowRead(
    () => ownerApi.zerodhaPortfolioOverview(),
    "Zerodha portfolio sync status",
    stopped,
  );

  for (let attempt = 0; attempt <= MAX_ZERODHA_SYNC_POLLS; attempt += 1) {
    if (stopped()) {
      throw new Error("Zerodha portfolio sync was cancelled by user.");
    }
    requireWorkflowOwner(owner);
    const latestCapturedAt = latestOverview.latest?.captured_at ?? null;
    if (latestCapturedAt && Date.parse(latestCapturedAt) > (previousCapturedAt ? Date.parse(previousCapturedAt) : 0)) {
      requireWorkflowOwner(owner);
      return latestOverview;
    }

    if (attempt === MAX_ZERODHA_SYNC_POLLS) break;
    await sleep(POLL_INTERVAL_MS);
    requireWorkflowOwner(owner);
    latestOverview = await retryWorkflowRead(
      () => ownerApi.zerodhaPortfolioOverview(),
      "Zerodha portfolio sync status",
      stopped,
    );
  }

  requireWorkflowOwner(owner);
  throw new Error("Portfolio sync timed out waiting for a new Zerodha snapshot. Check the sync status before retrying.");
}

async function waitForThreatCompletion(
  portfolio: WorkflowPortfolio,
  jobId: number,
  shouldStop?: () => boolean,
): Promise<ZerodhaThreatAnalysis | IndMoneyUsThreatAnalysis> {
  while (true) {
    if (shouldStop?.()) {
      throw new Error(`Threat job #${jobId} was cancelled by user.`);
    }
    const analysis = await retryWorkflowRead(
      () =>
        portfolio === "zerodha"
          ? apiService.zerodhaThreatJob(jobId)
          : apiService.indmoneyUsThreatJob(jobId),
      `threat job #${jobId} status`,
      shouldStop,
    );
    const status = (analysis.status || "").toLowerCase();
    if (["completed", "partial", "failed"].includes(status)) return analysis;
    await sleep(POLL_INTERVAL_MS);
  }
}

function getLatestMatchingRebalanceRuns(
  runs: RunResponse[],
  market: SwingTradeMarket,
) {
  const marketRuns = runs
    .filter((run) => isCompletedRebalanceRun(run, market))
    .sort(
      (a, b) => parseTimestampMs(b.created_at) - parseTimestampMs(a.created_at),
    );
  const latestRun = marketRuns[0];
  if (!latestRun) return [];
  const fingerprint = extractRebalanceInputFingerprint(latestRun.prompt);
  return marketRuns.filter(
    (run) => extractRebalanceInputFingerprint(run.prompt) === fingerprint,
  );
}

type BasketScoreRevision = {
  investorProfile?: string|null;
  finalId?: number;
  preview?: boolean;
  sourceNotice?: string;
  weights?: Record<string,number>;
  scorecards?: BasketScorecard[];
  threats?: CardFinal["threats"];
  finalRows?: Map<string, FinalRow>;
  protectionPin?: ProtectionPin;
  inputRevision?: number;
  formula: ScoreMatrixFormulaConfig | null;
  differences: string[];
  divisors: string[];
  sequence: number;
  version: string | null;
  capturedAt: string | null;
  replayed: boolean;
  originals: Map<string, number>;
  saved: Map<string, {score: number; divisor?: number; jobId?: number; threatReason?: string | null; comparisons?: number | null; pairwise?: number | null}>;
};

function sameFrozenScore(saved: unknown, current: number | null) {
  if (saved === current) return true;
  if (typeof saved !== "number" || current === null || !Number.isFinite(saved) || !Number.isFinite(current)) return false;
  return Math.abs(saved - current) <= 8 * Number.EPSILON * Math.max(Math.abs(saved), Math.abs(current));
}

function canonicalBasketInputs(value: unknown): string {
  if (Array.isArray(value)) return "[" + value.map(canonicalBasketInputs).join(",") + "]";
  if (value !== null && typeof value === "object") {
    const fields = Object.entries(value).sort(([a], [b]) => a.localeCompare(b));
    return "{" + fields.map(([key, val]) => JSON.stringify(key) + ":" + canonicalBasketInputs(val)).join(",") + "}";
  }
  return JSON.stringify(value);
}

const ZERODHA_BASKET_ACTIONS = new Set<ActionCategory>([
  "Sell All",
  "Trim",
  "Add more",
  "Buy New",
]);
const ZERODHA_BASKET_SECTION_ORDER: ActionCategory[] = [
  "Sell All",
  "Trim",
  "Buy New",
  "Add more",
];
const ZERODHA_BASKET_SECTION_LABELS: Partial<Record<ActionCategory, string>> = {
  "Sell All": "Sell All",
  Trim: "Trim",
  "Buy New": "Buy New",
  "Add more": "Buy More",
  Hold: "Hold",
};
const ZERODHA_BASKET_INCREASING_SCORE_ACTIONS = new Set<ActionCategory>(["Sell All", "Trim"]);
const ZERODHA_BASKET_DECREASING_SCORE_ACTIONS = new Set<ActionCategory>(["Add more", "Buy New"]);
const ZERODHA_DEFAULT_MARKET_PROTECTION = "-1";
type ZerodhaExecutionMode = "direct_market" | "publisher_limit";

const ZERODHA_ORDER_KINDS: ZerodhaBasketOrderKind[] = [
  "Market",
  "Limit",
  "After market",
];

const INDIA_MARKET_TIME_ZONE = "Asia/Kolkata";
const INDIA_MARKET_OPEN_MINUTES = 9 * 60 + 15;
const INDIA_MARKET_CLOSE_MINUTES = 15 * 60 + 30;

function getIndiaMarketStatus(now = new Date()) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: INDIA_MARKET_TIME_ZONE,
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(now);
  const value = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  const weekday = value("weekday");
  const hour = Number(value("hour"));
  const minute = Number(value("minute"));
  const minutes = hour * 60 + minute;
  const isWeekday = !["Sat", "Sun"].includes(weekday);
  const open = isWeekday && minutes >= INDIA_MARKET_OPEN_MINUTES && minutes <= INDIA_MARKET_CLOSE_MINUTES;
  return {
    open,
    label: open
      ? "NSE/BSE regular market appears open now."
      : "NSE/BSE regular market appears closed now. Selected regular orders will be submitted as Zerodha AMO.",
  };
}

function getZerodhaBasketOrderExecution(order: ZerodhaBasketPreviewOrder, marketOpen: boolean, executionMode: ZerodhaExecutionMode = "publisher_limit") {
  const variety = order.orderKind === "After market" || !marketOpen ? "amo" as const : "regular" as const;

  return {
    orderType: executionMode === "direct_market" ? "MARKET" as const : "LIMIT" as const,
    variety,
  };
}

function buildZerodhaKiteBasketPayload(orders: ZerodhaBasketPreviewOrder[], marketOpen: boolean) {
  assertWholeShareOrdersReviewed(orders);
  return orders.map((order) => {
    const execution = getZerodhaBasketOrderExecution(order, marketOpen, "publisher_limit");
    const payload: Record<string, string | number | boolean> = {
      variety: execution.variety,
      tradingsymbol: order.symbol.toUpperCase(),
      exchange: order.exchange.toUpperCase(),
      transaction_type: order.side,
      order_type: execution.orderType,
      quantity: Math.max(1, Math.floor(order.units ?? 0)),
      product: "CNC",
      validity: "DAY",
      readonly: false,
      tag: "credx",
    };
    if (execution.orderType === "MARKET") {
      throw new Error("Publisher basket payload cannot contain MARKET orders");
    } else if (order.price) {
      payload.price = Number(order.price.toFixed(2));
    }
    return payload;
  });
}

async function prepareZerodhaBasketOrdersForKite(orders: ZerodhaBasketPreviewOrder[], finalId?: number) {
  const limitOrders = orders.filter(isWholeShareOrderSelectable);
  if (limitOrders.length === 0) return orders;

  const response = await apiService.zerodhaPrepareBasketOrders({
    ...(finalId ? {buy_history_final_id: finalId} : {}),
    orders: limitOrders.map((order) => ({
      tradingsymbol: order.symbol.toUpperCase(),
      exchange: order.exchange.toUpperCase(),
      transaction_type: order.side,
      quantity: Math.max(1, Math.floor(order.units ?? 0)),
      price: order.price ?? 0,
      last_price: order.lastPrice ?? undefined,
    })),
  });
  const preparedByOrderId = new Map(
    limitOrders.map((order, index) => [order.id, response.orders[index]] as const),
  );

  return orders.map((order) => {
    const prepared = preparedByOrderId.get(order.id);
    return prepared
      ? {
          ...order,
          price: prepared.price,
          lastPrice: prepared.last_price,
          amount: calculateZerodhaBasketAmount(order.units, prepared.price),
        }
      : order;
  });
}

function postZerodhaKiteBasket(apiKey: string, orders: ZerodhaBasketPreviewOrder[], marketOpen: boolean, targetName: string) {
  postKitePublisherBasket(apiKey, buildZerodhaKiteBasketPayload(orders, marketOpen), targetName);
}

function buildZerodhaKiteClipboardText(orders: ZerodhaBasketPreviewOrder[], marketOpen: boolean) {
  assertWholeShareOrdersReviewed(orders);
  const lines = [
    "Cred-X Zerodha order basket for Kite",
    "Paste/reference this in Kite while placing the orders manually:",
    "",
    "Exchange, Symbol, Side, Qty, Order Type, Variety, Product, Validity, Price, Market Protection",
  ];

  orders.forEach((order) => {
    const execution = getZerodhaBasketOrderExecution(order, marketOpen, "publisher_limit");
    const price = execution.orderType === "LIMIT" && order.price ? order.price.toFixed(2) : "";
    const marketProtection = execution.orderType === "MARKET" ? String(ZERODHA_DEFAULT_MARKET_PROTECTION) : "";
    lines.push([
      order.exchange,
      order.symbol,
      order.side,
      Math.max(1, Math.floor(order.units ?? 0)),
      execution.orderType,
      execution.variety.toUpperCase(),
      "CNC",
      "DAY",
      price,
      marketProtection,
    ].join(", "));
  });

  return lines.join("\n");
}

async function copyZerodhaKiteBasketToClipboard(orders: ZerodhaBasketPreviewOrder[], marketOpen: boolean) {
  if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) return false;
  await navigator.clipboard.writeText(buildZerodhaKiteClipboardText(orders, marketOpen));
  return true;
}

function parseBasketNumber(value?: string | null) {
  const match = String(value || "")
    .replace(/,/g, "")
    .match(/-?\d+(?:\.\d+)?/);
  if (!match) return null;
  const parsed = Number(match[0]);
  return Number.isFinite(parsed) ? parsed : null;
}

function getBasketPrice(stock: StockConsensus, amount: number | null, units: number | null, fallbackPrice: number | null = null) {
  if (amount !== null && amount > 0 && units !== null && units !== 0) return Math.abs(amount / units);
  const representativePrice = parseBasketNumber(stock.representative["Price Per Unit"]);
  if (representativePrice !== null && representativePrice > 0) return representativePrice;
  return fallbackPrice !== null && fallbackPrice > 0 ? fallbackPrice : null;
}

function calculatePercentBasketUnits(
  baseUnits: number | null,
  percent: ZerodhaBasketOrderPercent,
  allowFractionalUnits = false,
) {
  if (baseUnits === null || baseUnits <= 0) return null;
  const rawUnits = Math.abs(baseUnits) * (percent / 100);
  if (allowFractionalUnits) return rawUnits > 0 ? rawUnits : null;
  if (percent < 100 && rawUnits < 1) return null;
  return Math.max(1, Math.floor(rawUnits));
}

function getZerodhaBasketSellUnitLimit(order: ZerodhaBasketPreviewOrder) {
  const availableUnits = order.currentUnits ?? order.baseUnits;
  if (availableUnits === null || availableUnits <= 0) return null;
  return order.allowFractionalUnits ? availableUnits : Math.floor(availableUnits);
}

function getZerodhaBasketBuyUnitLimit(order: ZerodhaBasketPreviewOrder) {
  if (order.price === null || order.price <= 0) return null;
  return order.availableBalance !== null && order.availableBalance > 0
    ? Math.floor(order.availableBalance / order.price)
    : null;
}

function getZerodhaBasketUnitLimit(order: ZerodhaBasketPreviewOrder) {
  return order.side === "SELL" ? getZerodhaBasketSellUnitLimit(order) : getZerodhaBasketBuyUnitLimit(order);
}

function clampZerodhaBasketUnits(
  units: number | null,
  maxUnits: number | null,
  allowFractionalUnits = false,
) {
  if (units === null || !Number.isFinite(units)) return null;
  const normalizedUnits = allowFractionalUnits ? Math.abs(units) : Math.floor(Math.abs(units));
  if (normalizedUnits <= 0 || (!allowFractionalUnits && normalizedUnits < 1)) return null;
  if (maxUnits !== null && maxUnits <= 0) return null;
  return Math.min(normalizedUnits, maxUnits ?? normalizedUnits);
}

function calculateZerodhaBasketAmount(units: number | null, price: number | null) {
  return units !== null && price !== null ? Math.abs(units * price) : null;
}

function calculateZerodhaBasketPercent(
  side: "BUY" | "SELL",
  units: number | null,
  amount: number | null,
  totalUnits: number | null,
  availableBalance: number | null,
) {
  if (side === "SELL") {
    if (units === null || totalUnits === null || totalUnits <= 0) return 0;
    return Math.min(100, Math.max(0, (units / totalUnits) * 100));
  }
  if (amount === null || availableBalance === null || availableBalance <= 0) return 0;
  return Math.max(0, (amount / availableBalance) * 100);
}

function formatBasketPercent(value: number) {
  if (!Number.isFinite(value)) return "0%";
  const normalized = Math.max(0, value);
  return `${new Intl.NumberFormat("en-IN", {
    maximumFractionDigits: normalized > 0 && normalized < 10 ? 1 : 0,
  }).format(normalized)}%`;
}

function formatZerodhaLtpRefreshTime(value: string | null) {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Using recently refreshed quoted LTP for the next basket";
  return `Quoted LTP refreshed ${new Intl.DateTimeFormat("en-IN", {
    timeZone: INDIA_TIMEZONE,
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
    hour12: true,
  }).format(parsed)} IST for the next basket`;
}

function getZerodhaBasketBaseUnits(action: ActionCategory, estimate: ActionEstimate) {
  if (action === "Sell All" || action === "Trim") {
    return estimate.currentUnits !== null && estimate.currentUnits > 0
      ? estimate.currentUnits
      : estimate.units;
  }
  return estimate.units;
}

function getZerodhaBasketActionForPercent(order: ZerodhaBasketPreviewOrder) {
  if (order.wholeShareReview && order.wholeShareReview !== "exit") return "Trim";
  if (order.side === "SELL") return order.percent >= 100 ? "Sell All" : "Trim";
  return order.action;
}

function applyZerodhaBasketPercent(
  order: ZerodhaBasketPreviewOrder,
  percent: ZerodhaBasketOrderPercent,
): ZerodhaBasketPreviewOrder {
  const baseUnits = order.side === "SELL" ? (order.currentUnits ?? order.baseUnits) : order.baseUnits;
  if (order.side === "SELL" && needsWholeShareTrimReview(baseUnits, baseUnits === null ? null : baseUnits * percent / 100, order.allowFractionalUnits)) {
    return { ...order, action: "Trim", units: null, amount: null, percent, wholeShareReview: "required" };
  }
  if (order.wholeShareReview && percent === 100) return order;
  const units = clampZerodhaBasketUnits(
    calculatePercentBasketUnits(baseUnits, percent, order.allowFractionalUnits),
    getZerodhaBasketUnitLimit(order),
    order.allowFractionalUnits,
  );
  const amount = calculateZerodhaBasketAmount(units, order.price);
  const normalizedPercent = calculateZerodhaBasketPercent(
    order.side,
    units,
    amount,
    order.side === "SELL" ? (order.currentUnits ?? order.baseUnits) : order.baseUnits,
    order.availableBalance,
  );

  return {
    ...order,
    action: order.side === "SELL" ? (normalizedPercent >= 100 ? "Sell All" : "Trim") : order.action,
    units,
    amount,
    percent: normalizedPercent,
    unitsTrace: { ...order.unitsTrace, manualAdjusted: false, latest: { kind: "Percentage change", previousUnits: order.units, requestedUnits: baseUnits === null ? null : Math.abs(baseUnits) * percent / 100, roundedUnits: calculatePercentBasketUnits(baseUnits, percent, order.allowFractionalUnits), cap: getZerodhaBasketUnitLimit(order), result: units, baseUnits, percent } },
  };
}

function applyZerodhaBasketUnitDelta(
  order: ZerodhaBasketPreviewOrder,
  delta: number,
): ZerodhaBasketPreviewOrder {
  if (order.wholeShareReview) return order;
  const units = clampZerodhaBasketUnits((order.units ?? 0) + delta, getZerodhaBasketUnitLimit(order), order.allowFractionalUnits);
  const amount = calculateZerodhaBasketAmount(units, order.price);
  const percent = calculateZerodhaBasketPercent(
    order.side,
    units,
    amount,
    order.side === "SELL" ? (order.currentUnits ?? order.baseUnits) : order.baseUnits,
    order.availableBalance,
  );

  return {
    ...order,
    action: order.side === "SELL" ? (percent >= 100 ? "Sell All" : "Trim") : order.action,
    units,
    amount,
    percent,
    unitsTrace: { ...order.unitsTrace, manualAdjusted: true, latest: { kind: "Manual Units adjustment", previousUnits: order.units, requestedUnits: (order.units ?? 0) + delta, roundedUnits: order.allowFractionalUnits ? Math.abs((order.units ?? 0) + delta) : Math.floor(Math.abs((order.units ?? 0) + delta)), cap: getZerodhaBasketUnitLimit(order), result: units } },
  };
}

function applyZerodhaBasketLivePricing(
  order: ZerodhaBasketPreviewOrder,
  price: number | null,
  lastPrice: number | null,
): ZerodhaBasketPreviewOrder {
  const pricedOrder = {
    ...order,
    price,
    lastPrice,
  };
  const units = clampZerodhaBasketUnits(order.units, getZerodhaBasketUnitLimit(pricedOrder), order.allowFractionalUnits);
  const amount = calculateZerodhaBasketAmount(units, price);
  const percent = calculateZerodhaBasketPercent(
    order.side,
    units,
    amount,
    order.side === "SELL" ? (order.currentUnits ?? order.baseUnits) : order.baseUnits,
    order.availableBalance,
  );

  return {
    ...pricedOrder,
    action: order.side === "SELL" ? (percent >= 100 ? "Sell All" : "Trim") : order.action,
    units,
    amount,
    percent,
    unitsTrace: { ...order.unitsTrace, latest: { kind: "Price refresh / quantity cap", previousUnits: order.units, requestedUnits: order.units, roundedUnits: order.units === null ? null : order.allowFractionalUnits ? Math.abs(order.units) : Math.floor(Math.abs(order.units)), cap: getZerodhaBasketUnitLimit(pricedOrder), result: units } },
  };
}

function mergePreparedZerodhaBasketOrders(
  currentOrders: ZerodhaBasketPreviewOrder[],
  preparedOrders: ZerodhaBasketPreviewOrder[],
) {
  const preparedById = new Map(preparedOrders.map((order) => [order.id, order] as const));
  return currentOrders.map((order) => {
    const prepared = preparedById.get(order.id);
    return prepared
      ? applyZerodhaBasketLivePricing(order, prepared.price, prepared.lastPrice)
      : order;
  });
}

function getZerodhaBasketScore(order: ZerodhaBasketPreviewOrder) {
  return order.detail.calculatedScore;
}

function getZerodhaBasketSelectableOrders(
  orders: ZerodhaBasketPreviewOrder[],
): ZerodhaBasketSelectableOrder[] {
  return orders.filter(isWholeShareOrderSelectable).map((order) => ({
    id: order.id,
    side: order.side,
    score: getZerodhaBasketScore(order),
    explicitSelectionRequired: order.wholeShareReview === "exit",
  }));
}

function formatZerodhaBasketScore(value: number | null) {
  return value === null ? "—" : value.toFixed(2);
}

function buildZerodhaBasketScoreWarningMessage(orders: ZerodhaBasketPreviewOrder[]) {
  const issueLines = orders.flatMap((order) => {
    const summary = getScoreMatrixValidationSummary(order.detail);
    if (!summary.finalScoreOutOfRange && summary.rangeIssues.length === 0) return [];

    return [
      `${order.exchange} ${order.symbol}: final score ${formatZerodhaBasketScore(summary.rawScore)}`,
      ...(summary.finalScoreMessage ? [`- ${summary.finalScoreMessage}`] : []),
      ...summary.rangeIssues.map((issue) => `- ${issue.parameter}: ${issue.message}`),
      "",
    ];
  });

  if (!issueLines.length) return null;

  return [
    "Warning: one or more selected Zerodha basket stocks have score inconsistencies.",
    "",
    ...issueLines,
    "Review the inconsistent inputs before placing the basket.",
  ].join("\n").trim();
}

function compareZerodhaBasketOrdersByScore(left: ZerodhaBasketPreviewOrder, right: ZerodhaBasketPreviewOrder) {
  // Editable India drafts are grouped by Action New. Their percent changes with
  // Units, so the legacy percent-derived action must not become a sort key.
  // Legacy/non-draft baskets keep their existing ordering semantics.
  const leftAction = left.draftContext ? basketActionGroup(left.draftContext.action) as ActionCategory : getZerodhaBasketActionForPercent(left);
  const rightAction = right.draftContext ? basketActionGroup(right.draftContext.action) as ActionCategory : getZerodhaBasketActionForPercent(right);
  const leftActionIndex = ZERODHA_BASKET_SECTION_ORDER.indexOf(leftAction);
  const rightActionIndex = ZERODHA_BASKET_SECTION_ORDER.indexOf(rightAction);
  const actionComparison = (leftActionIndex === -1 ? Number.MAX_SAFE_INTEGER : leftActionIndex)
    - (rightActionIndex === -1 ? Number.MAX_SAFE_INTEGER : rightActionIndex);
  if (actionComparison !== 0) return actionComparison;

  const leftScore = getZerodhaBasketScore(left);
  const rightScore = getZerodhaBasketScore(right);
  const leftMissingScore = leftScore === null || !Number.isFinite(leftScore);
  const rightMissingScore = rightScore === null || !Number.isFinite(rightScore);
  if (leftMissingScore !== rightMissingScore) return leftMissingScore ? 1 : -1;

  if (!leftMissingScore && !rightMissingScore) {
    const shouldSortIncreasing = ZERODHA_BASKET_INCREASING_SCORE_ACTIONS.has(leftAction);
    const shouldSortDecreasing = ZERODHA_BASKET_DECREASING_SCORE_ACTIONS.has(leftAction);
    const scoreComparison = shouldSortIncreasing
      ? leftScore - rightScore
      : shouldSortDecreasing
        ? rightScore - leftScore
        : 0;
    if (scoreComparison !== 0) return scoreComparison;
  }

  return left.symbol.localeCompare(right.symbol, undefined, { sensitivity: "base", numeric: true });
}

function formatBasketQuantity(value: number | null) {
  if (value === null) return "—";
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 }).format(value);
}

function formatBasketCurrency(value: number | null, currency: "INR" | "USD" = "INR") {
  return formatBasketDisplayCurrency(value, currency);
}

function getZerodhaAvailableMarginToneClass(
  availableMargin: number | null,
  buyBasketAmount: number,
) {
  if (availableMargin === null) return "text-slate-500";
  if (availableMargin <= buyBasketAmount) return "text-red-700";
  if (availableMargin > buyBasketAmount * 1.1) return "text-emerald-700";
  return "text-amber-600";
}

function normalizeZerodhaBasketSymbol(value?: string | null) {
  return (value || "")
    .trim()
    .toUpperCase()
    .replace(/^(?:NSE|BSE):/, "")
    .replace(/\.(?:NS|BO|NSE|BSE)$/i, "")
    .trim();
}

function buildZerodhaHoldingExchangeMap(snapshot?: ZerodhaPortfolioSnapshotDetail | null) {
  const map = new Map<string, string>();
  snapshot?.holdings.forEach((holding) => {
    const symbol = normalizeZerodhaBasketSymbol(holding.tradingsymbol);
    const exchange = holding.exchange?.trim().toUpperCase();
    if (symbol && exchange) map.set(symbol, exchange);
  });
  return map;
}

function buildZerodhaHoldingUnitsMap(snapshot?: ZerodhaPortfolioSnapshotDetail | null) {
  const map = new Map<string, number>();
  snapshot?.holdings.forEach((holding) => {
    const symbol = normalizeZerodhaBasketSymbol(holding.tradingsymbol);
    if (symbol && holding.quantity != null && Number.isFinite(holding.quantity)) map.set(symbol, Math.max(0, holding.quantity));
  });
  return map;
}

function buildZerodhaSnapshotPriceMap(snapshot?: ZerodhaPortfolioSnapshotDetail | null) {
  const map = new Map<string, number>();
  snapshot?.holdings.forEach((holding) => {
    const symbol = normalizeZerodhaBasketSymbol(holding.tradingsymbol);
    const price = holding.last_price || holding.close_price || holding.average_price || 0;
    if (symbol && price > 0) map.set(symbol, price);
  });
  [...(snapshot?.positions.net ?? []), ...(snapshot?.positions.day ?? [])].forEach((position) => {
    const symbol = normalizeZerodhaBasketSymbol(position.tradingsymbol);
    const price = position.last_price || position.close_price || position.average_price || 0;
    if (symbol && price > 0 && !map.has(symbol)) map.set(symbol, price);
  });
  return map;
}

function getZerodhaBasketExchange(
  stock: StockConsensus,
  side: "BUY" | "SELL",
  holdingExchangeBySymbol: Map<string, string>,
) {
  const symbol = normalizeZerodhaBasketSymbol(stock.symbol);
  const holdingExchange = symbol ? holdingExchangeBySymbol.get(symbol) : null;
  if (side === "SELL" && holdingExchange) return holdingExchange;

  const rawExchange = stock.exchange || stock.representative["Exchange Symbol"]?.split(/\s+/)[0] || "NSE";
  return rawExchange.trim().toUpperCase() || "NSE";
}

function isExplicitNonBuyDecision(stock: StockConsensus) {
  return stock.rows.length > 0 && stock.rows.every(row =>
    row.cells["Action (Buy/Add/Sell All/Trim/Hold/Buy New)"]?.trim() === "Hold"
    && ["Current Units", "Units Change", "Final Units", "Units to Buy", "Total Buy Amount"].every(key => /^[-+]?0(?:\.0+)?$/.test((row.cells[key] ?? "").trim()))
  );
}

function buildZerodhaBasketPreviewOrders(
  rows: DashboardActionRow[],
  technicalScans: Record<string, TechnicalScanResult>,
  snapshot?: ZerodhaPortfolioSnapshotDetail | null,
  options: { allowFractionalSellUnits?: boolean } = {},
): ZerodhaBasketPreviewOrder[] {
  const holdingExchangeBySymbol = buildZerodhaHoldingExchangeMap(snapshot);
  const holdingUnitsBySymbol = buildZerodhaHoldingUnitsMap(snapshot);
  const snapshotPriceBySymbol = buildZerodhaSnapshotPriceMap(snapshot);
  const availableBalance = snapshot?.available_margin ?? null;
  const basketRows = rows
    // Keep explicit zero-position non-buy decisions visible in allocationUniverse,
    // without converting them into executable orders through a later formula.
    .filter(row=>row.independentEligible !== false)
    .filter(row => !isExplicitNonBuyDecision(row.stock))
    .filter((row): row is DashboardActionRow & {formulaAction: ActionCategory} => row.formulaAction !== null && ZERODHA_BASKET_ACTIONS.has(row.formulaAction))
    .filter((row) => {
      if (row.formulaAction !== "Sell All" && row.formulaAction !== "Trim") return true;
      const symbol = normalizeZerodhaBasketSymbol(row.stock.symbol);
      return (holdingUnitsBySymbol.get(symbol) ?? 0) > 0;
    });
  const eligibleSellAmount = basketRows
    .filter((row) => row.formulaAction === "Sell All" || row.formulaAction === "Trim")
    .filter((row) => row.formulaAction !== "Trim" || !needsWholeShareTrimReview(
      holdingUnitsBySymbol.get(normalizeZerodhaBasketSymbol(row.stock.symbol)) ?? null,
      (holdingUnitsBySymbol.get(normalizeZerodhaBasketSymbol(row.stock.symbol)) ?? 0) * 0.5,
      Boolean(options.allowFractionalSellUnits),
    ))
    .reduce((sum, row) => sum + Math.abs(row.formulaEstimate.amount ?? 0), 0);
  const requestedBuyAmount = basketRows
    .filter((row) => row.formulaAction === "Buy New" || row.formulaAction === "Add more")
    .reduce((sum, row) => sum + Math.abs(row.formulaEstimate.amount ?? 0), 0);
  const safetyBuffer = requestedBuyAmount > 0 ? Math.max(50, requestedBuyAmount * 0.01) : 0;
  const projectedBuyPower = availableBalance !== null && eligibleSellAmount > 0
    ? Math.max(0, availableBalance + eligibleSellAmount - safetyBuffer)
    : availableBalance;

  return basketRows
    .map((row) => {
      const { stock } = row;
      const action = row.formulaAction;
      const estimate = row.formulaEstimate;
      const side: "BUY" | "SELL" = action === "Sell All" || action === "Trim" ? "SELL" : "BUY";
      const requestedPercent: ZerodhaBasketOrderPercent = action === "Trim" ? 50 : 100;
      const normalizedSymbol = normalizeZerodhaBasketSymbol(stock.symbol) || stock.symbol;
      const currentHoldingUnits = holdingUnitsBySymbol.get(normalizedSymbol) ?? null;
      const baseUnits = side === "SELL"
        ? currentHoldingUnits
        : getZerodhaBasketBaseUnits(action, estimate);
      const snapshotPrice = snapshotPriceBySymbol.get(normalizedSymbol) ?? null;
      const price = getBasketPrice(stock, estimate.amount, estimate.units, snapshotPrice);
      const allowFractionalUnits = side === "SELL" && Boolean(options.allowFractionalSellUnits);
      const wholeShareReview = action === "Trim" && needsWholeShareTrimReview(currentHoldingUnits, currentHoldingUnits === null ? null : currentHoldingUnits * 0.5, allowFractionalUnits) ? "required" as const : undefined;
      const rawUnits = calculatePercentBasketUnits(baseUnits, requestedPercent, allowFractionalUnits);
      const sellAvailableUnits = estimate.currentUnits ?? baseUnits;
      const maxUnits = side === "SELL"
        ? (sellAvailableUnits !== null && sellAvailableUnits > 0 ? (allowFractionalUnits ? sellAvailableUnits : Math.floor(sellAvailableUnits)) : null)
        : (projectedBuyPower !== null && price !== null && price > 0 ? Math.floor(projectedBuyPower / price) : null);
      const units = wholeShareReview ? null : clampZerodhaBasketUnits(rawUnits, maxUnits, allowFractionalUnits);
      const amount = wholeShareReview ? null : calculateZerodhaBasketAmount(units, price) ?? estimate.amount;
      const percent = calculateZerodhaBasketPercent(
        side,
        units,
        amount,
        side === "SELL" ? sellAvailableUnits : baseUnits,
        availableBalance,
      );
      return {
        id: `zerodha:${row.id}`,
        exchange: getZerodhaBasketExchange(stock, side, holdingExchangeBySymbol),
        symbol: normalizedSymbol,
        action,
        side,
        units,
        baseUnits,
        currentUnits: side === "SELL" ? currentHoldingUnits : estimate.currentUnits,
        price,
        amount,
        lastPrice: snapshotPrice,
        availableBalance: side === "BUY" ? projectedBuyPower : availableBalance,
        percent,
        orderKind: "Market" as const,
        stock,
        detail: row.detail,
        technicalScan: getTechnicalScanForStock(technicalScans, stock),
        allowFractionalUnits,
        wholeShareReview,
        unitsTrace: { initial: { sourceUnits: estimate.units, baseUnits, requestedPercent, rawUnits: baseUnits === null ? null : Math.abs(baseUnits) * requestedPercent / 100, roundedUnits: rawUnits, cap: maxUnits, result: units, price }, manualAdjusted: false },
      };
    })
    .filter((order) => order.wholeShareReview || (order.units !== null && order.units > 0))
    .sort(compareZerodhaBasketOrdersByScore);
}

function targetKey(target: ProviderModelTarget) {
  return `${target.provider}::${target.model}`;
}

function getSelectionMultipliers(keys: string[]) {
  return keys.reduce<Record<string, number>>((counts, key) => {
    counts[key] = (counts[key] ?? 0) + 1;
    return counts;
  }, {});
}

function expandSelectionKeys(selectedKeys: Set<string>, multipliers: Record<string, number>) {
  return Array.from(selectedKeys).flatMap((key) =>
    Array.from({ length: Math.max(1, multipliers[key] ?? 1) }, () => key),
  );
}

function getAutoRebalancePortfolioKey(portfolio: WorkflowPortfolio): AutoRebalanceRunMetadata["auto_rebalance_portfolio"] {
  return portfolio === "zerodha" ? "india" : "indmoney_us";
}

async function reserveAutoRebalanceRunMetadata(
  portfolio: WorkflowPortfolio,
  analysisOnly = false,
  maxCostInr?: number,
  budgetParentSequence?: number,
  onBudgetConfirmed?: (budget: WorkflowSpendLimit) => void,
  onStartedAt?: (timestamp: string) => void,
): Promise<AutoRebalanceRunMetadata> {
  const reserved = await apiService.reserveAutoRebalanceRunLabel(
    getAutoRebalancePortfolioKey(portfolio),
    analysisOnly,
    maxCostInr,
    budgetParentSequence,
  );
  if (analysisOnly && (reserved.side_effect_policy?.version !== 1 || reserved.side_effect_policy.mode !== "analysis_only")) {
    throw new Error("The server did not confirm notification and export suppression. This run has not started.");
  }
  if (maxCostInr !== undefined || budgetParentSequence !== undefined) {
    const limit = reserved.max_cost_inr;
    const remaining = reserved.headroom_inr;
    if (limit === undefined || (maxCostInr !== undefined && limit !== maxCostInr) ||
        (limit !== null && (typeof remaining !== "number" || !Number.isFinite(remaining) ||
          remaining < 0 || remaining > limit))) {
      throw new Error("The server did not confirm this run’s spending limit. No stages were started.");
    }
  }
  if (reserved.max_cost_inr != null) {
    onBudgetConfirmed?.({ max_cost_inr: reserved.max_cost_inr, headroom_inr: reserved.headroom_inr });
  }
  if (validWorkflowTimestamp(reserved.created_at)) onStartedAt?.(reserved.created_at);
  return {
    auto_rebalance_portfolio: reserved.portfolio,
    auto_rebalance_sequence: reserved.sequence,
    auto_rebalance_label: reserved.label,
  };
}

const recommendationAuditEnabled = process.env.NEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED === "true";

function buildRunPayload({
  prompt,
  targets,
  sheetName,
  runMetadata,
  scanLabel,
  auditContext,
}: {
  prompt: string;
  targets: ProviderModelTarget[];
  sheetName?: string;
  runMetadata?: AutoRebalanceRunMetadata | null;
  scanLabel?: "Swing Scan" | "Rebalance Scan" | "Technical Scan";
  auditContext?: import("@/types/recommendationAudit").AuditRunContext;
}): RunCreate {
  const uniqueTargets = targets;

  const metadata = runMetadata
    ? {
        ...runMetadata,
        auto_rebalance_label: scanLabel
          ? `${runMetadata.auto_rebalance_label} (${scanLabel})`
          : runMetadata.auto_rebalance_label,
      }
    : {};

  return {
    prompt,
    targets: uniqueTargets,
    ...(recommendationAuditEnabled && auditContext ? { recommendation_audit: auditContext } : {}),
    allow_parallel: true,
    auto_export_enabled: Boolean(sheetName),
    export_sheet_name: sheetName,
    ...metadata,
  };
}

function getRunProgress(run: RunResponse) {
  const jobs = run.run_jobs?.map((link) => link.job).filter(Boolean) ?? [];
  const classifications = jobs.map(classifyRunOutputJob);
  const passedLlms = classifications.filter(
    (state) => state === "completed",
  ).length;
  const partialLlms = classifications.filter((state) => state === "partial").length;
  const failedLlms = classifications.filter((state) => state === "failed").length;
  const activeLlms = jobs.filter((job) => {
    const status = (job.status || "").toLowerCase();
    return status === "pending" || status === "processing";
  }).length;
  const runStatus = (run.status || "").toLowerCase();
  const isActiveRun =
    runStatus === "pending" ||
    runStatus === "processing" ||
    activeLlms > 0;
  const costs = jobs.map(job => job.estimated_cost).filter(knownCost);
  const liveCost = run.observed_cost_usd ?? (costs.length ? costs.reduce((sum, cost) => sum + cost, 0) : null);
  return {
    ...(isActiveRun ? { costUsd: liveCost, costInr: null, costIncomplete: true } : {}),
    ...(jobs.length ? { distinctModels: new Set(jobs.map(job => job.provider + "/" + job.model)).size } : {}),
    completedLlms: passedLlms + partialLlms + failedLlms,
    passedLlms,
    partialLlms,
    failedLlms,
    totalLlms: jobs.length,
    runStatus: isActiveRun ? run.status || "processing" : partialLlms ? "partial" : run.status,
    endedAt: isActiveRun ? null : getLatestRunTimestamp(run),
  };
}

function isUsableStageJob(job?: { status?: string; response?: string | null }) {
  const status = (job?.status || "").toLowerCase();
  return status === "completed" || status === "partial";
}

function getRunJobTimestamp(
  run: RunResponse,
  job?: { updated_at?: string | null; created_at?: string | null },
) {
  return job?.updated_at ?? job?.created_at ?? getLatestRunTimestamp(run);
}

function buildRunJobCandidate(
  run: RunResponse,
  jobId: number | undefined,
  stageLabel: string,
  market: SwingTradeMarket,
): InputSelectionCandidate | null {
  const link = run.run_jobs?.find((item) => item.job?.id === jobId);
  const job = link?.job;
  if (!job?.response?.trim() || !isUsableStageJob(job)) return null;
  const costUsd =
    typeof job.estimated_cost === "number" ? job.estimated_cost : null;
  return {
    id: `run:${run.id}:job:${job.id}`,
    source: "run-job",
    label: `${stageLabel} · ${job.provider}/${job.model}`,
    jobNo: `#${run.id} / #${job.id}`,
    timestamp: getRunJobTimestamp(run, job),
    status: job.status || run.status,
    costUsd,
    error: job.error_message ?? null,
    run,
    jobId: job.id,
    content: job.response,
    market,
  };
}

function buildRunJobCandidates(runs: RunResponse[], stageLabel: string, market: SwingTradeMarket) {
  return runs.flatMap(
    (run) =>
      (run.run_jobs ?? [])
        .map((link) => buildRunJobCandidate(run, link.job?.id, stageLabel, market))
        .filter(Boolean) as InputSelectionCandidate[],
  );
}

function buildNextCandidate(
  stage: InputSelectionStage,
  market: SwingTradeMarket,
): InputSelectionCandidate {
  const labelByStage: Record<InputSelectionStage, string> = {
    threats: "Upcoming portfolio snapshot",
    swing: "Market and swing scan prompt",
    rebalance: "Upcoming Swing Scan output",
    technical: "Upcoming Rebalance Scan output",
    actionables: "Upcoming Technical Scan output",
  };
  return {
    id: `${stage}:next`,
    source: "next",
    label: labelByStage[stage],
    jobNo: "Upcoming run",
    timestamp: null,
    status: "reserved",
    costUsd: null,
    error: null,
    market,
  };
}

function getInputMarketLabel(market?: SwingTradeMarket) {
  if (market === "india") return "India";
  if (market === "us") return "US";
  return "Market unknown";
}

function getInputMarketBadgeClass(market?: SwingTradeMarket) {
  if (market === "india") return "border-orange-200 bg-orange-50 text-orange-800";
  if (market === "us") return "border-indigo-200 bg-indigo-50 text-indigo-800";
  return "border-slate-200 bg-slate-50 text-slate-600";
}

function getStagePromptPreview(portfolio: WorkflowPortfolio, stage: PromptPreviewStage, swingPrompt: string) {
  const market: SwingTradeMarket = portfolio === "zerodha" ? "india" : "us";
  const portfolioName = portfolio === "zerodha" ? "Zerodha" : "INDmoney US";
  if (stage === "threats") {
    const marker = portfolio === "zerodha" ? "[ZERODHA_THREATS]" : "[INDMONEY_US_THREATS]";
    return `${marker}
[ENABLE_WEB_SEARCH]
[THREAT_METADATA_DO_NOT_REPEAT]

${portfolioName} Threat Scan Flow

This dashboard queues the server-side ${portfolioName} threat prompt through the threat-scan worker endpoint. The runtime prompt includes the latest selected portfolio snapshot, web-search markers, and the normalized threat analysis instructions stored with the backend threat flow.`;
  }
  if (stage === "swing") {
    return swingPrompt;
  }
  if (stage === "rebalance") {
    return `${ensureRebalanceFlowMarker(buildRebalancePrompt(market), market)}

---

## Rebalance Input Bundle
Runtime inputs are appended here from the Select Inputs popup: latest portfolio snapshot, latest Threat Scan output, and all explicitly selected Swing Scan outputs. Selections may be historical. Capture times do not prove price freshness; the weekday close estimate does not validate exchange holidays or early closes.`;
  }
  return buildTechnicalScanPrompt([], market);
}

function withInrCost(info: Partial<StageInfo>, usdInrRate: number) {
  if (
    typeof info.costUsd !== "number" ||
    info.costUsd <= 0 ||
    !isVerifiedFxRate(usdInrRate)
  ) {
    return info;
  }
  return {
    ...info,
    costInr: info.costInr && info.costInr > 0 ? info.costInr : info.costUsd * usdInrRate,
  };
}

function getLatestRunTimestamp(run: Pick<RunResponse, "updated_at" | "exported_at" | "created_at"> & {
  run_jobs?: readonly { job?: Pick<JobResponse, "updated_at" | "created_at"> | null }[];
}) {
  const timestamps = [
    run.updated_at,
    run.exported_at,
    run.created_at,
    ...((run.run_jobs ?? []).flatMap((link) => [
      link.job?.updated_at,
      link.job?.created_at,
    ])),
  ]
    .map(parseTimestampMs)
    .filter(Boolean);
  if (timestamps.length === 0) return run.updated_at ?? run.exported_at ?? run.created_at ?? null;
  return new Date(Math.max(...timestamps)).toISOString();
}

function sortRunsByLatestTimestamp(runs: RunResponse[]) {
  return [...runs].sort(
    (a, b) =>
      parseTimestampMs(getLatestRunTimestamp(b)) -
      parseTimestampMs(getLatestRunTimestamp(a)),
  );
}

function isTechnicalScanRun(run: RunResponse, market: SwingTradeMarket) {
  return isAnalysisRunForStage(run, "technical", market);
}

function isCompletedTechnicalScanRun(
  run: RunResponse,
  market: SwingTradeMarket,
) {
  if (!isTechnicalScanRun(run, market)) return false;
  const hasUsableJob = (run.run_jobs ?? []).some((link) => {
    const job = link.job;
    return isUsableStageJob(job) && Boolean(job?.response?.trim());
  });
  return isUsableStageJob(run) || hasUsableJob;
}

function isRebalanceRunForMarket(run: RunResponse, market: SwingTradeMarket) {
  return isAnalysisRunForStage(run, "rebalance", market);
}

function getLatestStageRun(
  runs: RunResponse[],
  stage: Extract<WorkflowStageKey, "swing" | "rebalance" | "technical">,
  market: SwingTradeMarket,
) {
  const matchingRuns = runs.filter((run) => {
    if (stage === "swing") return isAnalysisRunForStage(run, "swing", market);
    if (stage === "rebalance") return isRebalanceRunForMarket(run, market);
    return isTechnicalScanRun(run, market);
  });
  return sortRunsByLatestTimestamp(matchingRuns)[0];
}

function listingsFromSwingRun(run: RunResponse) {
  const listings = new Set<string>();
  for (const { job } of run.run_jobs ?? []) {
    if (job?.status !== "completed") continue;
    let symbolIndex = -1, exchangeIndex = -1;
    for (const line of (job.response ?? "").split("\n")) {
      if (!line.trim().startsWith("|")) { symbolIndex = -1; continue; }
      const cells = line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
      const header = cells.findIndex(cell => /^(stock symbol|ticker symbol)$/i.test(cell));
      if (header >= 0) {
        symbolIndex = header;
        exchangeIndex = cells.findIndex(cell => /^(exchange|exchange symbol)$/i.test(cell));
        continue;
      }
      const symbol = cells[symbolIndex];
      if (symbolIndex < 0 || !symbol || /^[-:]+$/.test(symbol)) continue;
      listings.add(`${cells[exchangeIndex] ?? ""}:${symbol}`.toUpperCase());
    }
  }
  return [...listings];
}

function countUniqueStocksFromRun(run: RunResponse) {
  return listingsFromSwingRun(run).length || null;
}

function summarizeRunForIdleTile(
  run: RunResponse | undefined,
  usdInrRate: number,
  recommendedStocks?: number | null,
): Partial<StageInfo> {
  if (!run) return {};
  const progress = getRunProgress(run);
  const progressStatus = (progress.runStatus || "").toLowerCase();
  const isActiveRun =
    progressStatus === "pending" || progressStatus === "processing";
  return withInrCost(
    {
      ...summarizeRun(run),
      ...progress,
      startedAt: run.created_at,
      completedAt: isActiveRun ? null : getLatestRunTimestamp(run),
      lastRunId: run.id,
      workflowSequence: run.auto_rebalance_sequence ?? null,
      evidence: { kind: "saved", references: [`Run #${run.id} · ${run.status} · ${getLatestRunTimestamp(run) ?? run.created_at}`] },
      recommendedStocks: recommendedStocks ?? null,
    },
    usdInrRate,
  );
}

function getAutoRebalanceSummaryNumber(
  summary: Record<string, unknown>,
  key: string,
) {
  const value = summary[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function summarizeAutoRebalanceHistoryStage(
  history: AutoRebalanceHistoryItemResponse | null,
  stage: WorkflowStageKey,
  usdInrRate: number,
): Partial<StageInfo> {
  const item = history?.stages.find((entry) => entry.stage === stage);
  if (!item) return {};
  const summary = item.summary ?? {};
  const completedLlms =
    getAutoRebalanceSummaryNumber(summary, "completed_llms") ??
    item.completed_provider_count ??
    null;
  const failedLlms =
    getAutoRebalanceSummaryNumber(summary, "failed_llms") ??
    item.failed_provider_count ??
    null;
  const totalLlms =
    getAutoRebalanceSummaryNumber(summary, "total_llms") ??
    item.provider_count ??
    null;
  const costUsd =
    item.estimated_cost > 0 ? item.estimated_cost : getAutoRebalanceSummaryNumber(summary, "cost_usd");
  const finishedAt = item.completed_at ?? null;
  return withInrCost(
    {
      startedAt: item.started_at ?? null,
      endedAt: finishedAt,
      completedAt: finishedAt,
      runStatus:
        (typeof summary.run_status === "string" && summary.run_status.trim()
          ? summary.run_status
          : item.status) ?? null,
      provider:
        typeof summary.provider === "string" ? summary.provider : null,
      model: typeof summary.model === "string" ? summary.model : null,
      costUsd,
      costIncomplete: summary.cost_incomplete === true,
      costInr: getAutoRebalanceSummaryNumber(summary, "cost_inr"),
      error: item.error_message ?? null,
      lastRunId: item.run_id ?? null,
      workflowSequence: history?.sequence ?? null,
      jobId: item.job_id ?? null,
      evidence: { kind: "saved", references: [
        `${history?.portfolio} workflow #${history?.sequence} · ${stage} · ${item.status} · ${item.completed_at ?? item.started_at ?? "stage time unavailable"}`,
        ...(item.run_id ? [`Run #${item.run_id}`] : []),
        ...(item.job_id ? [`Job #${item.job_id}`] : []),
      ] },
      evidenceCoverage: typeof summary.evidence_coverage === "string" ? summary.evidence_coverage : undefined,
      distinctModels: getAutoRebalanceSummaryNumber(summary, "distinct_models") ?? undefined,
      completedLlms,
      passedLlms: getAutoRebalanceSummaryNumber(summary, "passed_llms") ?? Math.max(0, (item.completed_provider_count ?? 0) - (item.partial_provider_count ?? 0)),
      partialLlms: getAutoRebalanceSummaryNumber(summary, "partial_llms") ?? item.partial_provider_count ?? 0,
      partialNotice: typeof summary.partial_notice === "string" ? summary.partial_notice : null,
      failedLlms,
      totalLlms,
      recommendedStocks: getAutoRebalanceSummaryNumber(
        summary,
        "recommended_stocks",
      ),
      commonStocks: getAutoRebalanceSummaryNumber(summary, "common_stocks"),
      ...(stage === "sync" ? {
        portfolioStockCount: getAutoRebalanceSummaryNumber(summary, "portfolio_stock_count"),
        portfolioSnapshotAt: typeof summary.portfolio_snapshot_at === "string" ? summary.portfolio_snapshot_at : null,
      } : {}),
      rebalanceInputs: getAutoRebalanceSummaryNumber(
        summary,
        "rebalance_inputs",
      ),
    },
    usdInrRate,
  );
}

function getLatestAutoRebalanceHistoryItem(
  items: AutoRebalanceHistoryItemResponse[] | undefined,
  stage?: WorkflowStageKey,
) {
  const recordedStageTime = (invocation: AutoRebalanceHistoryItemResponse) => {
    const entry = stage ? invocation.stages.find((item) => item.stage === stage) : undefined;
    return parseTimestampMs(entry?.completed_at ?? entry?.started_at ?? invocation.completed_at ?? invocation.updated_at ?? invocation.created_at);
  };
  return [...(items ?? [])]
    .filter(
      (item) =>
        !stage || item.stages.some((stageItem) => stageItem.stage === stage),
    )
    .sort((a, b) => recordedStageTime(b) - recordedStageTime(a) || b.sequence - a.sequence)[0] ?? null;
}

function getStageCostInr(info: StageInfo, usdInrRate: number) {
  if (typeof info.costInr === "number" && info.costInr > 0) return info.costInr;
  if (
    typeof info.costUsd === "number" &&
    info.costUsd > 0 &&
    isVerifiedFxRate(usdInrRate)
  )
    return info.costUsd * usdInrRate;
  return 0;
}

function getWorkflowRunCost(state: WorkflowState, sequence: number | null, fx: number) {
  const stages = COST_BEARING_STAGES.map(stage => state[stage]).filter(info =>
    info.workflowSequence === sequence && (knownCost(info.costUsd) || knownCost(info.costInr) ||
      info.state === "running" || info.state === "failed" || (info.totalLlms ?? 0) > 0));
  return sumRebalanceCosts(stages, fx);
}

function getWorkflowRunDuration(state: WorkflowState, sequence: number | null, now = Date.now()) {
  const stages = COST_BEARING_STAGES.map(stage => state[stage]).filter(info =>
    (info.workflowSequence === sequence || (info.workflowSequence == null && info.state === "running")) &&
    ((info.totalLlms ?? 0) > 0 || (info.costUsd ?? 0) > 0 || (info.costInr ?? 0) > 0));
  const running = stages.some(info => info.state === "running" || activeExecution(info.runStatus ?? ""));
  const starts = stages.map(info => parseTimestampMs(info.startedAt)).filter(Boolean);
  const ends = stages.map(info => parseTimestampMs(info.endedAt ?? info.completedAt)).filter(Boolean);
  if (!starts.length) return null;
  return formatDuration(
    new Date(Math.min(...starts)).toISOString(),
    !running && ends.length ? new Date(Math.max(...ends)).toISOString() : null,
    running ? now : 0,
  );
}

function getRunDuration(run: RunResponse) {
  const jobs = run.run_jobs?.map((link) => link.job).filter(Boolean) ?? [];
  const startMs = Math.min(
    ...[
      parseTimestampMs(run.created_at),
      ...jobs.map((job) => parseTimestampMs(job.created_at)),
    ].filter(Boolean),
  );
  const endMs = Math.max(
    ...[
      parseTimestampMs(run.updated_at),
      ...jobs.map((job) => parseTimestampMs(job.updated_at)),
    ].filter(Boolean),
  );
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs)) return null;
  return formatDuration(
    new Date(startMs).toISOString(),
    new Date(endMs).toISOString(),
  );
}

function getRunOutputDisplayLabel(run: RunResponse) {
  return getAutoRebalanceRunDisplayLabel(run);
}

function getRunOutputSummary(run: RunResponse, usdInrRate: number) {
  const runLabel = getRunOutputDisplayLabel(run);
  const jobs = run.run_jobs?.map((link) => link.job).filter((job): job is JobResponse => Boolean(job)) ?? [];
  const classifications = jobs.map(classifyRunOutputJob);
  const completed = classifications.filter((state) => state === "completed").length;
  const partial = classifications.filter((state) => state === "partial").length;
  const failed = classifications.filter((state) => state === "failed").length;
  const totalCost = sumRebalanceCosts(jobs.map(job => ({ costUsd: job.estimated_cost })), usdInrRate);
  const duration = getRunDuration(run);
  return [
    `${runLabel} · ${formatTimestamp(run.created_at)} · Model jobs: ${jobs.length}`,
    `Completed: ${completed} · Partial: ${partial} · Failed: ${failed}`,
    duration ? `Time taken: ${duration}` : null,
    `Cost incurred: ${formatRebalanceCost(totalCost)}`,
  ]
    .filter(Boolean)
    .join("\n");
}

function formatInrCostFromUsd(value: number | null | undefined, usdInrRate: number) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return "Cost n/a";
  }
  return formatRebalanceCost({ costUsd: value }, usdInrRate);
}

function getJobDuration(job?: JobResponse | null) {
  return formatDuration(job?.created_at, job?.updated_at);
}

function getRunJobDisplayModels(jobs: JobResponse[]) {
  const totals = new Map<string, number>();
  jobs.forEach((job) => {
    const key = `${job.provider ?? "Unknown"}::${job.model ?? "Unknown"}`;
    totals.set(key, (totals.get(key) ?? 0) + 1);
  });
  const seen = new Map<string, number>();
  return jobs.map((job) => {
    const model = job.model ?? "Unknown";
    const key = `${job.provider ?? "Unknown"}::${model}`;
    const ordinal = (seen.get(key) ?? 0) + 1;
    seen.set(key, ordinal);
    return (totals.get(key) ?? 0) > 1 ? `${model} ${ordinal}` : model;
  });
}

function getAutoRebalanceStageForRun(
  run: RunListItem,
  portfolio: WorkflowPortfolio,
): AutoRebalanceCostBreakdownItem["stage"] | null {
  const market: SwingTradeMarket = portfolio === "zerodha" ? "india" : "us";
  const identity = getAnalysisRunIdentity(run);
  return identity.market === market && identity.stage !== "threats" ? identity.stage : null;
}

function buildThreatCostBreakdownItem(
  item: PortfolioAnalysisHistoryItem,
): AutoRebalanceCostBreakdownItem {
  return {
    id: `threat:${item.job_id}`,
    stage: "threats",
    sourceType: "job",
    jobId: item.job_id,
    runId: item.run_id ?? null,
    timestamp: item.updated_at ?? item.created_at ?? null,
    provider: item.provider,
    model: item.model,
    status: item.status,
    costUsd: typeof item.estimated_cost === "number" ? item.estimated_cost : null,
    llmCount: 1,
    autoRebalancePortfolio: item.auto_rebalance_portfolio ?? null,
    autoRebalanceSequence: item.auto_rebalance_sequence ?? null,
    autoRebalanceLabel: item.auto_rebalance_label ?? null,
  };
}

function buildRunCostBreakdownItems(
  run: RunListItem,
  portfolio: WorkflowPortfolio,
): AutoRebalanceCostBreakdownItem[] {
  const stage = getAutoRebalanceStageForRun(run, portfolio);
  if (!stage) return [];
  const jobs = run.run_jobs.map((link) => link.job);
  if (jobs.length === 0) {
    return [{
      id: `run:${run.id}:${stage}`,
      stage,
      sourceType: "run",
      runId: run.id,
      timestamp: getLatestRunTimestamp(run),
      runPrompt: run.prompt_preview,
      provider: "Unknown",
      model: "No LLM jobs",
      status: run.status,
      costUsd: null,
      llmCount: 0,
      autoRebalancePortfolio: run.auto_rebalance_portfolio ?? null,
      autoRebalanceSequence: run.auto_rebalance_sequence ?? null,
      autoRebalanceLabel: run.auto_rebalance_label ?? null,
    }];
  }
  return jobs.map((job) => ({
    id: `run:${run.id}:job:${job.id}:${stage}`,
    stage,
    sourceType: "run",
    runId: run.id,
    jobId: job.id,
    timestamp: job.updated_at ?? job.created_at ?? getLatestRunTimestamp(run),
    runPrompt: run.prompt_preview,
    provider: job.provider,
    model: job.model,
    status: job.status || run.status,
    costUsd: typeof job.estimated_cost === "number" ? job.estimated_cost : null,
    llmCount: 1,
    autoRebalancePortfolio: run.auto_rebalance_portfolio ?? job.auto_rebalance_portfolio ?? null,
    autoRebalanceSequence: run.auto_rebalance_sequence ?? job.auto_rebalance_sequence ?? null,
    autoRebalanceLabel: run.auto_rebalance_label ?? job.auto_rebalance_label ?? null,
  }));
}

function buildAutoRebalanceScanGroups(
  runs: RunListItem[],
  threatHistory: PortfolioAnalysisHistoryItem[],
  portfolio: WorkflowPortfolio,
  limited: boolean,
): AutoRebalanceScanGroup[] {
  const maxGapMs = 90 * 60 * 1000;
  const items = [
    ...threatHistory.map(buildThreatCostBreakdownItem),
    ...runs.flatMap((run) => buildRunCostBreakdownItems(run, portfolio)),
  ]
    .filter((item) => parseTimestampMs(item.timestamp) > 0)
    .sort((a, b) => parseTimestampMs(a.timestamp) - parseTimestampMs(b.timestamp));

  const groups: AutoRebalanceCostBreakdownItem[][] = [];
  items.forEach((item) => {
    const lastGroup = groups[groups.length - 1];
    const lastItem = lastGroup?.[lastGroup.length - 1];
    const hasReservedRunBoundary = Boolean(
      item.autoRebalanceSequence &&
      lastItem?.autoRebalanceSequence &&
      item.autoRebalancePortfolio &&
      lastItem.autoRebalancePortfolio,
    );
    const sameReservedRun = Boolean(
      hasReservedRunBoundary &&
      item.autoRebalancePortfolio === lastItem?.autoRebalancePortfolio &&
      item.autoRebalanceSequence === lastItem?.autoRebalanceSequence,
    );
    const differentReservedRun = Boolean(hasReservedRunBoundary && !sameReservedRun);
    const shouldStartNewGroup =
      !lastGroup ||
      !lastItem ||
      differentReservedRun ||
      (!sameReservedRun &&
        parseTimestampMs(item.timestamp) - parseTimestampMs(lastItem.timestamp) > maxGapMs);
    if (shouldStartNewGroup) {
      groups.push([item]);
      return;
    }
    lastGroup.push(item);
  });

  const chronologicalGroups = groups.map((group, index) => {
    const sortedItems = [...group].sort(
      (a, b) => parseTimestampMs(a.timestamp) - parseTimestampMs(b.timestamp),
    );
    const explicitSequence = sortedItems.find((item) => item.autoRebalanceSequence)?.autoRebalanceSequence ?? null;
    return {
      chronologicalSequence: index + 1,
      explicitSequence,
      sortedItems,
    };
  });
  const explicitSequenceCounts = chronologicalGroups.reduce<Record<number, number>>((counts, group) => {
    if (typeof group.explicitSequence === "number" && group.explicitSequence > 0) {
      counts[group.explicitSequence] = (counts[group.explicitSequence] ?? 0) + 1;
    }
    return counts;
  }, {});

  return chronologicalGroups
    .map((group) => {
      const { chronologicalSequence, explicitSequence, sortedItems } = group;
      const latestTimestamp = new Date(
        Math.max(...sortedItems.map((item) => parseTimestampMs(item.timestamp))),
      ).toISOString();
      const stageRank: Record<AutoRebalanceCostBreakdownItem["stage"], number> = {
        pairwise: 5,
        threats: 1,
        swing: 2,
        rebalance: 3,
        technical: 4,
      };
      const idParts = sortedItems.map((item) => item.id).join("|");
      let sequence = chronologicalSequence;
      let canUseExplicitLabel = false;
      if (
        typeof explicitSequence === "number" &&
        explicitSequence > 0 &&
        explicitSequenceCounts[explicitSequence] === 1
      ) {
        sequence = explicitSequence;
        canUseExplicitLabel = true;
      }
      const marketLabel = portfolio === "zerodha" ? "India" : "INDmoney US";
      const fallbackLabel = limited && !canUseExplicitLabel
        ? `${marketLabel} · ${getAutoRebalanceItemJobNumber(sortedItems[0])}`
        : `${marketLabel} Run #${sequence}`;
      const explicitLabel = sortedItems.find((item) => item.autoRebalanceLabel)?.autoRebalanceLabel ?? null;
      const label = canUseExplicitLabel && explicitLabel ? explicitLabel : fallbackLabel;
      return {
        id: `${portfolio}:${sequence}:${idParts}`,
        portfolio,
        timestamp: latestTimestamp,
        totalCostUsd: sortedItems.reduce(
          (total, item) => total + (item.costUsd ?? 0),
          0,
        ),
        label,
        sequence,
        items: sortedItems.sort((a, b) => {
          const rankDelta = stageRank[a.stage] - stageRank[b.stage];
          return rankDelta || parseTimestampMs(a.timestamp) - parseTimestampMs(b.timestamp);
        }),
      };
    })
    .sort((a, b) => parseTimestampMs(b.timestamp) - parseTimestampMs(a.timestamp));
}

function formatAutoRebalanceStageLabel(
  stage: AutoRebalanceCostBreakdownItem["stage"],
) {
  return getStageTileLabel(stage);
}

function getAutoRebalanceItemRunHref(item: AutoRebalanceCostBreakdownItem) {
  if (item.runId) return getRunDetailPathFromPrompt(item.runId, item.runPrompt);
  if (item.jobId) return URLs.routes.console.jobDetail(item.jobId);
  return null;
}

function getAutoRebalanceItemLlmHref(item: AutoRebalanceCostBreakdownItem) {
  const runHref = getAutoRebalanceItemRunHref(item);
  if (!runHref) return null;
  if (item.runId && item.jobId) return `${runHref}#llm-output-job-${item.jobId}`;
  return runHref;
}

function getAutoRebalanceItemJobNumber(item: AutoRebalanceCostBreakdownItem) {
  if (item.jobId) return `Job #${item.jobId}`;
  if (item.runId) return `Run #${item.runId}`;
  return "—";
}

function groupAutoRebalanceItemsByStage(items: AutoRebalanceCostBreakdownItem[]) {
  const stageOrder: AutoRebalanceCostBreakdownItem["stage"][] = [
    "threats",
    "swing",
    "rebalance",
    "technical",
    "pairwise",
  ];
  return stageOrder
    .map((stage) => ({
      stage,
      items: items.filter((item) => item.stage === stage),
    }))
    .filter((section) => section.items.length > 0);
}

function AutoRebalanceCostLink({
  href,
  children,
  className,
}: {
  href: string | null;
  children: ReactNode;
  className?: string;
}) {
  if (!href) return <span className={className}>{children}</span>;
  return (
    <Link href={href} className={cn("hover:text-blue-700 hover:underline", className)}>
      {children}
    </Link>
  );
}

function isRunForStageHistory(
  run: RunResponse,
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio,
) {
  const market: SwingTradeMarket = portfolio === "zerodha" ? "india" : "us";
  if (isCard(stage) || stage === "swing") return isAnalysisRunForStage(run, stage, market);
  return false;
}

function buildStageLlmHistoryEntries(
  runs: RunResponse[],
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio,
): StageLlmHistoryEntry[] {
  return runs
    .filter((run) => isRunForStageHistory(run, stage, portfolio))
    .flatMap((run) =>
      (run.run_jobs ?? []).flatMap((link) => {
        const job = link.job;
        if (!job) return [];
        return [{
          id: `${run.id}:${job.id}`,
          runId: run.id,
          jobId: job.id,
          timestamp: job.updated_at ?? job.created_at ?? run.updated_at ?? run.created_at ?? null,
          provider: job.provider,
          model: job.model,
          runtime: getJobDuration(job),
          costUsd: typeof job.estimated_cost === "number" ? job.estimated_cost : null,
          status: classifyRunOutputJob(job),
          rawStatus: job.status || run.status || "unknown",
        }];
      }),
    )
    .sort((a, b) => parseTimestampMs(b.timestamp) - parseTimestampMs(a.timestamp));
}

function hasKnownUsdCost(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

function toHistoricalLlmCostKey(
  provider: string | null | undefined,
  model: string | null | undefined,
) {
  return provider && model ? `${provider}::${model}` : null;
}

function toRoundedInrCost(usdCost: number, usdInrRate: number) {
  return Math.round(usdCost * usdInrRate * 100) / 100;
}

function buildRunHistoricalCostMapInr(
  runs: RunResponse[],
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio,
  usdInrRate: number,
): HistoricalLlmCostMapInr {
  const costs: HistoricalLlmCostMapInr = {};
  if (!isVerifiedFxRate(usdInrRate)) return costs;
  buildStageLlmHistoryEntries(runs, stage, portfolio).forEach((entry) => {
    const key = toHistoricalLlmCostKey(entry.provider, entry.model);
    if (!key || costs[key] !== undefined) return;
    // The Auto-rebalance history popup reports actual incurred cost for any
    // job that reached the backend and recorded spend, including partial runs.
    // Use the same source for Select LLM indicatory costs so the selector
    // mirrors the latest incurred amount instead of falling back to stale
    // provider estimates for non-completed-but-charged jobs.
    if (!hasKnownUsdCost(entry.costUsd)) return;
    costs[key] = toRoundedInrCost(entry.costUsd, usdInrRate);
  });
  return costs;
}

function buildThreatHistoricalCostMapInr(
  history: PortfolioAnalysisHistoryItem[],
  usdInrRate: number,
): HistoricalLlmCostMapInr {
  const costs: HistoricalLlmCostMapInr = {};
  if (!isVerifiedFxRate(usdInrRate)) return costs;
  history
    .slice()
    .sort(
      (a, b) =>
        parseTimestampMs(b.updated_at ?? b.created_at) -
        parseTimestampMs(a.updated_at ?? a.created_at),
    )
    .forEach((item) => {
      const key = toHistoricalLlmCostKey(item.provider, item.model);
      if (!key || costs[key] !== undefined) return;
      if (!hasKnownUsdCost(item.estimated_cost)) return;
      costs[key] = toRoundedInrCost(item.estimated_cost, usdInrRate);
    });
  return costs;
}

async function loadStageHistoricalCostMapInr(
  stage: WorkflowStageKey,
  portfolio: WorkflowPortfolio,
  usdInrRate: number,
): Promise<HistoricalLlmCostMapInr> {
  if (!isVerifiedFxRate(usdInrRate)) return {};
  if (stage === "sync" || stage === "actionables") return {};
  if (stage === "threats") {
    const response = portfolio === "zerodha"
      ? await apiService.zerodhaThreatsHistory({ limit: 200 })
      : await apiService.indmoneyUsThreatsHistory({ limit: 200 });
    return buildThreatHistoricalCostMapInr(response.history ?? [], usdInrRate);
  }

  const runs = await fetchAllFullRuns();
  return buildRunHistoricalCostMapInr(runs, stage, portfolio, usdInrRate);
}

function getRunOutputStatusClass(status: RunOutputJobStatus) {
  if (status === "completed") return "border-emerald-200 bg-emerald-50 text-emerald-700";
  if (status === "partial") return "border-sky-200 bg-sky-50 text-sky-700";
  if (status === "failed") return "border-red-200 bg-red-50 text-red-700";
  return "border-slate-200 bg-slate-50 text-slate-600";
}

function getRunOutputStatusLabel(status: RunOutputJobStatus) {
  if (status === "completed") return "Completed";
  if (status === "partial") return "Partial";
  if (status === "failed") return "Failed";
  return "Other";
}

function RunOutputDetails({ run, pairwise = false }: { run: RunResponse; pairwise?: boolean }) {
  const { rate: usdInrRate } = useRebalanceCostQuote();
  const [highlightedJobId, setHighlightedJobId] = useState<number | null>(null);
  const jobs = run.run_jobs?.map((link) => link.job).filter((job): job is JobResponse => Boolean(job)) ?? [];
  const classifications = jobs.map(classifyRunOutputJob);
  const completed = classifications.filter((state) => state === "completed").length;
  const partial = classifications.filter((state) => state === "partial").length;
  const failed = classifications.filter((state) => state === "failed").length;
  const duration = getRunDuration(run);
  const totalCost = sumRebalanceCosts(jobs.map(job => ({ costUsd: job.estimated_cost })), usdInrRate);
  const runLabel = getRunOutputDisplayLabel(run);
  const displayModels = getRunJobDisplayModels(jobs);

  const scrollToJob = (jobId: number) => {
    setHighlightedJobId(jobId);
    window.setTimeout(() => setHighlightedJobId((current) => (current === jobId ? null : current)), 1000);
    document.getElementById(`run-output-job-${jobId}`)?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  };

  return (
    <div className="max-w-full space-y-4 overflow-x-hidden bg-white p-5 text-slate-900">
      <section className="rounded-3xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.22em] text-slate-400">
              Last Run Summary
            </p>
            <h4 className="mt-2 text-lg font-extrabold text-slate-950">
              {runLabel} · {formatTimestamp(run.created_at)}
              <span className="block text-sm font-semibold text-slate-600 sm:ml-2 sm:inline">
                Models used: {new Set(jobs.map(job => job.provider + "/" + job.model)).size} · Model jobs: {jobs.length}{duration ? ` · Time taken: ${duration}` : ""}
              </span>
            </h4>
          </div>
          <div className="grid grid-cols-3 gap-2 text-center text-xs font-bold uppercase tracking-[0.14em]">
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-5 py-3 text-emerald-700">
              <span className="block text-xl">{completed}</span>Completed
            </div>
            <div className="rounded-2xl border border-sky-200 bg-sky-50 px-5 py-3 text-sky-700">
              <span className="block text-xl">{partial}</span>Partial
            </div>
            <div className="rounded-2xl border border-red-200 bg-red-50 px-5 py-3 text-red-700">
              <span className="block text-xl">{failed}</span>Failed
            </div>
          </div>
        </div>
        <p className="mt-2 text-sm font-semibold text-slate-600">Cumulative cost: {formatRebalanceCost(totalCost)}</p>
        <div className="mt-4 overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="overflow-x-auto">
            <SortableDataTable className="min-w-full text-left text-sm">
              <thead className="bg-slate-50 text-[11px] uppercase tracking-[0.14em] text-slate-500">
                <tr>
                  <th className="px-4 py-3 font-bold">Provider</th>
                  <th className="px-4 py-3 font-bold">Model</th>
                  <th className="px-4 py-3 font-bold">Status</th>
                  <th className="px-4 py-3 font-bold">Runtime</th>
                  <th className="px-4 py-3 font-bold">Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {jobs.map((job, index) => {
                  const state = classifyRunOutputJob(job);
                  const jobDuration = getJobDuration(job);
                  return (
                    <tr
                      key={`summary-job-${job.id}`}
                      role="button"
                      tabIndex={0}
                      onClick={() => scrollToJob(job.id)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") scrollToJob(job.id);
                      }}
                      className="cursor-pointer bg-white transition hover:bg-slate-50"
                      title={`Jump to ${job.provider}/${job.model}`}
                    >
                      <td className="px-4 py-3 font-bold capitalize text-slate-900">{job.provider}</td>
                      <td className="px-4 py-3 font-semibold text-slate-700">{displayModels[index]}</td>
                      <td className="px-4 py-3">
                        <span className={`rounded-full border px-2.5 py-1 text-xs font-bold ${getRunOutputStatusClass(state)}`}>
                          {getRunOutputStatusLabel(state)}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-600">{jobDuration ?? "n/a"}</td>
                      <td className="px-4 py-3 font-bold text-slate-700">{formatInrCostFromUsd(job.estimated_cost, usdInrRate)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </SortableDataTable>
          </div>
        </div>
        <p className="mt-4 text-xs text-slate-500">
          Partially usable LLM outputs are counted separately. Missing or unaligned values are excluded from calculations.
        </p>
      </section>

      {jobs.map((job, index) => {
        const state = classifyRunOutputJob(job);
        const isHighlighted = highlightedJobId === job.id;
        return (
          <section
            key={`details-job-${job.id}`}
            id={`run-output-job-${job.id}`}
            className={`scroll-mt-6 overflow-hidden rounded-2xl border bg-white transition duration-300 ${
              isHighlighted
                ? "border-blue-400 ring-4 ring-blue-200"
                : "border-slate-200"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div>
                <h4 className="font-bold text-slate-950">
                  <span className="capitalize">{job.provider}</span>
                  <span className="ml-3 text-sm font-medium text-slate-500">{displayModels[index]}</span>
                  <span className="ml-3 text-sm font-medium text-slate-500">Job #{job.id}</span>
                </h4>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                <span>Run timer: {getJobDuration(job) ?? "n/a"}</span>
                <span>Cost: {formatInrCostFromUsd(job.estimated_cost, usdInrRate)}</span>
                <span className={`rounded-full border px-2 py-1 ${getRunOutputStatusClass(state)}`}>
                  {getRunOutputStatusLabel(state)}
                </span>
              </div>
            </div>
            {job.error_message ? (
              <div className={cn("m-5 rounded-none border p-4 text-sm leading-6", state === "partial" ? "border-amber-200 bg-amber-50 text-amber-800" : "border-red-200 bg-red-50 text-red-700")}>
                {job.error_message}
              </div>
            ) : null}
            {job.response?.trim() ? (
              <div className="m-5 max-w-full overflow-x-auto rounded-2xl bg-slate-50 p-5">
                <StandardLlmOutputRenderer content={job.response.trim()} pairwisePrompt={pairwise ? job.prompt || run.prompt : undefined} />
              </div>
            ) : (
              <div className="m-5 rounded-2xl bg-slate-50 p-5 text-xs leading-6 text-slate-700">
                No response text saved.
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}

function getStageOutputRoute(
  portfolio: WorkflowPortfolio,
  stage: WorkflowStageKey,
) {
  const zerodha = portfolio === "zerodha";
  const routeByStage: Record<WorkflowStageKey, string> = {
    pairwise: URLs.routes.console.dashboard(),
    sync: zerodha
      ? URLs.routes.console.zerodha()
      : URLs.routes.console.indmoneyUs(),
    threats: zerodha
      ? URLs.routes.console.zerodhaThreats()
      : URLs.routes.console.indmoneyUsThreats(),
    swing: zerodha
      ? URLs.routes.console.zerodhaSwingTrade()
      : URLs.routes.console.indmoneyUsSwingTrade(),
    rebalance: zerodha
      ? URLs.routes.console.zerodhaRebalance()
      : URLs.routes.console.indmoneyUsRebalance(),
    technical: URLs.routes.console.dashboard(),
    actionables: `${URLs.routes.console.dashboard()}#final-actionables`,
  };
  return routeByStage[stage];
}

const indmoneyBasketColumns: BasketColumnLayout = {
  hidden: ["Consensus", "Action", "Side", "Action New", "Quoted LTP", "Limit Price", "Status"],
  order: ["Selection", "Stock", "Screener", "Score", "Historical Weighted Score",
    "Current Weight", "Target Weight", "Weight Difference", "Action Indmoney Stocks", "Action Indmoney Amount",
    "Target Indmoney Stocks", "Target Indmoney Amount", "Units", "%", "Vendor LTP", "Amount", "Order Type"],
  names: {},
};

function ZerodhaBasketPreviewDialog(props: Parameters<typeof ScopedZerodhaBasketPreviewDialog>[0]) {
  const { user } = useAuth();
  const owner = user && Number.isSafeInteger(user.id) && user.id > 0 ? user.id : null;
  const [columnPreferences, setColumnPreferences] = useState<Record<string, BasketColumnLayout>>({});
  const swingScope = props.savedSwingRun ? ":swing-playbooks" : "";
  const preferenceScope = `${owner ?? "anonymous"}:${props.basketBrokerLabel ?? "Zerodha"}:${props.tradingViewMarket ?? "india"}${swingScope}`;
  const defaults = props.tradingViewMarket === "us" ? indmoneyBasketColumns : undefined;
  useEffect(() => {
    if (owner === null) return;
    const hidden = readBasketColumnLayout(preferenceScope, defaults);
    setColumnPreferences(current => Object.hasOwn(current, preferenceScope) ? current : { ...current, [preferenceScope]: hidden });
  }, [owner, preferenceScope, defaults]);
  const saved = columnPreferences[preferenceScope] ?? defaults;
  function updateLayout(change: (layout: BasketColumnLayout) => BasketColumnLayout) {
    const previous = saved ?? (owner === null ? emptyBasketColumnLayout() : readBasketColumnLayout(preferenceScope));
    const next = change(previous);
    if (owner !== null) writeBasketColumnLayout(preferenceScope, next);
    setColumnPreferences(current => ({ ...current, [preferenceScope]: next }));
  }
  return <ScopedZerodhaBasketPreviewDialog
    key={`${preferenceScope}:${props.savedSwingRun?.id ?? props.detailsData.portfolioSnapshot?.captured_at ?? "missing"}:${props.open}`}
    {...props}
    widthOwner={props.savedSwingRun ? null : owner}
    columnPreferences={{
      hiddenColumns: saved?.hidden ?? [],
      order: saved?.order ?? [],
      names: saved?.names ?? {},
      toggle: id => updateLayout(layout => ({
        ...layout,
        hidden: layout.hidden.includes(id) ? layout.hidden.filter(value => value !== id) : [...layout.hidden, id],
      })),
      reorder: order => updateLayout(layout => ({ ...layout, order })),
      rename: (id, name) => updateLayout(layout => ({ ...layout, names: { ...layout.names, [id]: name } })),
    }}
  />;
}

export type SwingPlaybooksBasketRow = {
  listing: string;
  symbol: string;
  exchange: string;
  name: string;
  playbook: string;
  score: number | null;
  rank: number | null;
  status: string;
  action: string;
  reason: string;
  evidenceStatus?: string | null;
  currentUnits?: number | null;
  currentValue?: number | null;
  price?: number | null;
  quoteAt?: string | null;
  quoteSource?: string | null;
  targetUnits?: number | null;
  targetWeight?: number | null;
  entryQuality?: number | null;
  setup?: number | null;
  quality?: number | null;
  stop?: number | null;
  risk?: number | null;
  draft?: { units: number; price: number; amount: number; side: "BUY" | "SELL" } | null;
};

export type SwingPlaybooksBasketRun = {
  id: string;
  capturedAt: string;
  rows: SwingPlaybooksBasketRow[];
  riskAppetite: string;
  holdingHorizon: string;
  availableCash: number | null;
  portfolioValue: number | null;
  snapshotAt?: string | null;
  limits: {
    maximumStocks?: number | null;
    maxStockWeightPct?: number | null;
    cashReserve?: number | null;
    maxSectorWeightPct?: number | null;
    maxTradeRisk?: number | null;
    maxPortfolioRisk?: number | null;
  };
  submissionBlocker?: string | null;
};

const swingRankName = "Swing Rank Scorecard";
const swingEvidenceName = "AI Evidence Review";
const swingBasketBlocker = "Swing Playbooks order placement requires broker preflight and is currently unavailable.";
const emptySwingDetails: BasketDetailsData = {portfolioSnapshot: null, eventsAnalysis: null, threatsAnalysis: null, error: null};

// The adapter provides the native basket with frozen Swing values. The basket
// uses these values directly, including when a row is ineligible for execution.
function adaptSwingPlaybooksBasket(run: SwingPlaybooksBasketRun) {
  const finalRows = new Map<string, FinalRow>();
  const orders: ZerodhaBasketPreviewOrder[] = [];
  for (const row of run.rows) {
    const listing = stockIdentity(row.symbol, row.exchange);
    if (row.listing !== listing || finalRows.has(listing)) continue;
    const action = parseActionLabel(row.action);
    const draft = row.draft;
    const hasDraft = draft && action && draftDirection(action) === draft.side &&
      ["NSE", "BSE"].includes(row.exchange) && Number.isSafeInteger(draft.units) && draft.units > 0 &&
      validDisplayPrice(draft.price) !== null && Number.isFinite(draft.amount) && draft.amount > 0 &&
      Math.abs(draft.units * draft.price - draft.amount) <= 0.011;
    finalRows.set(listing, {
      listing, symbol: row.symbol, exchange: row.exchange, name: row.name, origin: "Swing Playbooks",
      screeners: row.playbook ? [row.playbook] : [],
      status: row.status, rank: row.rank, final: row.score, signed: row.score === null ? null : row.score - 50,
      action: row.action, sizing_reason: row.reason, available_weight: row.score === null ? 0 : 100,
      scores: {[swingRankName]: row.score, [swingEvidenceName]: null},
      contributions: {rebalance: null, technical: null, threats: null, pairwise: null},
      units: row.currentUnits ?? null, settled: row.currentUnits ?? null, value: row.currentValue ?? null,
      price: row.price ?? draft?.price ?? null, suggested_units: hasDraft ? draft.units : null,
    });
    if (!hasDraft) continue;
    const actions = STANDARD_ACTION_ORDER.map(key => [key, 0]);
    const position = {currentUnits: row.currentUnits ?? null, currentInvestmentAmount: row.currentValue ?? null};
    const stock: StockConsensus = {
      key: listing, symbol: row.symbol, exchange: row.exchange,
      representative: {"Stock Symbol": row.symbol, "Stock Name": row.name, "Exchange Symbol": row.exchange},
      positionContext: {source: "portfolio-snapshot", ...position},
      consensusAction: action, totalSuggestions: 0,
      actionCounts: Object.fromEntries(actions) as StockConsensus["actionCounts"],
      actionAverages: Object.fromEntries(STANDARD_ACTION_ORDER.map(key => [key, {...position, units: null, amount: null}])) as StockConsensus["actionAverages"],
      rows: [], breakupEntries: [], swingScanEntries: [],
    };
    const detail: ScoreMatrixDetail = {
      stockKey: listing, stockSymbol: row.symbol, stockName: row.name, stockExchange: row.exchange,
      currentUnits: position.currentUnits, calculationPolicy: "swing-playbooks", calculatedScore: row.score,
      calculatedAction: action, calculatedUnitsChange: draft.side === "BUY" ? draft.units : -draft.units,
      modeAction: null, meanScore: null, meanUnitsChange: null, meanModeAction: null, meanModeUnitsChange: null,
      matchedRuleId: "saved-swing-playbooks-draft", rows: [], rules: [], detailedRationaleRows: [],
      detailedRationaleFinalScore: row.score, detailedRationaleDenominator: 0, rebalanceSourceLabel: null,
      rebalanceSourceRunId: null, technicalScanSourceLabel: null, technicalScanSourceRunId: null,
    };
    orders.push({
      id: listing, symbol: row.symbol, exchange: row.exchange, stock, detail, action, side: draft.side,
      units: draft.units, baseUnits: draft.units, currentUnits: position.currentUnits,
      price: draft.price, lastPrice: row.price ?? draft.price, amount: draft.amount, availableBalance: run.availableCash,
      percent: draft.side === "SELL" && position.currentUnits ? draft.units / position.currentUnits * 100 : 100,
      orderKind: "Market", technicalScan: null,
      draftContext: {action, originalAction: row.action, suggestedUnits: draft.units, source: row.quoteSource ?? undefined, asOf: row.quoteAt ?? undefined},
    });
  }
  const revision: BasketScoreRevision = {
    capturedAt: run.capturedAt, formula: null, differences: [], divisors: [], sequence: 0,
    version: "swing-playbooks", replayed: false, originals: new Map(), saved: new Map(), finalRows,
    scorecards: [
      {id: swingRankName, weight: 100, scored: [...finalRows.values()].filter(row => row.final !== null).length, inputs: finalRows.size, pending: false},
      {id: swingEvidenceName, weight: 0, scored: 0, inputs: finalRows.size, pending: false},
    ],
    weights: {[swingRankName]: 100, [swingEvidenceName]: 0},
  };
  return {orders, revision};
}

export function SwingPlaybooksBasketDialog({open, onClose, run, initialPresentation = "v1"}: {open: boolean; onClose: () => void; run: SwingPlaybooksBasketRun; initialPresentation?: BasketPresentation}) {
  const [presentation, setPresentation] = useState<BasketPresentation>(initialPresentation);
  const {orders, revision} = useMemo(() => adaptSwingPlaybooksBasket(run), [run]);
  const [selected, setSelected] = useState<{runId: string; ids: Set<string>} | null>(null);
  const selectedIds = selected?.runId === run.id ? selected.ids : new Set<string>();
  const toggleAll = (ids: string[] = []) => setSelected(current => ({
    runId: run.id, ids: toggleVisibleSelection(current?.runId === run.id ? current.ids : new Set(), ids),
  }));
  const close = () => { setSelected(null); onClose(); };
  return <ZerodhaBasketPreviewDialog
    open={open} onClose={close} presentation={presentation} onPresentationChange={setPresentation} loading={false} error={null} orders={orders} selectedIds={selectedIds}
    onToggle={id => toggleAll([id])} onToggleAll={toggleAll} onToggleSection={(_, ids) => toggleAll(ids)}
    onOrderKindChange={() => {}} onPercentChange={() => {}} onUnitsChange={() => {}}
    onPlaceOrder={() => {}} placing={false} directMarketAvailable={false} orderSubmissionBlockedReason={run.submissionBlocker || swingBasketBlocker}
    executionMode="direct_market" onExecutionModeChange={() => {}} onRefreshLtp={() => {}} ltpRefreshing={false}
    ltpRefreshedAt={null} submission={null} detailsData={emptySwingDetails} historicalRows={[]}
    formulaConfig={normalizeScoreMatrixFormulaConfig()} onFormulaConfigChange={() => {}} buyThreshold={0} buyThresholdDraft="0"
    onBuyThresholdDraftChange={() => {}} scoreRevision={revision} savedSwingRun={run}
    basketInfoText="These selections preview the saved Swing Playbooks drafts and their estimated amounts. Review the saved quote, entry and risk before execution."
  />;
}

function BasketThreats({source, rows}: {source: NonNullable<CardFinal["threats"]>; rows?: Map<string, FinalRow>}) {
  const listings = [...(rows?.values() ?? [])];
  const severe = listings.filter(row => row.threats?.severe);
  const review = listings.filter(row => row.threats?.shadow_review?.reason);
  const carry = {
    eligible: "Within carry requirements",
    expired: "Past the carry limit",
    method_mismatch: "Scoring method differs",
    unverified: "Carry provenance unavailable",
  };
  const scoring = source.scoring_output_id;
  const assessment = source.assessment_output_id;
  return <details className="mb-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-800">
    <summary className="cursor-pointer font-semibold">
      Threats evidence {scoring ? `· Scorecard output #${scoring} (${source.scoring_freshness})` : "· No consolidated score used"}
      {severe.length > 0 && ` · Severe verified events for ${severe.length} listings`}
    </summary>
    <p className="mt-2">{assessment ? `Assessment output #${assessment} · Stage 2 #${source.assessment_revision_id} · ${source.assessment_status} · ${formatTimestamp(source.assessment_as_of)}` : "No saved assessment"}</p>
    {scoring && <p>Scoring evidence · Stage 2 #{source.scoring_revision_id} · {formatTimestamp(source.scoring_as_of)}</p>}
    {source.scoring_carry_status && <p>{carry[source.scoring_carry_status]} · {source.carry_hours}h carry horizon
      {!source.strict_carry && " · Review only"}</p>}
    {source.scoring_excluded_reason && <p>{source.scoring_excluded_reason === "stage4_consumption_disabled"
      ? "Stage 4 Threats scoring disabled for this market or account"
      : "Saved Threats rows were ineligible for this calculation"}</p>}
    <p>Assigned weight {source.assigned_weight}% · Available weight {source.available_weight}%</p>
    {severe.length > 0 && <ul className="mt-2 list-inside list-disc">
      {severe.map(row => <li key={row.listing}>{row.listing} · {row.threats?.assessment_freshness} evidence · {row.threats?.verified_categories ?? "—"}/8 categories</li>)}
    </ul>}
    {source.shadow_review && <details className="mt-3">
      <summary className="cursor-pointer">Shadow review · {review.length} listings flagged</summary>
      <ul className="mt-2 list-inside list-disc">
        {review.map(row => {
          const check = row.threats?.shadow_review;
          return <li key={row.listing}>{row.listing} · {check?.reason === "severe_verified_event" ? "Severe event" : "Incomplete evidence"}
            {check?.known_risk_floor != null && ` · Risk bounds ${check.known_risk_floor}–${check.known_risk_ceiling}/100`}
          </li>;
        })}
      </ul>
    </details>}
  </details>;
}

type AnalysisOnlyBasket = Pick<CardFinal, "sequence" | "stage2_coverage">;
type BasketDetailsData = StockDetailsData & {
  buyHistorySnapshot?: StockDetailsData["portfolioSnapshot"];
  partialBuyHistory?: PartialUsBuyHistoryReceipt | null;
  analysisOnly?: AnalysisOnlyBasket;
};

const basketScreenerNames: Record<string, string> = {
  "trend-pullback": "Trend & Pullback Scan",
  "tight-base": "Tight Base Scan",
  "base-reclaim": "Base & Reclaim Scan",
  swing: "Swing Scan",
  csv: "CSV Screener",
};

function ZerodhaAnalysisOnlyOrderPreview({ sequence, stage2_coverage: coverage }: AnalysisOnlyBasket) {
  const incompleteSources = Object.entries(coverage?.sources ?? {}).filter(([, source]) => source.status !== "completed");

  return (
    <section data-basket-v2-section="orders blocked" className="mt-3 rounded-xl border border-slate-200 bg-white text-sm">
      <div className="overflow-x-auto">
        <table aria-label="Order preview" className="w-full min-w-96 text-left">
          <thead className="border-b border-slate-200 bg-slate-50">
            <tr>
              <th scope="col" className="px-4 py-2 font-semibold">Stock</th>
              <th scope="col" className="px-4 py-2 font-semibold">Side</th>
              <th scope="col" className="px-4 py-2 text-right font-semibold">Units</th>
              <th scope="col" className="px-4 py-2 text-right font-semibold">Estimated amount</th>
            </tr>
          </thead>
          <tbody>
            <tr><td colSpan={4} className="px-4 py-3 text-slate-700">No orders to preview for India run #{sequence}.</td></tr>
          </tbody>
        </table>
      </div>
      <div className="space-y-2 border-t border-slate-200 px-4 py-3">
        {coverage?.holdings_available === false && (
          <p>Stage 1 holdings evidence is unavailable{coverage.rejected_holdings_receipt?.reason
            ? ` · ${coverage.rejected_holdings_receipt.reason}` : "."}</p>
        )}
        {coverage && <p>Stage 2 has usable results from {coverage.successful} of {coverage.selected} selected sources.</p>}
        {incompleteSources.length > 0 && (
          <ul aria-label="Incomplete Stage 2 sources" className="list-disc space-y-1 pl-5">
            {incompleteSources.map(([key, source]) => (
              <li key={key}>
                <span className="font-medium">{basketScreenerNames[key] ?? key}</span>
                {" · "}{source.error || source.status}
              </li>
            ))}
          </ul>
        )}
        <Link href={`/console/auto-rebalance-runs/zerodha/${sequence}`} className="inline-block text-blue-700 underline">
          View India run #{sequence} evidence
        </Link>
      </div>
    </section>
  );
}

function ScopedZerodhaBasketPreviewDialog({
  open,
  presentation = "v1",
  onPresentationChange,
  loading,
  error,
  allocationUniverse = [],
  scoreSourceRuns = [],
  orders,
  selectedIds,
  onClose,
  onToggle,
  onToggleAll,
  onToggleSection,
  onOrderKindChange,
  onPercentChange,
  onUnitsChange,
  onWholeShareChoice,
  onPlaceOrder,
  placing,
  directMarketAvailable,
  orderSubmissionBlockedReason,
  receiptReview,
  selectionLocked = false,
  showSubmissionNotice = true,
  executionMode,
  onExecutionModeChange,
  onRefreshLtp,
  ltpRefreshing,
  ltpRefreshedAt,
  submission,
  detailsData,
  historicalRows,
  formulaConfig,
  onFormulaConfigChange,
  buyThreshold,
  buyThresholdDraft,
  onBuyThresholdDraftChange,
  previewLabel = "Zerodha Basket Preview",
  onDefaultSelection,
  basketTitle = "Zerodha India Place Order Basket",
  basketBrokerLabel = "Zerodha",
  tradingViewMarket = "india",
  tradingViewTitle = "Zerodha India Basket TradingView URLs",
  tradingViewAriaLabel = "Open Zerodha India basket TradingView URL list",
  loadingLabel = "Preparing Zerodha basket…",
  scoreRevision: savedRevision, weightBoard, refreshWeights, viewPreviousBasket,
  openSavedBasket,
  compareCurrentSettings,
  scoreScanCompletedAt: scoreScanCompletedAtOverride = null,
  primaryButtonLabel,
  basketInfoText = "All rows are visible and selectable. Selection does not assert execution validity. Review the basket here, use protected MARKET for all selected stocks by default whenever direct Kite Connect access is enabled during regular market hours. Market drafts require enabled direct broker access; no silent LIMIT fallback is used.",
  basketCurrency = "INR",
  savedSwingRun,
  widthOwner,
  captureEvidence = false,
  onEvidenceCaptured,
  columnPreferences,
}: {
  open: boolean;
  presentation?: BasketPresentation;
  onPresentationChange?: (presentation: BasketPresentation) => void;
  captureEvidence?: boolean;
  onEvidenceCaptured?: () => void;
  loading: boolean;
  error: string | null;
  orders: ZerodhaBasketPreviewOrder[];
  allocationUniverse?: DashboardActionRow[];
  scoreSourceRuns?: RunResponse[];
  selectedIds: Set<string>;
  onClose: () => void;
  onToggle: (id: string) => void;
  onToggleAll: (ids?: string[]) => void;
  onDefaultSelection?: (ids: Set<string>) => void;
  onToggleSection: (action: ActionCategory, visibleIds?: string[]) => void;
  onOrderKindChange: (id: string, orderKind: ZerodhaBasketOrderKind) => void;
  onPercentChange: (id: string, percent: ZerodhaBasketOrderPercent) => void;
  onUnitsChange: (id: string, delta: number) => void;
  onWholeShareChoice?: (id: string, choice: "keep" | "exit") => void;
  onPlaceOrder: (drafts?: ZerodhaBasketPreviewOrder[]) => void;
  placing: boolean;
  directMarketAvailable: boolean;
  orderSubmissionBlockedReason?: string | null;
  receiptReview?: ComponentProps<typeof ZerodhaBasketReceipt>;
  selectionLocked?: boolean;
  showSubmissionNotice?: boolean;
  executionMode: ZerodhaExecutionMode;
  onExecutionModeChange: (mode: ZerodhaExecutionMode) => void;
  onRefreshLtp: () => void;
  ltpRefreshing: boolean;
  ltpRefreshedAt: string | null;
  submission: ZerodhaBasketSubmission | null;
  detailsData: BasketDetailsData;
  historicalRows: HistoricalDashboardActionRow[];
  formulaConfig: ScoreMatrixFormulaConfig;
  onFormulaConfigChange: (updater: (current: ScoreMatrixFormulaConfig) => ScoreMatrixFormulaConfig) => void;
  buyThreshold: number;
  buyThresholdDraft: string;
  onBuyThresholdDraftChange: (value: string) => void;
  previewLabel?: string;
  basketTitle?: string;
  basketBrokerLabel?: string;
  tradingViewMarket?: SwingTradeMarket;
  tradingViewTitle?: string;
  tradingViewAriaLabel?: string;
  loadingLabel?: string;
  openSavedBasket?: () => void;
  compareCurrentSettings?: () => void;
  scoreRevision?: BasketScoreRevision | null;
  weightBoard?:Board|null;
  viewPreviousBasket?: () => void;
  refreshWeights?:(weights:Record<string,number>,version:number,profile?:string,edit?:PackageEdit)=>Promise<WeightReceipt>;
  scoreScanCompletedAt?: string | null;
  primaryButtonLabel?: string;
  basketInfoText?: ReactNode;
  basketCurrency?: "INR" | "USD";
  savedSwingRun?: SwingPlaybooksBasketRun;
  widthOwner?: number | null;
  columnPreferences?: { hiddenColumns: string[]; order?: string[]; names?: Record<string, string>; toggle: (label: string) => void; reorder?: (order: string[]) => void; rename?: (id: string, name: string) => void };
}) {
  const reviewDialog = useReviewDialog<HTMLDivElement>(open, onClose);
  const [basketV2Tab, setBasketV2Tab] = useState<BasketV2Tab>("orders");
  const [basketV2Compact, setBasketV2Compact] = useState(true);
  const v2 = basketV2Enabled && presentation === "v2";
  const orderBlockersId = useId();
  const [scoreListing,setScoreListing] = useState<string|null>(null);
  const [profilePending,setProfilePending] = useState(false);
  const [scorecardsExpanded, setScorecardsExpanded] = useState(false);
  const scoreRevision = savedRevision;
  const shownScorecards = scorecardsExpanded ? scoreRevision?.scorecards ?? [] : [];
  const scoreRow = scoreListing ? scoreRevision?.finalRows?.get(scoreListing) : undefined;
  const swingRows = new Map<string, SwingPlaybooksBasketRow>();
  for (const row of savedSwingRun?.rows ?? []) {
    if (row.listing === stockIdentity(row.symbol, row.exchange) && !swingRows.has(row.listing)) swingRows.set(row.listing, row);
  }
  const swingScoreRow = scoreListing ? swingRows.get(scoreListing) : undefined;
  const [marketNoticeOpen, setMarketNoticeOpen] = useState(false);
  const [usOrderReview, setUsOrderReview] = useState(false);
  const [usCopyStatus, setUsCopyStatus] = useState<string | null>(null);
  const usBasket = tradingViewMarket === "us";
  const isZerodhaPreview = tradingViewMarket === "india";
  const editStrategySetups = !savedSwingRun;
  const entryEnabled = !savedSwingRun;
  const basketMarket = usBasket ? "indmoney_us" : "india";
  const exitMarket = usBasket ? "us" : "india";
  const exitCoverage = useExitCoverage(exitMarket, open && (usBasket || isZerodhaPreview));
  const entryScope = [scoreRevision?.sequence, scoreRevision?.inputRevision, scoreRevision?.finalId].join(":");
  const [expandedEntry, setExpandedEntry] = useState<{ id: string; scope: string } | null>(null);
  if (expandedEntry && (!open || expandedEntry.scope !== entryScope)) setExpandedEntry(null);
  const entryDetailsId = open && expandedEntry?.scope === entryScope ? expandedEntry.id : null;
  const entryEvidence = useBasketChartReview(open && entryEnabled, widthOwner, basketMarket, scoreRevision?.sequence, scoreRevision?.inputRevision, scoreRevision?.finalId);
  const [, refreshEntryClock] = useState(0);
  const [strategyAllocation, setStrategyAllocation] = useState(defaultStrategyAllocation);
  const [strategyDraft, setStrategyDraft] = useState<StrategyAllocationDraft>(() =>
    Object.fromEntries(strategySetups.map(({ id }) => [id, String(defaultStrategyAllocation[id])])) as StrategyAllocationDraft);
  const strategyInputTotal = readStrategyAllocation(strategyDraft).basisPoints;
  const [selectedMatrixDetail, setSelectedMatrixDetail] = useState<ScoreMatrixDetail | null>(null);
  const [basketInfoOpen, setBasketInfoOpen] = useState(false);
  const [swingParametersOpen, setSwingParametersOpen] = useState(false);
  const [priceReviews, setPriceReviews] = useState<Set<string>>(new Set());
  const [manualDraftUnits, setManualDraftUnits] = useState<Record<string, number>>({});
  const [churnDraft, setChurnDraft] = useState<ChurnPolicyDraft | null>(null);
  const [churnSettingsOpen, setChurnSettingsOpen] = useState(false);
  useEffect(() => {
    if (loading || !open) {
      setManualDraftUnits({});
      setPriceReviews(new Set());
    }
    if (!open) {setUsOrderReview(false); setChurnDraft(null); setChurnSettingsOpen(false);}
  }, [loading, open]);
  const changeStrategyAllocation = (id: StrategySetup, value: string) => {
    const draft = { ...strategyDraft, [id]: value };
    setStrategyDraft(draft);
    const { allocation } = readStrategyAllocation(draft);
    if (allocation && strategySetups.some(({ id }) => allocation[id] !== strategyAllocation[id])) {
      setStrategyAllocation(allocation);
      setManualDraftUnits({});
    }
  };
  const [unitsDetailId, setUnitsDetailId] = useState<string | null>(null);
  const [localHiddenColumns, setHiddenColumns] = useState<string[]>([]);
  const hiddenColumns = (columnPreferences?.hiddenColumns ?? localHiddenColumns).filter(label => label !== "Risk Exit Status");
  const [columnMenu, setColumnMenu] = useState<string[] | null>(null);
  const [renameColumn, setRenameColumn] = useState<string | null>(null);
  useEffect(() => { if (!open) { setUnitsDetailId(null); setColumnMenu(null); } }, [open]);
  const unitsDetailOrder = unitsDetailId ? orders.find(order => order.id === unitsDetailId) : undefined;

  const availableMargin = savedSwingRun ? savedSwingRun.availableCash : portfolioParameterMargin(detailsData.portfolioSnapshot, tradingViewMarket);
  const currentWeights = kiteWeightContext(tradingViewMarket === "india" ? detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null : null);
  // One saved-snapshot valuation for tile, weights, differences and display sizing.
  // Include T1 delivery exposure; never add intraday/net positions or quote-refresh values.
  const portfolioAssets = savedSwingRun ? {
    portfolioValue: savedSwingRun.portfolioValue,
    availableMargin,
    totalAssets: savedSwingRun.portfolioValue === null || availableMargin === null ? null : savedSwingRun.portfolioValue + availableMargin,
  } : tradingViewMarket === "india"
    ? { portfolioValue: currentWeights.portfolioValue, availableMargin, totalAssets: currentWeights.totalAssets }
    : portfolioParameterAssets(detailsData.portfolioSnapshot, tradingViewMarket, availableMargin);
  const finalListings = Array.from(scoreRevision?.finalRows?.values() ?? []);
  const churnEnabled = !savedSwingRun && Boolean(scoreRevision?.finalId && finalListings.some(row => row.aggregation === "scorecard-mean-v1"));
  const savedWorkflowEligibility = scoreRevision?.finalId && !scoreRevision.preview && finalListings.length > 0
    && finalListings.every(row => typeof row.trade_eligible === "boolean")
    ? finalListings.filter(row => row.trade_eligible).length
    : null;
  const quoteRows = allocationUniverse.map(row => row.stock);
  const screenerLabels = (row?: FinalRow, hasSwing = false) => row?.screeners ?? (hasSwing ? ["Swing Scan"] : []);
  const indiaListings = [...quoteRows, ...finalListings];
  const quoteInstruments = [...(usBasket ? quoteRows : indiaListings), ...orders]
    .map(row => `${row.exchange.toUpperCase()}:${row.symbol.toUpperCase()}`);
  const useIndiaDraftPrice = isZerodhaPreview && !savedSwingRun;
  const columnNames = { ...(tradingViewMarket === "india" ? { "Score": "Current Workflow final score", "Consensus": "Votes for proposed trade", "Side": "Trade side", "Action New": "Proposed trade" } : {}), ...(useIndiaDraftPrice ? { "Quoted LTP": "Order estimate price" } : {}), ...(usBasket ? {
    "Score": "Current Workflow final score", "Vendor LTP": "Alpaca IEX price",
    "Action New": "Allocation estimate",
    "Action Indmoney Stocks": "Action IndMoney Stocks", "Action Indmoney Amount": "Action IndMoney Amount",
    "Target Indmoney Stocks": "Target IndMoney Stocks", "Target Indmoney Amount": "Target IndMoney Amount",
  } : {}), ...(savedSwingRun ? {Consensus: "Evidence review", "Historical Weighted Score": "Historical Swing rank", "Screener": "Playbook", "Upstox LTP": "Saved price"} : {}), ...columnPreferences?.names, ...(churnEnabled ? {"Action New":"Raw Proposed Trade","Target Weight":"Model Target Weight","Weight Difference":"Model Weight Difference","Target Zerodha Stocks":"Model Target Zerodha Stocks","Target Zerodha Amount":"Model Target Zerodha Amount","Target Indmoney Stocks":"Model Target IndMoney Stocks","Target Indmoney Amount":"Model Target IndMoney Amount","Side":"Trade side"} : {}) } as Record<string, string>;
  const marketOpenForQuotes = useCallback(() => usBasket ? usEquitySession() !== "closed" : getIndiaMarketStatus().open, [usBasket]);
  const readingBasket = (open || captureEvidence) && !savedSwingRun;
  const quoteRead = useBasketDisplayQuotes(readingBasket, tradingViewMarket, quoteInstruments,
    detailsData.portfolioSnapshot?.captured_at ?? null, { upstoxOnly: isZerodhaPreview, marketOpen: marketOpenForQuotes });
  const referenceListings = new Map((quoteRead.referenceListings ?? []).map(row => [row.instrument, row]));
  const usQuote = (symbol: string, exchange: string) => quoteRead.vendorQuotes?.find(
    quote => quote.instrument === stockIdentity(symbol, exchange)
  );
  const marketStatus = getIndiaMarketStatus();
  const usSession = usBasket ? usEquitySession() : null;
  const entryCheckedAt = Date.now();
  const entryQuotes = usBasket ? (quoteRead.vendorQuotes ?? []).filter(quote => !quote.stale && quote.eligible_for_readiness)
    : quoteRead.upstoxQuotes ?? [];
  const nextEntryQuoteExpiry = entryQuotes.reduce((nearest, quote) => {
    const expiry = basketEntryQuoteExpires({ price: quote.price, asOf: quote.as_of, source: quote.source, eligible: true });
    return expiry > entryCheckedAt ? Math.min(nearest, expiry) : nearest;
  }, Infinity);
  useEffect(() => {
    if (!open || !entryEnabled || !Number.isFinite(nextEntryQuoteExpiry)) return;
    const timer = setTimeout(() => refreshEntryClock(version => version + 1), Math.max(1, nextEntryQuoteExpiry - Date.now()));
    return () => clearTimeout(timer);
  }, [open, entryEnabled, nextEntryQuoteExpiry]);
  const formatBasketUsdQuote = (price: number | null) => price !== null && Math.round(price * 100) / 100 !== price
    ? price.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 6 })
    : formatBasketCurrency(price, "USD");
  const providerPriceCell = (symbol: string, exchange: string) => {
    if (savedSwingRun) {
      const row = swingRows.get(stockIdentity(symbol, exchange));
      const price = row?.draft?.price ?? row?.price ?? null;
      return <td className="whitespace-nowrap px-4 py-3 text-slate-700" data-sort-value={price ?? undefined} title={row?.quoteSource ?? undefined}>
        {formatBasketCurrency(price, basketCurrency)}
        {row?.quoteAt && <time dateTime={row.quoteAt} className="block text-[10px] text-slate-500">{formatCompactQuoteTime(row.quoteAt)}</time>}
      </td>;
    }
    const quote = verifiedFetchedDisplayQuote(tradingViewMarket === "india" ? (quoteRead.upstoxQuotes ?? []).filter(row => row.source.startsWith("Upstox ")) : quoteRead.quotes, symbol, exchange);
    const vendor = usBasket ? usQuote(symbol, exchange) : undefined;
    const stale = vendor?.stale ?? (isZerodhaPreview && quote && Date.now() - Date.parse(quote.asOf) > BASKET_QUOTE_MAX_AGE_MS);
    const priceStatus = stale
      ? vendor?.price_kind ? "IEX quote over 2 min old"
        : usBasket || marketStatus.open ? "Last trade over 2 min old" : "Last trade before market close"
      : vendor?.price_kind ? "IEX bid/ask midpoint" : null;
    return <td className="whitespace-nowrap px-4 py-3 text-slate-700" data-sort-value={usBasket ? quote?.price : undefined} data-provider={tradingViewMarket === "india" ? "upstox" : "alpaca-iex"} title={quote ? `${quote.source} · As of ${quote.asOf}` : tradingViewMarket === "india" ? "No Upstox quote available for this exact listing" : "No verified Alpaca IEX price available for this exact listing"}>
      {quote ? <><div>{usBasket ? formatBasketUsdQuote(quote.price) : formatBasketCurrency(quote.price, basketCurrency)}</div><time dateTime={quote.asOf} className="block text-[10px] text-slate-500">{formatCompactQuoteTime(quote.asOf)}</time>{priceStatus && <span className={cn("block text-xs", stale ? "text-amber-700" : "text-slate-600")}>{priceStatus}</span>}</> : quoteRead.loading ? "Loading…" : "Unavailable"}
    </td>;
  };
  const displayQuote = (symbol: string, exchange: string) => {
    if (savedSwingRun) {
      const row = swingRows.get(stockIdentity(symbol, exchange));
      return {ltp: row?.price ?? row?.draft?.price ?? null, limitPrice: null, ltpAsOf: row?.quoteAt ?? undefined, ltpSource: row?.quoteSource ?? undefined, quoteLoading: false};
    }
    const quote = verifiedFetchedDisplayQuote(quoteRead.quotes, symbol, exchange) ?? verifiedDisplayQuote(detailsData.portfolioSnapshot, tradingViewMarket, symbol, exchange);
    const order = orders.find(row => row.symbol === symbol && row.exchange === exchange);
    const rowQuote = tradingViewMarket === "india" ? validDisplayPrice(order?.lastPrice) : null;
    return { ltp: quote?.price ?? rowQuote, limitPrice: tradingViewMarket === "india" ? validDisplayPrice(order?.price) : null, ltpAsOf: quote?.asOf ?? (rowQuote !== null ? ltpRefreshedAt ?? undefined : undefined), ltpSource: quote?.source ?? (rowQuote !== null ? "Quoted LTP shown in this exact row; freshness not independently verified" : undefined), quoteLoading: quoteRead.loading && !quote && rowQuote === null };
  };
  const venueEvidence = (symbol: string, exchange: string) => {
    const holding = tradingViewMarket === "india" ? kiteHoldingQuantity(detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null, symbol, exchange) : null;
    const upstox = verifiedFetchedDisplayQuote((quoteRead.upstoxQuotes ?? []).filter(quote => quote.source.startsWith("Upstox ")), symbol, exchange);
    const snapshot = detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null;
    const listing = stockIdentity(symbol, exchange);
    const reference = referenceListings.get(listing);
    const exact = tradingViewMarket === "india" ? snapshot?.holdings?.filter(h => stockIdentity(h.tradingsymbol, h.exchange) === listing) ?? [] : [];
    const savedRow = scoreRevision?.finalRows?.get(listing);
    const liveIdentities = [...exact.map(h => h.isin), upstox?.isin, reference?.isin].filter((s): s is string => Boolean(s));
    const savedIsin = savedRow?.isin && /^IN[A-Z0-9]{9}[0-9]$/.test(savedRow.isin) ? savedRow.isin : undefined;
    const idsForVenue = new Set(savedIsin ? [...liveIdentities, savedIsin] : liveIdentities);
    const issuer = idsForVenue.size === 1 ? [...idsForVenue][0] : null;
    const group = savedRow?.verified_venues;
    const venues = issuer && group?.isin===issuer ? group.listings : [stockIdentity(symbol,exchange)];
    const quantities = venues.map(key=>{const [venue,ticker]=key.split(":");return kiteHoldingQuantity(snapshot,ticker,venue);});
    const combined = venues.length>1 && holding && quantities.every(q=>q!=null)
      ? {...holding,quantity:quantities.reduce((sum,q)=>sum+(q?.quantity ?? 0),0),source:"Kite snapshot · combined verified ISIN holdings"} : holding;
    const currentValue = currentWeights.valid ? venues.reduce((sum,key)=>sum+(currentWeights.values.get(key) ?? 0),0) : null;
    const hasOutsideHolding = issuer && snapshot?.holdings?.some(h => h.isin === issuer && !venues.includes(stockIdentity(h.tradingsymbol,h.exchange)) && !indiaListings.some(item => stockIdentity(item.symbol, item.exchange) === stockIdentity(h.tradingsymbol, h.exchange)));
    const officialClose = reference?.isin === issuer && reference?.source === exchange + " official closing price"
      && reference.as_of && Number.isFinite(Date.parse(reference.as_of)) && reference.price != null && validDisplayPrice(reference.price) != null
      ? {price: reference.price, asOf: reference.as_of, source: reference.source} : undefined;
    const recorded = savedRow?.basket_reference;
    const workflowPrice = recorded?.listing === listing && recorded.isin === issuer && validDisplayPrice(recorded.price) != null
      ? {price: recorded.price, asOf: recorded.as_of, source: recorded.source} : undefined;
    const portfolioPrice = issuer && exact.length === 1 && tradingViewMarket === "india"
      ? verifiedDisplayQuote(snapshot, "india", symbol, exchange) : null;
    const references = [officialClose, portfolioPrice, workflowPrice].filter(price => price != null);
    const referencePrice = references.filter(price => Number.isFinite(Date.parse(price.asOf)))
      .sort((a, b) => Date.parse(b.asOf) - Date.parse(a.asOf))[0];
    const verifiedLiveIdentity = !upstox || issuer != null && liveIdentities.includes(issuer);
    return {holding:combined, currentValue, upstox, referencePrice,
      isin: hasOutsideHolding || group && group.isin!==issuer || !verifiedLiveIdentity ? null : issuer};
  };
  const displayStock = (row: DashboardActionRow) => {
    const currentOrder = orders.find(order => order.symbol === row.stock.symbol && order.exchange === row.stock.exchange);
    const currentDetail = currentOrder?.detail ?? row.detail;
    const { holding, currentValue, upstox, referencePrice, isin } = venueEvidence(row.stock.symbol, row.stock.exchange);
    const modelPrices = row.stock.rows.map(({meta, cells}) => ({
      job: meta.jobId, provider: meta.provider, time: meta.createdAt,
      price: validDisplayPrice(Number(String(cells["Price Per Unit"] ?? "").replace(/,/g, ""))),
      excluded: Object.entries(cells).filter(([header, value]) => header.startsWith("Score Rationale") && (!/^-?\d+(?:\.\d+)?$/.test(String(value).trim()) || Math.abs(Number(value)) > 3)).map(([header]) => header.replace(/^Score Rationale\s*[-–]?\s*/, "")),
      fields: Object.entries(cells).filter(([header, value]) => header.startsWith("Score Rationale") && /^-?\d+(?:\.\d+)?$/.test(String(value).trim()) && Math.abs(Number(value)) <= 3).length,
    }));
    const sourceRow = scoreRevision?.finalRows?.get(stockIdentity(row.stock.symbol, row.stock.exchange));
    const usHolding = usBasket && sourceRow ? indmoneyBasketHolding(
      detailsData.portfolioSnapshot as IndMoneyUsPortfolioSnapshotDetail | null,
      sourceRow, quoteRows, !row.stock.identityIssue && row.stock.usIdentity?.holdingSafe === true,
    ) : null;
    const vendor = tradingViewMarket === "us" ? verifiedFetchedDisplayQuote(quoteRead.quotes, row.stock.symbol, row.stock.exchange) : null;
    const ids = [...new Set([...row.stock.rows.map(source => source.meta.runId), ...(currentDetail.technicalScanSourceRunId ? [currentDetail.technicalScanSourceRunId] : [])])];
    const scoreSources = ids.map(runId => {
      const run = scoreSourceRuns.find(source => source.id === runId);
      const sameMarket = run && ["rebalance", "technical", "swing", "threats"].some(stage => isAnalysisRunForStage(run, stage as "rebalance" | "technical" | "swing" | "threats", tradingViewMarket));
      return { runId, createdAt: parseApiTimestamp(run?.created_at)?.toISOString() ?? "", completed: run?.status === "completed", status: run?.status, market: sameMarket ? tradingViewMarket : null };
    });
    const saved = openSavedBasket ? scoreRevision?.saved.get(stockIdentity(row.stock.symbol, row.stock.exchange)) : undefined;
    return { savedComparison: saved && {score: saved.score, divisor: saved.divisor, currentDivisor: currentDetail.detailedRationaleDenominator}, modelUnits: currentDetail.meanUnitsChange, isin, referencePrice, modelPrices, verifiedUsIdentity: row.stock.usIdentity?.listing ? {securityId:row.stock.usIdentity.listing.security_id,exchangeAliases:row.stock.usIdentity.holdingSafe ? ["US"] : []} : undefined, identityIssue: row.stock.identityIssue, vendorReady: (quoteRead.vendorQuotes ?? []).find(quote => quote.instrument === stockIdentity(row.stock.symbol, row.stock.exchange))?.eligible_for_readiness === true, investedValue: usHolding?.investedValue ?? null, vendorLtp: vendor?.price ?? null, vendorSource: vendor?.source, vendorAsOf: vendor?.asOf, currentValue: tradingViewMarket === "us" ? usHolding?.currentValue ?? null : currentValue, holdingQuantity: tradingViewMarket === "us" ? usHolding?.quantity ?? null : holding?.quantity ?? null, holdingAsOf: holding?.asOf, holdingSource: holding?.source, upstoxLtp: upstox?.price ?? null, upstoxAsOf: upstox?.asOf, upstoxSource: upstox?.source, symbol: row.stock.symbol, exchange: row.stock.exchange, score: currentOrder ? currentDetail.calculatedScore : row.formulaScore, action: currentOrder ? getZerodhaBasketActionForPercent(currentOrder) : row.formulaAction, scoreSources, screeners: screenerLabels(sourceRow, Boolean(row.stock.swingScanEntries?.length)), ...displayQuote(row.stock.symbol, row.stock.exchange) };
  };
  const calculationStocks = allocationUniverse.map(displayStock);
  const knownListings = new Set(calculationStocks.map(stock => stockIdentity(stock.symbol, stock.exchange)));
  const finalOnlyStocks = savedSwingRun ? [] : finalListings.filter(row => !knownListings.has(row.listing)).map(row => {
    const stock = {symbol:row.symbol, exchange:row.exchange, score:row.signed, currentValue:row.value,
      holdingQuantity:row.units, action:row.action, ...displayQuote(row.symbol, row.exchange)};
    if (tradingViewMarket !== "india") return { ...stock, screeners: row.screeners };
    const {holding, currentValue, upstox, referencePrice, isin} = venueEvidence(row.symbol, row.exchange);
    return {...stock, isin, currentValue, referencePrice, holdingQuantity:holding?.quantity ?? null, upstoxLtp:upstox?.price ?? null,
      upstoxAsOf:upstox?.asOf, upstoxSource:upstox?.source};
  });
  const displayCalculations = useBasketDisplayCalculations(readingBasket, tradingViewMarket, [...calculationStocks, ...finalOnlyStocks], savedSwingRun ? null : portfolioAssets.totalAssets, detailsData.portfolioSnapshot?.captured_at ?? null, basketBrokerLabel, savedSwingRun ? undefined : { portfolioValue: portfolioAssets.portfolioValue, availableMargin: portfolioAssets.availableMargin }, tradingViewMarket === "india" ? "issuer-v2" : "listing-final", scoreRevision?.finalId,
    savedSwingRun ? undefined : scoreRevision?.finalRows, scoreRevision?.sequence && (usBasket || scoreRevision.preview || scoreRevision.finalId)
      ? { sequence: scoreRevision.sequence, at: usBasket || scoreRevision.preview ? scoreRevision.capturedAt : null,
          policyKey: JSON.stringify([scoreRevision.investorProfile, scoreRevision.weights]) }
    : undefined, undefined, editStrategySetups ? strategyAllocation : undefined, quoteRead.loading, entryEnabled);
  const { setParameters } = displayCalculations;
  const changeDisplayParameters = useCallback((next: DisplayParameters) => {
    setParameters(next);
    if (editStrategySetups) setManualDraftUnits({});
  }, [setParameters, editStrategySetups]);
  const strategyPlan = displayCalculations.strategies;
  const indiaEstimateOnly = isZerodhaPreview && !savedSwingRun
    && (displayCalculations.indiaBasis === "reference" || displayCalculations.indiaBasis === "scores");
  const historyGroup = !savedSwingRun && isZerodhaPreview && (displayCalculations.loading || displayCalculations.error || displayCalculations.historyIncomplete)
    ? "Review scores" : null;
  const legacyDisplayOnlyRows = allocationUniverse.filter(row => {
    const final = scoreRevision?.finalRows?.get(stockIdentity(row.stock.symbol,row.stock.exchange));
    return (final ? usableIndiaBasketScore(final) : row.independentEligible !== false)
      && !orders.some(order => order.symbol === row.stock.symbol && order.exchange === row.stock.exchange);
  });
  const visibleScore = (_score: number | null) => true;
  const churn = useAntiChurningReview(readingBasket && churnEnabled, basketMarket, widthOwner, scoreRevision?.finalId,
    detailsData.portfolioSnapshot?.captured_at, displayCalculations.parameters.maximumStocks, churnDraft);
  const churnRows = churn.data?.rows ?? {};
  const churnWeightTolerance = churn.data?.policy_settings?.weight_tolerance ?? .01;
  const churnCashReservePct = (churn.data?.policy_settings?.cash_reserve_fraction ?? .05) * 100;
  const rawGroupById = new Map<string, string>();
  // Allocate only existing free cash, never a rejected exit's hypothetical proceeds.
  const churnAllowed = new Set<string>();
  const churnSizing = new Map<string, {action: string; units: number; quote?: ReturnType<typeof verifiedFetchedDisplayQuote>}>();
  const churnSizingReasons = new Map<string, string>();
  if (churnEnabled && churn.data && portfolioAssets.totalAssets != null && availableMargin != null) {
    let cash = Math.max(0, Math.min(availableMargin, Number(churn.data.available_cash ?? 0)) - Math.max(portfolioAssets.totalAssets, Number(churn.data.assets ?? 0)) * Math.max(churnCashReservePct, displayCalculations.parameters.cash) / 100);
    let slots = Math.max(0, displayCalculations.parameters.maximumStocks - churn.data.holding_count);
    const prioritized = [...calculationStocks, ...finalOnlyStocks].sort((a,b) =>
      (churnRows[stockIdentity(a.symbol,a.exchange)]?.rank ?? Infinity) - (churnRows[stockIdentity(b.symbol,b.exchange)]?.rank ?? Infinity));
    for (const stock of prioritized) {
      const key = stockIdentity(stock.symbol, stock.exchange);
      const checked = churnRows[key], raw = displayCalculations.metrics(stock);
      if (!checked || churnSizing.has(key)) continue;
      const rawAction = raw.comparison.action;
      const eligible = ["Trim", "Sell All", "Buy New", "Add more"].includes(checked.decision);
      if (!eligible) {
        const reason = directionalBlockerReason(checked, rawAction);
        if (reason) churnSizingReasons.set(key, reason);
        continue;
      }
      if (churn.data.refinement?.enabled && ["routine_trim", "confirmed_exit"].includes(checked.exit_path ?? "") &&
          (checked.decision === "Trim" || checked.decision === "Sell All")) {
        const provider = usBasket ? "US vendor Alpaca" : "Upstox ";
        const quotes = usBasket ? quoteRead.quotes : quoteRead.upstoxQuotes ?? [];
        const quote = verifiedFetchedDisplayQuote(quotes.filter(item=>item.source.startsWith(provider)), stock.symbol, stock.exchange);
        const units = Number(checked.max_sell_quantity);
        if (!quote || !Number.isFinite(units) || units <= 0) {
          churnSizingReasons.set(key, "Verified broker quote or rounded exit quantity unavailable.");
          continue;
        }
        churnSizing.set(key, {action:checked.decision, units, quote});
        churnAllowed.add(key);
        continue;
      }
      if (raw.comparison.difference == null || Math.abs(raw.comparison.difference) < churnWeightTolerance ||
          !raw.actionSizing.price || !raw.actionSizing.stocks) {
        churnSizingReasons.set(key, "Guard permits review, but raw allocation, meaningful weight difference or verified sizing is unavailable.");
        continue;
      }
      const round = (value: number) => usBasket ? Math.floor(value * 1e8) / 1e8 : Math.floor(value);
      if (checked.decision === "Trim" || checked.decision === "Sell All") {
        if (rawAction !== "Sell All" && rawAction !== "Trim") {
          churnSizingReasons.set(key, "Guarded exit not aligned with the raw allocation side.");
          continue;
        }
        const units = round(Math.min(Math.abs(raw.actionSizing.stocks), Number(checked.max_sell_quantity)));
        if (!Number.isFinite(units) || units <= 0) {
          churnSizingReasons.set(key, "No executable sale quantity after FIFO, weekly turnover and broker rounding.");
          continue;
        }
        const action = units >= Number(checked.holding_quantity) ? "Sell All" : "Trim";
        churnSizing.set(key, { action, units });
        churnAllowed.add(key);
        continue;
      }
      if (checked.decision !== rawAction || (checked.decision !== "Buy New" && checked.decision !== "Add more")) {
        churnSizingReasons.set(key, "Guarded entry does not agree with the raw allocation side.");
        continue;
      }
      if (checked.decision === "Buy New" && slots <= 0) {
        churnSizingReasons.set(key, "No remaining new stock slot.");
        continue;
      }
      const units = round(Math.min(Math.abs(raw.actionSizing.stocks), Number(checked.max_buy_amount) / raw.actionSizing.price,
        cash / (raw.actionSizing.price * 1.01)));
      if (!Number.isFinite(units) || units <= 0 || units * raw.actionSizing.price < churnWeightTolerance * portfolioAssets.totalAssets) {
        churnSizingReasons.set(key, "No meaningful executable buy after existing cash reserve, weight limit and broker rounding.");
        continue;
      }
      cash -= units * raw.actionSizing.price * 1.01;
      if (checked.decision === "Buy New") slots--;
      churnSizing.set(key, {action: checked.decision, units});
      churnAllowed.add(key);
    }
  }
  let pairedCapture: PairedBasketCapture | null = null;
  const captureReview = churn.savedData;
  const snapshotAt = detailsData.portfolioSnapshot?.captured_at;
  if (readingBasket && churnEnabled && !churn.previewActive && !churnSettingsOpen && !loading && !scoreRevision?.preview && scoreRevision?.finalId && scoreRevision.inputRevision &&
      captureReview?.snapshot_id && captureReview.snapshot_at && snapshotAt &&
      Date.parse(captureReview.snapshot_at) === Date.parse(snapshotAt) && !quoteRead.loading &&
      displayCalculations.historyReady && !displayCalculations.loading && displayCalculations.parameters.valid &&
      portfolioAssets.totalAssets != null && portfolioAssets.totalAssets > 0 && availableMargin != null && availableMargin >= 0) {
    const raw = new Map<string, PairedBasketCapture["rows"][number]>();
    for (const stock of [...calculationStocks, ...finalOnlyStocks]) {
      const listing = stockIdentity(stock.symbol, stock.exchange);
      if (raw.has(listing)) continue;
      const values = displayCalculations.metrics(stock);
      const action = values.comparison.action;
      const direction = draftDirection(action);
      const rawUnits = suggestedDraftUnits(values.actionSizing.stocks);
      const observedQuote = usBasket
        ? verifiedFetchedDisplayQuote(quoteRead.quotes, stock.symbol, stock.exchange)
        : verifiedFetchedDisplayQuote(quoteRead.upstoxQuotes ?? [], stock.symbol, stock.exchange);
      const provider = usBasket ? "US vendor Alpaca" : "Upstox ";
      const price = observedQuote?.source.startsWith(provider) && (!direction || observedQuote.price === values.actionSizing.price)
        ? observedQuote : null;
      const weight = values.comparison.difference;
      const currentLimit = Number(captureReview.refinement?.preview[listing]?.current_sell_quantity ?? 0);
      const currentSell = direction==="SELL" && rawUnits!=null && weight!=null && Math.abs(weight)>=churnWeightTolerance
        ? Math.min(rawUnits, currentLimit) : 0;
      const guardUnits = captureReview.refinement?.enabled && direction!=="BUY" ? currentSell
        : churnSizing.get(listing)?.quote ? 0 : churnSizing.get(listing)?.units ?? 0;
      raw.set(listing, {
        listing, raw_action: direction === "BUY" ? (action === "Buy New" ? action : "Add more")
          : direction === "SELL" ? (action === "Sell All" ? action : "Trim") : action == null ? null : "Hold",
        raw_units: direction && rawUnits != null ? rawUnits.toFixed(8) : direction ? null : "0",
        guarded_units: guardUnits.toFixed(8),
        weight_difference: weight != null && Number.isFinite(weight) && Math.abs(weight) <= 2 ? weight.toFixed(12) : null,
        price: price?.price.toFixed(12) ?? null, price_at: price?.asOf ?? null, price_source: price?.source ?? null,
      });
    }
    if (raw.size) {
      const parameters = displayCalculations.parameters;
      pairedCapture = {sequence: scoreRevision.sequence, final_id: scoreRevision.finalId, revision_id: scoreRevision.inputRevision,
        snapshot_id: captureReview.snapshot_id, checked_at: captureReview.checked_at,
        assets: portfolioAssets.totalAssets.toFixed(8), cash: availableMargin.toFixed(8),
        score_days: parameters.days, maximum_stocks: parameters.maximumStocks, policy_revision: captureReview.policy_revision, reserve_pct: parameters.cash,
        max_weight_pct: parameters.normalised, rows: [...raw.values()]};
    }
  }
  const pairReceipt = usePairedBasketCapture(widthOwner, basketMarket, pairedCapture);
  useEffect(() => {
    if (captureEvidence && pairReceipt.receipt) onEvidenceCaptured?.();
  }, [captureEvidence, pairReceipt.receipt, onEvidenceCaptured]);
  const guardedWeight = (symbol: string, exchange: string, amount: number | null, direction: "BUY" | "SELL" | null) => {
    const stock = [...calculationStocks, ...finalOnlyStocks].find(item => stockIdentity(item.symbol,item.exchange) === stockIdentity(symbol,exchange));
    const current = stock ? displayCalculations.metrics(stock).comparison.current : null;
    return current == null || !portfolioAssets.totalAssets || amount == null ? null
      : current + (direction === "BUY" ? amount : direction === "SELL" ? -amount : 0) / portfolioAssets.totalAssets;
  };
  const draftGroups = new Map<string, string>();
  const buildEditableRow = (existing: ZerodhaBasketPreviewOrder | undefined, row?: DashboardActionRow): ZerodhaBasketPreviewOrder => {
    const stock = existing ? { symbol: existing.symbol, exchange: existing.exchange, score: existing.detail.calculatedScore, ...displayQuote(existing.symbol, existing.exchange) } : displayStock(row!);
    const metrics = displayCalculations.metrics?.(stock);
    const sizing = metrics?.actionSizing;
    const rawAction = displayCalculations.indiaBasis === "scores" ? null : metrics?.comparison.action ?? null;
    const listing = stockIdentity(stock.symbol, stock.exchange);
    const exitQuote = churnSizing.get(listing)?.quote;
    const protectedTrade = churnEnabled && !churnAllowed.has(listing);
    const action = protectedTrade ? "Hold" : churnSizing.get(listing)?.action ?? rawAction;
    const direction = draftDirection(action);
    const suggested = protectedTrade ? 0 : churnSizing.get(listing)?.units ?? suggestedDraftUnits(sizing?.stocks);
    const sharesAlreadyAtTarget = sizing && "targetShares" in sizing && sizing.stocks === 0 &&
      typeof sizing.targetShares === "number" && sizing.targetShares > 0 && sizing.targetShares === sizing.holdingQuantity
      ? sizing.targetShares : undefined;
    const id = existing?.id ?? `basket:${stockIdentity(stock.symbol, stock.exchange)}`;
    rawGroupById.set(id, basketActionGroup(rawAction, metrics?.comparison.current, metrics?.target));
    draftGroups.set(id, (!exitQuote && historyGroup) || (protectedTrade ? (metrics?.comparison.current ? "Hold" : "No Action") : basketActionGroup(action, metrics?.comparison.current, metrics?.target)));
    const price = exitQuote?.price ?? (indiaEstimateOnly ? null : metrics?.actionSizing.price ?? null);
    const snapshotAmount = protectedTrade ? null : usBasket && price === null ? sizing?.amount : null;
    const units = protectedTrade ? 0 : !churn.previewActive && !indiaEstimateOnly && snapshotAmount == null && Object.hasOwn(manualDraftUnits, id)
      ? (churnEnabled ? Math.min(manualDraftUnits[id], suggested ?? 0) : manualDraftUnits[id]) : suggested;
    const amount = protectedTrade ? 0 : snapshotAmount == null ? editableDraftAmount(units, price) : Math.abs(snapshotAmount);
    const holding = tradingViewMarket === "india" ? kiteHoldingQuantity(detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null, stock.symbol, stock.exchange)
      : {quantity: metrics?.sourceStock.holdingQuantity ?? null};
    const upstox = verifiedFetchedDisplayQuote((quoteRead.upstoxQuotes ?? []).filter(quote => quote.source.startsWith("Upstox ")), stock.symbol, stock.exchange);
    return { ...existing, id, symbol: stock.symbol, exchange: stock.exchange,
      action: (basketActionGroup(action) === 'Unavailable' ? 'Hold' : basketActionGroup(action)) as ActionCategory,
      side: direction ?? existing?.side ?? 'BUY', units, baseUnits: suggested, currentUnits: holding?.quantity ?? null,
      price, lastPrice: price, amount, availableBalance: availableMargin,
      percent: direction === 'SELL' && holding?.quantity ? (units ?? 0) / holding.quantity * 100 : usBasket && suggested ? (units ?? 0) / suggested * 100 : 100,
      orderKind: 'Market', wholeShareReview: tradingViewMarket === 'india' ? existing?.wholeShareReview : undefined, stock: existing?.stock ?? row!.stock, detail: existing?.detail ?? row!.detail,
      technicalScan: existing?.technicalScan ?? null,
      draftContext: { action, directionConflict: !exitQuote && sizing && "directionConflict" in sizing ? sizing.directionConflict : false, originalAction: (existing ? existing.detail.calculatedAction : row!.formulaAction) ?? undefined, suggestedUnits: suggested, sharesAlreadyAtTarget, source: exitQuote?.source ?? (tradingViewMarket === "india" ? upstox?.source : displayQuote(stock.symbol, stock.exchange).ltpSource), asOf: exitQuote?.asOf ?? (tradingViewMarket === "india" ? upstox?.asOf : displayQuote(stock.symbol, stock.exchange).ltpAsOf) },
    };
  };
  const basketRows = savedSwingRun ? orders : [
    ...orders.map(order => buildEditableRow(order)),
    ...legacyDisplayOnlyRows.map(row => buildEditableRow(undefined, row)),
  ];
  if (savedSwingRun) for (const order of orders) draftGroups.set(order.id, order.action);
  const editableListings = new Set(basketRows.map(row => stockIdentity(row.symbol, row.exchange)));
  const screenerCell = (labels: string[], listing: string) => {
    const id = strategyPlan?.listingTags.get(listing);
    const matched = id && labels.find(label => screenerStrategy(label) === id && label !== id);
    const assigned = matched || strategySetups.find(setup => setup.id === id)?.label;
    return <td className="whitespace-nowrap px-4 py-3" data-sort-value={assigned || undefined}>
      {assigned && <div className="mb-0.5 inline-block rounded bg-violet-100 px-1.5 py-0.5 text-xs font-semibold text-violet-950"
        title="Assigned strategy setup">{assigned}</div>}
      {labels.filter(label => label !== assigned).map(label => <div key={label}>{label}</div>)}
      {!assigned && !labels.length && "—"}
      {entryEnabled && <ScreenerProvenanceDetails items={scoreRevision?.finalRows?.get(listing)?.screener_provenance} assignedSetup={assigned} />}
    </td>;
  };
  const renderSavedScore = (row: FinalRow) => <SavedBasketScore row={row} onOpen={()=>setScoreListing(row.listing)}/>;
  const reviewRows = Array.from(scoreRevision?.finalRows?.values() ?? [])
    .filter(row => !editableListings.has(row.listing));
  const displayedChurnKeys = new Set([...editableListings, ...reviewRows.map(row => row.listing)]);
  const additionalChurnReviews = Object.entries(churnRows).filter(([listing]) => !displayedChurnKeys.has(listing));
  const buyHistorySnapshot = selectBasketBuyHistorySnapshot(tradingViewMarket, detailsData.portfolioSnapshot,
    detailsData.buyHistorySnapshot, Boolean(scoreRevision?.finalRows));
  const currentBrokerReceiptSnapshot = tradingViewMarket === "us"
    ? brokerReconciliationSnapshot(detailsData.buyHistorySnapshot) : null;
  const buyCandidates = [
    ...basketRows.map(order => ({
      symbol: order.symbol, exchange: order.exchange,
      group: scoreRevision?.finalRows?.get(stockIdentity(order.symbol, order.exchange))?.verified_venues,
      usIdentityIssue: Boolean(order.stock.identityIssue) || order.stock.usIdentity?.holdingSafe === false,
    })),
    ...reviewRows.map(row => ({symbol: row.symbol, exchange: row.exchange, group: row.verified_venues})),
  ];
  const mappedBuyHoldings = basketBuyHoldings(buyHistorySnapshot, tradingViewMarket, buyCandidates);
  const buyHoldings = tradingViewMarket === "us" ? recoverSavedUsBuyHoldings(buyHistorySnapshot,
    detailsData.portfolioSnapshot, mappedBuyHoldings, buyCandidates, Array.from(scoreRevision?.finalRows?.values() ?? [])) : mappedBuyHoldings;
  const buyHistory = useBasketBuyHistory(open && !savedSwingRun && widthOwner != null, tradingViewMarket,
    Array.from(buyHoldings.values(), holding => holding.listing), buyHistorySnapshot?.captured_at);
  const protection = useTechnicalProtectionColumns({
    enabled: open && !savedSwingRun, market: exitMarket, pin: scoreRevision?.protectionPin ?? null,
    surface: "basket", exitState: exitCoverage, tableBodyId: buyHistory.bodyId,
  });
  const buyCoverage = !buyHistory.loading && !buyHistory.error && (buyHoldings.size || (tradingViewMarket === "us" && buyHistorySnapshot))
    ? basketBrokerBuyCoverage(buyHoldings, buyHistory.rows, buyHistorySnapshot, tradingViewMarket) : null;
  const stockHistory = (symbol: string, exchange: string) => {
    const key = stockIdentity(symbol, exchange);
    const holding = buyHoldings.get(key);
    if (!buyHistory.shown || !holding) return null;
    const quote = verifiedFetchedDisplayQuote(quoteRead.quotes, symbol, exchange)
      ?? verifiedFetchedDisplayQuote(quoteRead.upstoxQuotes ?? [], symbol, exchange);
    return basketBuyHistory(holding, quote?.price ?? null, buyHistory.rows[key]);
  };
  const historyCells = (history: ReturnType<typeof stockHistory>) => buyHistoryCells(
    buyHistory.shown, basketCurrency, history?.primary?.metrics ?? history?.summary, history?.primary ?? undefined,
    Boolean(history?.transactions.length),
  );
  const aggregateLabel = (history: ReturnType<typeof stockHistory>) => history?.transactions.length
    ? <span className="ml-2 text-xs font-normal text-slate-600" title={history.reconciled
      ? "Current position and weighted average purchase cost" : "Current broker holding. The saved trades could not fully verify its open purchase lots."}>Aggregate</span>
    : null;
  const indiaSource = (order: ZerodhaBasketPreviewOrder) => calculationStocks.find(stock => stockIdentity(stock.symbol, stock.exchange) === stockIdentity(order.symbol, order.exchange));
  const priceReviewKey = (order: ZerodhaBasketPreviewOrder) => JSON.stringify([order.exchange, order.symbol, order.price, order.draftContext?.asOf, indiaSource(order)?.modelPrices]);
  const divergent = (order: ZerodhaBasketPreviewOrder) => indiaSource(order)?.modelPrices.some(model => model.price && order.price && Math.abs(order.price / model.price - 1) >= 0.10);
  const kiteNetPositions = isZerodhaPreview ? (detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null)?.positions?.net : undefined;
  const candidateRows = savedSwingRun ? basketRows : isZerodhaPreview ? basketRows.filter(order => {
    const key = stockIdentity(order.symbol, order.exchange);
    if (churnEnabled && !churnAllowed.has(key)) return false;
    if ((!churnSizing.get(key)?.quote && (indiaEstimateOnly || historyGroup)) || selectionLocked || unsettledDeliveryBuy(order, kiteNetPositions)) return false;
    const final = scoreRevision?.finalRows?.get(stockIdentity(order.symbol,order.exchange));
    const stock = calculationStocks.find(row => stockIdentity(row.symbol,row.exchange) === stockIdentity(order.symbol,order.exchange));
    const quotedAt = Date.parse(order.draftContext?.asOf ?? "");
    // After hours the basket previews the last known trade. Submission rechecks freshness.
    const checkAt = marketStatus.open ? Date.now() : Math.min(Date.now(), quotedAt);
    return stock?.isin && (!final || usableIndiaBasketScore(final))
      && (!divergent(order) || priceReviews.has(priceReviewKey(order))) && (!order.wholeShareReview || order.wholeShareReview === "exit")
      && !editableDraftIssues(order,checkAt).length && order.amount != null && order.amount > 0;
  }) : basketRows.filter(order => {
    if (churnEnabled && !churnAllowed.has(stockIdentity(order.symbol, order.exchange))) return false;
    const saved = scoreRevision?.finalRows?.get(stockIdentity(order.symbol, order.exchange));
    const hasEstimate = order.price === null
      ? order.amount != null && order.amount > 0
      : order.baseUnits != null && order.baseUnits > 0;
    return (displayCalculations.historyReady || churnSizing.get(stockIdentity(order.symbol,order.exchange))?.quote) && saved && usableIndiaBasketScore(saved)
      && Boolean(order.draftContext?.action && draftDirection(order.draftContext.action))
      && !order.draftContext?.directionConflict && !order.stock.identityIssue
      && order.currentUnits === saved.settled && order.currentUnits != null && hasEstimate;
  });
  // Hypothetical basket rows may be displayed and sized, but never selected,
  // frozen for approval, sent to a broker, or captured for calibration.
  const selectableRows = churn.previewActive ? [] : candidateRows;
  const rawExitListings = new Set(basketRows.filter(row => ["Trim", "Sell All"].includes(rawGroupById.get(row.id) ?? ""))
    .map(row => stockIdentity(row.symbol, row.exchange)));
  const rawExitsReady = !scoreRevision?.preview && !displayCalculations.loading && !quoteRead.loading && !loading &&
    !displayCalculations.error && displayCalculations.historyReady && displayCalculations.indiaBasis !== "scores";
  const exitReconciliation = churnEnabled && rawExitsReady && !churn.loading && !churn.error && churn.data
    ? reconcileRawExits(rawExitListings, (churn.previewActive ? candidateRows : selectableRows).map(row =>
      ({listing: stockIdentity(row.symbol, row.exchange), side: row.side})), churnRows) : null;
  const calculateEntry = (symbol: string, exchange: string, side: "BUY" | "SELL" | null, order?: ZerodhaBasketPreviewOrder, now = entryCheckedAt) => {
    const listing = stockIdentity(symbol, exchange);
    const saved = scoreRevision?.finalRows?.get(listing);
    const chart = entryEvidence.rows[listing] ?? (saved?.research_listing ? entryEvidence.rows[saved.research_listing] : undefined);
    const vendor = usBasket ? usQuote(symbol, exchange) : undefined;
    const upstox = !usBasket ? verifiedFetchedDisplayQuote(
      (quoteRead.upstoxQuotes ?? []).filter(row => row.source.startsWith("Upstox ")), symbol, exchange) : null;
    const quote = vendor
      ? { price: vendor.price, asOf: vendor.as_of, source: vendor.source, eligible: !vendor.stale && vendor.eligible_for_readiness }
      : upstox ? { ...upstox, eligible: true } : undefined;
    const setup = strategyPlan?.listingTags.get(listing);
    return getBasketEntryReview({ side, venue: listing, evidence: chart, quote,
      marketOpen: now === entryCheckedAt ? (usBasket ? usSession === "open" : marketStatus.open)
        : usBasket ? usEquitySession(new Date(now)) === "open" : getIndiaMarketStatus(new Date(now)).open,
      checking: entryEvidence.loading || quoteRead.loading || quoteRead.refreshing && !quote?.eligible,
      selectedSetup: setup === "swing" ? undefined : setup,
      draftMode: usBasket ? "manual" : order?.orderKind === "Limit" ? "limit" : "market",
      draftLimit: order?.orderKind === "Limit" ? order.price : null,
      now });
  };
  const entryReviews = new Map(entryEnabled ? basketRows.map(order => [
    order.id, calculateEntry(order.symbol, order.exchange, draftDirection(order.draftContext?.action), order),
  ] as const) : []);
  const selectableIds = selectableRows.map(order => order.id);
  const availableSelection = JSON.stringify(selectableIds);
  const needsThreatReview = (order: ZerodhaBasketPreviewOrder) =>
    Boolean(churnRows[stockIdentity(order.symbol,order.exchange)]?.exit_caution);
  const pilot = useBasketSelectionPilot({
    owner: widthOwner, market: basketMarket, open: open && entryEnabled && !selectionLocked && !scoreRevision?.preview && !churn.previewActive && !churnSettingsOpen,
    sequence: scoreRevision?.sequence, finalId: scoreRevision?.finalId,
    readyToInitialize: !loading && !displayCalculations.loading && !quoteRead.loading && !entryEvidence.loading,
    rows: selectableRows.map(order => {
      const status = entryReviews.get(order.id)?.status;
      return { id: order.id, side: order.side, listing: stockIdentity(order.symbol, order.exchange),
        ready: !needsThreatReview(order) && (status === "market-now" || status === "limit-now") };
    }),
  });
  const bulkSelectableIds = selectableRows.filter(order => selectedIds.has(order.id) ||
    (!needsThreatReview(order) && !pilot.isParked(order.id))).map(order=>order.id);
  const fundSelection = (rows: ZerodhaBasketPreviewOrder[]) => fundedZerodhaSelection(
    [...rows].sort(compareZerodhaBasketOrdersByScore), availableMargin, portfolioAssets.totalAssets, displayCalculations.parameters.cash,
  );
  const finalRows = scoreRevision?.finalRows;
  const defaultRows = !savedSwingRun && finalRows ? selectableRows.filter(order => {
    const row = finalRows.get(stockIdentity(order.symbol, order.exchange));
    return !needsThreatReview(order) && row?.status === "Complete" && draftDirection(row.action) === order.side
      && (!usBasket || row.action === draftGroups.get(order.id));
  }) : selectableRows;
  const defaultSelection = isZerodhaPreview && !savedSwingRun
    ? fundSelection(defaultRows)
    : usBasket
      ? fundedIndMoneySelection(defaultRows, availableMargin, portfolioAssets.totalAssets, displayCalculations.parameters.cash)
      : defaultRows.map(order => order.id);
  const defaultIds = JSON.stringify(pilot.restrictDefaults(defaultSelection));
  const selectionEdited = useRef(false);
  const staleIds = [...selectedIds].some(id=>!selectableIds.includes(id));
  useEffect(() => {
    if (!open || loading) { selectionEdited.current = false; return; }
    if (!onDefaultSelection || submission || pilot.pending || churn.previewActive || churnSettingsOpen) return;
    if (!selectionEdited.current) onDefaultSelection(new Set<string>(JSON.parse(defaultIds)));
    else if (staleIds) onDefaultSelection(new Set((JSON.parse(availableSelection) as string[]).filter(id=>selectedIds.has(id))));
  }, [open, loading, defaultIds, availableSelection, onDefaultSelection, submission, pilot.pending, staleIds, staleIds ? selectedIds : null, churn.previewActive, churnSettingsOpen]);
  if (!open) return null;

  const savedReview = reviewRows.map(row => {
    const stock = { symbol: row.symbol, exchange: row.exchange, score: row.signed, ...displayQuote(row.symbol, row.exchange) };
    if (savedSwingRun) return { id: `review:${row.listing}`, row, stock, action: null, units: null, amount: null, estimatePrice: null, group: "No Action" };
    const metrics = isZerodhaPreview ? displayCalculations.metrics?.(stock) : undefined;
    const action = metrics?.comparison.action ?? null;
    const units = manualDraftUnits[row.listing] ?? suggestedDraftUnits(metrics?.actionSizing.stocks);
    const estimatePrice = metrics?.actionSizing.price ?? null;
    const amount = editableDraftAmount(units, estimatePrice);
    const group = isZerodhaPreview ? historyGroup ?? basketActionGroup(action, metrics?.comparison.current, metrics?.target) : "Unavailable";
    return { id: `review:${row.listing}`, row, stock, action, units, amount, estimatePrice, group };
  });
  const allSelected = bulkSelectableIds.length > 0 && bulkSelectableIds.every(id => selectedIds.has(id));
  const selectedOrders = selectableRows.filter(order => selectedIds.has(order.id));
  const receiptRows: ApprovalRow[] = selectedOrders.flatMap((order): ApprovalRow[] => {
    const listing = stockIdentity(order.symbol, order.exchange);
    const saved = scoreRevision?.finalRows?.get(listing);
    const action = draftGroups.get(order.id);
    if (!saved || !(action === "Sell All" || action === "Trim" || action === "Add more" || action === "Buy New")
      || !(order.orderKind === "Market" || order.orderKind === "Limit")) return [];
    const metrics = displayCalculations.metrics?.({symbol: order.symbol, exchange: order.exchange, score: order.detail.calculatedScore, ...displayQuote(order.symbol, order.exchange)});
    const labels = screenerLabels(saved, Boolean(order.stock.swingScanEntries?.length));
    const strategy = strategyPlan?.listingTags.get(listing);
    const assigned = strategy && (labels.find(label => screenerStrategy(label) === strategy && label !== strategy) || strategySetups.find(setup => setup.id === strategy)?.label);
    const mean = metrics?.mean;
    const decimal = (value: number | null, precision: number) =>
      value != null && Number.isFinite(value) && value > 0 ? value.toFixed(precision) : null;
    return [{
      listing, action, side: order.side, quantity: decimal(order.units, 12),
      amount: decimal(order.amount, 2), order_type: order.orderKind,
      limit_price: order.orderKind === "Limit" ? decimal(order.price, 12) : null,
      final_score: saved.final ?? null, mean_score: mean?.score ?? null,
      mean_count: mean?.rows.length ?? 0, mean_days: displayCalculations.parameters.days,
      screeners: [...new Set([...(assigned ? [assigned] : []), ...labels])],
    }];
  });
  const receiptDisabled = Boolean(churn.previewActive || churnSettingsOpen || savedSwingRun || scoreRevision?.preview || placing || !displayCalculations.historyReady ||
    receiptRows.length !== selectedOrders.length || !receiptRows.length);
  const freezeApproved = <FreezeBasketButton market={tradingViewMarket} finalId={scoreRevision?.finalId}
    sequence={scoreRevision?.sequence} rows={receiptRows} disabled={receiptDisabled} />;
  const selectedEstimates = churn.previewActive ? candidateRows : selectedOrders;
  const usEstimatesOnly = usBasket && selectedOrders.some(order => usQuote(order.symbol, order.exchange)?.stale !== false);
  const kiteHoldings = editStrategySetups && currentWeights.portfolioValue != null
    ? (detailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null)?.holdings ?? [] : [];
  const holdingIsins = new Map(kiteHoldings.map(row => [stockIdentity(row.tradingsymbol.trim(), row.exchange.trim()), row.isin]));
  const setupForHolding = (key: string) => strategyPlan?.listingTags.get(key)
    ?? strategyPlan?.issuerTags.get(holdingIsins.get(key) ?? "");
  const usExposures = usBasket && portfolioAssets.portfolioValue != null
    ? [...calculationStocks, ...finalOnlyStocks].flatMap(stock => stock.currentValue != null && stock.currentValue > 0
      ? [{ setup: setupForHolding(stockIdentity(stock.symbol, stock.exchange)), amount: stock.currentValue }] : []) : [];
  const usResidual = portfolioAssets.portfolioValue == null ? null
    : portfolioAssets.portfolioValue - usExposures.reduce((sum, stock) => sum + stock.amount, 0);
  const currentStrategyExposure = !editStrategySetups ? null : usBasket
    ? usResidual == null || usResidual < -0.01 ? null : [...usExposures, { setup: undefined, amount: Math.max(0, usResidual) }]
    : currentWeights.portfolioValue == null ? null : Array.from(currentWeights.values, ([key, amount]) => ({ setup: setupForHolding(key), amount }));
  const selectedStrategyTrades = editStrategySetups ? selectedEstimates.flatMap(order => order.amount == null ? [] : [{
    setup: setupForHolding(stockIdentity(order.symbol, order.exchange)),
    amount: order.side === "SELL" ? -order.amount : order.amount,
  }]) : [];
  const selectedFees = isZerodhaPreview && !savedSwingRun ? selectedEstimates.reduce<number | null>((sum, item) => {
    if (sum == null || item.amount == null || !Number.isFinite(item.amount)) return null;
    const trade = Math.round(item.amount * 100) * (item.side === "SELL" ? -1 : 1);
    return sum + deliveryCostPaise(item.exchange + ":", trade) / 100;
  }, 0) : 0;
  const selectedCount = selectedEstimates.length;
  const selectedAmount = (side: "BUY" | "SELL") => {
    let total = 0;
    for (const item of selectedEstimates) {
      if (item.side !== side && item.side !== null) continue;
      if (item.amount == null || !Number.isFinite(item.amount) || (item.side === null && item.amount !== 0)) return null;
      total += item.amount;
    }
    return total;
  };
  const stockCount = (count:number) => ` (${count} stock${count===1?"":"s"})`;
  const selectedBuyAmount = selectedAmount("BUY");
  const selectedSellAmount = selectedAmount("SELL");
  const netPurchases = selectedBuyAmount === null || selectedSellAmount === null ? null : selectedBuyAmount - selectedSellAmount;
  const selectedCashPaise = availableMargin != null && netPurchases != null && selectedFees != null
    ? Math.round((availableMargin - netPurchases - selectedFees) * 100) : null;
  const minimumCashPaise = isZerodhaPreview && !savedSwingRun && portfolioAssets.totalAssets != null
    ? zerodhaMinimumCashPaise(Math.round(portfolioAssets.totalAssets * 100), displayCalculations.parameters.cash) : null;
  const cashShortfall = isZerodhaPreview && !savedSwingRun && Boolean(selectedBuyAmount) && selectedCashPaise != null && minimumCashPaise != null
    && selectedCashPaise < minimumCashPaise ? (minimumCashPaise - selectedCashPaise) / 100 : 0;
  const availableMarginToneClass = getZerodhaAvailableMarginToneClass(availableMargin, selectedBuyAmount ?? 0);
  const safetyBufferAmount = isZerodhaPreview && selectedBuyAmount !== null && selectedBuyAmount > 0 ? Math.max(50, selectedBuyAmount * 0.01) : 0;
  const cashFloor = savedSwingRun ? savedSwingRun.limits.cashReserve : safetyBufferAmount;
  const projectedBuyPower = availableMargin === null || netPurchases === null || selectedSellAmount === null || cashFloor == null
    ? null : Math.max(0, availableMargin + selectedSellAmount - cashFloor);

  const submittedOrderIds = new Set(submission?.orders.map((order) => order.id) ?? []);
  const placedOrderIds = new Set(submission?.placedOrderIds ?? []);
  const skippedOrderIds = new Set(submission?.skippedOrderIds ?? []);
  const executionPricesByOrderId = submission?.executionPricesByOrderId ?? {};
  const scoreScanCompletedAt = scoreScanCompletedAtOverride ?? (
    orders
      .map((order) => order.technicalScan?.createdAt ?? null)
      .filter((value): value is string => Boolean(value))
      .sort((left, right) => parseTimestampMs(right) - parseTimestampMs(left))[0] ?? null
  );
  const issuerDraftIssue = (order: ZerodhaBasketPreviewOrder) => {
    const source = indiaSource(order);
    if (!source?.isin) return "Provisional allocation: a security identity is missing, conflicts, or has holdings outside this basket.";
    const members = calculationStocks.filter(stock => stock.isin === source.isin);
    if (members.some(stock => stock.holdingQuantity == null || !stock.upstoxLtp && stock.holdingQuantity !== 0)) return "Combined holdings or exact-venue prices are unavailable.";
    const selections = selectedOrders.filter(item => indiaSource(item)?.isin === source.isin);
    const additions = selections.filter(item => item.side === "BUY");
    if (additions.length && selections.some(item => item.side === "SELL")) return "Opposing trades for the same equity require review.";
    if (additions.length > 1) return "Route this equity's purchase to one venue.";
    const held = members.reduce((n, stock) => n + (stock.holdingQuantity ?? 0) * (stock.upstoxLtp ?? 0), 0);
    const projected = selections.reduce((n, item) => n + (item.side === "BUY" ? 1 : -1) * (item.amount ?? 0), held);
    if (selections.length && (portfolioAssets.totalAssets == null || projected > portfolioAssets.totalAssets * displayCalculations.parameters.normalised / 100 + 0.001)) return "Selected units exceed the combined issuer weight cap.";
    return null;
  };
  const rowDraftIssues = (order: ZerodhaBasketPreviewOrder) => savedSwingRun ? [] : !isZerodhaPreview ? [
    ...(order.stock.identityIssue ? [order.stock.identityIssue] : []),
    ...(!draftDirection(order.draftContext?.action) ? ["No calculated buy or sell quantity is available."] : []),
    ...(order.units == null || !Number.isFinite(order.units) || order.units <= 0 ? ["A positive fractional or whole quantity is required."] : []),
    ...(order.price == null || order.amount == null ? ["Verified US vendor price and calculated amount are required."] : []),
    ...(usQuote(order.symbol, order.exchange)?.stale !== false ? ["Copying orders requires an IEX trade or bid/ask quote from the past 2 minutes."] : []),
    ...(order.draftContext?.directionConflict ? ["The snapshot and quote indicate different trade directions."] : []),
    ...(order.side === "SELL" && (order.currentUnits == null || order.units == null || order.units > order.currentUnits) ? ["Sell estimate exceeds known holdings or holdings are unavailable; review the saved snapshot."] : []),
    ...(displayCalculations.loading || displayCalculations.error ? ["Complete score history is required."] : []),
  ] : [
    ...editableDraftIssues(order),
    ...(unsettledDeliveryBuy(order, kiteNetPositions) ? [UNSETTLED_DELIVERY_BUY] : []),
    ...[issuerDraftIssue(order)].filter((reason): reason is string => Boolean(reason)),
    ...(divergent(order) && !priceReviews.has(priceReviewKey(order)) ? ["Model price differs from the venue quote by at least 10%. Review price provenance before execution."] : []),
    ...(order.wholeShareReview && order.wholeShareReview !== "exit" ? ["Existing whole-share choice requires explicit review."] : []),
    ...(!directMarketAvailable || !marketStatus.open || executionMode !== 'direct_market' ? ['Market execution requires enabled direct broker access during regular market hours.'] : []),
  ];
  const affordabilityIssue = isZerodhaPreview && !savedSwingRun ? basketAffordabilityIssue(selectedOrders, availableMargin) : null;
  const issuesByReason = new Map<string, Set<string>>();
  for (const order of selectedOrders) {
    for (const detail of rowDraftIssues(order)) {
      const reason = detail.startsWith("Last Upstox trade on ")
        ? "Last Upstox trade is older than 2 minutes."
        : detail;
      const stocks = issuesByReason.get(reason) ?? new Set<string>();
      stocks.add(order.exchange + ":" + order.symbol);
      issuesByReason.set(reason, stocks);
    }
  }
  const selectedDraftIssues = Array.from(issuesByReason.keys());
  const sectionGroups = [...STANDARD_ACTION_ORDER, "No Action", historyGroup ?? "Unavailable"].map((action) => ({
    action,
    label: isZerodhaPreview && action === "Add more" ? "Add More" : ZERODHA_BASKET_SECTION_LABELS[action as ActionCategory] ?? action,
    review: savedReview.filter(item => item.group === action),
    orders: basketRows
      .filter((order) => draftGroups.get(order.id) === action && visibleScore(order.detail.calculatedScore))
      .sort(savedSwingRun ? (left, right) => (swingRows.get(left.id)?.rank ?? Infinity) - (swingRows.get(right.id)?.rank ?? Infinity) || left.id.localeCompare(right.id) : compareZerodhaBasketOrdersByScore),
  })).filter((group) => group.orders.length > 0 || group.review.length > 0);

  const usSelectionBlockers = (() => {
    if (!usBasket || selectedCount) return [];
    if (selectableIds.length) return ["Select at least one stock."];
    if (loading || displayCalculations.loading || quoteRead.loading) return ["Checking saved allocation and IEX prices."];
    return ["No stocks have a verified allocation and a basket estimate."];
  })();
  const orderBlockers = savedSwingRun ? [orderSubmissionBlockedReason || swingBasketBlocker] : [
    ...(isZerodhaPreview && weightBoard?.version && !weightBoard.enabled.length ? ["Add a scorecard to this strategy before placing an order."] : []),
    ...(profilePending ? ["Finish updating Strategy Risk & Horizon before placing an order."] : []),
    ...(editStrategySetups && strategyInputTotal !== 10000 ? ["Recommended strategy allocations must add up to 100%."] : []),
    ...(historyGroup ? ["The current basket requires complete score history before placing an order."] : []),
    ...(usBasket ? usSelectionBlockers : !selectedCount && !selectionLocked ? ["Select at least one stock."] : []),
    ...(placing ? ["Order submission is in progress."] : []),
    ...(usBasket && selectedCount > 0 && quoteRead.refreshing ? ["IEX price refresh is in progress."] : []),
    ...(ltpRefreshing ? ["Quote refresh is in progress."] : []),
    ...(orderSubmissionBlockedReason ? [orderSubmissionBlockedReason] : []),
    ...selectedDraftIssues,
    ...(affordabilityIssue ? [affordabilityIssue] : []),
    ...(usBasket && selectedBuyAmount != null && selectedBuyAmount > 0 && netPurchases != null && availableMargin != null &&
      portfolioAssets.totalAssets != null && availableMargin - netPurchases + 1e-7 < portfolioAssets.totalAssets * displayCalculations.parameters.cash / 100
      ? ["Selected buys would bring cash below the configured minimum."] : []),
    ...(cashShortfall ? [`Selected buys leave cash ${formatBasketCurrency(cashShortfall, basketCurrency)} below the ${displayCalculations.parameters.cash}% minimum after estimated delivery charges.`] : []),
  ];
  const basketNeedsPrices = isZerodhaPreview && !savedSwingRun && quoteInstruments.length > 0
    && !quoteRead.upstoxQuotes?.length;
  const selectionIsOnlyBlocker = isZerodhaPreview && orderBlockers.length === 1 && !selectedCount
    && orderBlockers[0] === "Select at least one stock.";
  const reviewBlockers = churn.previewActive || churnSettingsOpen ? ["Close the blocker preview and save settings before reviewing orders."] : usBasket ? usSelectionBlockers : orderBlockers;
  const usReviewTitle = usEstimatesOnly ? "Review Basket Estimates" : "Review Final Order";
  const buttonText = isZerodhaPreview ? "Place Order" : usEstimatesOnly ? usReviewTitle : (primaryButtonLabel ?? "Place Order");
  const busyText = executionMode === "direct_market" ? "Placing…" : "Opening…";
  const swingPercent = (value: number | null | undefined) => value == null || !Number.isFinite(value)
    ? "—" : `${value.toLocaleString("en-IN", {maximumFractionDigits: 2})}%`;
  const swingCash = (value: number | null | undefined) => formatBasketCurrency(value ?? null, basketCurrency);
  const swingLimitValues = savedSwingRun ? [
    ["Maximum Stocks", savedSwingRun.limits.maximumStocks ?? "—"],
    ["Max Weight per Stock", swingPercent(savedSwingRun.limits.maxStockWeightPct)],
    ["Cash reserve", swingCash(savedSwingRun.limits.cashReserve)],
    ["Max Sector Weight", swingPercent(savedSwingRun.limits.maxSectorWeightPct)],
    ["Max Trade Risk", swingCash(savedSwingRun.limits.maxTradeRisk)],
    ["Max Portfolio Risk", swingCash(savedSwingRun.limits.maxPortfolioRisk)],
  ] as const : [];
  const swingCells = (row?: SwingPlaybooksBasketRow) => {
    const totalAssets = portfolioAssets.totalAssets;
    const currentWeight = row?.currentValue != null && totalAssets != null && totalAssets > 0 ? row.currentValue * 100 / totalAssets : null;
    const targetWeight = row?.targetWeight ?? null;
    const difference = currentWeight != null && targetWeight != null ? targetWeight - currentWeight : null;
    const price = row?.draft?.price ?? row?.price;
    const targetAmount = row?.targetUnits != null && price != null ? row.targetUnits * price : null;
    return <>
      <td className="px-4 py-3 text-slate-500" title="Only the saved Swing run is shown">—</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={currentWeight ?? undefined}>{swingPercent(currentWeight)}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={targetWeight ?? undefined}>{swingPercent(targetWeight)}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={difference ?? undefined}>{swingPercent(difference)}</td>
      <td className="whitespace-nowrap px-4 py-3">{row?.action ?? "—"}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={row?.draft?.units}>{row?.draft?.units ?? "—"}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={row?.draft?.amount}>{swingCash(row?.draft?.amount)}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={row?.targetUnits ?? undefined}>{row?.targetUnits ?? "—"}</td>
      <td className="whitespace-nowrap px-4 py-3" data-sort-value={targetAmount ?? undefined}>{swingCash(targetAmount)}</td>
    </>;
  };
  const swingDetailsButton = (listing: string) => <button type="button" onClick={() => setScoreListing(listing)}
    aria-label={`Open saved Swing details for ${listing}`} className="mr-1 inline-flex size-7 items-center justify-center rounded border border-blue-100 text-blue-700 hover:bg-blue-50">
    <Info size={14} aria-hidden="true" />
  </button>;
  const swingPortfolios = (() => {
    if (!savedSwingRun) return [];
    const recommended = orders.reduce((total, order) => total + (order.amount ?? 0) * (order.side === "BUY" ? 1 : -1), 0);
    return [["Current", 0], ["Recommended", recommended], ["Selected", netPurchases]] as const;
  })();
  const entryDetailDomId = (id: string) => `${orderBlockersId}-entry-${id}`;
  const entryCell = (id: string, review: BasketEntryReview) => {
    const expanded = entryDetailsId === id;
    const link = review.status === "exit" ? "Exit review" : "Entry details";
    return <td className="min-w-40 bg-indigo-50/40 px-4 py-3" data-sort-value={review.label}>
      <BasketEntrySummary review={review} currency={basketCurrency} />
      {pilot.isParked(id) && !selectedIds.has(id) && <small className="block text-amber-800">Pilot · left unchecked</small>}
      {review.status !== "no-action" && <button type="button" aria-expanded={expanded} aria-controls={expanded ? entryDetailDomId(id) : undefined}
        aria-label={`${link} for ${review.venue}`} className="text-left text-xs font-semibold text-blue-700 underline"
        onClick={() => {
          setExpandedEntry(expanded ? null : { id, scope: entryScope });
          if (!expanded && review.status !== "exit") {
            refreshEntryClock(version => version + 1);
            void recordEntryReview(basketRows.filter(order => order.id === id)).catch(() => undefined);
          }
        }}>{link}{expanded ? " ▾" : " ›"}</button>}
    </td>;
  };
  const entryDetailsRow = (id: string, review: BasketEntryReview, executable?: boolean) => entryDetailsId === id
    ? <tr id={entryDetailDomId(id)} data-basket-v2-executable={executable ? "true" : undefined} className="bg-indigo-50/70">
      <td colSpan={24} className="px-5 py-4"><BasketEntryDetails review={review} currency={basketCurrency} /></td>
    </tr> : null;
  const recordEntryReview = async (ordersToReview: readonly ZerodhaBasketPreviewOrder[]) => {
    if (!scoreRevision?.finalId || scoreRevision.preview || !ordersToReview.length) return;
    const owner = captureWorkflowOwner();
    if (!owner || owner.id !== widthOwner) return;
    const checkedAt = Date.now();
    const rows = ordersToReview.flatMap(order => {
      if (order.side !== "BUY" || draftDirection(order.draftContext?.action) !== "BUY") return [];
      const review = calculateEntry(order.symbol, order.exchange, order.side, order, checkedAt);
      if (review.status === "exit" || review.status === "no-action") return [];
      return [{ listing: review.venue, status: review.status, reason_code: review.reasonCode,
        quote_at: review.quote?.asOf ?? null, quote_price: review.quote?.price ?? null,
        chart_known_at: review.evidence?.known_at ?? null, chart_session: review.evidence?.session ?? null }];
    }).slice(0, 100);
    if (!rows.length) return;
    const path = `${URLs.runs.list()}/scorecards/${basketMarket}/workflows/${scoreRevision.sequence}/chart-risk-replay/entry-observation`;
    await workflowOwnedApi(apiService, owner).post(path, { observation_id: crypto.randomUUID(), final_id: scoreRevision.finalId, rows });
  };
  const renderPlaceOrderButton = (className?: string) => (
    <Button
      type="button"
      onClick={() => {
        if (savedSwingRun || churn.previewActive || churnSettingsOpen) return;
        refreshEntryClock(version => version + 1);
        if (!usBasket) return onPlaceOrder(selectableRows);
        const needsQuoteCheck = usSession === "open" && selectedOrders.some(order => {
          if (order.side !== "BUY") return false;
          const quote = entryReviews.get(order.id)?.quote;
          return !quote?.eligible || Date.now() >= basketEntryQuoteExpires(quote);
        });
        if (needsQuoteCheck && !quoteRead.loading && !quoteRead.refreshing) quoteRead.retry();
        // Recording replay coverage must not affect the review or submit a draft.
        void recordEntryReview(selectedOrders).catch(() => undefined);
        setUsCopyStatus(null);
        setUsOrderReview(true);
      }}
      aria-describedby={reviewBlockers.length ? orderBlockersId : undefined}
      disabled={reviewBlockers.length > 0}
      className={cn(
        "shrink-0 rounded-full bg-blue-600 px-5 text-sm font-bold text-white shadow-md shadow-blue-600/25 hover:bg-blue-700 disabled:opacity-50",
        className,
      )}
    >
      {placing ? busyText : buttonText}
    </Button>
  );

  return (
    <>
    <div inert={churnSettingsOpen || scoreRow || displayCalculations.popupOpen || protection.popupOpen || unitsDetailOrder || columnMenu || renameColumn || marketNoticeOpen || usOrderReview || swingParametersOpen ? true : undefined} className="basket-review-backdrop" onClick={onClose}>
      <div {...reviewDialog} role="dialog" aria-modal="true" aria-label={basketTitle} className={cn("basket-review-panel", v2 && "basket-v2")} data-basket-presentation={v2 ? "v2" : "v1"} data-basket-v2-tab={v2 ? basketV2Tab : undefined} data-basket-v2-compact={v2 && basketV2Compact && !buyHistory.shown && !scorecardsExpanded && !churn.expanded ? "true" : undefined} onClick={(event) => event.stopPropagation()}>
        <BasketResizeHandles panelRef={reviewDialog.ref} owner={widthOwner} />
        <div className="basket-review-layout">
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 p-5">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.35em] text-slate-400">
              {previewLabel}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <div><h3 className="text-xl font-bold text-slate-950">{basketTitle}</h3>
                {isZerodhaPreview && <p className="text-xs text-slate-600">Last updated: {scoreRevision?.capturedAt ? new Date(scoreRevision.capturedAt).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"}) + " IST" : "Unavailable"}</p>}
              </div>
              <BasketMarketClosedNotice closed={usBasket ? usSession === "closed" : !marketStatus.open} executionMode={executionMode} onOpenChange={setMarketNoticeOpen} market={tradingViewMarket} />
              {usSession === "unknown" && <span className="text-xs text-slate-600">US session schedule unavailable</span>}
              <div className="relative">
                <button
                  type="button"
                  onClick={() => setBasketInfoOpen((current) => !current)}
                  className="inline-flex size-8 items-center justify-center rounded-full border border-blue-100 bg-blue-50 text-blue-600 transition hover:border-blue-200 hover:bg-blue-100 hover:text-blue-700"
                  aria-label={`Show ${basketBrokerLabel} basket selection guidance`}
                  aria-expanded={basketInfoOpen}
                >
                  <Info className="size-4" />
                </button>
                {basketInfoOpen ? (
                  <div className="absolute left-0 top-10 z-20 w-96 max-w-[calc(100vw-3rem)] rounded-2xl border border-blue-100 bg-white p-4 text-sm leading-6 text-slate-600 shadow-xl shadow-slate-900/10">
                    {basketInfoText}
                  </div>
                ) : null}
              </div>
              <TradingViewUrlListButton
                items={orders.map((order) => ({
                  symbol: order.symbol,
                  market: tradingViewMarket,
                  exchange: order.exchange,
                }))}
                title={tradingViewTitle}
                ariaLabel={tradingViewAriaLabel}
              />
            </div>
            {scoreScanCompletedAt ? (
              <p
                className="mt-2 text-xs font-semibold text-slate-600"
                data-testid="basket-score-scan-completed-at"
              >
                Last score scan: {formatCompactStageTime(scoreScanCompletedAt)}
                {scoreRevision && <span className="ml-2">Run #{scoreRevision.sequence}</span>}
              </p>
            ) : null}
          </div>
          <div className="flex items-center gap-3">
            {basketV2Enabled && onPresentationChange && <button type="button" className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100" onClick={() => onPresentationChange(v2 ? "v1" : "v2")}>
              {v2 ? "Switch to original Basket" : "Switch to Basket 2"}
            </button>}
            <button
              type="button"
              onClick={onClose}
              className="rounded-full border border-slate-200 p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              aria-label={`Close ${basketBrokerLabel} basket preview`}
            >
              <X className="size-5" />
            </button>
          </div>
        </div>

        {compareCurrentSettings && <button type="button" className="mx-5 mt-2 self-start underline" onClick={compareCurrentSettings}>Compare with current settings</button>}
        {showSubmissionNotice && orderSubmissionBlockedReason ? (
          <div role="alert" className="mx-5 mt-4 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
            {scoreRevision?.divisors.length ? <p className="font-semibold">Rationale divisor (basket → saved): {scoreRevision.divisors.join(", ")}</p> : null}
            <p>{orderSubmissionBlockedReason}</p>
            {receiptReview && <ZerodhaBasketReceipt {...receiptReview} />}
            {scoreRevision?.differences.length ? <details><summary>Affected listings ({scoreRevision.differences.length})</summary>{tradingViewText(scoreRevision.differences.join(", "))}</details> : null}
            {openSavedBasket && <button type="button" className="mt-2 underline" onClick={openSavedBasket}>Open basket with saved scoring settings</button>}
          </div>
        ) : null}
        {v2 && <BasketV2Navigation tab={basketV2Tab} onTab={setBasketV2Tab} compact={basketV2Compact} onCompact={setBasketV2Compact} />}
        <div role="region" aria-label="Basket orders, scroll to inspect" tabIndex={0} className="basket-review-content">
          {loading ? (isZerodhaPreview ? <ZerodhaBasketLoading /> : (
            <ZerodhaBasketLoading label={loadingLabel}/>
          )) : orders.length || allocationUniverse.length || reviewRows.length || !error || usBasket ? (
            <>
              <div className="sticky left-5">
                {scoreRevision?.sourceNotice && (
                  <p className="mb-5 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">{scoreRevision.sourceNotice}</p>
                )}
                {scoreRevision?.threats && <BasketThreats
                  source={scoreRevision.threats} rows={scoreRevision.finalRows}
                />}
                {savedSwingRun && <div className="contents" data-basket-v2-section="allocation audit">
                  <details className="mb-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-800">
                    <summary className="cursor-pointer font-semibold">AI Evidence Review · saved Swing run</summary>
                    <p className="mt-2">A verified material event or unresolved required evidence can withhold a buy. Evidence contributes 0% to the numeric score.</p>
                    <p className="mt-1">Listings carrying an evidence outcome: {[...swingRows.values()].filter(row => row.evidenceStatus).length} of {swingRows.size}.</p>
                  </details>
                  <StrategyRiskHorizonDisclosure className="mb-4 text-sm text-slate-800">
                    <div className="mt-2 grid gap-4 md:grid-cols-2">
                      <div><dl className="space-y-2">
                        <div><dt className="text-slate-600">Risk appetite</dt><dd className="font-semibold">{savedSwingRun.riskAppetite}</dd></div>
                        <div><dt className="text-slate-600">Holding horizon</dt><dd className="font-semibold">{savedSwingRun.holdingHorizon}</dd></div>
                      </dl><p className="mt-2 text-slate-600">The saved risk settings apply to sizing and exposure. The holding horizon sets the planning window.</p></div>
                      <table className="w-full text-left">
                        <thead><tr><th>Scorecard</th><th className="text-right">Weight</th></tr></thead>
                        <tbody><tr><td>{swingRankName}</td><td className="text-right">100.00%</td></tr><tr><td>{swingEvidenceName}</td><td className="text-right">0.00%</td></tr></tbody>
                        <tfoot><tr className="font-semibold"><td>Total</td><td className="text-right">100%</td></tr></tfoot>
                      </table>
                    </div>
                    <details className="mt-3 border-t border-slate-200 pt-2">
                      <summary className="cursor-pointer text-indigo-700">View saved risk settings</summary>
                      <p className="my-2">Saved run {savedSwingRun.id}</p>
                      <dl className="grid grid-cols-2 gap-1">{swingLimitValues.map(([label, value]) => <Fragment key={label}><dt>{label}</dt><dd>{value}</dd></Fragment>)}</dl>
                    </details>
                  </StrategyRiskHorizonDisclosure>
                </div>}
                <div className="contents" data-basket-v2-section="allocation">
                {weightBoard?.investor_presets && (savedRevision?.finalId || savedRevision?.preview || usBasket) && refreshWeights &&
                  <InvestorProfile key={savedRevision?.finalId ?? "basket-profile"} board={weightBoard} finalId={savedRevision?.finalId ?? 0}
                    collapsible autoApply={!usBasket && Boolean(savedRevision?.finalId)} saved={savedRevision?.investorProfile} onPending={setProfilePending}
                    onApply={async (weights,version,profile,edit)=>{
                      await refreshWeights(weights,version,profile,edit); setManualDraftUnits({}); setPriceReviews(new Set());
                    }}/>}
                {editStrategySetups && <BasketStrategySetups draft={strategyDraft} onChange={changeStrategyAllocation} currency={usBasket ? "USD" : "INR"}
                  inputTotal={strategyInputTotal} plan={strategyPlan} current={currentStrategyExposure}
                  recommendedTrades={displayCalculations.strategyTrades} selectedTrades={selectedStrategyTrades}
                  totalAssets={portfolioAssets.totalAssets} maximumStocks={displayCalculations.parameters.maximumStocks}
                  ready={displayCalculations.historyReady && !quoteRead.loading && displayCalculations.parameters.valid} />}
                </div>
                {error ? (
                  <div className={cn("mb-5 rounded-2xl border p-4 text-sm",
                    usBasket && (/^Viewing the last|waiting for eligible|without an eligible saved basket/.test(error))
                      ? "border-amber-200 bg-amber-50 text-amber-900"
                      : "border-red-200 bg-red-50 text-red-700")}>
                    {error}
                    {usBasket && !scoreRevision && viewPreviousBasket && /waiting for eligible|without an eligible saved basket/.test(error) &&
                      <button className="ml-2 underline" onClick={viewPreviousBasket}>View last published basket</button>}
                  </div>
                ) : null}

                {savedSwingRun ? <section aria-label="Saved portfolio allocation" className="mb-4 overflow-hidden rounded-xl border border-slate-200 text-sm">
                  <div className={v2 ? "basket-v2-cards" : "grid grid-cols-1 md:grid-cols-3"}>
                    {swingPortfolios.map(([label, change], index) => <Fragment key={label}>
                      {v2 && index === 1 && <section data-card="target" aria-label="Saved Scorecard Target" className="basket-v2-card">
                        <h4>Saved Scorecard Target</h4><p>Independent saved aggregate not exposed</p>
                        <dl><div><dt>Investments</dt><dd>Unavailable</dd></div><div><dt>Cash</dt><dd>Unavailable</dd></div></dl>
                      </section>}
                    <div className={v2 ? "basket-v2-card" : undefined} data-card={v2 ? ["current", "recommended", "selected"][index] : undefined}>
                      <h4 className={v2 ? undefined : cn("p-2 text-center font-semibold", ["bg-sky-100", "bg-violet-100", "bg-emerald-100"][index])}>{v2 ? ["Current Portfolio", "Basket Recommended", "After Selected Orders"][index] : label}</h4>
                      <dl className="divide-y divide-slate-100 p-2"><div className="flex justify-between gap-2"><dt>Investments</dt><dd>{swingCash(portfolioAssets.portfolioValue == null || change == null ? null : portfolioAssets.portfolioValue + change)}</dd></div>
                        <div className="flex justify-between gap-2"><dt>Cash</dt><dd>{swingCash(availableMargin == null || change == null ? null : availableMargin - change)}</dd></div></dl>
                    </div></Fragment>)}
                  </div>
                  <p className="border-t border-slate-100 px-3 py-2 text-slate-600">Saved portfolio values and proposed trades, before estimated order charges.</p>
                </section> : displayCalculations.renderDisclosure(netPurchases, selectedFees, v2 ? "v2" : "v1")}

                {!isZerodhaPreview ? <p className="mb-5 text-sm font-semibold text-slate-700">IndMoney US basket review · USD</p> : null}

                {submission ? (
                  <div className={cn("mb-5 rounded-2xl border px-4 py-3 text-sm", submission.executionMode === "direct_market"
                    ? submission.brokerOutcomeHasExceptions ? "border-amber-200 bg-amber-50 text-amber-900" : "border-emerald-200 bg-emerald-50 text-emerald-900"
                    : "border-blue-200 bg-blue-50 text-blue-800")}>
                    {submission.executionMode === "direct_market" ? (
                      <div className="flex flex-col gap-1">
                        <div className="font-bold">{submission.brokerOutcome}</div>
                      </div>
                    ) : (
                      <>
                        Created {submission.basketCount} Kite protected LIMIT basket tray{submission.basketCount === 1 ? "" : "s"} for {submission.redirected} selected order{submission.redirected === 1 ? "" : "s"}.
                        {submission.basketCount > 1 ? ` Each tray contains at most ${ZERODHA_KITE_PUBLISHER_BATCH_SIZE} orders; place every tray in Kite.` : ""}
                        {submission.clipboardCopied ? " A backup order checklist was copied to your clipboard." : " Use the table below as your backup manual-entry checklist if Kite rejects the basket payload."}
                      </>
                    )}
                  </div>
                ) : null}

                {(!isZerodhaPreview || savedWorkflowEligibility !== null) && <div className="mb-5 space-y-2 rounded-2xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
                  {savedWorkflowEligibility !== null && <p>
                    Saved Stage 4 trade eligibility: {savedWorkflowEligibility} of {finalListings.length} listings.
                    {" "}The basket calculates its own draft sides and quantities from the allocation targets.
                  </p>}
                  {isZerodhaPreview ? <p>Basket quantities use portfolio allocation targets and current quote checks.</p> :
                    <p>Basket groups, draft quantities and amounts are allocation estimates. Recommended cash uses saved holdings values. Projected cash uses the selected quantities and IEX estimate prices. Entry guidance uses the saved chart and the verified quote for the execution venue.</p>}
                </div>}

                <div data-basket-v2-section="orders portfolio allocation audit" className="mb-5 grid gap-3 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3 basket-v2-funds">
                  <div className="rounded-2xl border border-emerald-100 bg-emerald-50 p-4">
                    <div className="text-xs font-bold uppercase tracking-wide text-emerald-700">{churn.previewActive ? "Preview Buy Basket" : "Buy Basket"}{stockCount(selectedEstimates.filter(o=>o.side==="BUY").length)}</div>
                    <div className="mt-2 text-2xl font-black text-emerald-950">{formatBasketCurrency(selectedBuyAmount, basketCurrency)}</div>
                    <div className={cn("mt-3 text-xs font-bold uppercase tracking-wide", availableMarginToneClass)}>
                      Available Margin
                    </div>
                    <div className={cn("mt-1 text-lg font-black", availableMarginToneClass)}>
                      {availableMargin === null ? "Not available" : formatBasketCurrency(availableMargin, basketCurrency)}
                    </div>
                    <div className="mt-2 whitespace-nowrap text-sm text-emerald-900">After sales: <strong>{projectedBuyPower === null ? "Not available" : formatBasketCurrency(projectedBuyPower, basketCurrency)}</strong></div>
                    {useIndiaDraftPrice && safetyBufferAmount > 0 && <p className="text-xs text-slate-600">{formatBasketCurrency(safetyBufferAmount, basketCurrency)} held back as a safety buffer</p>}
                  </div>
                  <div className="rounded-2xl border border-red-100 bg-red-50 p-4">
                    <div className="text-xs font-bold uppercase tracking-wide text-red-700">{churn.previewActive ? "Preview Sell Basket" : "Sell Basket"}{stockCount(selectedEstimates.filter(o=>o.side==="SELL").length)}</div>
                    <div className="mt-2 text-2xl font-black text-red-950">{formatBasketCurrency(selectedSellAmount, basketCurrency)}</div>
                  </div>
                  {savedSwingRun ? <section className="min-w-0 rounded-2xl border border-violet-200 bg-violet-50 p-4">
                    <button type="button" onClick={() => setSwingParametersOpen(true)} aria-haspopup="dialog" className="text-xs font-bold uppercase tracking-wide text-violet-800 underline">Portfolio Parameters</button>
                    <dl className="mt-2 grid grid-cols-2 gap-2 text-sm">{swingLimitValues.slice(0, 2).map(([label, value]) => <Fragment key={label}><dt className="font-semibold">{label}</dt><dd>{value}</dd></Fragment>)}</dl>
                  </section> : <PortfolioParametersTile inline={usBasket} valuationNote={tradingViewMarket === "india" ? "Portfolio exposure includes settled + T1 delivery units at each listing’s saved last price. Total Assets adds Available Margin once; net/day positions are not added." : undefined} onDisplayParametersChange={changeDisplayParameters} key={`${basketBrokerLabel}:${tradingViewMarket}:${detailsData.portfolioSnapshot?.captured_at ?? "unavailable"}`} currency={basketCurrency} {...portfolioAssets} capturedAt={detailsData.portfolioSnapshot?.captured_at ?? null} />}
                </div>
                {(quoteRead.loading || quoteRead.refreshing) && displayCalculations.indiaBasis !== "reference" ? <p role="status" className="mb-3 text-slate-600">{quoteRead.refreshing ? "Refreshing display prices…" : isZerodhaPreview ? "Loading verified Upstox prices for trade sizing…" : "Loading display prices…"}</p> : null}
                {displayCalculations.indiaBasis === "reference" && <p role="status" className="mb-3 text-slate-600">
                  Basket estimates use the available reference prices shown in each row. Orders require a current Upstox quote. <button type="button" onClick={quoteRead.retry} className="underline">Retry prices</button>
                </p>}
                {basketNeedsPrices && displayCalculations.indiaBasis !== "reference" && !quoteRead.loading && !quoteRead.refreshing && (
                  <p role="status" className="mb-3 text-slate-600">
                    {quoteRead.upstoxEnabled
                      ? "Target weights use eligible scores. Verified prices are needed to calculate share quantities."
                      : "Verified Upstox prices are required for this basket. Upstox access could not be confirmed."}{" "}
                    <button type="button" onClick={quoteRead.retry} className="underline">Retry prices</button>
                  </p>
                )}
                {!savedSwingRun && quoteInstruments.length > 0 && <div className="mb-3 text-sm text-slate-600">
                  {`${isZerodhaPreview ? "Upstox" : "IEX"} prices refresh automatically while this basket is visible.`}
                  {quoteRead.checkedAt && <> Last checked <time dateTime={quoteRead.checkedAt}>{formatCompactQuoteTime(quoteRead.checkedAt)}</time>.</>}
                  {usBasket && quoteRead.error && !quoteRead.loading && <p className="mt-1 text-amber-800">{quoteRead.error}{" "}
                    <button type="button" className="underline" onClick={quoteRead.retry} disabled={quoteRead.refreshing}>Retry prices</button>
                  </p>}
                </div>}
                {historyGroup && displayCalculations.loading && <p role="status" className="mb-3 text-slate-600">Updating score history and basket allocations. Current scorecard results are ready to review.</p>}
                {!savedSwingRun && (displayCalculations.error || (historyGroup && displayCalculations.historyIncomplete)) && <p role="alert" className="mb-3 text-red-700">
                  {historyGroup && "Basket allocations are paused while score history is unavailable. "}
                  {displayCalculations.historyIssue ?? displayCalculations.error}{" "}
                  <button type="button" onClick={displayCalculations.retry} className="underline">Retry historical scores</button>
                </p>}
              </div>
              <h3 data-basket-v2-section="orders blocked" className="sticky left-5 mb-2 text-lg font-bold text-slate-900">Order Basket</h3>
              <ExitRiskBanner state={exitCoverage} market={exitMarket} />
              {pilot.error && <p role="alert" className="sticky left-5 mb-3 text-sm text-red-700">{pilot.error}</p>}
              {!savedSwingRun && tradingViewMarket === "us" && <div data-basket-v2-section="orders blocked" className="sticky left-5">
                {open && widthOwner != null && currentBrokerReceiptSnapshot && <PortfolioTradeReconciliation
                  key={String(widthOwner) + ":" + currentBrokerReceiptSnapshot.id + ":" + currentBrokerReceiptSnapshot.captured_at}
                  market="us" expectedSnapshot={currentBrokerReceiptSnapshot} />}
                {!loading && !currentBrokerReceiptSnapshot && <p role="status" className="mb-2 text-xs text-amber-800">Current broker ledger: holdings snapshot unavailable; reconciliation not verified.</p>}
                {!loading && detailsData.partialBuyHistory !== undefined && (detailsData.partialBuyHistory
                  ? open && widthOwner != null && <PartialUsBuyHistory
                    key={String(widthOwner) + ":" + detailsData.partialBuyHistory.finalId + ":" + detailsData.partialBuyHistory.snapshot.id}
                    receipt={detailsData.partialBuyHistory} />
                  : <p role="status" className="mb-2 text-xs text-amber-800">Saved partial holdings acquisition history not assessed: exact frozen receipt unavailable.</p>)}
                {!loading && detailsData.partialBuyHistory === undefined && !buyHistorySnapshot && <p role="status" className="mb-2 text-xs text-amber-800">
                  Basket buy history and purchase-time score coverage not assessed: no eligible saved basket holdings snapshot.
                  The broker ledger is independent; no purchase evidence has been inferred.
                </p>}
                {buyHistorySnapshot && <p className="mb-2 text-xs text-slate-600">Basket buy-history holdings capture: <time
                  dateTime={buyHistorySnapshot.captured_at}>{formatCompactQuoteTime(buyHistorySnapshot.captured_at)}</time>.
                  Coverage below is for this saved basket, not a later broker capture.</p>}
                {buyHistorySnapshot && buyHistory.loading && <p role="status" className="mb-2 text-xs text-slate-600">Checking saved basket acquisition history…</p>}
                {buyHistorySnapshot && buyHistory.error && <p role="alert" className="mb-2 text-xs text-red-700">Basket acquisition history unavailable. <button type="button" className="underline" onClick={buyHistory.retry}>Retry</button></p>}
              </div>}
              {!savedSwingRun && buyCoverage && <p role="status" className={`sticky left-5 mb-2 text-xs ${buyCoverage.reconciled === buyCoverage.total && !buyCoverage.identityGaps.length ? "text-emerald-700" : "text-amber-800"}`}>
                Buy history: {buyCoverage.reconciled}/{buyCoverage.total} holdings reconciled · {buyCoverage.scored}/{buyCoverage.total} with purchase scores.
                {buyCoverage.identityGaps.length > 0 && <> Unresolved holdings identity: {buyCoverage.identityGaps.join(", ")}.</>}
                {buyCoverage.missing.length > 0 && <> Missing execution records: {buyCoverage.missing.join(", ")}.</>}
                {buyCoverage.unreconciled.length > 0 && <> Quantity/cost or earlier FIFO discrepancy: {buyCoverage.unreconciled.join(", ")}.</>}
                {buyCoverage.reconciled < buyCoverage.total && <> <button type="button" className="underline font-semibold" onClick={() => buyHistory.setShown(true)}>Review/import trades</button> · <button type="button" className="underline" onClick={buyHistory.retry}>Retry</button></>}
              </p>}
              {buyHistory.shown && (tradingViewMarket !== "us" || buyHistorySnapshot) && <BuyHistoryTools market={tradingViewMarket} loading={buyHistory.loading}
                hasTrades={Object.values(buyHistory.rows).some(rows => rows.length > 0)} error={buyHistory.error} onReload={buyHistory.retry} />}
              {!savedSwingRun && <div role="status" className={`mb-3 rounded-lg border p-3 text-sm ${scoreRevision?.preview || loading || displayCalculations.loading || quoteRead.loading || (churnEnabled && churn.loading) ? "border-slate-300 bg-slate-50 text-slate-700" : selectableRows.length > 0 ? "border-emerald-300 bg-emerald-50 text-emerald-900" : "border-amber-300 bg-amber-50 text-amber-900"}`}>
                <strong>Order preview readiness:</strong>{" "}
                {churn.previewActive ? (churn.loading ? "Recalculating unsaved policy preview… Orders disabled." : "Unsaved policy preview — not executable") : scoreRevision?.preview ? "Provisional scores — not executable" : loading || displayCalculations.loading || quoteRead.loading || (churnEnabled && churn.loading) ? "Checking saved inputs and safeguards…" : selectableRows.length > 0 ? `${selectableRows.length} selectable rows; final order checks still required` : "No selectable trades — review the evidence and order blockers below."}
                <p>Completion of Stage 4 is not authorization or readiness to execute an order.</p>
                {churnEnabled && (exitReconciliation ? <div aria-label="Raw exit reconciliation" className="mt-2 space-y-1 border-t border-slate-300 pt-2 text-xs">
                  <p><strong>Raw model sell/trim proposals: {exitReconciliation.raw}</strong> · {churn.previewActive ? "Hypothetical sell candidates" : "Selectable sells"} from raw proposals: {exitReconciliation.matchingSells} · Sells outside raw proposals: {exitReconciliation.outsideRawSells}.</p>
                  <p>Raw exit outcomes: {exitReconciliation.hold} hold · {exitReconciliation.manualReview} manual review ({exitReconciliation.urgentReview} urgent) · {exitReconciliation.otherNotSelectable} other non-selectable · {exitReconciliation.unavailable} review unavailable.</p>
                  {exitReconciliation.blockers.length > 0 && <p>Exit checks (overlapping counts): {exitReconciliation.blockers.map(item => item.label + ": " + item.count).join(" · ")}. Raw allocations alone do not authorize exits.</p>}
                </div> : <p className="mt-2 text-xs">Raw exit reconciliation {scoreRevision?.preview ? "unavailable — provisional scores" : rawExitsReady && !churn.loading ? "unavailable — verified guard review required" : "pending verified inputs"}.</p>)}
              </div>}
              {churnEnabled && <section data-basket-v2-section="blocked audit" aria-label="Anti-churning impact" className="mb-3 rounded-xl border border-violet-200 bg-violet-50 p-3 text-sm text-violet-950">
                <strong>Anti-Churning Engine</strong> · {churn.loading ? "Checking verified evidence…" : churn.error ? "Review unavailable — orders blocked" : churn.data ? "Policy " + churn.data.policy : "Saved review unavailable"}
                <BasketChurnSettings key={String(widthOwner)+":"+basketMarket} portfolio={basketMarket} review={churn.data} savedReview={churn.savedData}
                  previewActive={churn.previewActive} onPreview={setChurnDraft} onOpenChange={setChurnSettingsOpen}
                  candidateRows={candidateRows.map(row=>({listing:stockIdentity(row.symbol,row.exchange),side:row.side,action:row.draftContext?.action??row.action,units:row.units,amount:row.amount}))}
                  currency={basketCurrency}
                  loading={churn.loading} reviewError={churn.error} disabled={!widthOwner || Boolean(submission) || placing || usOrderReview} onRefresh={churn.retry}
                  onSaved={() => {setChurnDraft(null); selectionEdited.current = true; onDefaultSelection?.(new Set<string>()); setManualDraftUnits({}); setPriceReviews(new Set()); setUsOrderReview(false); churn.retry();}}
                  sizingReasons={churnSizingReasons} sized={churnSizing} cashTarget={displayCalculations.parameters.cash}
                  rawSellListings={rawExitsReady ? rawExitListings : undefined}
                  maximumStocks={displayCalculations.parameters.maximumStocks} maxWeight={displayCalculations.parameters.normalised} selectableCount={candidateRows.length}/>
                {churn.error && <p role="alert">{churn.error} <button type="button" className="underline" onClick={churn.retry}>Retry</button></p>}
                <p>{churn.previewActive ? "All-direction preview candidates" : "All-direction final selectable trades"}: {churn.previewActive ? candidateRows.length : selectableRows.length} · Raw allocations are estimates; final quantities follow evidence and portfolio checks.</p>
                {churn.data && <p>Evidence checked {new Date(churn.data.checked_at).toLocaleString()} · weekly executed sales {Number(churn.data.weekly_sold).toFixed(2)} · remaining weekly sell budget {Number(churn.data.weekly_sell_budget).toFixed(2)} · {Object.values(churnRows).filter(r => r.decision === "Manual Review").length} manual reviews · {Object.values(churnRows).filter(r => r.decision === "Watchlist").length} watchlist candidates.</p>}
                {additionalChurnReviews.length > 0 && <details className="mt-2 text-xs"><summary className="cursor-pointer font-medium">{additionalChurnReviews.length} additional guarded listing{additionalChurnReviews.length === 1 ? "" : "s"} outside the displayed allocation rows — no order available</summary><ul className="list-disc pl-5">{additionalChurnReviews.map(([listing, checked]) => <li key={listing}>{listing}: {checked.decision} · {checked.reason}</li>)}</ul></details>}
                {pairReceipt.receipt && <p>Basket pair #{pairReceipt.receipt.id} saved for calibration · {pairReceipt.receipt.raw_trades} raw / {pairReceipt.receipt.guarded_trades} guarded trades{pairReceipt.receipt.snapshot_issue && ` · ${pairReceipt.receipt.snapshot_issue}`}.</p>}
                {pairReceipt.error && <p role="status">Basket pair pending · {pairReceipt.error} <button type="button" className="underline" onClick={() => {churn.retry(); pairReceipt.retry();}}>Retry capture</button></p>}
                {!churn.previewActive && churn.data?.replay && <AntiChurningReplay replay={churn.data.replay} portfolio={basketMarket} /> }
                {scoreRevision?.finalId && <AntiChurningRiskControls key={String(widthOwner) + ":" + basketMarket + ":" + scoreRevision.finalId} portfolio={basketMarket} finalId={scoreRevision.finalId} owner={widthOwner} onReview={churn.retry} />}
              </section>}
              {v2 && basketV2Tab === "blocked" && <p className="mb-2 text-xs text-slate-600">Review existing non-selectable and review-only rows. All selected orders remain selected; return to Orders to inspect or change the full selection.
                {!sectionGroups.some(group => group.review.length || group.orders.some(order => !selectableIds.includes(order.id))) && <span className="block font-semibold">No blocked or review-only rows in this display.</span>}</p>}
              <div data-basket-v2-section="orders blocked" className="basket-preview-scroll mb-5 w-max min-w-full rounded-2xl border border-slate-200">
                  <BasketColumnTable presentationColumns={v2 && basketV2Compact && !buyHistory.shown && !scorecardsExpanded && !churn.expanded ? [...basketV2CompactColumns, ...technicalProtectionColumnIds] : undefined} hidden={hiddenColumns} order={columnPreferences?.order} names={displayCalculations.parameters ? { "Historical Weighted Score": `${displayCalculations.parameters.days}-day mean of Workflow final score`, ...columnNames } : columnNames} onOpen={labels => { if (v2) setBasketV2Compact(false); setColumnMenu(labels); }} onRequestRename={setRenameColumn}
                    attached={savedSwingRun ? [{before: "Screener", labels: ["Risk Exit Status"], independent: true}, basketScorecardColumns(shownScorecards)] : [
                      {before: "Screener", labels: ["Risk Exit Status", ...protection.columns.map(column => column.id)], independent: true},
                      buyHistoryColumns(buyHistory.shown), basketScorecardColumns(shownScorecards),
                      { before: "Current Weight", labels: ["Entry"] },
                      ...(churnEnabled ? [churnColumns(churn.expanded)] : []),
                    ]}>
                  <SortableDataTable aria-label="Order Basket" className="min-w-[92rem] w-full border-separate border-spacing-0 text-sm"
                    groupedSortColumns={technicalProtectionColumnIds}
                    headerLeadingControls={scoreRevision?.scorecards?.length ? {Score: <BasketScorecardToggle
                      expanded={scorecardsExpanded} bodyId={buyHistory.bodyId} onToggle={() => setScorecardsExpanded(expanded => !expanded)} />} : undefined}>
                    <thead className="bg-slate-50">
                      <tr className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
                        <th className="px-4 py-3 font-semibold" data-column-label="Selection">
                          <input type="checkbox" disabled={placing || pilot.pending || !bulkSelectableIds.length} checked={allSelected} onChange={() => { selectionEdited.current = pilot.active || (isZerodhaPreview && !savedSwingRun) || allSelected; onToggleAll(bulkSelectableIds); }} aria-label="Select or deselect all basket rows" data-basket-v2-bulk="true" className="size-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500" />
                        </th>
                        <th className="px-4 py-3 font-semibold">Stock</th>
                        <th className="px-4 py-3 font-semibold">Risk Exit Status</th>
                        {protection.headers}
                        {!savedSwingRun && buyHistoryHeaders(buyHistory.shown, buyHistory.bodyId, () => buyHistory.setShown(!buyHistory.shown))}
                        <th className="px-4 py-3 font-semibold">Screener</th>
                        <th className="px-4 py-3 font-semibold">Score</th>
                        {basketScorecardHeaders(shownScorecards, weightBoard)}
                        <th className="px-4 py-3 font-semibold">Consensus</th>
                        {!entryEnabled && <th className="px-4 py-3 font-semibold">Action</th>}
                        <th className="px-4 py-3 font-semibold">Side</th>
                        {displayCalculations.headersWithChurn?.(churnEnabled ? churnHeaders(churn.expanded, buyHistory.bodyId, churn.toggleExpanded) : undefined) ?? displayCalculations.headers}
                        <th className="px-4 py-3 font-semibold">Units</th>
                        <th className="px-4 py-3 font-semibold">%</th>
                        <th className="px-4 py-3 font-semibold" data-column-label={usBasket ? "Vendor LTP" : undefined}>{isZerodhaPreview ? "Upstox LTP" : "Alpaca IEX price"}</th>
                        <th className="px-4 py-3 font-semibold">Quoted LTP</th>
                        <th className="px-4 py-3 font-semibold">Limit Price</th>
                        <th className="px-4 py-3 font-semibold">Amount</th>
                        <th className="px-4 py-3 font-semibold">Order Type</th>
                        <th className="px-4 py-3 font-semibold">Status</th>
                      </tr>
                    </thead>
                    <tbody id={buyHistory.bodyId} className="divide-y divide-slate-100">
                      {!sectionGroups.length && !reviewRows.length ? <tr><td colSpan={24} className="px-4 py-6 text-slate-500">No basket rows available.</td></tr> : null}
                      {sectionGroups.map((group) => {
                        const sectionSelectable = group.orders.map(order => order.id).filter(id => bulkSelectableIds.includes(id));
                        const sectionSelected = sectionSelectable.filter(id => selectedIds.has(id)).length;
                        const sectionAllSelected = sectionSelectable.length > 0 && sectionSelected === sectionSelectable.length;
                        const groupHasBlocked = group.review.length > 0 || group.orders.some(order => !selectableIds.includes(order.id));
                        return (
                          <Fragment key={group.action}>
                            <tr data-basket-v2-executable={!groupHasBlocked ? "true" : undefined} className={cn("border-y border-slate-200 text-slate-900", STANDARD_ACTION_ROW_CLASS[parseActionLabel(group.action)!] ?? "bg-slate-100")}>
                              <td className="px-4 py-3" colSpan={24}>
                                <label className="inline-flex items-center gap-3 text-sm font-black">
                                  <input
                                    type="checkbox"
                                    checked={sectionAllSelected}
                                    onChange={() => { selectionEdited.current = true; onToggleSection(group.action as ActionCategory, sectionSelectable); }}
                                    disabled={pilot.pending || !sectionSelectable.length}
                                    data-basket-v2-bulk="true" aria-label={`Select or deselect ${group.label} ${basketBrokerLabel} basket orders`}
                                    className="size-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                                  />
                                  <span>{group.label}{isZerodhaPreview && stockCount(group.orders.length+group.review.length)}</span>
                                </label>
                              </td>
                            </tr>
                            {group.orders.map((order) => {
                              const savedRow = scoreRevision?.finalRows?.get(stockIdentity(order.symbol, order.exchange));
                              const swingRow = swingRows.get(order.id);
                              const entryReview = entryReviews.get(order.id);
                              const history = stockHistory(order.symbol, order.exchange);
                              const labels = screenerLabels(savedRow, Boolean(order.stock.swingScanEntries?.length));
                              const isSubmitted = submittedOrderIds.has(order.id);
                              const isSkipped = skippedOrderIds.has(order.id);
                              const isPlaced = placedOrderIds.has(order.id) || (submission?.executionMode === "publisher_limit" && isSubmitted);
                              const hasDraftQuantity = order.units !== null && order.units > 0;
                              const executionPrice = executionPricesByOrderId[order.id] ?? null;
                              const usPrice = usBasket ? usQuote(order.symbol, order.exchange) : undefined;
                              const estimatePrice = displayCalculations.indiaBasis === "reference" ? indiaSource(order)?.referencePrice : undefined;
                              const usPriceNote = usBasket && !quoteRead.loading && draftDirection(order.draftContext?.action)
                                ? usPrice?.stale ? "Uses last known IEX price" : !usPrice && order.amount !== null ? "Uses saved portfolio values" : null
                                : null;
                              return (
                              <Fragment key={order.id}>
                              <tr data-basket-v2-executable={selectableIds.includes(order.id) ? "true" : undefined} className={cn("transition", isSkipped ? "bg-orange-50/80 ring-1 ring-inset ring-orange-100" : isPlaced ? "bg-emerald-50/80 ring-1 ring-inset ring-emerald-100" : isSubmitted ? "bg-amber-50/70" : "bg-white")}>
                                <td className="px-4 py-3">
                                  <input
                                    type="checkbox"
                                    disabled={pilot.pending || !selectableIds.includes(order.id)}
                                    checked={selectableIds.includes(order.id) && selectedIds.has(order.id)}
                                    onChange={async () => {
                                      selectionEdited.current = true;
                                      if (pilot.isParked(order.id) && !selectedIds.has(order.id) &&
                                        !(await pilot.confirmOverride(order.id, entryReview?.label ?? "Entry unverified"))) return;
                                      onToggle(order.id);
                                    }}
                                    aria-label={`Select ${order.exchange} ${order.symbol}`}
                                    className="size-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                                  />
                                </td>
                                <td className="whitespace-nowrap px-4 py-3 font-bold text-slate-950">
                                  <div className="inline-flex items-center gap-1.5">
                                    {swingRow ? swingDetailsButton(order.id) : <StockDetailsButton
                                      stock={order.stock}
                                      savedFinal={savedRow}
                                      formulaConfig={formulaConfig}
                                      market={tradingViewMarket}
                                      technicalScan={order.technicalScan}
                                      detailsData={detailsData}
                                      historicalRows={historicalRows}
                                    />}
                                    <TradingViewSymbolLink
                                      symbol={savedRow?.research_listing?.split(":")[1] ?? order.symbol}
                                      market={tradingViewMarket}
                                      exchange={savedRow?.research_listing?.split(":")[0] ?? order.exchange}
                                      className="underline-offset-4 transition hover:text-blue-700 hover:underline"
                                    >
                                      {savedRow?.research_listing ?? stockIdentity(order.symbol, order.exchange)}
                                    </TradingViewSymbolLink>
                                    {savedRow?.research_listing && savedRow.research_listing!==savedRow.listing && <small>Order via {order.exchange}</small>}
                                    {aggregateLabel(history)}
                                  </div>
                                  {usPriceNote && <small className="block font-normal text-amber-800">{usPriceNote}</small>}
                                </td>
                                <td className="px-4 py-3"><ExitRiskCell state={exitCoverage} market={exitMarket} listing={stockIdentity(order.symbol, order.exchange)} identity={usBasket ? savedRow?.identity : savedRow?.isin} /></td>
                                {protection.tableCells(savedRow ?? { listing: stockIdentity(order.symbol, order.exchange) })}
                                {!swingRow && historyCells(history)}
                                {screenerCell(labels, stockIdentity(order.symbol, order.exchange))}
                                <td className="whitespace-nowrap px-4 py-3 font-semibold text-slate-800" data-sort-value={(savedRow ? savedRow.final : getZerodhaBasketScore(order)) ?? undefined}>
                                  {savedRow ? renderSavedScore(savedRow) : <ScoreMatrixButton workflowScale detail={order.detail} savedScore={scoreRevision?.saved.get(stockIdentity(order.symbol, order.exchange))} originalDenominator={scoreRevision?.originals.get(stockIdentity(order.symbol, order.exchange))} formulaConfig={formulaConfig} onOpenDetail={setSelectedMatrixDetail} />}
                                </td>
                                {basketScorecardCells(shownScorecards, savedRow)}
                                {swingRow ? <td className="whitespace-nowrap px-4 py-3">{swingRow.evidenceStatus ?? "—"}</td> : <td className="whitespace-nowrap px-4 py-3">
                                  <ConsensusBreakupButton stock={order.stock} action={getZerodhaBasketActionForPercent(order)} />
                                  {<details className="text-xs text-slate-600"><summary>Rationale coverage {indiaSource(order)?.modelPrices.filter(m => m.fields === 6).length ?? 0}/{order.stock.rows?.length ?? 0} jobs</summary>{indiaSource(order)?.modelPrices.map(m => <div key={m.job}>#{m.job} {m.provider} · {m.fields}/6 scored · model {formatBasketDisplayCurrency(m.price, basketCurrency)} · job {m.time}{m.excluded.length ? ` · excluded: ${m.excluded.join(", ")}` : ""}</div>)}{isZerodhaPreview && <div>Upstox ₹{order.price ?? "unavailable"} · last trade {order.draftContext?.asOf ?? "unavailable"}</div>}{isZerodhaPreview && divergent(order) && <button type="button" className="text-blue-700 underline" disabled={priceReviews.has(priceReviewKey(order))} onClick={() => setPriceReviews(previous => new Set([...previous, priceReviewKey(order)]))}>{priceReviews.has(priceReviewKey(order)) ? "Price difference reviewed" : "Acknowledge this price difference"}</button>}</details>}
                                </td>}
                                {!entryEnabled && <td className="whitespace-nowrap px-4 py-3 text-slate-700">{swingRow?.action ?? "—"}</td>}
                                <td className="px-4 py-3">
                                  <span className={cn(
                                    "rounded-full px-3 py-1 text-xs font-bold",
                                    !draftDirection(order.draftContext?.action) ? "bg-slate-100 text-slate-700" : order.side === "BUY" ? "bg-emerald-100 text-emerald-700" : "bg-red-100 text-red-700",
                                  )}>
                                    {draftDirection(order.draftContext?.action) ?? "—"}
                                  </span>
                                  {!churnEnabled && !swingRow && savedRow?.action && <span className="mt-1 block text-xs text-slate-600">Stage 4 signal: {savedRow.action}</span>}
                                </td>
                                {swingRow ? swingCells(swingRow) : displayCalculations.cells({ symbol: order.symbol, exchange: order.exchange, score: order.detail.calculatedScore, ...displayQuote(order.symbol, order.exchange) },
                                  entryReview ? entryCell(order.id, entryReview) : undefined, churnEnabled ? churnCells(churn.expanded, churnRows[stockIdentity(order.symbol, order.exchange)] && {...churnRows[stockIdentity(order.symbol, order.exchange)], decision: churnSizing.get(stockIdentity(order.symbol, order.exchange))?.action ?? (churnRows[stockIdentity(order.symbol, order.exchange)].decision === "Manual Review" ? "Manual Review" : churnRows[stockIdentity(order.symbol, order.exchange)].decision === "Watchlist" ? "Watchlist" : "Hold")}, churn.loading, guardedWeight(order.symbol, order.exchange, order.amount, draftDirection(order.draftContext?.action)), churnSizingReasons.get(stockIdentity(order.symbol, order.exchange)) ?? (churnRows[stockIdentity(order.symbol, order.exchange)] ? directionalBlockerReason(churnRows[stockIdentity(order.symbol, order.exchange)], rawGroupById.get(order.id)) : undefined)) : undefined,
                                  churnEnabled ? { units: order.units ?? 0, amount: order.amount ?? 0, side: draftDirection(order.draftContext?.action) } : undefined)}
                                <td className="whitespace-nowrap px-4 py-3 text-slate-700" data-sort-value={usBasket ? order.units : undefined}>
                                  {swingRow ? formatBasketQuantity(order.units) : <BasketDraftUnits fractional={usBasket} symbol={order.symbol} action={order.draftContext?.action ?? null} units={order.units} onChange={churnEnabled && !churnAllowed.has(stockIdentity(order.symbol, order.exchange)) || indiaEstimateOnly || usBasket && order.price === null ? undefined : units => setManualDraftUnits(current => ({ ...current, [order.id]: units }))}>{displayCalculations.units?.({ symbol: order.symbol, exchange: order.exchange, score: order.detail.calculatedScore, ...displayQuote(order.symbol, order.exchange) }, "Units action", order.units)}</BasketDraftUnits>}
                                  {isZerodhaPreview && order.units === 0 && order.baseUnits === 0 && order.draftContext?.sharesAlreadyAtTarget !== undefined && (
                                    <small className="mt-1 block whitespace-nowrap text-slate-600"
                                      title="Units is the final whole-share target minus shares held. The allocation weight can differ even when the share counts match.">
                                      {order.draftContext.sharesAlreadyAtTarget} held / {order.draftContext.sharesAlreadyAtTarget} target
                                    </small>
                                  )}
                                </td>
                                <td className="px-4 py-3" data-sort-value={usBasket ? order.percent : undefined}>
                                  {usBasket && order.price !== null && selectableIds.includes(order.id) ? <input
                                    type="number" min="0" max="100" step="any"
                                    aria-label={order.symbol + " order percentage"}
                                    className="w-20 rounded border px-1 py-1"
                                    value={Number(order.percent.toFixed(6))}
                                    onChange={event => {
                                      const percent = event.currentTarget.valueAsNumber;
                                      const base = order.side === "SELL" ? order.currentUnits : order.baseUnits;
                                      if (base != null && percent >= 0 && percent <= 100) {
                                        setManualDraftUnits(current => ({ ...current, [order.id]: base * percent / 100 }));
                                      }
                                    }} /> : <span>{hasDraftQuantity ? formatBasketPercent(order.percent) : "—"}</span>}
                                </td>
                                {providerPriceCell(order.symbol, order.exchange)}
                                <td className="whitespace-nowrap px-4 py-3 text-slate-700"
                                  title={estimatePrice?.source ?? (useIndiaDraftPrice ? "Exact-venue Upstox price used for the order estimate" : undefined)}>
                                  {formatBasketCurrency(useIndiaDraftPrice ? order.price ?? estimatePrice?.price ?? null : displayQuote(order.symbol, order.exchange).ltp, basketCurrency)}
                                  {estimatePrice && <time dateTime={estimatePrice.asOf} className="block text-xs text-slate-600">{estimatePrice.source} · {formatCompactQuoteTime(estimatePrice.asOf)}</time>}
                                </td>
                                <td className="whitespace-nowrap px-4 py-3 text-slate-700" title={hasDraftQuantity
                                  ? swingRow ? "Market draft. The saved price is a sizing reference." : `Market orders have no limit price; estimated value uses ${isZerodhaPreview ? "Upstox" : "US vendor"} LTP.`
                                  : undefined}>—</td>
                                <td className="whitespace-nowrap px-4 py-3 text-slate-700">{formatBasketCurrency(estimatePrice ? editableDraftAmount(order.units, estimatePrice.price) : order.amount, basketCurrency)}</td>
                                <td className="px-4 py-3">
                                  {hasDraftQuantity ? <span>Market</span> : "—"}
                                </td>
                                <td className="whitespace-nowrap px-4 py-3 text-xs font-semibold text-slate-600">
                                  {isSkipped ? (
                                    <span className="inline-flex rounded-full bg-orange-100 px-3 py-1 font-bold text-orange-800">Buy skipped/reduced</span>
                                  ) : isPlaced ? (
                                    <span className="inline-flex flex-col rounded-xl bg-emerald-100 px-3 py-1 font-bold text-emerald-800">
                                      <span>{submission?.executionMode === "direct_market" ? (order.side === "SELL" ? "Sell phase placed" : "Buy phase placed") : "Sent to protected LIMIT tray"}</span>
                                      {executionPrice !== null ? (
                                        <span className="text-[11px] font-black text-emerald-950">Avg. Price {formatBasketCurrency(executionPrice, basketCurrency)}</span>
                                      ) : null}
                                    </span>
                                  ) : isSubmitted ? (
                                    <span className="inline-flex rounded-full bg-amber-100 px-3 py-1 font-bold text-amber-800">Failed / check Kite</span>
                                  ) : (
                                    <span className="inline-block max-w-xs whitespace-normal">{swingRow ? swingRow.reason
                                      : nonTradePreviewStatus(group.action, order.units, order.draftContext?.action)
                                      ?? (rowDraftIssues(order).join(" ") || (isZerodhaPreview ? "Ready for broker validation" : "Estimate for manual review · not an execution quote"))}</span>
                                  )}
                                </td>
                              </tr>
                              {entryReview && entryDetailsRow(order.id, entryReview, selectableIds.includes(order.id))}
                              {buyHistoryTransactionRows(history, basketCurrency, labels, selectableIds.includes(order.id))}
                              {order.wholeShareReview && (
                                <tr data-basket-v2-executable={selectableIds.includes(order.id) ? "true" : undefined} className="bg-amber-50/40">
                                  <td colSpan={24} className="px-4 pb-4 pt-2">
                                    <WholeShareTrimChoice
                                      symbol={order.symbol}
                                      choice={order.wholeShareReview}
                                      locked={placing || isSubmitted || isPlaced}
                                      onChoose={choice => onWholeShareChoice?.(order.id, choice)}
                                    />
                                  </td>
                                </tr>
                              )}
                              </Fragment>
                              );
                            })}
                            {group.review.map(({ id, row, stock, action, units, amount, estimatePrice }) => {
                              const fullStock = allocationUniverse.find(item => stockIdentity(item.stock.symbol, item.stock.exchange) === row.listing)?.stock;
                              const swingRow = swingRows.get(row.listing);
                              const entryReview = entryEnabled ? calculateEntry(row.symbol, row.exchange, isZerodhaPreview ? draftDirection(action) : null) : null;
                              const history = stockHistory(row.symbol, row.exchange);
                              const labels = screenerLabels(row, Boolean(fullStock?.swingScanEntries?.length));
                              return <Fragment key={row.listing}>
                              <tr data-display-only={isZerodhaPreview && !swingRow ? undefined : "true"}>
                                <td className="px-4">
                                  <input type="checkbox" disabled checked={false}
                                    aria-label={isZerodhaPreview ? `Select ${row.exchange} ${row.symbol}` : row.listing + " review only"}
                                    readOnly
                                    className="size-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500" />
                                </td>
                                <td className="whitespace-nowrap px-4 py-3"><div className="inline-flex items-center">
                                  {swingRow ? swingDetailsButton(row.listing) : <StockDetailsButton stock={fullStock ?? {
                                    key: row.listing, symbol: row.symbol, exchange: row.exchange, rows: [], swingScanEntries: [],
                                    representative: {"Stock Symbol":row.symbol, "Stock Name":row.name, "Exchange Symbol":row.exchange},
                                  }} savedFinal={row} formulaConfig={formulaConfig} market={tradingViewMarket} technicalScan={null}
                                    detailsData={detailsData} historicalRows={historicalRows} />}
                                  <div>
                                    <TradingViewSymbolLink
                                      symbol={row.symbol}
                                      market={tradingViewMarket}
                                      exchange={row.exchange}
                                      className="font-bold underline-offset-4 hover:text-blue-700 hover:underline"
                                    >
                                      {row.research_listing ?? row.listing}
                                    </TradingViewSymbolLink>
                                    {aggregateLabel(history)}
                                    <small className="block"><TradingViewSymbolLink symbol={row.symbol} exchange={row.exchange} market={tradingViewMarket}>{row.name}</TradingViewSymbolLink></small>
                                  </div>
                                </div></td>
                                <td className="px-4 py-3"><ExitRiskCell state={exitCoverage} market={exitMarket} listing={row.listing} identity={usBasket ? row.identity : row.isin} /></td>
                                {protection.tableCells(row)}
                                {!swingRow && historyCells(history)}
                                {screenerCell(labels, row.listing)}
                                <td className="whitespace-nowrap px-4 py-3" data-sort-value={row.final ?? undefined}>{renderSavedScore(row)}</td>
                                {basketScorecardCells(shownScorecards, row)}
                                {swingRow ? <td className="whitespace-nowrap px-4 py-3">{swingRow.evidenceStatus ?? "—"}</td> : <td>—</td>}
                                {!entryEnabled && <td>{swingRow?.action ?? "—"}</td>}<td>{churnEnabled ? "—" : draftDirection(action) ?? "—"}</td>
                                {swingRow ? swingCells({...swingRow, draft: null}) : displayCalculations.cells(stock, entryReview ? entryCell(id, entryReview) : undefined,
                                  churnEnabled ? churnCells(churn.expanded, churnRows[row.listing] && {...churnRows[row.listing], decision: ["Manual Review", "Watchlist"].includes(churnRows[row.listing].decision) ? churnRows[row.listing].decision : "Hold"}, churn.loading, guardedWeight(row.symbol, row.exchange, 0, null), churnSizingReasons.get(row.listing) ?? (churnRows[row.listing] ? directionalBlockerReason(churnRows[row.listing], displayCalculations.metrics(stock).comparison.action) : undefined) ?? (["Buy New", "Add more", "Sell All", "Trim"].includes(churnRows[row.listing]?.decision ?? "") ? "No executable draft for this listing." : undefined)) : undefined,
                                  churnEnabled ? { units: 0, amount: 0, side: null } : undefined)}
                                <td className="whitespace-nowrap px-4 py-3 text-slate-700">
                                  {isZerodhaPreview && !swingRow ? (
                                    <BasketDraftUnits symbol={row.symbol} action={action} units={units}
                                      onChange={churnEnabled && !churnAllowed.has(id) ? undefined : value => setManualDraftUnits(current => ({ ...current, [row.listing]: value }))}>
                                      {displayCalculations.units(stock, "Units action", units)}
                                    </BasketDraftUnits>
                                  ) : "—"}
                                </td>
                                <td>—</td>{providerPriceCell(row.symbol, row.exchange)}
                                <td className="whitespace-nowrap px-4 py-3">{useIndiaDraftPrice ? formatBasketCurrency(estimatePrice, basketCurrency) : "—"}</td><td>—</td>
                                <td className="whitespace-nowrap px-4 py-3">{isZerodhaPreview && !swingRow ? formatBasketCurrency(amount, basketCurrency) : "—"}</td>
                                <td className="px-4 py-3">{isZerodhaPreview && !swingRow && (units ?? 0) > 0 ? "Market" : "—"}</td>
                                <td className="px-4 text-xs">{row.sizing_reason === "Hold" ? "Review only" : row.sizing_reason ?? "Review only"}</td>
                              </tr>
                              {entryReview && entryDetailsRow(id, entryReview)}
                              {buyHistoryTransactionRows(history, basketCurrency, labels)}
                              </Fragment>;
                            })}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </SortableDataTable>
                  </BasketColumnTable>
              </div>
            </>
          ) : (
            <>
              <ExitRiskBanner state={exitCoverage} market={exitMarket} />
              {error ? (
                <div className="rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
                  {error}
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50 px-4 py-12 text-center text-sm text-slate-500">
                  No Sell All, Trim, Add more, or Buy New {basketBrokerLabel} actionables are available yet.
                </div>
              )}
              {detailsData.analysisOnly && <ZerodhaAnalysisOnlyOrderPreview {...detailsData.analysisOnly} />}
            </>
          )}
        </div>

        <div className="basket-v2-footer sticky bottom-0 z-10 flex shrink-0 items-end gap-3 border-t border-slate-200 bg-white p-4 sm:p-5">
          {!isZerodhaPreview ? <div className="min-w-0 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
            Review selected US stock quantities and USD amounts before confirming the final basket.
          </div> : null}
          <span role="status" className="shrink-0 text-sm font-semibold">{selectedCount} {churn.previewActive?"preview candidates":"selected"}</span>
          {cashShortfall > 0 && onDefaultSelection && <button type="button" className="shrink-0 text-sm font-semibold text-indigo-700 underline" disabled={placing} onClick={() => {
            selectionEdited.current = true;
            onDefaultSelection(new Set(fundSelection(selectedOrders)));
          }}>Fit buys to cash minimum</button>}
          {selectionIsOnlyBlocker
            ? <span id={orderBlockersId} className="text-sm text-slate-600">{orderBlockers[0]}</span>
            : reviewBlockers.length ? <details id={orderBlockersId} className="min-w-0 flex-1 text-sm text-amber-800"><summary>{usBasket ? "Why basket review is unavailable" : "Why Place Order is unavailable"}</summary><ul tabIndex={0} aria-label="Blocking order checks" className="mt-2 max-h-40 overflow-y-auto">{reviewBlockers.map((reason, index) => <li key={`${index}:${reason}`} className="grid grid-cols-[minmax(0,1fr)_minmax(5rem,1fr)] gap-3 py-1"><span>{reason}</span><strong>{issuesByReason.has(reason) ? issuesByReason.get(reason)!.size === selectedCount ? "All" : Array.from(issuesByReason.get(reason)!).join(", ") : selectedCount ? "All" : "—"}</strong></li>)}</ul></details> : null}
          {!usBasket && !savedSwingRun && freezeApproved}
          {renderPlaceOrderButton("ml-auto self-end justify-center")}
        </div>

        <ScoreMatrixModal
          detail={selectedMatrixDetail}
          formulaConfig={formulaConfig}
          onFormulaConfigChange={onFormulaConfigChange}
          onClose={() => setSelectedMatrixDetail(null)}
        />
        </div>
      </div>
    </div>
    {open && usOrderReview && <BasketModalLayer title={usReviewTitle} eyebrow="IndMoney US" onClose={() => setUsOrderReview(false)}
      footer={<>
        <button type="button" className="rounded border px-4 py-2" onClick={() => setUsOrderReview(false)}>Back to basket</button>
        {freezeApproved}
        <button type="button" className="rounded border px-4 py-2" disabled={orderBlockers.length > 0} onClick={async () => {
          const lines = selectedOrders.map(order => [stockIdentity(order.symbol, order.exchange), order.side, order.units, order.amount?.toFixed(2), order.orderKind].join("\t"));
          try {
            await navigator.clipboard.writeText(["Stock\tSide\tUnits\tEstimated USD\tOrder Type", ...lines].join("\n"));
            setUsCopyStatus("Selected orders copied.");
          } catch {
            setUsCopyStatus("Could not copy orders. Use the order details shown above.");
          }
        }}>Copy selected orders</button>
        <a className="rounded bg-blue-600 px-4 py-2 font-semibold text-white" href="https://www.indmoney.com/" target="_blank" rel="noopener noreferrer">Open INDmoney</a>
      </>}>
      <dl className="mb-3 grid grid-cols-2 gap-3 text-sm">
        <div><dt>Buy Basket estimate</dt><dd className="font-semibold">{formatBasketCurrency(selectedBuyAmount, "USD")}</dd></div>
        <div><dt>Sell Basket estimate</dt><dd className="font-semibold">{formatBasketCurrency(selectedSellAmount, "USD")}</dd></div>
        <div><dt>Projected cash</dt><dd className="font-semibold">{formatBasketCurrency(selectedCashPaise === null ? null : selectedCashPaise / 100, "USD")}</dd></div>
        <div><dt>Minimum cash</dt><dd className="font-semibold">{formatBasketCurrency(portfolioAssets.totalAssets === null ? null : portfolioAssets.totalAssets * displayCalculations.parameters.cash / 100, "USD")}</dd></div>
      </dl>
      {orderBlockers.length > 0 && <ul className="mb-3 list-disc space-y-1 pl-5 text-sm text-amber-800" aria-label="Order copy requirements">
        {orderBlockers.map(reason => <li key={reason}>{reason}</li>)}
      </ul>}
      {orderBlockers.length === 0 && <p className="mb-3 text-sm">Check the latest prices and quantities in IndMoney before entering orders.</p>}
      <SortableDataTable className="w-full border-collapse text-left text-sm">
        <thead><tr>{["Stock", "Stage 4 action", "Basket side", "Units", "Estimate price (USD)", "Estimated Amount (USD)", "Price source", "Order Type", "Entry"].map(label => <th key={label} className="p-2">{label}</th>)}</tr></thead>
        <tbody>{selectedOrders.map(order => {
          const quote = usQuote(order.symbol, order.exchange);
          const source = quote ? quote.price_kind ? "IEX bid/ask midpoint" : "IEX last trade" : "Saved portfolio values";
          const asOf = quote?.as_of ?? detailsData.portfolioSnapshot?.captured_at;
          const review = entryReviews.get(order.id);
          return <tr key={order.id} className="border-t">
            <td className="p-2">{stockIdentity(order.symbol, order.exchange)}</td>
            <td>{finalRows?.get(stockIdentity(order.symbol, order.exchange))?.action ?? "—"}</td><td>{order.side}</td>
            <td>{order.units === null ? "—" : String(order.units)}</td><td>{formatBasketUsdQuote(order.price)}</td>
            <td>{formatBasketCurrency(order.amount, "USD")}</td>
            <td>{source}{quote?.stale ? " (last known)" : ""}{asOf && <time className="block text-xs text-slate-500" dateTime={asOf}>{formatCompactQuoteTime(asOf)}</time>}</td>
            <td>{order.price === null ? "—" : order.orderKind}</td>
            <td className="p-2">{review ? <BasketEntrySummary review={review} currency={basketCurrency} /> : "—"}</td>
          </tr>;
        })}</tbody>
      </SortableDataTable>
      {usCopyStatus && <p role="status" className="mt-3 text-sm">{usCopyStatus}</p>}
    </BasketModalLayer>}
    {swingParametersOpen && <BasketModalLayer title="Portfolio Parameters" eyebrow="Swing Playbooks / saved run" onClose={() => setSwingParametersOpen(false)}
      footer={<Button type="button" variant="outline" onClick={() => setSwingParametersOpen(false)}>Done</Button>} footerNote="Settings saved with this Swing run">
      <dl className="grid grid-cols-2 gap-2 text-sm">{swingLimitValues.map(([label, value]) => <Fragment key={label}><dt>{label}</dt><dd>{value}</dd></Fragment>)}</dl>
      <p className="mt-3 text-sm">{savedSwingRun?.snapshotAt ? `Portfolio snapshot ${formatTimestamp(savedSwingRun.snapshotAt)}` : "Portfolio snapshot unavailable"}</p>
    </BasketModalLayer>}
    {swingScoreRow && <BasketModalLayer title={swingScoreRow.listing} eyebrow="Swing Playbooks / saved row" onClose={() => setScoreListing(null)}
      footer={<Button type="button" variant="outline" onClick={() => setScoreListing(null)}>Done</Button>} footerNote="Decision saved with this Swing run">
      <p className="mb-3 font-semibold">{swingScoreRow.name}</p>
      <dl className="grid grid-cols-2 gap-2 text-sm">
        {([
          ["Playbook", swingScoreRow.playbook], ["Rank", swingScoreRow.rank], ["Final score /100", swingScoreRow.score],
          ["Setup /100", swingScoreRow.setup], ["Entry /100", swingScoreRow.entryQuality], ["Business quality /100", swingScoreRow.quality],
          ["Status", swingScoreRow.status], ["Evidence review", swingScoreRow.evidenceStatus], ["Action", swingScoreRow.action],
          ["Saved price", swingCash(swingScoreRow.draft?.price ?? swingScoreRow.price)], ["Price source", swingScoreRow.quoteSource],
          ["Price as of", swingScoreRow.quoteAt ? formatTimestamp(swingScoreRow.quoteAt) : null],
          ["Stop", swingCash(swingScoreRow.stop)], ["Trade risk", swingCash(swingScoreRow.risk)],
          ["Saved draft units", orders.find(order => order.id === swingScoreRow.listing)?.units], ["Decision reason", swingScoreRow.reason],
        ] as const).map(([label, value]) => <Fragment key={label}><dt className="font-medium">{label}</dt><dd>{value ?? "—"}</dd></Fragment>)}
      </dl>
    </BasketModalLayer>}
    {scoreRow && !savedSwingRun && <WeightDialog key={scoreRow.listing+":"+Boolean(weightBoard)} row={scoreRow} weights={scoreRevision?.weights} board={weightBoard} onCancel={()=>setScoreListing(null)}
      onSave={weightBoard && refreshWeights && scoreRevision?.finalId ? async (weights,version)=>{
        const receipt=await refreshWeights(weights,version);
        setManualDraftUnits({});setPriceReviews(new Set());return receipt;
      } : undefined}
      basketState={{finalId:scoreRevision?.finalId,ready:displayCalculations.historyReady,error:displayCalculations.historyIssue}} retryBasket={displayCalculations.retry}/>}
    {displayCalculations.renderPopup(netPurchases, selectedFees)}
    {protection.popup}
    {unitsDetailOrder ? <BasketUnitsPopup row={unitsDetailOrder} broker={basketBrokerLabel} onClose={() => setUnitsDetailId(null)} /> : null}
    {renameColumn ? <BasketColumnRename key={renameColumn} id={renameColumn} name={columnNames[renameColumn] ?? renameColumn} onSave={name => columnPreferences?.rename?.(renameColumn, name)} onClose={() => setRenameColumn(null)} /> : null}
    {columnMenu ? <BasketColumnPicker covered={Boolean(renameColumn)} labels={columnMenu} hidden={hiddenColumns} order={columnPreferences?.order} names={columnNames} onReorder={columnPreferences?.reorder} onRequestRename={setRenameColumn} onToggle={label => columnPreferences ? columnPreferences.toggle(label) : setHiddenColumns(current => current.includes(label) ? current.filter(value => value !== label) : [...current, label])} onClose={() => setColumnMenu(null)} /> : null}
    </>
  );
}


function summarizeInputError(error: string) {
  const normalized = error.replace(/\s+/g, " ").trim();
  const partialMatch = normalized.match(
    /returned partial rebalance table \(missing (\d+) current portfolio holding row\(s\)/i,
  );
  if (partialMatch) {
    return `Partial rebalance table: missing ${partialMatch[1]} holding row${
      partialMatch[1] === "1" ? "" : "s"
    }.`;
  }

  const malformedMatch = normalized.match(/returned (malformed table output \([^)]*\))/i);
  if (malformedMatch) return malformedMatch[1];

  const firstSentence = normalized.match(/^(.{1,140}?[.!?])(?:\s|$)/)?.[1];
  if (firstSentence) return firstSentence;
  return normalized.length > 140 ? `${normalized.slice(0, 137)}…` : normalized;
}

function InputErrorPreview({ error }: { error: string | null }) {
  if (!error) return <span className="text-slate-400">—</span>;

  const summary = summarizeInputError(error);
  if (summary === error) {
    return <span className="text-red-700">{summary}</span>;
  }

  return (
    <details className="group max-w-xs text-red-700">
      <summary className="cursor-pointer list-none text-xs font-semibold leading-5 underline decoration-red-300 underline-offset-2 hover:text-red-800 focus:outline-none focus:ring-2 focus:ring-red-300">
        {summary} <span className="font-bold text-red-500">Details</span>
      </summary>
      <div className="mt-2 max-h-36 overflow-auto whitespace-pre-wrap rounded-lg border border-red-100 bg-red-50 p-2 text-xs leading-5 text-red-700">
        {error}
      </div>
    </details>
  );
}


function InputSelectionDialog({
  open,
  stage,
  candidates,
  selectedIds,
  usdInrRate,
  loading,
  error,
  onToggle,
  onToggleAll,
  onResetDefaults,
  onClose,
}: {
  open: boolean;
  stage: InputSelectionStage | null;
  candidates: InputSelectionCandidate[];
  selectedIds: Set<string>;
  usdInrRate: number;
  loading: boolean;
  error: string | null;
  onToggle: (id: string) => void;
  onToggleAll: () => void;
  onResetDefaults: () => void;
  onClose: () => void;
}) {
  const titleId = useId();
  const selectAllRef = useRef<HTMLInputElement | null>(null);
  const [expandedRunKeys, setExpandedRunKeys] = useState<Set<string>>(() => new Set());
  const allSelected =
    candidates.length > 0 &&
    candidates.every((candidate) => selectedIds.has(candidate.id));
  const someSelected = candidates.some((candidate) =>
    selectedIds.has(candidate.id),
  );
  const selectedCount = candidates.filter((candidate) =>
    selectedIds.has(candidate.id),
  ).length;

  const runGroups = useMemo(() => {
    const groups = new Map<
      string,
      {
        key: string;
        runId: number | null;
        title: string;
        timestamp: string | null;
        market?: SwingTradeMarket;
        candidates: InputSelectionCandidate[];
      }
    >();

    candidates.forEach((candidate) => {
      const key = candidate.run ? `run:${candidate.run.id}` : candidate.id;
      const existing = groups.get(key);
      if (existing) {
        existing.candidates.push(candidate);
        existing.market = existing.market ?? candidate.market;
        if (
          candidate.timestamp &&
          (!existing.timestamp || parseTimestampMs(candidate.timestamp) > parseTimestampMs(existing.timestamp))
        ) {
          existing.timestamp = candidate.timestamp;
        }
        return;
      }

      groups.set(key, {
        key,
        runId: candidate.run?.id ?? null,
        title: candidate.run ? getAutoRebalanceRunDisplayLabel(candidate.run) : candidate.jobNo,
        timestamp: candidate.timestamp,
        market: candidate.market,
        candidates: [candidate],
      });
    });

    return Array.from(groups.values()).sort((left, right) => {
      const leftIsUpcoming = left.candidates.some((candidate) => candidate.source === "next");
      const rightIsUpcoming = right.candidates.some((candidate) => candidate.source === "next");
      if (leftIsUpcoming !== rightIsUpcoming) return leftIsUpcoming ? -1 : 1;
      return parseTimestampMs(right.timestamp) - parseTimestampMs(left.timestamp);
    });
  }, [candidates]);

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someSelected && !allSelected;
    }
  }, [allSelected, someSelected]);

  if (!open || !stage) return null;

  const titleByStage: Record<InputSelectionStage, string> = {
    threats: `Select ${getStageTileLabel("threats")} inputs`,
    swing: `Select ${getStageTileLabel("swing")} inputs`,
    rebalance: `Select ${getStageTileLabel("rebalance")} inputs`,
    technical: `Select ${getStageTileLabel("technical")} inputs`,
    actionables: `Select ${getStageTileLabel("actionables")} inputs`,
  };
  const rationaleByStage: Record<InputSelectionStage, string> = {
    threats:
      threatInputRationale(candidates, selectedIds, loading, error),
    swing:
      "Swing Scan discovers contenders using the selected market and swing prompt. The next stage assesses threats across holdings and contenders.",
    rebalance:
      "Default: only the upcoming Swing output from this workflow. Saved Swing jobs are included only when you explicitly select them. Opening this picker never changes your choices. Latest saved stage outputs are shown with their timestamps, including scans from before the latest market close.",
    technical:
      "Default: only the upcoming Rebalance output from this workflow. Select saved Rebalance jobs explicitly if needed; no latest-run fallback is added.",
    actionables:
      "Final Actionables freezes the Technical output generated in this workflow and its exact Rebalance inputs. Run Technical and Final Actionables together; saved historical outputs are not substituted.",
  };

  const toggleRunGroup = (groupCandidates: InputSelectionCandidate[]) => {
    const groupAllSelected = groupCandidates.every((candidate) => selectedIds.has(candidate.id));
    groupCandidates.forEach((candidate) => {
      if (groupAllSelected ? selectedIds.has(candidate.id) : !selectedIds.has(candidate.id)) {
        onToggle(candidate.id);
      }
    });
  };

  return (
    <ModelPickerDialogFrame enabled title={titleByStage[stage]} titleId={titleId} onClose={onClose}
      overlayClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4 backdrop-blur-sm"
      panelClassName={cn("flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-[28px] shadow-2xl", stage === "threats" ? "border border-slate-300 bg-[#f5f4fc]" : "bg-white")}>
        <div className="flex shrink-0 items-start justify-between gap-3 px-4 pb-3 pt-4 sm:px-6 sm:pb-4 sm:pt-6">
          <div>
            <h3 id={titleId} className="text-xl font-extrabold sm:text-2xl tracking-tight text-slate-950">
              {titleByStage[stage]}
            </h3>
            <p className="mt-2 text-sm text-slate-500 sm:text-base">
              Choose which previous-stage outputs should be included in the next
              prompt.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-full p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Close input selection"
          >
            <X className="size-5" />
          </button>
        </div>
        <div className="mx-4 mb-3 flex shrink-0 flex-wrap sm:mx-6 sm:mb-4 items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900 sm:px-4 sm:py-3">
          {stage === "threats" ? <InputEvidenceSummary candidates={candidates} selectedIds={selectedIds} loading={loading} error={error} /> : <span>{selectedCount} output{selectedCount === 1 ? "" : "s"} selected.</span>}
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-2 text-xs font-extrabold uppercase tracking-[0.18em] text-blue-950">
              <input
                ref={selectAllRef}
                type="checkbox"
                checked={allSelected}
                onChange={onToggleAll}
                aria-label="Select or deselect all inputs"
              />
              Select all
            </label>
            <button
              type="button"
              onClick={onResetDefaults}
              className="rounded-full border border-slate-300 bg-white px-5 py-2 text-xs font-extrabold uppercase tracking-[0.18em] text-slate-900 shadow-sm hover:bg-slate-50"
            >
              Reset defaults
            </button>
          </div>
        </div>
        <div className="mx-4 min-h-0 flex-1 overflow-auto rounded-2xl border border-slate-200 bg-slate-50/60 p-2 sm:mx-6 sm:p-3">
          <div className="mb-3 max-w-3xl rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm leading-5 sm:px-4 sm:py-3 sm:leading-6 text-amber-900">
            <span className="font-extrabold">Input selection rationale:</span>{" "}
            {rationaleByStage[stage]}
          </div>
          {stage === "threats" ? <InputEvidenceRows candidates={candidates} selectedIds={selectedIds} loading={loading} error={error} onToggle={onToggle} formatTimestamp={formatTimestamp} formatCost={(value) => formatUsdAsVerifiedInr(value, usdInrRate)} /> : loading ? (
            <div className="flex items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-white p-8 text-sm text-slate-500">
              <Loader2 className="size-4 animate-spin" /> Loading eligible
              outputs…
            </div>
          ) : candidates.length === 0 ? (
            <div className="rounded-2xl border border-slate-200 bg-white p-8 text-sm text-slate-500">
              No eligible outputs are available yet.
            </div>
          ) : (
            <div className="space-y-3">
              {runGroups.map((group) => {
                const groupSelectedCount = group.candidates.filter((candidate) => selectedIds.has(candidate.id)).length;
                const groupAllSelected = groupSelectedCount === group.candidates.length;
                const expanded = expandedRunKeys.has(group.key);
                const statusSummary = Array.from(new Set(group.candidates.map((candidate) => candidate.status || "unknown"))).join(", ");
                const totalCostUsd = group.candidates.reduce(
                  (total, candidate) => total + (typeof candidate.costUsd === "number" ? candidate.costUsd : 0),
                  0,
                );

                return (
                  <div key={group.key} className="rounded-2xl border border-slate-200 bg-white shadow-sm">
                    <div className="flex flex-wrap items-center gap-3 px-4 py-3">
                      <input
                        type="checkbox"
                        checked={groupAllSelected}
                        onChange={() => toggleRunGroup(group.candidates)}
                        aria-label={`Select all LLM jobs in ${group.title}`}
                      />
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedRunKeys((current) => {
                            const next = new Set(current);
                            if (next.has(group.key)) next.delete(group.key);
                            else next.add(group.key);
                            return next;
                          })
                        }
                        className="flex items-center gap-2 rounded-full px-2 py-1 text-left font-extrabold text-slate-950 hover:bg-slate-100"
                        aria-expanded={expanded}
                        aria-label={`${expanded ? "Collapse" : "Expand"} ${group.title} LLM job details`}
                      >
                        {expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                      </button>
                      {group.runId ? (
                        <Link
                          href={URLs.routes.console.runDetail(group.runId)}
                          className="font-extrabold text-slate-950 underline-offset-4 hover:text-blue-700 hover:underline"
                        >
                          {group.title}
                        </Link>
                      ) : (
                        <span className="font-extrabold text-slate-950">{group.title}</span>
                      )}
                      <span
                        className={cn(
                          "rounded-full border px-3 py-1 text-xs font-extrabold uppercase tracking-[0.14em]",
                          getInputMarketBadgeClass(group.market),
                        )}
                        title={`Scan market: ${getInputMarketLabel(group.market)}`}
                      >
                        {getInputMarketLabel(group.market)}
                      </span>
                      <span className="rounded-full bg-blue-50 px-3 py-1 text-xs font-bold text-blue-800">
                        {groupSelectedCount}/{group.candidates.length} LLM job{group.candidates.length === 1 ? "" : "s"} selected
                      </span>
                      <span className="text-sm text-slate-500">
                        {group.timestamp ? formatTimestamp(group.timestamp) : "Reserved for next output"}
                      </span>
                      <span className="text-sm capitalize text-slate-500">{statusSummary}</span>
                      <span className="ml-auto text-sm font-semibold text-slate-600">
                        {totalCostUsd > 0 ? formatUsdAsVerifiedInr(totalCostUsd, usdInrRate) : "Cost n/a"}
                      </span>
                    </div>
                    {expanded ? (
                      <div className="border-t border-slate-100 px-4 pb-4 pt-2">
                        <SortableDataTable className="w-full min-w-[760px] text-left text-sm">
                          <thead className="text-xs font-extrabold uppercase tracking-wide text-slate-500">
                            <tr>
                              <th className="w-10 py-2 pr-3">Select</th>
                              <th className="px-3 py-2">Job</th>
                              <th className="px-3 py-2">Timestamp</th>
                              <th className="px-3 py-2">Status</th>
                              <th className="px-3 py-2">Market</th>
                              <th className="px-3 py-2">LLM / Source</th>
                              <th className="px-3 py-2">Cost (INR)</th>
                              <th className="px-3 py-2">Error</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {group.candidates.map((candidate) => (
                              <tr key={candidate.id} className={candidate.source === "next" ? "bg-blue-50/60" : "bg-white"}>
                                <td className="py-3 pr-3 align-top">
                                  <input
                                    type="checkbox"
                                    checked={selectedIds.has(candidate.id)}
                                    onChange={() => onToggle(candidate.id)}
                                    aria-label={`Select ${candidate.label}`}
                                  />
                                </td>
                                <td className="px-3 py-3 align-top font-semibold text-slate-900">{candidate.jobNo}</td>
                                <td className="px-3 py-3 align-top text-slate-600">
                                  {candidate.timestamp ? formatTimestamp(candidate.timestamp) : "Reserved for next output"}
                                </td>
                                <td className="px-3 py-3 align-top">
                                  <span className={cn("rounded-full px-2 py-1 text-xs font-semibold capitalize ring-1", getInputStatusBadgeClass(candidate.status))}>
                                    {candidate.status}
                                  </span>
                                </td>
                                <td className="px-3 py-3 align-top">
                                  <span className={cn("rounded-full border px-2 py-1 text-xs font-bold", getInputMarketBadgeClass(candidate.market))}>
                                    {getInputMarketLabel(candidate.market)}
                                  </span>
                                </td>
                                <td className="px-3 py-3 align-top text-slate-700">{candidate.label}</td>
                                <td className="px-3 py-3 align-top text-slate-600">
                                  {typeof candidate.costUsd === "number"
                                    ? formatUsdAsVerifiedInr(candidate.costUsd, usdInrRate)
                                    : "n/a"}
                                </td>
                                <td className="max-w-xs px-3 py-3 align-top text-xs"><InputErrorPreview error={candidate.error} /></td>
                              </tr>
                            ))}
                          </tbody>
                        </SortableDataTable>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </div>
        <div className="flex shrink-0 justify-end px-4 py-3 sm:px-6 sm:py-5">
          <Button
            type="button"
            onClick={onClose}
            className="rounded-full bg-slate-950 px-7 font-extrabold uppercase tracking-[0.18em] text-white hover:bg-slate-800"
          >
            Done
          </Button>
        </div>
    </ModelPickerDialogFrame>
  );
}

function AutoRebalanceCostHistoryDialog({
  open,
  portfolio,
  groups,
  loading,
  limited,
  error,
  onRetry,
  usdInrRate,
  onClose,
}: {
  open: boolean;
  portfolio: WorkflowPortfolio | null;
  groups: AutoRebalanceScanGroup[];
  loading: boolean;
  limited: boolean;
  error: string | null;
  onRetry: () => void;
  usdInrRate: number;
  selectedGroup: AutoRebalanceScanGroup | null;
  onSelectGroup: (group: AutoRebalanceScanGroup) => void;
  onClose: () => void;
  onCloseBreakdown: () => void;
}) {
  const reviewDialog = useReviewDialog<HTMLDivElement>(open, onClose);
  const [collapsedRunIds, setCollapsedRunIds] = useState<Set<string>>(() => new Set());
  const [collapsedStageKeys, setCollapsedStageKeys] = useState<Set<string>>(() => new Set());

  if (!open || !portfolio) return null;
  const title = portfolio === "zerodha" ? "Zerodha scan cost history" : "INDmoney US scan cost history";
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 p-4 backdrop-blur-sm" onClick={onClose}>
      <div {...reviewDialog} role="dialog" aria-modal="true" aria-label={title} className="flex h-full w-full max-w-4xl flex-col overflow-hidden rounded-3xl bg-white shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 p-5">
          <div>
            <p className="text-[11px] font-bold uppercase tracking-[0.2em] text-blue-600">
              Auto-rebalance history
            </p>
            <h3 className="mt-1 text-lg font-extrabold text-slate-950">{title}</h3>
            <p className="mt-1 text-sm text-slate-500">
              Each Run button press is tracked as an independent India or IndMoney US run.
              Each run section is split by stage, and each stage can list one or many LLM/source rows.
            </p>
            <Link href={URLs.routes.console.autoRebalanceRuns(portfolio)} className="mt-2 inline-block text-sm font-semibold text-blue-700 hover:underline">
              Browse saved workflow runs
            </Link>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-full p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Close auto-rebalance cost history"
          >
            <X className="size-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5">
          {!loading && !error && limited ? (
            <p role="status" className="mb-4 rounded-xl bg-amber-50 p-3 text-sm text-amber-900">
              Showing recent saved receipts. Subtotals reflect the rows shown. Browse saved workflow runs for earlier records.
            </p>
          ) : null}
          {loading ? (
            <div role="status" className="flex items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-slate-50 py-12 text-sm text-slate-500">
              <Loader2 className="size-4 animate-spin" /> Loading runs…
            </div>
          ) : error ? (
            <div className="space-y-3 rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
              <p role="alert">{error}</p>
              <Button type="button" variant="outline" aria-label="Retry cost history" onClick={onRetry}>Retry</Button>
            </div>
          ) : groups.length === 0 ? (
            <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-500">
              {limited ? "No matching receipts were found in the loaded history." : "No previous runs were found for this portfolio yet."}
            </div>
          ) : (
            <div className="space-y-4">
              {groups.map((group) => {
                const runCollapsed = collapsedRunIds.has(group.id);

                return (
                  <section key={group.id} className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
                    <div className="flex flex-col gap-3 border-b border-slate-200 bg-slate-50/70 p-4 sm:flex-row sm:items-start sm:justify-between">
                      <div className="flex items-start gap-3">
                        <button
                          type="button"
                          onClick={() => {
                            setCollapsedRunIds((current) => {
                              const next = new Set(current);
                              if (next.has(group.id)) next.delete(group.id);
                              else next.add(group.id);
                              return next;
                            });
                          }}
                          className="mt-0.5 rounded-full p-1 text-slate-500 hover:bg-white hover:text-blue-700"
                          aria-expanded={!runCollapsed}
                          aria-label={`${runCollapsed ? "Expand" : "Collapse"} ${group.label}`}
                        >
                          {runCollapsed ? <ChevronRight className="size-4" /> : <ChevronDown className="size-4" />}
                        </button>
                        <div>
                          <h4 className="text-sm font-extrabold text-slate-950">
                            {group.label} · {formatTimestamp(group.timestamp)}
                          </h4>
                          <p className="mt-1 text-xs text-slate-500">
                            {group.items.length} cost item{group.items.length === 1 ? "" : "s"} · {group.items.reduce((total, item) => total + item.llmCount, 0)} LLM job{group.items.reduce((total, item) => total + item.llmCount, 0) === 1 ? "" : "s"}
                          </p>
                        </div>
                      </div>
                      <div className="text-left sm:text-right">
                        <p className="text-base font-extrabold text-emerald-700">
                          {formatRebalanceCost(sumRebalanceCosts(group.items, usdInrRate))}
                        </p>
                        <p className="mt-1 text-[11px] font-bold uppercase tracking-[0.14em] text-slate-400">
                          {limited ? "Recorded subtotal" : "Recorded cost"}
                        </p>
                      </div>
                    </div>

                    {!runCollapsed ? (
                      <div className="overflow-x-auto">
                        <SortableDataTable className="min-w-full divide-y divide-slate-200 text-sm">
                          <thead className="bg-white text-left text-[11px] font-bold uppercase tracking-[0.14em] text-slate-500">
                            <tr>
                              <th className="px-4 py-3">Job No</th>
                              <th className="px-4 py-3">Stage/Scan</th>
                              <th className="px-4 py-3">LLM / Source</th>
                              <th className="px-4 py-3">Timestamp</th>
                              <th className="px-4 py-3 text-right">Cost</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 bg-white">
                            {groupAutoRebalanceItemsByStage(group.items).map((section) => {
                              const sectionKey = `${group.id}:${section.stage}`;
                              const sectionCollapsed = collapsedStageKeys.has(sectionKey);
                              const showSectionCost =
                                section.stage === "swing" || section.stage === "rebalance" || section.stage === "pairwise";

                              return (
                                <Fragment key={sectionKey}>
                                  <tr className="bg-blue-50/70">
                                    <td colSpan={5} className="px-4 py-2 text-[11px] font-extrabold uppercase tracking-[0.18em] text-blue-700">
                                      <span className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                                        <button
                                          type="button"
                                          onClick={() => {
                                            setCollapsedStageKeys((current) => {
                                              const next = new Set(current);
                                              if (next.has(sectionKey)) next.delete(sectionKey);
                                              else next.add(sectionKey);
                                              return next;
                                            });
                                          }}
                                          className="flex items-center gap-2 text-left hover:text-blue-900"
                                          aria-expanded={!sectionCollapsed}
                                          aria-label={`${sectionCollapsed ? "Expand" : "Collapse"} ${formatAutoRebalanceStageLabel(section.stage)} rows`}
                                        >
                                          {sectionCollapsed ? <ChevronRight className="size-4" /> : <ChevronDown className="size-4" />}
                                          <span>{formatAutoRebalanceStageLabel(section.stage)}</span>
                                        </button>
                                        {showSectionCost ? (
                                          <span className="text-emerald-700">
                                            Cumulative cost:{" "}
                                            {formatRebalanceCost(sumRebalanceCosts(section.items, usdInrRate))}
                                          </span>
                                        ) : null}
                                      </span>
                                    </td>
                                  </tr>
                                  {!sectionCollapsed
                                    ? section.items.map((item) => {
                                        const runHref = getAutoRebalanceItemRunHref(item);
                                        const llmHref = getAutoRebalanceItemLlmHref(item);
                                        return (
                                          <tr key={item.id} className="align-top">
                                            <td className="whitespace-nowrap px-4 py-3 font-semibold text-slate-700">
                                              <AutoRebalanceCostLink href={runHref}>
                                                {getAutoRebalanceItemJobNumber(item)}
                                              </AutoRebalanceCostLink>
                                            </td>
                                            <td className="px-4 py-3">
                                              <AutoRebalanceCostLink href={runHref} className="font-bold text-slate-950">
                                                {formatAutoRebalanceStageLabel(item.stage)}
                                              </AutoRebalanceCostLink>
                                              <p className="mt-1 text-xs capitalize text-slate-500">{item.status || "unknown"}</p>
                                            </td>
                                            <td className="min-w-56 px-4 py-3">
                                              <AutoRebalanceCostLink href={llmHref} className="font-semibold text-blue-700">
                                                {item.provider}/{item.model}
                                              </AutoRebalanceCostLink>
                                              <p className="mt-1 text-xs text-slate-500">
                                                {item.runId ? (item.jobId ? `Output section for job #${item.jobId}` : "Run-level source") : "Standalone source job"}
                                              </p>
                                            </td>
                                            <td className="whitespace-nowrap px-4 py-3 text-slate-600">{formatTimestamp(item.timestamp)}</td>
                                            <td className="whitespace-nowrap px-4 py-3 text-right font-extrabold text-emerald-700">
                                              {formatInrCostFromUsd(item.costUsd, usdInrRate)}
                                            </td>
                                          </tr>
                                        );
                                      })
                                    : null}
                                </Fragment>
                              );
                            })}
                          </tbody>
                        </SortableDataTable>
                      </div>
                    ) : null}
                  </section>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function StageLlmSelectorDialog({
  open,
  stage,
  portfolio,
  providers,
  selectedKeys,
  onToggle,
  onSelectAll,
  onClear,
  onResetDefaults,
  onReplaceSelection,
  selectedMultipliers,
  onMultiplierChange,
  onClose,
  lastRunCostInr,
  historicalEstimatedCostInrByTarget = {},
  loading = false,
  error = null,
  onRetry, saving = false, saveError, onImportPrevious,
}: {
  saving?: boolean;
  saveError?: string | null;
  onImportPrevious?: () => void;
  open: boolean;
  stage: WorkflowStageKey | null;
  portfolio: WorkflowPortfolio | null;
  providers: ProviderInfo[];
  selectedKeys: Set<string>;
  onToggle: (key: string) => void;
  onSelectAll: () => void;
  onClear: () => void;
  onResetDefaults: () => void;
  onReplaceSelection: (keys: Set<string>) => void;
  selectedMultipliers: Record<string, number>;
  onMultiplierChange: (key: string, nextValue: number) => void;
  onClose: () => void;
  lastRunCostInr?: number | null;
  historicalEstimatedCostInrByTarget?: HistoricalLlmCostMapInr;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
}) {
  const [savedMixes, setSavedMixes] = useState<SavedModelMix[]>(() =>
    readSavedModelMixes(),
  );
  const [selectedMixId, setSelectedMixId] = useState("");
  const selectorTitleId = useId();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyEntries, setHistoryEntries] = useState<StageLlmHistoryEntry[]>([]);
  const [historyKey, setHistoryKey] = useState("");
  const { rate: usdInrRate } = useRebalanceCostQuote();
  const currentHistoryKey = stage && portfolio ? `${portfolio}:${stage}` : "";
  const activeHistoryOpen = historyOpen && historyKey === currentHistoryKey;
  const hasLastRunCost =
    typeof lastRunCostInr === "number" &&
    Number.isFinite(lastRunCostInr) &&
    lastRunCostInr > 0;
  const selectorScanLabel = stage
    ? getLlmSelectorScanLabel(stage, portfolio)
    : "this scan";
  const selectorTitle = stage
    ? getLlmSelectorTitle(stage, portfolio, lastRunCostInr)
    : "Select LLMs";
  const loadHistory = useCallback(async () => {
    if (!stage || !portfolio || !currentHistoryKey) return;
    if (historyKey === currentHistoryKey) {
      setHistoryOpen((current) => !current);
      if (historyEntries.length > 0) return;
    } else {
      setHistoryKey(currentHistoryKey);
      setHistoryEntries([]);
      setHistoryError(null);
      setHistoryOpen(true);
    }
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const runs = await fetchAllFullRuns();
      setHistoryEntries(buildStageLlmHistoryEntries(runs, stage, portfolio).slice(0, 60));
    } catch (error) {
      setHistoryError(normalizeError(error));
    } finally {
      setHistoryLoading(false);
    }
  }, [currentHistoryKey, historyEntries.length, historyKey, portfolio, stage]);

  const persistSavedMixes = useCallback((mixes: SavedModelMix[]) => {
    setSavedMixes(mixes);
    try {
      window.localStorage.setItem(MODEL_MIX_STORAGE_KEY, JSON.stringify(mixes));
    } catch {
      // Keep selector usable even when localStorage is unavailable.
    }
  }, []);

  const getEstimatedCostInr = useCallback(
    (providerName: string, model: string) => {
      const override = historicalEstimatedCostInrByTarget[`${providerName}::${model}`];
      if (typeof override === "number" && Number.isFinite(override)) {
        return override;
      }
      return providers.find((provider) => provider.name === providerName)
        ?.model_estimated_cost_inr?.[model];
    },
    [historicalEstimatedCostInrByTarget, providers],
  );

  if (!open || !stage) return null;

  const organizedPicker = isCard(stage);
  const singleJob = usesSingleScorecardJob(stage, portfolio);
  const singleSelect = singleJob || stage === "threats" || stage === "technical";
  const compatibleTargets = new Set(
    providers.flatMap((provider) =>
      provider.models
        .filter(
          (model) =>
            provider.configured &&
            provider.model_compatibility?.[model]?.compatible !== false,
        )
        .map((model) => `${provider.name}::${model}`),
    ),
  );
  const modelMixControls = (
    <LlmModelMixControls
      mixes={savedMixes}
      selectedMixId={selectedMixId}
      onApply={(id) => {
        if (!id || id === "none") {
          setSelectedMixId("");
          return;
        }
        const mix = savedMixes.find((item) => item.id === id);
        if (!mix) return;
        const filteredTargets = mix.targets.filter((target) =>
          compatibleTargets.has(target),
        );
        if (filteredTargets.length < mix.targets.length) {
          window.alert(
            "Some models in this mix are incompatible with current API access and were skipped.",
          );
        }
        if (singleSelect) {
          onReplaceSelection(new Set(filteredTargets.slice(0, 1)));
        } else {
          onReplaceSelection(new Set(filteredTargets));
        }
        setSelectedMixId(id);
      }}
      onSave={() => {
        const name = window.prompt("Name this model mix:");
        if (!name) return;
        const cleaned = name.trim();
        if (!cleaned) return;
        const targets = Array.from(selectedKeys);
        if (targets.length === 0) {
          window.alert("Select at least one model before saving a mix.");
          return;
        }
        const now = new Date().toISOString();
        const existing = savedMixes.find(
          (mix) => mix.name.toLowerCase() === cleaned.toLowerCase(),
        );
        if (existing) {
          const updated = { ...existing, name: cleaned, targets, updated_at: now };
          persistSavedMixes(
            savedMixes.map((mix) => (mix.id === existing.id ? updated : mix)),
          );
          setSelectedMixId(existing.id);
          return;
        }
        const created = {
          id: `mix_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`,
          name: cleaned,
          targets,
          updated_at: now,
        };
        persistSavedMixes([created, ...savedMixes]);
        setSelectedMixId(created.id);
      }}
      onEdit={() => {
        if (!selectedMixId) return;
        const current = savedMixes.find((mix) => mix.id === selectedMixId);
        if (!current) return;
        const name = window.prompt("Edit model mix name:", current.name);
        if (!name?.trim()) return;
        persistSavedMixes(
          savedMixes.map((mix) =>
            mix.id === selectedMixId
              ? { ...mix, name: name.trim(), updated_at: new Date().toISOString() }
              : mix,
          ),
        );
      }}
      onDelete={() => {
        if (!selectedMixId) return;
        const current = savedMixes.find((mix) => mix.id === selectedMixId);
        if (!window.confirm(`Delete model mix "${current?.name || selectedMixId}"?`)) {
          return;
        }
        persistSavedMixes(savedMixes.filter((mix) => mix.id !== selectedMixId));
        setSelectedMixId("");
      }}
    />
  );

  return (
    <ModelPickerDialogFrame enabled title={selectorTitle} titleId={selectorTitleId} onClose={onClose}>
        <div className={cn("flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-5", organizedPicker && "shrink-0 px-4 py-3 sm:px-6")}>
          <div>
            <p id={selectorTitleId} className="text-xs font-semibold uppercase tracking-[0.18em] text-blue-600">
              {selectorTitle}
            </p>
            <h3 className="mt-1 text-xl font-bold text-slate-950">
              {getStageLabel(stage, "idle")}
            </h3>
            {stage === "threats" ? <p className="mt-2 text-sm text-slate-600">{STAGE_METADATA[stage].tileDescription}</p> : null}
            <p className="mt-1 text-sm text-slate-500">
              {singleJob ? "Choose one model. The same model handles every batch needed for this scorecard." : "Choose the provider/model targets this dashboard stage should use."}
            </p>
            {hasLastRunCost ? (
              <p className="mt-2 inline-flex rounded-full bg-emerald-50 px-3 py-1 text-sm font-semibold text-emerald-700 ring-1 ring-emerald-100">
                Last {selectorScanLabel} cost incurred: {formatInrCost(lastRunCostInr)}
              </p>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={loadHistory}
              className={cn(
                "rounded-full p-2 text-slate-500 hover:bg-blue-50 hover:text-blue-700",
                activeHistoryOpen ? "bg-blue-50 text-blue-700 ring-1 ring-blue-200" : "",
              )}
              aria-label={`Show LLM run history for ${selectorTitle}`}
              title={`${selectorTitle} run history`}
            >
              <History className="size-5" />
            </button>
            <button
              type="button"
              onClick={() => {
                setHistoryOpen(false);
                onClose();
              }}
              className="rounded-full p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
              data-dialog-initial-focus
              aria-label="Close LLM selector"
            >
              <X className="size-5" />
            </button>
          </div>
        </div>

        <div className={cn("flex-1 overflow-y-auto px-6 py-5", organizedPicker && "min-h-0 overscroll-contain px-4 py-4 sm:px-6")}>
          {activeHistoryOpen ? (
            <div className="mb-5 rounded-2xl border border-blue-100 bg-blue-50/50 p-4">
              <div className="mb-3 flex items-center justify-between gap-3">
                <div>
                  <h4 className="text-sm font-extrabold uppercase tracking-[0.16em] text-blue-900">LLM run history</h4>
                  <p className="mt-1 text-xs text-slate-600">Click any LLM tile to open that job on the run details page.</p>
                </div>
                {historyLoading ? <Loader2 className="size-4 animate-spin text-blue-700" /> : null}
              </div>
              {historyError ? (
                <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{historyError}</div>
              ) : historyLoading && historyEntries.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500">Loading LLM history…</div>
              ) : historyEntries.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500">No prior LLM jobs were found for this stage.</div>
              ) : (
                <div className="grid max-h-72 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
                  {historyEntries.map((entry) => (
                    <Link
                      key={entry.id}
                      href={`${URLs.routes.console.runDetail(entry.runId)}#llm-output-job-${entry.jobId}`}
                      className="rounded-2xl border border-slate-200 bg-white p-3 text-left shadow-sm transition hover:border-blue-300 hover:shadow-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-slate-500">Run #{entry.runId} / Job #{entry.jobId}</p>
                          <p className="mt-1 truncate text-sm font-bold text-slate-950">{entry.provider}/{entry.model}</p>
                        </div>
                        <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-bold capitalize", getRunOutputStatusClass(entry.status))}>
                          {getRunOutputStatusLabel(entry.status)}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-600">
                        <span>{entry.timestamp ? formatTimestamp(entry.timestamp) : "No timestamp"}</span>
                        <span>Runtime: {entry.runtime ?? "n/a"}</span>
                        <span>Cost: {formatInrCostFromUsd(entry.costUsd, usdInrRate)}</span>
                        <span>Status: {entry.rawStatus}</span>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          ) : null}
          {error ? (
            <div className="mb-4 rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
              <p className="font-semibold">Model settings could not be loaded.</p>
              <p className="mt-1">{error}</p>
              {onRetry ? (
                <Button
                  type="button"
                  variant="outline"
                  onClick={onRetry}
                  className="mt-3 rounded-full border-red-300 bg-white text-red-800 hover:bg-red-100"
                >
                  Retry
                </Button>
              ) : null}
            </div>
          ) : null}
          {loading && providers.length === 0 ? (
            <div className="mb-4 flex items-center gap-2 rounded-2xl border border-blue-100 bg-blue-50 p-4 text-sm text-blue-800">
              <Loader2 className="size-4 animate-spin" />
              Loading provider models…
            </div>
          ) : null}
          {saveError && <p role="alert" className="mb-3 text-sm text-red-800">{saveError}</p>}
          {saving && <p role="status" className="mb-2 text-sm">Saving model selection…</p>}
          <fieldset disabled={loading || saving || Boolean(error)} className="min-w-0">
            {onImportPrevious && <button type="button" onClick={onImportPrevious} className="mb-3 text-sm text-indigo-700 underline">Use this browser’s previous selection</button>}
            <LlmModelSelectionPanel
              organized={organizedPicker}
              loading={organizedPicker && loading}
              providers={providers}
              selectedKeys={selectedKeys}
              selectedMultipliers={singleSelect ? undefined : selectedMultipliers}
              onMultiplierChange={singleSelect ? undefined : onMultiplierChange}
              selectionMode={singleSelect ? "single" : "multiple"}
              emptyMessage={organizedPicker ? "No provider models are available. Retry when provider access is restored." : "Loading provider models..."}
              showBulkActions={!singleSelect}
              modelMixControls={modelMixControls}
              getEstimatedCostInr={getEstimatedCostInr}
              onToggle={onToggle}
              onSelectAll={singleSelect ? undefined : onSelectAll}
              onClear={singleJob ? undefined : onClear}
              costSummaryLabel="Estimated selected run"
              onToggleProvider={singleJob ? undefined : (providerName, models) => {
                const providerModelKeys = models.map(
                  (model) => `${providerName}::${model}`,
                );
                const allSelected =
                  providerModelKeys.length > 0 &&
                  providerModelKeys.every((key) => selectedKeys.has(key));
                const next = new Set(selectedKeys);
                for (const key of providerModelKeys) {
                  if (allSelected) next.delete(key);
                  else next.add(key);
                }
                onReplaceSelection(next);
              }}
            />
          </fieldset>
        </div>

        <div className={cn("flex items-center justify-between gap-3 border-t border-slate-200 px-6 py-4", organizedPicker && "shrink-0 flex-wrap px-4 py-3 sm:px-6")}>
          {organizedPicker ? <span className="text-sm font-semibold text-slate-700">{selectedKeys.size} selected</span> : null}
          <button
            type="button"
            disabled={loading || saving || Boolean(error)}
            onClick={onResetDefaults}
            className="rounded-full border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Reset defaults
          </button>
          <Button
            type="button"
            onClick={onClose}
            className="rounded-full bg-slate-950 text-white hover:bg-slate-800"
          >
            Done
          </Button>
        </div>
    </ModelPickerDialogFrame>
  );
}

const readLatestIndmoneySnapshot = () => apiService.indmoneyUsPortfolioOverview();
const readIndmoneySession = (capturedAt?: string) => apiService.indmoneyUsSessionSuggestion(capturedAt);

const NO_DASHBOARD_REFRESH = async () => {};

export function RebalanceWorkflowSections({
  // Standalone workflows refresh stage data and dispatch final-actionables-refresh
  // themselves; only embedded consumers need an additional dashboard refresh.
  onDashboardRefresh = NO_DASHBOARD_REFRESH,
  stageLedger = false,
  surface,
}: {
  onDashboardRefresh?: () => Promise<void>;
  stageLedger?: boolean;
  surface?: WorkflowSurface | null;
}) {
  const router = useRouter();
  const [cardEvidence, setCardEvidence] = useState<{market:WorkflowPortfolio; card:CardKey; sequence:number; tab:ScorecardTab}|null>(null);
  const [cardReview, setCardReview] = useState<{portfolio:WorkflowPortfolio;stage:CardKey|"actionables"|"source"; revision?: number; attempt?: number; sequence?: number; launchMode?: "run" | "retry"}|null>(null);
  const [indiaHistoryReady, setIndiaHistoryReady] = useState(false);
  const [latestIndiaWorkflow, setLatestIndiaWorkflow] = useState<AutoRebalanceHistoryItemResponse | null>(null);
  const [latestUsWorkflow, setLatestUsWorkflow] = useState<AutoRebalanceHistoryItemResponse | null>(null);
  const [usHistoryReady, setUsHistoryReady] = useState(false);
  const [preparedSwing, setPreparedSwing] = useState<{ id: number; sequence: number; listings: number; snapshot_id: number; swing_job_ids: number[] } | null>(null);
  const [preparingSwing, setPreparingSwing] = useState(false);
  const [recoveryIssue, setRecoveryIssue] = useState("");
  const [actionablesRecovery, setActionablesRecovery] = useState<{key:string;busy:boolean;error?:string}|null>(null);
  const [sourceSelections,setSourceSelections] = useState<Partial<Record<WorkflowPortfolio,number>>>({});
  const [scoreSupportedFactors] = useState(true);
  const [pairPlanningBudget, setPairPlanningBudget] = useState<Partial<Record<WorkflowPortfolio, string>>>({});
  const [runSpendLimit, setRunSpendLimit] = useState<Partial<Record<WorkflowPortfolio, string>>>({});
  const [cardPolicies,setCardPolicies] = useState<Partial<Record<WorkflowPortfolio,CardPolicy>>>({});
  const [preflightPortfolios, setPreflightPortfolios] = useState({ zerodha: false, indmoneyUs: false });
  const setPreflightPortfolio = useCallback((portfolio: WorkflowPortfolio, checking: boolean) => {
    setPreflightPortfolios(current => ({ ...current, [portfolio]: checking }));
  }, []);
  const [preflightErrors, setPreflightErrors] = useState<Partial<Record<WorkflowPortfolio, string[]>>>({});
  const [runtimeOwner] = useState(captureWorkflowOwner);
  const [swingSettings, setSwingSettings] = useState(() => ({
    india: readSwingScanSettings("india", runtimeOwner?.id),
    us: readSwingScanSettings("us", runtimeOwner?.id),
  }));
  const { rate: usdInrRate, verifiedRate, label: costRateLabel } = useRebalanceCostQuote();
  const swingUsdInrQuote = useMemo(() => ({ rate: usdInrRate, label: costRateLabel }), [usdInrRate, costRateLabel]);
  const apiService = useMemo(() => workflowOwnedApi(workflowApiService, runtimeOwner), [runtimeOwner]);
  const {board:indiaBoard, issue:boardIssue, reload:reloadBoard,setBoard:setIndiaBoard} = useScorecardBoard(apiService);
  const {board:usBoard, issue:usBoardIssue, reload:reloadUsBoard, setBoard:setUsBoard} =
    useScorecardBoard(apiService, "indmoney_us", surface?.market !== "zerodha");
  const swingPrompts = useMemo(() => ({
    zerodha: buildOgSwingTradePrompt("india", swingSettings.india, indiaBoard?.investor_profile),
    indmoneyUs: buildOgSwingTradePrompt("us", swingSettings.us, usBoard?.investor_profile, swingUsdInrQuote),
  }), [swingSettings, swingUsdInrQuote, indiaBoard?.investor_profile, usBoard?.investor_profile]);
  const indiaScorecardRemoval = useScorecardRemoval({client: apiService, board: indiaBoard, market: "india", ownerId: runtimeOwner?.id, setBoard: setIndiaBoard, reload: reloadBoard});
  const usScorecardRemoval = useScorecardRemoval({client: apiService, board: usBoard, market: "indmoney_us", ownerId: runtimeOwner?.id, setBoard: setUsBoard, reload: reloadUsBoard});
  const indiaScreeners = useScreenerLibrary(runtimeOwner);
  const usScreeners = useScreenerLibrary(runtimeOwner, "us", surface?.market !== "zerodha");
  const {library:screenLibrary, error:screenLibraryIssue} = indiaScreeners;
  const {library:usScreenLibrary, error:usScreenLibraryIssue, reload:reloadUsScreeners} = usScreeners;
  const indiaSelection = useWorkflowRunSelection(apiService, "india", Boolean(runtimeOwner) && surface?.market !== "indmoneyUs");
  const usSelection = useWorkflowRunSelection(apiService, "indmoney_us", Boolean(runtimeOwner) && surface?.market !== "zerodha");
  const excludedExtras = useMemo(() => ({ zerodha: indiaSelection.excluded, indmoneyUs: usSelection.excluded }),
    [indiaSelection.excluded, usSelection.excluded]);
  const parameterWaitSelection = useMemo(() => ({ zerodha: indiaSelection.waitForParameters, indmoneyUs: usSelection.waitForParameters }),
    [indiaSelection.waitForParameters, usSelection.waitForParameters]);
  const [customStatuses,setCustomStatuses] = useState<Partial<Record<WorkflowPortfolio, {
    sequence: number; cards: Record<string, string>; screens: Record<string, string>;
  }>>>({});
  const { user: basketOwner } = useAuth();
  const basketSafety = useBasketSubmissionSafety(basketOwner?.id ?? null);
  const [initialPersisted] = useState(() => runtimeOwner ? readPersistedWorkflow("indmoneyUs", runtimeOwner.id) : null);
  // India uses its reserved-run checkpoint. US polling may restore only the
  // initiating tab's snapshot; other tabs follow the broker's saved history.
  const initialRunningPortfolio = getRestorableRunningPortfolio(initialPersisted) === "indmoneyUs" &&
    !(runtimeOwner && readUsRuleCheckpoint(runtimeOwner.id)) ? "indmoneyUs" : null;
  const [states, setStates] = useState<Record<WorkflowPortfolio, WorkflowState>>(() =>
    initialRunningPortfolio && initialPersisted
      ? { ...buildInitialStates(), indmoneyUs: restoreCurrentWorkflowStages(initialPersisted.states.indmoneyUs) }
      : buildInitialStates(),
  );
  const [ledgerMarket, setLedgerMarket] = useState<WorkflowPortfolio>(() => initialRunningPortfolio ?? "zerodha");
  const [ledgerView, setLedgerView] = useState<WorkflowLedgerView>("ledger");
  const [runningPortfolios, setRunningPortfolios] = useState(() => ({
    zerodha: false, indmoneyUs: initialRunningPortfolio !== null,
  }));
  const setRunningPortfolio = useCallback((portfolio: WorkflowPortfolio, running: boolean) => {
    setRunningPortfolios(current => ({ ...current, [portfolio]: running }));
  }, []);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [workflowHistoryError, setWorkflowHistoryError] = useState<string | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [indMoneySyncOnly, setIndMoneySyncOnly] = useState(false);
  const [now, setNow] = useState(0);
  const [workflowPaused, setPausedPortfolios] = useState({ zerodha: false, indmoneyUs: false });
  const setWorkflowPaused = useCallback((portfolio: WorkflowPortfolio, paused: boolean) => {
    setPausedPortfolios(current => ({ ...current, [portfolio]: paused }));
  }, []);
  const [analysisOnlyRuns, setAnalysisOnlyRuns] = useState<Record<WorkflowPortfolio, boolean>>({ zerodha: false, indmoneyUs: false });
  const [specificMode] = useState({zerodha:true, indmoneyUs:true});
  const workflowExecution = useRef({
    zerodha: newWorkflowExecution(),
    indmoneyUs: newWorkflowExecution(),
  });
  const restoringUs = initialRunningPortfolio !== null && runningPortfolios.indmoneyUs && !workflowExecution.current.indmoneyUs.executing;
  const restoredStages = restoringUs && initialPersisted?.specificMode?.indmoneyUs
    ? initialPersisted.selectedStages.indmoneyUs : null;
  const selectedStages = useMemo(() => ({
    zerodha: new Set(STAGE_ORDER.filter(stage => !excludedExtras.zerodha.includes(stage))),
    indmoneyUs: new Set(restoredStages ?? STAGE_ORDER.filter(stage => !excludedExtras.indmoneyUs.includes(stage))),
  }), [excludedExtras, restoredStages]);
  const [selectedInputs, setSelectedInputs] = useState<
    Record<WorkflowPortfolio, Record<InputSelectionStage, Set<string>>>
  >(() => ({
    zerodha: {
      threats: new Set(["threats:next"]),
      swing: new Set(["swing:next"]),
      rebalance: new Set(["rebalance:next"]),
      technical: new Set(["technical:next"]),
      actionables: new Set(["actionables:next"]),
    },
    indmoneyUs: {
      threats: new Set(
        initialRunningPortfolio === "indmoneyUs"
          ? (initialPersisted?.selectedInputs?.indmoneyUs?.threats ?? [
              "threats:next",
            ])
          : ["threats:next"],
      ),
      swing: new Set(
        initialRunningPortfolio === "indmoneyUs"
          ? (initialPersisted?.selectedInputs?.indmoneyUs?.swing ?? [
              "swing:next",
            ])
          : ["swing:next"],
      ),
      rebalance: new Set(
        initialRunningPortfolio === "indmoneyUs"
          ? (initialPersisted?.selectedInputs?.indmoneyUs?.rebalance ?? [
              "rebalance:next",
            ])
          : ["rebalance:next"],
      ),
      technical: new Set(
        initialRunningPortfolio === "indmoneyUs"
          ? (initialPersisted?.selectedInputs?.indmoneyUs?.technical ?? [
              "technical:next",
            ])
          : ["technical:next"],
      ),
      actionables: new Set(
        initialRunningPortfolio === "indmoneyUs"
          ? (initialPersisted?.selectedInputs?.indmoneyUs?.actionables ?? [
              "actionables:next",
            ])
          : ["actionables:next"],
      ),
    },
  }));
  const [savedRunCosts, setSavedRunCosts] = useState<Partial<Record<WorkflowPortfolio, StageCost & { sequence: number }>>>({});
  const [activeAutoRebalanceMetadata, setActiveAutoRebalanceMetadata] = useState<
    Partial<Record<WorkflowPortfolio, ActiveWorkflowMetadata>>
  >(() => {
    const metadata = initialPersisted?.activeAutoRebalanceMetadata?.indmoneyUs;
    if (!initialRunningPortfolio) return {};
    try {
      assertAutoRebalanceRunMetadata(metadata, "indmoney_us");
      return { indmoneyUs: metadata };
    } catch {
      // Invalid cached identity is ignored; saved stage output stays visible.
      return {};
    }
  });
  const [auditStates, setAuditStates] = useState<
    Partial<Record<WorkflowPortfolio, AutoRebalanceAuditState>>
  >(() => Object.fromEntries(workflowPortfolios.flatMap(portfolio => {
    const audit = readPersistedWorkflow(portfolio)?.auditStates?.[portfolio];
    const restored = restoreAutoRebalanceAuditState(audit);
    return restored ? [[portfolio, restored]] : [];
  })));
  const [completionEmailWarnings, setCompletionEmailWarnings] = useState<
    Partial<Record<WorkflowPortfolio, string>>
  >({});
  const [inputDialog, setInputDialog] = useState<{
    portfolio: WorkflowPortfolio;
    stage: InputSelectionStage;
  } | null>(null);
  const [inputCandidates, setInputCandidates] = useState<
    InputSelectionCandidate[]
  >([]);
  const [inputCandidatesLoading, setInputCandidatesLoading] = useState(false);
  const [inputCandidatesError, setInputCandidatesError] = useState<string | null>(null);
  const [llmDialogStage, setLlmDialogStage] = useState<ModelStage | null>(null);
  const [llmDialogPortfolio, setLlmDialogPortfolio] = useState<WorkflowPortfolio | null>(
    null,
  );
  const [llmDialogProviders, setLlmDialogProviders] = useState<ProviderInfo[]>(
    [],
  );
  const [llmDialogSelectedKeys, setLlmDialogSelectedKeys] = useState<
    Set<string>
  >(new Set());
  const [llmDialogMultipliers, setLlmDialogMultipliers] = useState<Record<string, number>>({});
  const [llmDialogHistoricalCosts, setLlmDialogHistoricalCosts] =
    useState<HistoricalLlmCostMapInr>({});
  const [llmDialogLoading, setLlmDialogLoading] = useState(false);
  const [llmDialogError, setLlmDialogError] = useState<string | null>(null);
  const [savingModels, setSavingModels] = useState(false);
  const [modelSaveError, setModelSaveError] = useState<string | null>(null);
  const [legacyKeys, setLegacyKeys] = useState<string[] | null>(null);
  const pendingModelSave = useRef<Promise<void> | null>(null);
  const loadModelPreferences = useCallback(async () => {
    await pendingModelSave.current;
    return apiService.getWorkflowModels();
  }, [apiService]);
  const llmDialogRequestRef = useRef(0);
  const [costHistoryPortfolio, setCostHistoryPortfolio] = useState<WorkflowPortfolio | null>(null);
  const [stockFlowPortfolio, setStockFlowPortfolio] =
    useState<RebalanceStockFlowPortfolio | null>(null);
  const [costHistoryGroups, setCostHistoryGroups] = useState<AutoRebalanceScanGroup[]>([]);
  const [costHistoryLoading, setCostHistoryLoading] = useState(false);
  const [costHistoryLimited, setCostHistoryLimited] = useState(false);
  const costHistoryRequest = useRef<AbortController | null>(null);
  const [costHistoryError, setCostHistoryError] = useState<string | null>(null);
  const [selectedCostGroup, setSelectedCostGroup] = useState<AutoRebalanceScanGroup | null>(null);
  const [outputDialog, setOutputDialog] = useState<{
    portfolio: WorkflowPortfolio;
    stage: WorkflowStageKey;
    title: string;
    body: string;
    loading: boolean;
    error: string | null;
    requestedRunId?: number;
    savedAt?: string | null;
    provenance?: string | null;
    routeUrl?: string | null;
    run?: RunResponse | null;
  } | null>(null);
  const outputRequestRef = useRef(0);
  const closeOutputDialog = useCallback(() => {
    outputRequestRef.current += 1;
    setOutputDialog(null);
    setActionablesCalculationsPortfolio(null);
  }, []);
  const [actionablesCalculationsPortfolio, setActionablesCalculationsPortfolio] =
    useState<WorkflowPortfolio | null>(null);
  const [promptDialog, setPromptDialog] = useState<{
    portfolio: WorkflowPortfolio;
    stage: PromptPreviewStage;
    title: string;
  } | null>(null);
  const promptMarket = promptDialog?.portfolio === "indmoneyUs" ? "us" : "india";
  const [zerodhaBasketOpen, setZerodhaBasketOpen] = useState(false);
  const [zerodhaBasketPresentation, setZerodhaBasketPresentation] = useState<BasketPresentation>("v1");
  const [zerodhaBasketPreparation, setZerodhaBasketPreparation] =
    useState<"idle" | "loading" | "ready" | "unavailable">("idle");
  const zerodhaBasketLoading = zerodhaBasketPreparation === "loading";
  const [zerodhaBasketPlacing, setZerodhaBasketPlacing] = useState(false);
  const [zerodhaBasketSubmission, setZerodhaBasketSubmission] = useState<ZerodhaBasketSubmission | null>(null);
  const [brokerOrderBlock, setZerodhaOrderSubmissionBlockedReason] = useState<string | null>(null);
  const [zerodhaBasketError, setZerodhaBasketError] = useState<string | null>(null);
  const [zerodhaAllocationUniverse, setZerodhaAllocationUniverse] = useState<DashboardActionRow[]>([]);
  const [zerodhaBasketOrders, setZerodhaBasketOrders] = useState<ZerodhaBasketPreviewOrder[]>([]);
  const [zerodhaBasketHistoryRuns, setZerodhaBasketHistoryRuns] = useState<RunResponse[]>([]);
  const [zerodhaExecutionMode, setZerodhaExecutionMode] = useState<ZerodhaExecutionMode>("publisher_limit");
  const [zerodhaDirectMarketAvailable, setZerodhaDirectMarketAvailable] = useState(false);
  const [zerodhaBasketLtpRefreshing, setZerodhaBasketLtpRefreshing] = useState(false);
  const [zerodhaBasketLtpRefreshedAt, setZerodhaBasketLtpRefreshedAt] = useState<string | null>(null);
  const [zerodhaBasketScoreScanCompletedAt, setZerodhaBasketScoreScanCompletedAt] = useState<string | null>(null);
  const [zerodhaBasketDetailsData, setZerodhaBasketDetailsData] = useState<BasketDetailsData>({
    portfolioSnapshot: null,
    eventsAnalysis: null,
    threatsAnalysis: null,
    error: null,
  });
  const { scoreMatrixFormulaConfig, setScoreMatrixFormulaConfig, zerodhaBasketBuyThreshold, setZerodhaBasketBuyThreshold, zerodhaBasketBuyThresholdDraft, setZerodhaBasketBuyThresholdDraft, indmoneyBasketBuyThreshold, setIndmoneyBasketBuyThreshold, indmoneyBasketBuyThresholdDraft, setIndmoneyBasketBuyThresholdDraft, buyThresholdSaveError, buyThresholdPersistence } = useWorkflowConfiguration();
  const [localBasketFormula, setLocalBasketFormula] = useState<ScoreMatrixFormulaConfig | null>(null);
  const basketFormula = localBasketFormula ?? scoreMatrixFormulaConfig;
  const [scoreRevision, setScoreRevision] = useState<BasketScoreRevision | null>(null);
  const [verificationIssue, setVerificationIssue] = useState<string | null>(null);
  const [verifiedBasketFormula, setVerifiedBasketFormula] = useState<string | null>(null);
  const zerodhaOrderSubmissionBlockedReason = [brokerOrderBlock, verifiedBasketFormula === canonicalBasketInputs(basketFormula) ? null :
    (verifiedBasketFormula ? "The scoring formula changed after verification." : verificationIssue ?? "Basket inputs await verification.")].filter(Boolean).join(" ") || null;
  const [selectedZerodhaBasketIds, setSelectedZerodhaBasketIds] = useState<Set<string>>(new Set());
  const reconcileAttempt = basketSafety.attempt;
  const basketReconciledAt = reconcileAttempt?.state === "reconciled" ? reconcileAttempt.reconciledAt : undefined;
  const staleAfterBasketReconciliation = basketReconciledAt != null &&
    !(parseTimestampMs(zerodhaBasketDetailsData.portfolioSnapshot?.captured_at) > basketReconciledAt);
  const pendingBasketAttempt = reconcileAttempt?.state === "reconciled" ? null : reconcileAttempt;
  const openAttemptTag = pendingBasketAttempt?.tag;
  const completeBasketAttempt = basketSafety.complete;
  const completePastBasketAttempt = basketSafety.completePastAttempt;
  const [basketRecovery, setBasketRecovery] = useState<{ key: string; message: string } | null>(null);
  const readBasketReceipt = useCallback((tag: string) => apiService.zerodhaBasketReconciliation(tag), [apiService]);
  const receiptCheck = useKiteBasketReconciliation(
    openAttemptTag, zerodhaBasketOpen && !zerodhaBasketPlacing, readBasketReceipt,
  );
  const brokerReceipt = receiptCheck.receipt;
  const basketRecoveryKey = pendingBasketAttempt
    ? pendingBasketAttempt.startedAt : staleAfterBasketReconciliation ? String(basketReconciledAt) : "";
  const recoveryNotice = basketRecovery?.key === basketRecoveryKey ? basketRecovery.message : null;
  const basketAttemptNotice = staleAfterBasketReconciliation && zerodhaBasketPreparation === "ready"
    ? recoveryNotice ?? "Refreshing Kite holdings and rebuilding this basket."
    : pendingBasketAttempt
      ? recoveryNotice ?? (brokerReceipt && !brokerReceipt.resolved
        ? brokerReceipt.conflict ? "Kite receipts disagree with the previous basket. Order placement is paused."
          : `${brokerReceipt.unresolved} prior basket ${brokerReceipt.unresolved === 1 ? "row is" : "rows are"} unverified. Order placement is paused.`
        : receiptCheck.error ?? "Checking the previous basket with Kite.")
      : basketSafety.blockedReason;
  useEffect(() => {
    const tag = openAttemptTag;
    if (!tag || !brokerReceipt?.resolved || !zerodhaBasketOpen || zerodhaBasketLoading || !isCurrentWorkflowOwner(runtimeOwner)) return;
    void (async () => {
      setSelectedZerodhaBasketIds(new Set());
      const filled = brokerReceipt.orders.some(order => order.filled_quantity > 0);
      if (await completeBasketAttempt(tag, filled) && isCurrentWorkflowOwner(runtimeOwner)) {
        setZerodhaBasketSubmission(kiteBasketSubmission(brokerReceipt, zerodhaBasketOrders));
      }
    })().catch(() => {});
  }, [openAttemptTag, brokerReceipt, completeBasketAttempt, runtimeOwner, zerodhaBasketOrders, zerodhaBasketOpen, zerodhaBasketLoading]);

  const [indmoneyBasketOpen, setIndmoneyBasketOpen] = useState(false);
  const [indmoneyBasketPresentation, setIndmoneyBasketPresentation] = useState<BasketPresentation>("v1");
  const [indmoneyBasketLoading, setIndmoneyBasketLoading] = useState(false);
  const [indmoneyBasketError, setIndmoneyBasketError] = useState<string | null>(null);
  const [indmoneyAllocationUniverse, setIndmoneyAllocationUniverse] = useState<DashboardActionRow[]>([]);
  const [indmoneyBasketHistoryRuns, setIndmoneyBasketHistoryRuns] = useState<RunResponse[]>([]);
  const [indmoneyBasketDetailsData, setIndmoneyBasketDetailsData] = useState<BasketDetailsData>({
    portfolioSnapshot: null,
    eventsAnalysis: null,
    threatsAnalysis: null,
    error: null,
  });
  const [selectedIndmoneyBasketIds, setSelectedIndmoneyBasketIds] = useState<Set<string>>(new Set());
  const activeAutoRebalanceMetadataRef = useRef<
    Partial<Record<WorkflowPortfolio, AutoRebalanceRunMetadata>>
  >(activeAutoRebalanceMetadata);
  const auditSessionsRef = useRef<Partial<Record<WorkflowPortfolio, AutoRebalanceAuditSession>>>({});
  const persistedActive = useRef({ zerodha: false, indmoneyUs: false });
  const [restoredUsCoordinatorReady, setRestoredUsCoordinatorReady] = useState(false);
  useEffect(() => {
    if (!runtimeOwner || !restoringUs || !usHistoryReady) return;
    let disposed = false;
    let releaseCoordinator: (() => void) | null = null;
    void claimIndmoneyCoordinator(runtimeOwner.id).then(release => {
      if (disposed || !isCurrentWorkflowOwner(runtimeOwner)) {
        release?.();
        return;
      }
      if (!release) {
        setRunningPortfolio("indmoneyUs", false);
        return;
      }
      releaseCoordinator = release;
      setRestoredUsCoordinatorReady(true);
    });
    return () => {
      disposed = true;
      releaseCoordinator?.();
    };
  }, [runtimeOwner, restoringUs, usHistoryReady, setRunningPortfolio]);

  useEffect(() => {
    if (!runtimeOwner || !isCurrentWorkflowOwner(runtimeOwner)) return;
    for (const portfolio of workflowPortfolios) {
      const running = runningPortfolios[portfolio];
      if (portfolio === "indmoneyUs" && restoringUs && !restoredUsCoordinatorReady) continue;
      if (!running && !persistedActive.current[portfolio]) continue;
      persistWorkflow(portfolio, {
        states,
        runningPortfolio: running ? portfolio : null,
        specificMode,
        selectedStages: {
          zerodha: Array.from(selectedStages.zerodha),
          indmoneyUs: Array.from(selectedStages.indmoneyUs),
        },
        selectedInputs: Object.fromEntries(workflowPortfolios.map(key => [
          key, Object.fromEntries(Object.entries(selectedInputs[key]).map(([stage, ids]) => [stage, Array.from(ids)])),
        ])) as PersistedWorkflow["selectedInputs"],
        activeAutoRebalanceMetadata,
        auditStates,
        savedAt: new Date().toISOString(),
      }, runtimeOwner.id);
      persistedActive.current[portfolio] = running;
    }
  }, [runtimeOwner, activeAutoRebalanceMetadata, auditStates, runningPortfolios, selectedInputs, selectedStages, specificMode, states, restoringUs, restoredUsCoordinatorReady]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!runtimeOwner) return;
    const sync = (event: StorageEvent) => {
      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
      for (const portfolio of workflowPortfolios) {
        const metadata = activeAutoRebalanceMetadata[portfolio];
        if (!runningPortfolios[portfolio] || !metadata ||
            event.key !== workflowControlKey(runtimeOwner.id, metadata.auto_rebalance_sequence, metadata.auto_rebalance_portfolio)) continue;
        const execution = workflowExecution.current[portfolio];
        if (event.newValue === "kill") execution.cancelled = true;
        execution.paused = event.newValue === "pause";
        setWorkflowPaused(portfolio, execution.paused);
      }
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [runtimeOwner, runningPortfolios, activeAutoRebalanceMetadata, setWorkflowPaused]);

  const openAutoRebalanceCostHistory = useCallback(async (portfolio: WorkflowPortfolio) => {
    costHistoryRequest.current?.abort();
    const request = new AbortController();
    costHistoryRequest.current = request;
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(20_000)]);
    setCostHistoryPortfolio(portfolio);
    setSelectedCostGroup(null);
    setCostHistoryGroups([]);
    setCostHistoryLimited(false);
    setCostHistoryLoading(true);
    setCostHistoryError(null);
    try {
      const [archive, threatHistory] = await Promise.all([
        loadRebalanceCostRunSummaries((page, limit) => apiService.getRuns({ page, limit, summary: true }, { signal })),
        portfolio === "zerodha"
          ? apiService.zerodhaThreatsHistory({ limit: REBALANCE_COST_THREAT_LIMIT }, { signal })
          : apiService.indmoneyUsThreatsHistory({ limit: REBALANCE_COST_THREAT_LIMIT }, { signal }),
      ]);
      if (costHistoryRequest.current !== request) return;
      const threats = threatHistory.history ?? [];
      const limited = archive.limited || threats.length >= REBALANCE_COST_THREAT_LIMIT;
      setCostHistoryLimited(limited);
      setCostHistoryGroups(buildAutoRebalanceScanGroups(archive.runs, threats, portfolio, limited).slice(0, 40));
    } catch (error) {
      if (costHistoryRequest.current === request) {
        setCostHistoryError(signal.aborted ? "Saved cost history timed out." : normalizeError(error));
      }
    } finally {
      if (costHistoryRequest.current === request) {
        costHistoryRequest.current = null;
        setCostHistoryLoading(false);
        request.abort();
      }
    }
  }, [apiService]);

  const zerodhaBasketHistoricalRows = useMemo(
    () => buildHistoricalDashboardActionRows(
      zerodhaBasketHistoryRuns,
      "india",
      zerodhaBasketDetailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null,
      buildTechnicalScanMap(zerodhaBasketHistoryRuns),
      basketFormula,
    ),
    [basketFormula, zerodhaBasketDetailsData.portfolioSnapshot, zerodhaBasketHistoryRuns],
  );

  const indmoneyBasketHistoricalRows = useMemo(
    () => buildHistoricalDashboardActionRows(
      indmoneyBasketHistoryRuns,
      "us",
      indmoneyBasketDetailsData.portfolioSnapshot as IndMoneyUsPortfolioSnapshotDetail | null,
      buildTechnicalScanMap(indmoneyBasketHistoryRuns),
      scoreMatrixFormulaConfig,
    ),
    [indmoneyBasketDetailsData.portfolioSnapshot, indmoneyBasketHistoryRuns, scoreMatrixFormulaConfig],
  );

  const handleScoreMatrixFormulaConfigChange = useCallback((updater: (current: ScoreMatrixFormulaConfig) => ScoreMatrixFormulaConfig) => {
    const updateConfig = localBasketFormula ? (fn: (value: ScoreMatrixFormulaConfig) => ScoreMatrixFormulaConfig) => setLocalBasketFormula(fn(localBasketFormula)) : setScoreMatrixFormulaConfig;
    updateConfig((current) => {
      const next = updater(current);
      if (zerodhaBasketOpen && zerodhaBasketOrders.length > 0) {
        const currentOrders = zerodhaBasketOrders;

        const stocksByKey = new Map<string, StockConsensus>();
        const technicalScansBySymbol: Record<string, TechnicalScanResult> = {};
        currentOrders.forEach((order) => {
          stocksByKey.set(order.stock.key, order.stock);
          if (order.technicalScan) {
            technicalScansBySymbol[`SYMBOL:${order.symbol.toUpperCase()}`] = order.technicalScan;
            technicalScansBySymbol[`SYMBOL:${order.stock.symbol.toUpperCase()}`] = order.technicalScan;
          }
        });

        const actionRows = buildDashboardActionRows(
          [...stocksByKey.values()],
          "india",
          technicalScansBySymbol,
          next,
        );
        const rebuiltOrders = buildZerodhaBasketPreviewOrders(
          actionRows,
          technicalScansBySymbol,
          zerodhaBasketDetailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null,
        );
        const previousBySymbol = new Map(currentOrders.map((order) => [order.symbol, order]));
        const nextOrders = rebuiltOrders.map((order) => {
          const previousOrder = previousBySymbol.get(order.symbol);
          if (!previousOrder) return order;
          return applyZerodhaBasketLivePricing(
            {
              ...order,
              orderKind: previousOrder.orderKind,
            },
            previousOrder.price ?? order.price,
            previousOrder.lastPrice ?? order.lastPrice,
          );
        });
        setZerodhaBasketOrders(nextOrders);
        setSelectedZerodhaBasketIds(new Set());
      }
      setZerodhaBasketSubmission(null);
      return next;
    });
  }, [localBasketFormula, setScoreMatrixFormulaConfig, zerodhaBasketDetailsData.portfolioSnapshot, zerodhaBasketOpen, zerodhaBasketOrders]);

  const closeAutoRebalanceCostHistory = useCallback(() => {
    costHistoryRequest.current?.abort();
    costHistoryRequest.current = null;
    setCostHistoryPortfolio(null);
    setSelectedCostGroup(null);
    setCostHistoryError(null);
  }, []);

  useEffect(() => {
    closeAutoRebalanceCostHistory();
    return () => {
      costHistoryRequest.current?.abort();
      costHistoryRequest.current = null;
    };
  }, [runtimeOwner, closeAutoRebalanceCostHistory]);

  const zerodhaPreparation = useRef(0);
  const indmoneyPreparation = useRef(0);
  const verifyBasketRevision = useCallback(async (market: "india" | "us", stocks: StockConsensus[], technicalScans: ReturnType<typeof buildTechnicalScanMap>, initialFormula: ScoreMatrixFormulaConfig, rebalance: RunResponse[], technical: RunResponse, sequence: number, requested?: {sequence:number; formula:ScoreMatrixFormulaConfig}) => {
    const broker = market === "india" ? "india" : "indmoney_us";
    let formula = initialFormula;
    let actionRows = buildDashboardActionRows(stocks, market, technicalScans, formula);
    const [history, hashes, verification] = await Promise.all([
      apiService.getAutoRebalanceHistoryDetail(broker, sequence), auditResponseHashes([...rebalance, technical], technical), apiService.getScoreVerification(broker, sequence),
    ]);

    const stage = history.stages.find(s => s.stage === "actionables");
    const corrected = stage?.summary?.corrected_final_v2;
    const frozen = verification.verified ? verification.record : (corrected ?? stage?.summary?.frozen_final) as Record<string, unknown> | undefined;
    const original = stage?.summary?.frozen_final as Record<string, unknown> | undefined;
    const originals = new Map<string, number>();
    for (const saved of Array.isArray(original?.rows) ? original.rows : []) {
      const denominator = saved?.formula_inputs?.detailedRationaleDenominator;
      if (typeof denominator === "number" && Number.isFinite(denominator)) {
        originals.set(stockIdentity(saved.symbol, saved.exchange), denominator);
      }
    }
    const ranking = frozen?.actionable_ranking as {rows?: {listing:string;threat_reason?:string | null}[]} | undefined;
    const reasons = new Map(ranking?.rows?.map(item=>[item.listing,item.threat_reason]));
    const saved = new Map<string, {score: number; divisor?: number; jobId?: number; threatReason?: string | null; comparisons?: number | null; pairwise?: number | null}>();
    for (const row of Array.isArray(frozen?.rows) ? frozen.rows : []) {
      if (typeof row?.effectiveScore === "number" && Number.isFinite(row.effectiveScore)) {
        const evidence = verification.verified ? verification.evidence[row.exchange + ":" + row.symbol] : undefined;
        saved.set(stockIdentity(row.symbol, row.exchange), {score: row.effectiveScore, divisor: row.formula_inputs?.detailedRationaleDenominator, jobId: evidence?.job_id, comparisons: evidence?.comparisons, pairwise: evidence?.pairwise, threatReason: verification.verified ? evidence?.threat_reason ?? reasons.get(row.exchange + ":" + row.symbol) : null});
      }
    }
    const storedFormula = verification.verified && frozen?.formula && typeof frozen.formula === "object"
      ? normalizeScoreMatrixFormulaConfig(frozen.formula as Partial<ScoreMatrixFormulaConfig>) : null;
    const verifiedSettings = storedFormula && canonicalBasketInputs(storedFormula) === canonicalBasketInputs(frozen?.formula) ? storedFormula : null;
    if (!requested && verifiedSettings) {
      formula = verifiedSettings;

      actionRows = buildDashboardActionRows(stocks, market, technicalScans, formula);
    }
    const divisors = new Set<string>();
    const differences = actionRows.filter(row => {
      const entry = saved.get(stockIdentity(row.stock.symbol, row.stock.exchange));
      if (entry?.divisor != null && entry.divisor !== row.detail.detailedRationaleDenominator)
        divisors.add(`${row.detail.detailedRationaleDenominator} → ${entry.divisor}`);
      return !entry || !sameFrozenScore(entry.score, row.formulaScore) || entry.divisor !== row.detail.detailedRationaleDenominator;
    }).map(row => stockIdentity(row.stock.symbol, row.stock.exchange));
    const revision = {
      formula: verifiedSettings,
      divisors: [...divisors], differences,
      sequence, version: typeof frozen?.formula_version === "string" ? frozen.formula_version : null,
      capturedAt: typeof frozen?.captured_at === "string" ? frozen.captured_at : null,
      replayed: Boolean(corrected), originals, saved,
    };
    const rows = Array.isArray(frozen?.rows) ? frozen.rows : [];
    const listingKey = (exchange: string, symbol: string) => JSON.stringify([exchange, symbol]);
    const savedByListing = new Map(rows.map(saved => [listingKey(saved.exchange, saved.symbol), saved]));
    const problems = [
      requested && sequence !== requested.sequence && "requested workflow sequence",
      !verification.verified && verification.reason,
      !(stage?.status === "completed" || corrected) && "Actionables completion or saved replay",
      (frozen?.schema !== "workflow-final-v2" || frozen.formula_version !== "score-matrix-v2") && "formula version",
      (frozen?.broker !== broker || frozen.workflow_sequence !== sequence) && "workflow identity",
      frozen?.technical_run_id !== technical.id && "Technical source run",
      canonicalBasketInputs(frozen?.rebalance_run_ids) !== canonicalBasketInputs(rebalance.map(r => r.id)) && "Rebalance source runs",
      canonicalBasketInputs(frozen?.response_hashes) !== canonicalBasketInputs(hashes) && "source response revisions",
      canonicalBasketInputs(frozen?.formula) !== canonicalBasketInputs(formula) && "formula settings",
      (!rows.length || savedByListing.size !== rows.length || rows.length !== actionRows.length ||
        new Set(actionRows.map(row => listingKey(row.stock.exchange, row.stock.symbol))).size !== actionRows.length) && "listing coverage",
      ...actionRows.flatMap(row => {
        const saved = savedByListing.get(listingKey(row.stock.exchange, row.stock.symbol));
        return saved && saved.action === row.formulaAction && sameFrozenScore(saved.score, row.formulaScore)
          ? [] : [row.stock.exchange + ":" + row.stock.symbol + " action or score"];
      }),
    ].filter(Boolean);
    const issue = problems.length ? "Could not match " + problems.filter(problem => !String(problem).endsWith(" action or score")).concat(problems.some(problem => String(problem).endsWith(" action or score")) ? ["listing actions or scores"] : []).join(", ") + "." : null;
    return {actionRows, formula, revision, issue};
  }, [apiService]);
  const [basketEvidenceMarket, setBasketEvidenceMarket] = useState<"india" | "indmoney_us" | null>(null);
  const basketEvidenceAttempts = useRef(new Set<string>());
  const finishBasketEvidence = useCallback(() => setBasketEvidenceMarket(null), []);
  const zerodhaBasketRequest = useRef<ZerodhaBasketRequest>(undefined);
  const openZerodhaBasketPreview = useCallback(async (
    options?: ZerodhaBasketRequest, refreshedPortfolio?: ZerodhaPortfolioSnapshotDetail, captureEvidence = false,
  ) => {
    if (!captureEvidence) setBasketEvidenceMarket(current => current === "india" ? null : current);
    zerodhaBasketRequest.current = options;
    const selected = options && "selectedCards" in options ? options.selectedCards : undefined;
    const liveSequence = options && "selectedCards" in options ? options.liveSequence : undefined;
    const workflowActive = options && "selectedCards" in options && options.workflowActive;
    const requested = options && "sequence" in options ? options : undefined;
    let formula = requested?.formula ?? scoreMatrixFormulaConfig;
    setLocalBasketFormula(requested?.formula ?? null);
    const generation = ++zerodhaPreparation.current;
    setVerifiedBasketFormula(null);
    setVerificationIssue(null);
    setScoreRevision(null);
    setZerodhaAllocationUniverse([]);
    setZerodhaBasketOrders([]);
    setZerodhaBasketHistoryRuns([]);
    setSelectedZerodhaBasketIds(new Set());
    setZerodhaBasketDetailsData({ portfolioSnapshot: null, eventsAnalysis: null, threatsAnalysis: null, error: null });
    if (!captureEvidence) setZerodhaBasketOpen(true);
    setZerodhaBasketPreparation("loading");
    setZerodhaBasketError(null);
    if (!refreshedPortfolio) setZerodhaBasketSubmission(null);
    setZerodhaBasketLtpRefreshedAt(null);
    setZerodhaBasketScoreScanCompletedAt(null);
    setZerodhaDirectMarketAvailable(false);
    let prepared = false;
    try {
      if (selected?.length === 0 && !liveSequence) {
        setZerodhaBasketError("Select at least one OG Strategy scorecard to view the Final Basket.");
        return;
      }
      const scorecards = scorecardApi(apiService, "india");
      const [stockFlowResult, statusResult, loginResult, finalResult] = await Promise.allSettled([
        selected ? (refreshedPortfolio ? Promise.resolve({latest: refreshedPortfolio}) : apiService.zerodhaPortfolioOverview()).then(overview => ({
          portfolioSnapshot: overview.latest, runs: [] as RunResponse[], warning: undefined,
        })).catch(() => ({ portfolioSnapshot: null, runs: [] as RunResponse[], warning: "Could not read the latest Kite snapshot." }))
          : fetchRebalanceStockFlowSource("zerodha"),
        apiService.zerodhaStatus(),
        apiService.zerodhaLoginUrl(),
        liveSequence ? (selected?.length ? scorecards.latestBasket(selected, liveSequence) : scorecards.latestFinal(liveSequence))
          : selected ? scorecards.latestBasket(selected) : scorecards.latestFinal(requested?.sequence),
      ]);
      if (generation !== zerodhaPreparation.current) return;
      if (stockFlowResult.status === "rejected") throw stockFlowResult.reason;
      if (finalResult.status === "rejected") throw finalResult.reason;
      if (liveSequence && finalResult.value?.sequence !== liveSequence) {
        recordWorkflowObservation(runtimeOwner, "india", liveSequence, { kind: "basket", stage: "basket",
          status: finalResult.value ? "identity_mismatch" : "waiting" });
        setZerodhaBasketError(workflowActive
          ? `Workflow #${liveSequence} is waiting for eligible saved scorecards.`
          : `Workflow #${liveSequence} has no eligible saved basket. See Stock Flow or the run record for details.`);
        return;
      }
      if (selected && !finalResult.value) {
        setZerodhaBasketError("No usable saved output is available for the selected OG Strategy scorecards yet.");
        return;
      }
      if (finalResult.value?.analysis_only) {
        const { sequence, stage2_coverage } = finalResult.value;
        setZerodhaBasketDetailsData({
          portfolioSnapshot: null, eventsAnalysis: null, threatsAnalysis: null, error: null,
          analysisOnly: { sequence, stage2_coverage },
        });
        setZerodhaBasketError(stage2_coverage?.reason ?? "PARTIAL / ANALYSIS-ONLY — no executable orders");
        setVerificationIssue("A verified Stage 1 and Stage 2 publication is required to generate orders.");
        setZerodhaDirectMarketAvailable(false);
        return;
      }
      const portfolioSnapshot = refreshedPortfolio ?? stockFlowResult.value.portfolioSnapshot;
      const independent=routeIndiaFinal(finalResult.value,(portfolioSnapshot as ZerodhaPortfolioSnapshotDetail|null)?.holdings ?? []);
      const preview = independent && "preview" in independent ? independent : null;
      const provisional = Boolean(preview || (liveSequence && (workflowActive || independent?.pending_cards?.length)));
      const runs = independent && !preview
        ? await Promise.all(basketSourceRunIds(independent).map(id => apiService.getRun(id)))
        : stockFlowResult.value.runs;
      if (generation !== zerodhaPreparation.current) return;
      setZerodhaBasketHistoryRuns(runs);
      const status = statusResult.status === "fulfilled" ? statusResult.value : null;
      const login = loginResult.status === "fulfilled" ? loginResult.value : null;
      setZerodhaOrderSubmissionBlockedReason(status?.order_submission_blocked_reason ?? login?.order_submission_blocked_reason ?? null);
      const directMarketEnabled = Boolean(
        status?.connected
          && login?.configured
          && status.direct_market_orders_enabled
          && login.direct_market_orders_enabled,
      );
      setZerodhaDirectMarketAvailable(
        directMarketEnabled,
      );
      setZerodhaExecutionMode("direct_market");
      const [eventsResult, threatsResult] = await Promise.allSettled([
        apiService.zerodhaEventsLatest(),
        apiService.zerodhaThreatsLatest(),
      ]);
      if (generation !== zerodhaPreparation.current) return;
      const stocks = buildConsensusRows(
        getLatestMatchingRebalanceRuns(runs, "india"),
        "india",
        portfolioSnapshot,
      );
      const technicalScans = buildTechnicalScanMap(runs);
      setZerodhaBasketScoreScanCompletedAt(
        Object.values(technicalScans)
          .map((scan) => scan.createdAt)
          .filter((value): value is string => Boolean(value))
          .sort((left, right) => parseTimestampMs(right) - parseTimestampMs(left))[0] ?? null,
      );
      let actionRows = buildDashboardActionRows(includeFinalListings(stocks,independent), "india", technicalScans, formula);
      const rebalance = getLatestMatchingRebalanceRuns(runs, "india");
      const technicalIds = [...new Set(actionRows.map(row => row.detail?.technicalScanSourceRunId))];
      const technical = technicalIds.length === 1 ? runs.find(run => run.id === technicalIds[0]) : null;
      if(independent){
        const verified=bindIndependentBasket(actionRows,independent,formula,finalResult.value?.rows);
        actionRows=verified.rows;
        setScoreRevision({
          ...verified.revision,
          sourceNotice: indiaBasketSourceNotice(independent, card => indiaBoard ? cardLabel(indiaBoard, card) : card),
        });
        if (stockFlowResult.value.warning || !portfolioSnapshot) {
          setVerificationIssue(stockFlowResult.value.warning ?? "A saved Kite portfolio snapshot is required.");
        } else {
          setVerifiedBasketFormula(canonicalBasketInputs(formula));
        }
      } else if (technical?.auto_rebalance_sequence && !stockFlowResult.value.warning) {
        const sequence = technical.auto_rebalance_sequence;
        try {
          const verified = await verifyBasketRevision("india", stocks, technicalScans, formula, rebalance, technical, sequence, requested);
          if (generation !== zerodhaPreparation.current) return;
          ({actionRows, formula} = verified);
          setLocalBasketFormula(formula);
          setScoreRevision(verified.revision);
          if (verified.issue) setVerificationIssue(verified.issue);
          else setVerifiedBasketFormula(canonicalBasketInputs(formula));
        } catch {
          if (generation === zerodhaPreparation.current) setVerificationIssue("Could not read the saved revision or verify its source responses.");
        }
      }
      if (generation !== zerodhaPreparation.current) return;
      const orders = provisional ? [] : buildZerodhaBasketPreviewOrders(
        actionRows,
        technicalScans,
        portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null,
      );
      const capturedDetailsErrors = [eventsResult, threatsResult]
        .filter((result): result is PromiseRejectedResult => result.status === "rejected")
        .map((result) => normalizeError(result.reason));
      setZerodhaBasketDetailsData({
        portfolioSnapshot,
        eventsAnalysis: eventsResult.status === "fulfilled" ? eventsResult.value.analysis : null,
        threatsAnalysis: threatsResult.status === "fulfilled" ? threatsResult.value.analysis : null,
        error: capturedDetailsErrors.length ? capturedDetailsErrors.join("; ") : null,
      });
      setZerodhaAllocationUniverse(!independent && stockFlowResult.value.warning ? [] : actionRows);
      if (!independent && stockFlowResult.value.warning) setZerodhaBasketError(`Display calculations unavailable for cached source: ${stockFlowResult.value.warning}`);
      setZerodhaBasketOrders(orders);
      setSelectedZerodhaBasketIds(new Set());
      if (liveSequence && independent) recordWorkflowObservation(runtimeOwner, "india", liveSequence, {
        kind: "basket", stage: "basket", status: provisional ? "provisional" : "ready",
        revision_id: independent.revision_id, final_id: independent.id ?? undefined,
        listings: actionRows.length, drafts: orders.length, pending: independent.pending_cards?.length,
      });
      prepared = true;
    } catch (error) {
      if (generation !== zerodhaPreparation.current) return;
      if (liveSequence) recordWorkflowObservation(runtimeOwner, "india", liveSequence, {
        kind: "basket", stage: "basket", status: "failed",
      });
      setZerodhaAllocationUniverse([]);
      setZerodhaBasketOrders([]);
      setZerodhaBasketHistoryRuns([]);
      setZerodhaDirectMarketAvailable(false);
      setZerodhaBasketDetailsData({ portfolioSnapshot: null, eventsAnalysis: null, threatsAnalysis: null, error: normalizeError(error) });
      setSelectedZerodhaBasketIds(new Set());
      setZerodhaBasketError(`Could not prepare Zerodha basket: ${normalizeError(error)}`);
    } finally {
      if (generation === zerodhaPreparation.current) {
        setZerodhaBasketPreparation(prepared ? "ready" : "unavailable");
      }
    }
  }, [apiService, indiaBoard, runtimeOwner, scoreMatrixFormulaConfig, zerodhaBasketBuyThreshold, verifyBasketRevision]);

  useEffect(() => {
    if (!zerodhaBasketOpen || zerodhaBasketLoading || zerodhaBasketPlacing || !basketRecoveryKey ||
        !runtimeOwner || !isCurrentWorkflowOwner(runtimeOwner) || (pendingBasketAttempt && brokerReceipt?.resolved)) return;
    const owner = runtimeOwner;
    const generation = zerodhaPreparation.current;
    let active = true;
    let timer: number | undefined;
    const stopped = () => !active || generation !== zerodhaPreparation.current || !isCurrentWorkflowOwner(owner);
    const retry = () => { if (!stopped()) timer = window.setTimeout(() => void recover(), 30_000); };
    const show = (message: string) => {
      if (!stopped()) setBasketRecovery({ key: basketRecoveryKey, message });
    };

    async function recover() {
      if (stopped()) return;
      try {
        if (pendingBasketAttempt) {
          if (!pastKiteBasketSession(pendingBasketAttempt.startedAt, Date.now())) {
            if (!pendingBasketAttempt.tag) show("Kite verification will resume automatically after the next daily reset.");
            retry();
            return;
          }
          const book = await apiService.zerodhaOrders();
          if (stopped()) return;
          if (!kiteOrdersAreTerminal(book.data)) {
            show("Kite has open orders or an incomplete order book. Cred-X will check again automatically.");
            retry();
            return;
          }
          const checkedAt = parseTimestampMs(book.checked_at);
          setSelectedZerodhaBasketIds(new Set());
          if (!await completePastBasketAttempt(pendingBasketAttempt, checkedAt)) retry();
          return;
        }

        // A fresh holdings snapshot can rebuild an admitted preview.
        // A terminal preparation result (including analysis-only) must stay visible.
        if (zerodhaBasketPreparation !== "ready" || !basketReconciledAt || !navigator.locks) return;
        await navigator.locks.request(`${basketAttemptKey(owner.id)}:portfolio-refresh`, async () => {
          if (stopped()) return;
          show("Refreshing Kite holdings and rebuilding this basket.");
          let portfolio = (await apiService.zerodhaPortfolioOverview()).latest;
          if (stopped()) return;
          if (!portfolio || parseTimestampMs(portfolio.captured_at) <= basketReconciledAt) {
            const sync = await apiService.zerodhaSyncPortfolio();
            if (sync.status !== "queued") throw new Error("Kite portfolio sync could not be queued.");
            portfolio = (await waitForZerodhaPortfolioSync(new Date(basketReconciledAt).toISOString(), stopped, owner)).latest;
          }
          if (!stopped() && portfolio && parseTimestampMs(portfolio.captured_at) > basketReconciledAt) {
            await openZerodhaBasketPreview(zerodhaBasketRequest.current, portfolio);
          }
        });
      } catch (error) {
        show(kiteOrderReadNeedsConnection(error) || error instanceof APIError && error.status === 401
          ? "Reconnect Zerodha to finish refreshing the basket."
          : "Kite verification or portfolio sync is still pending. Cred-X will retry automatically.");
        retry();
      }
    }
    void recover();
    return () => { active = false; window.clearTimeout(timer); };
  }, [apiService, basketReconciledAt, basketRecoveryKey, brokerReceipt?.resolved, completePastBasketAttempt,
    openZerodhaBasketPreview, pendingBasketAttempt, runtimeOwner, zerodhaBasketLoading, zerodhaBasketOpen, zerodhaBasketPlacing,
    zerodhaBasketPreparation]);

  useEffect(()=>{
    const update=(event:StorageEvent)=>{
      if(event.key!==boardChanged+":"+runtimeOwner?.id) return;
      reloadBoard();
      if(zerodhaBasketOpen && scoreRevision?.sequence && event.newValue) {
        const change=JSON.parse(event.newValue);
        if (change.sequence === scoreRevision.sequence) {
          if (scoreRevision.preview) {
            void openZerodhaBasketPreview({selectedCards: scoreRevision.scorecards?.map(card => card.id) ?? [],
              liveSequence: scoreRevision.sequence, workflowActive: true});
          } else {
            void openZerodhaBasketPreview({sequence: change.sequence, formula: basketFormula});
          }
        }
      }
    };
    window.addEventListener("storage",update);
    return ()=>window.removeEventListener("storage",update);
  },[runtimeOwner,reloadBoard,zerodhaBasketOpen,scoreRevision,openZerodhaBasketPreview,basketFormula]);

  const [usScanAt, setUsScanAt] = useState<string | null>(null);
  const [usRevision, setUsRevision] = useState<BasketScoreRevision | null>(null);
  const activeUsBasketSequence = useRef<number | undefined>(undefined);
  const openIndmoneyBasketPreview = useCallback(async (sequence?: number, previous = false, captureEvidence = false) => {
    if (!captureEvidence) setBasketEvidenceMarket(current => current === "indmoney_us" ? null : current);
    const generation = ++indmoneyPreparation.current;
    const read = scorecardApi(apiService, "indmoney_us");
    activeUsBasketSequence.current = sequence;
    const formula = scoreMatrixFormulaConfig;
    setUsRevision(null);
    setUsScanAt(null);
    setIndmoneyAllocationUniverse([]);
    setIndmoneyBasketHistoryRuns([]);
    setSelectedIndmoneyBasketIds(new Set());
    setIndmoneyBasketDetailsData({ portfolioSnapshot: null, eventsAnalysis: null, threatsAnalysis: null, error: null });
    if (!captureEvidence) setIndmoneyBasketOpen(true);
    setIndmoneyBasketLoading(true);
    setIndmoneyBasketError(null);
    try {
      const [final, stockFlow, events, threats] = await Promise.all([
        sequence && !previous ? read.usBasket(sequence) : read.latestFinal(),
        fetchRebalanceStockFlowSource("indmoneyUs"),
        apiService.indmoneyUsEventsLatest().catch(() => null),
        apiService.indmoneyUsThreatsLatest().catch(() => null),
      ]);
      if (generation !== indmoneyPreparation.current) return;
      if (!final) {
        if (sequence && !previous) recordWorkflowObservation(runtimeOwner, "indmoney_us", sequence, {
          kind: "basket", stage: "basket", status: "waiting",
        });
        setIndmoneyBasketDetailsData({ portfolioSnapshot: stockFlow.portfolioSnapshot, buyHistorySnapshot: stockFlow.portfolioSnapshot, eventsAnalysis: null, threatsAnalysis: null, error: null });
        setIndmoneyBasketError(sequence && !previous
          ? latestUsWorkflow?.sequence === sequence && !activeExecution(latestUsWorkflow.status)
            ? `Workflow #${sequence} ended (${latestUsWorkflow.status}) without an eligible saved basket. Open Stock Flow or view the last published basket.`
            : `Workflow #${sequence} is waiting for eligible saved scorecards. Open Stock Flow or view the last published basket.`
          : "There is no published IndMoney workflow final yet.");
        return;
      }
      if (final.analysis_only) {
        // The exact archived snapshot is for acquisition evidence ONLY; leave
        // the execution snapshot, allocation universe and score revision empty.
        const savedSnapshot = final.snapshot_id
          ? await apiService.indmoneyUsPortfolioSnapshot(final.snapshot_id).catch(() => null) : null;
        if (generation !== indmoneyPreparation.current) return;
        setIndmoneyBasketDetailsData({ portfolioSnapshot: null, buyHistorySnapshot: stockFlow.portfolioSnapshot,
          partialBuyHistory: partialUsBuyHistoryReceipt(final, savedSnapshot, sequence && !previous ? sequence : undefined),
          eventsAnalysis: null, threatsAnalysis: null, error: null });
        setIndmoneyBasketError(final.stage2_coverage?.reason ?? "PARTIAL / ANALYSIS-ONLY — no executable orders");
        return;
      }
      const configured = stockFlow.verifiedUsListings ?? [];
      const mapped = new Set(configured.map(row => row.instrument));
      const missing = [...new Set(final.rows.map(row => row.listing))].filter(listing =>
        !mapped.has(listing) && /^(NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN):[A-Z0-9]{1,24}$/.test(listing));
      const listingRequests = Array.from({ length: Math.ceil(missing.length / 50) }, (_, index) =>
        apiService.indmoneyVerifiedListings(missing.slice(index * 50, index * 50 + 50)).catch(() => null));
      const [runs, savedSnapshot, listingResults] = await Promise.all([
        Promise.all(basketSourceRunIds(final).map(id => apiService.getRun(id))),
        final.snapshot_id ? apiService.indmoneyUsPortfolioSnapshot(final.snapshot_id) : Promise.resolve(null),
        Promise.all(listingRequests),
      ]);
      if (generation !== indmoneyPreparation.current) return;
      const snapshot = savedSnapshot && savedSnapshot.id === final.snapshot_id && final.snapshot_at &&
        Number.isFinite(Date.parse(final.snapshot_at)) && Date.parse(savedSnapshot.captured_at) === Date.parse(final.snapshot_at) ? savedSnapshot : null;
      if (!snapshot) {
        setIndmoneyBasketError(`Workflow #${final.sequence} has no matching saved IndMoney snapshot. Quantities are unavailable.`);
      }
      const verifiedListings = [...configured, ...listingResults.flatMap(result => result?.listings ?? [])];
      const technical = buildTechnicalScanMap(runs);
      const stocks = buildConsensusRows(getLatestMatchingRebalanceRuns(runs, "us"), "us", snapshot, runs, verifiedListings);
      const all = includeFinalListings(stocks, final, true).map(stock => {
        if (stock.usIdentity) return stock;
        const identity = resolveUsIdentity(stock, verifiedListings);
        return {...stock, usIdentity: identity, identityIssue: stock.identityIssue ?? identity.issue};
      });
      const bound = bindIndependentBasket(buildDashboardActionRows(all, "us", technical, formula), final, formula);
      setUsRevision({
        ...bound.revision,
        sourceNotice: final.pending_cards?.length ? `Results from this run. Waiting for ${final.pending_cards.map(card => usBoard ? cardLabel(usBoard, card) : card).join(", ")}.` : final.id == null
          ? `Basket from saved scorecards for workflow #${final.sequence} · Scoring input revision #${final.revision_id}. Final Actionables publication is pending.`
          : undefined,
      });
      setUsScanAt(final.updated_at ?? null);
      setIndmoneyBasketHistoryRuns(runs);
      setIndmoneyAllocationUniverse(bound.rows);
      setIndmoneyBasketDetailsData({
        portfolioSnapshot: snapshot, buyHistorySnapshot: stockFlow.portfolioSnapshot,
        eventsAnalysis: events?.analysis ?? null, threatsAnalysis: threats?.analysis ?? null, error: null,
      });
      if (sequence && !previous) recordWorkflowObservation(runtimeOwner, "indmoney_us", sequence, {
        kind: "basket", stage: "basket", status: final.id == null || final.pending_cards?.length ? "provisional" : "ready",
        revision_id: final.revision_id, final_id: final.id ?? undefined,
        listings: bound.rows.length, pending: final.pending_cards?.length,
      });
      if (snapshot && previous) {
        setIndmoneyBasketError(`Viewing the last published IndMoney basket · workflow #${final.sequence}.`);
      }
    } catch (error) {
      if (generation === indmoneyPreparation.current) {
        setIndmoneyBasketError(`Could not prepare IndMoney basket: ${normalizeError(error)}`);
      }
    } finally {
      if (generation === indmoneyPreparation.current) setIndmoneyBasketLoading(false);
    }
  }, [apiService, runtimeOwner, scoreMatrixFormulaConfig, usBoard, latestUsWorkflow]);

  // Reuse the ordinary preview inputs after a completed workflow. Keep the
  // dialog closed so evidence collection cannot change focus or select orders.
  useEffect(() => {
    if (!runtimeOwner || !isCurrentWorkflowOwner(runtimeOwner) || basketEvidenceMarket ||
        zerodhaBasketOpen || indmoneyBasketOpen || zerodhaBasketPlacing || zerodhaBasketLoading || indmoneyBasketLoading) return;
    const candidates = [
      {portfolio: "india" as const, ready: indiaHistoryReady, workflow: latestIndiaWorkflow, generation: zerodhaPreparation},
      {portfolio: "indmoney_us" as const, ready: usHistoryReady, workflow: latestUsWorkflow, generation: indmoneyPreparation},
    ].filter(({portfolio, ready, workflow}) => ready && workflow?.status === "completed" &&
      (!surface?.market || (surface.market === "zerodha" ? portfolio === "india" : portfolio === "indmoney_us")) &&
      Date.now() - Date.parse(workflow.completed_at ?? workflow.updated_at) < 36 * 3600000);
    const candidate = candidates.find(({portfolio, workflow}) =>
      !basketEvidenceAttempts.current.has(JSON.stringify([runtimeOwner.id, portfolio, workflow?.sequence])));
    if (!candidate?.workflow) return;
    const {portfolio, workflow, generation} = candidate;
    const initial = generation.current;
    const key = JSON.stringify([runtimeOwner.id, portfolio, workflow.sequence]);
    const controller = new AbortController();
    const path = `${URLs.runs.create()}/scorecards/${portfolio}/anti-churning/calibration`;
    apiService.get<{latest_pair?: {sequence: number}}>(path, {signal: controller.signal}).then(value => {
      if (controller.signal.aborted || !isCurrentWorkflowOwner(runtimeOwner) || generation.current !== initial) return;
      basketEvidenceAttempts.current.add(key);
      if (value.latest_pair?.sequence === workflow.sequence) return;
      setBasketEvidenceMarket(portfolio);
      if (portfolio === "india") {
        void openZerodhaBasketPreview({selectedCards: [], liveSequence: workflow.sequence, workflowActive: false}, undefined, true);
      } else {
        void openIndmoneyBasketPreview(workflow.sequence, false, true);
      }
    }).catch(() => { /* A later dashboard read or an opened preview can retry. */ });
    return () => controller.abort();
  }, [runtimeOwner, basketEvidenceMarket, zerodhaBasketOpen, indmoneyBasketOpen, zerodhaBasketPlacing,
    zerodhaBasketLoading, indmoneyBasketLoading, indiaHistoryReady, usHistoryReady, latestIndiaWorkflow, latestUsWorkflow,
    surface?.market, openIndmoneyBasketPreview, openZerodhaBasketPreview]);
  useEffect(() => {
    if (!basketEvidenceMarket) return;
    const expiry = setTimeout(finishBasketEvidence, 120_000);
    return () => clearTimeout(expiry);
  }, [basketEvidenceMarket, finishBasketEvidence]);

  const updateZerodhaBasketBuyThresholdDraft = useCallback((value: string) => {
    setZerodhaBasketBuyThresholdDraft(value);
    const trimmedValue = value.trim();
    if (!trimmedValue) return;

    const parsed = Number(trimmedValue);
    if (!Number.isFinite(parsed)) return;

    setZerodhaBasketBuyThreshold(parsed);
    setZerodhaBasketSubmission(null);

  }, [setZerodhaBasketBuyThreshold, setZerodhaBasketBuyThresholdDraft, zerodhaBasketOrders]);

  const toggleZerodhaBasketOrder = useCallback((id: string) => {
    setSelectedZerodhaBasketIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, [zerodhaBasketOrders]);

  const toggleAllZerodhaBasketOrders = useCallback((ids?: string[]) => {
    const allIds = ids ?? zerodhaBasketOrders.map(order => order.id);
    setSelectedZerodhaBasketIds(current => allIds.every(id => current.has(id)) ? new Set() : new Set(allIds));
  }, [zerodhaBasketOrders]);
  const toggleZerodhaBasketSection = useCallback((action: ActionCategory, ids?: string[]) => {
    const groupIds = ids ?? zerodhaBasketOrders.filter(order => getZerodhaBasketActionForPercent(order) === action).map(order => order.id);
    setSelectedZerodhaBasketIds(current => toggleVisibleSelection(current, groupIds));
  }, [zerodhaBasketOrders]);

  const updateZerodhaBasketOrderKind = useCallback(
    (id: string, orderKind: ZerodhaBasketOrderKind) => {
      setZerodhaBasketSubmission(null);
      setZerodhaBasketOrders((current) =>
        current.map((order) => (order.id === id ? { ...order, orderKind } : order)),
      );
    },
    [],
  );

  const updateZerodhaBasketPercent = useCallback(
    (id: string, percent: ZerodhaBasketOrderPercent) => {
      setZerodhaBasketSubmission(null);
      setSelectedZerodhaBasketIds(current => { const next = new Set(current); next.delete(id); return next; });
      setZerodhaBasketOrders((current) =>
        current.map((order) => (order.id === id ? applyZerodhaBasketPercent(order, percent) : order)),
      );
    },
    [],
  );

  const updateZerodhaBasketUnits = useCallback(
    (id: string, delta: number) => {
      setZerodhaBasketSubmission(null);
      setZerodhaBasketOrders((current) =>
        current.map((order) => (order.id === id ? applyZerodhaBasketUnitDelta(order, delta) : order)),
      );
    },
    [],
  );

  const reviewZerodhaWholeShareChoice = useCallback((id: string, choice: "keep" | "exit") => {
    if (zerodhaBasketPlacing || zerodhaBasketSubmission?.orders.some(order => order.id === id)) return;
    setZerodhaBasketSubmission(null);
    // Reviewing the choice never selects or submits an order.
    setSelectedZerodhaBasketIds(current => { const next = new Set(current); next.delete(id); return next; });
    setZerodhaBasketOrders(current => current.map(order => {
      if (order.id !== id || !order.wholeShareReview || order.currentUnits !== 1) return order;
      return { ...order, wholeShareReview: choice, action: choice === "exit" ? "Sell All" : "Trim", units: choice === "exit" ? 1 : null, amount: choice === "exit" ? order.price : null, percent: choice === "exit" ? 100 : 0 };
    }));
  }, [zerodhaBasketPlacing, zerodhaBasketSubmission]);

  const updateIndmoneyBasketBuyThresholdDraft = useCallback((value: string) => {
    setIndmoneyBasketBuyThresholdDraft(value);
    const trimmedValue = value.trim();
    if (!trimmedValue) return;

    const parsed = Number(trimmedValue);
    if (!Number.isFinite(parsed)) return;

    setIndmoneyBasketBuyThreshold(parsed);

  }, [setIndmoneyBasketBuyThreshold, setIndmoneyBasketBuyThresholdDraft]);

  const toggleIndmoneyBasketOrder = useCallback((id: string) => {
    setSelectedIndmoneyBasketIds(current => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }, []);
  const toggleAllIndmoneyBasketOrders = useCallback((visibleIds?: string[]) => {
    setSelectedIndmoneyBasketIds(current => toggleVisibleSelection(current, visibleIds ?? []));
  }, []);
  const toggleIndmoneyBasketSection = useCallback((action: ActionCategory, visibleIds?: string[]) => {
    const ids = visibleIds ?? [];
    setSelectedIndmoneyBasketIds(current => toggleVisibleSelection(current, ids));
  }, []);

  const refreshZerodhaBasketLtp = useCallback(async () => {
    if (!zerodhaBasketOrders.length) return;
    setZerodhaBasketLtpRefreshing(true);
    setZerodhaBasketSubmission(null);
    setZerodhaBasketError(null);
    try {
      const preparedOrders = await prepareZerodhaBasketOrdersForKite(zerodhaBasketOrders);
      setZerodhaBasketOrders((current) => mergePreparedZerodhaBasketOrders(current, preparedOrders));
      setZerodhaBasketLtpRefreshedAt(new Date().toISOString());
    } catch (error) {
      setZerodhaBasketError(`Could not refresh live LTP: ${normalizeError(error)}`);
    } finally {
      setZerodhaBasketLtpRefreshing(false);
    }
  }, [zerodhaBasketOrders]);

  const changeZerodhaExecutionMode = useCallback((mode: ZerodhaExecutionMode) => {
    setZerodhaExecutionMode(mode);
    setZerodhaBasketSubmission(null);
    setZerodhaBasketError(null);
  }, []);

  const placeSelectedZerodhaBasketOrders = useCallback(async (previewDrafts?: ZerodhaBasketPreviewOrder[]) => {
    if (basketSafety.blockedReason) return;
    if (staleAfterBasketReconciliation || zerodhaBasketPlacing || zerodhaBasketLtpRefreshing || zerodhaOrderSubmissionBlockedReason) {
      setZerodhaBasketError(zerodhaOrderSubmissionBlockedReason ?? "Refresh the basket before placing new orders.");
      return;
    }
    const sourceDrafts = previewDrafts ?? zerodhaBasketOrders;
    const missingIds = [...selectedZerodhaBasketIds].filter(id => !sourceDrafts.some(order => order.id === id));
    if (missingIds.length) { setZerodhaBasketError(`Selected rows missing from the reviewed draft: ${missingIds.join(', ')}. Reopen and review the complete basket.`); return; }
    const selectedOrders = sourceDrafts.filter(order => selectedZerodhaBasketIds.has(order.id)).sort(compareZerodhaBasketOrdersByScore);
    const netPositions = (zerodhaBasketDetailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail | null)?.positions?.net;
    if (selectedOrders.some(order => unsettledDeliveryBuy(order, netPositions))) {
      setZerodhaBasketError(UNSETTLED_DELIVERY_BUY);
      return;
    }
    if (previewDrafts) {
      const errors = selectedOrders.flatMap(order => editableDraftIssues(order).map(reason => `${order.exchange}:${order.symbol}: ${reason}`));
      if (new Set(selectedOrders.map(order => stockIdentity(order.symbol, order.exchange))).size !== selectedOrders.length) errors.push('Duplicate exact listing in selected drafts.');
      if (zerodhaExecutionMode !== 'direct_market' || !getIndiaMarketStatus().open) errors.push('Market drafts require direct broker access during regular market hours; protected LIMIT fallback is not used.');
      if (errors.length) { setZerodhaBasketError(errors.join(' ')); return; }
    }
    const affordabilityIssue = basketAffordabilityIssue(selectedOrders, portfolioParameterMargin(zerodhaBasketDetailsData.portfolioSnapshot, "india"));
    if (affordabilityIssue) { setZerodhaBasketError(affordabilityIssue); return; }
    try { assertWholeShareOrdersReviewed(selectedOrders); }
    catch (error) { setZerodhaBasketError(normalizeError(error)); return; }
    if (!selectedOrders.length) {
      window.alert("Select at least one Zerodha basket row before opening Kite.");
      return;
    }
    if (!previewDrafts) {
      const scoreWarningMessage = buildZerodhaBasketScoreWarningMessage(selectedOrders);
      if (scoreWarningMessage) window.alert(scoreWarningMessage);
    }
    const marketStatus = getIndiaMarketStatus();
    const isPublisherBuySecondStep = zerodhaExecutionMode === "publisher_limit" && zerodhaBasketSubmission?.phase === "sell_first";
    const publisherOrdersForThisStep = isPublisherBuySecondStep ? selectedOrders.filter((order) => order.side === "BUY") : selectedOrders;
    const mixedPublisherSides = zerodhaExecutionMode === "publisher_limit" && !isPublisherBuySecondStep && selectedOrders.some((order) => order.side === "SELL") && selectedOrders.some((order) => order.side === "BUY");
    const orderChunks = chunkZerodhaBasketOrders(mixedPublisherSides ? selectedOrders.filter((order) => order.side === "SELL") : publisherOrdersForThisStep);
    const shouldContinue = window.confirm(
      `${marketStatus.label}

${zerodhaExecutionMode === "direct_market"
  ? `This will place SELL protected MARKET orders first through Kite Connect with market_protection=-1, wait for sell status, refresh margins, then place only affordable BUY orders. Execution is not atomic or guaranteed. Continue?`
  : `This will open protected LIMIT Kite basket tray(s). If both SELL and BUY rows are selected, only SELL trays open first; after you place sells in Kite, click Refresh & Open Buy Basket to reprice and open affordable BUY trays. Continue?`}`,
    );
    if (!shouldContinue) return;

    setZerodhaBasketPlacing(true);
    setZerodhaBasketSubmission(null);
    setZerodhaBasketError(null);

    if (zerodhaExecutionMode === "direct_market") {
      if (!marketStatus.open) {
        setZerodhaBasketPlacing(false);
        setZerodhaBasketError("Protected MARKET orders are available only during regular NSE/BSE trading hours. Switch back to the protected LIMIT basket after market close.");
        return;
      }
      let tag: string | undefined;
      try {
        tag = await basketSafety.begin(zerodhaBasketDetailsData.portfolioSnapshot?.captured_at);
        const response = await apiService.zerodhaPlaceProtectedMarketOrdersSequenced({
          basket_attempt: tag,
          ...(scoreRevision?.finalId ? {buy_history_final_id: scoreRevision.finalId} : {}),
          orders: selectedOrders.map((order) => ({
            tradingsymbol: order.symbol.toUpperCase(),
            exchange: order.exchange.toUpperCase() as "NSE" | "BSE",
            transaction_type: order.side,
            quantity: Math.max(1, Math.floor(order.units ?? 0)),
            product: "CNC",
            validity: "DAY",
            market_protection: ZERODHA_DEFAULT_MARKET_PROTECTION,
            estimated_price: order.price || order.lastPrice || undefined,
            last_price: order.lastPrice || order.price || undefined,
          })),
          sell_first: true,
          wait_for_sell_completion: true,
          safety_buffer_amount: Math.max(50, selectedOrders.filter((order) => order.side === "BUY").reduce((sum, order) => sum + (order.amount ?? 0), 0) * 0.01),
        });
        if (basketResponseIssue(response, selectedOrders)) basketSafety.uncertain(tag);
      } catch (error) {
        if (tag && error instanceof APIError && definitiveBasketRejection(error)) {
          await basketSafety.complete(tag);
          setZerodhaBasketError(normalizeError(error));
        } else if (tag) {
          basketSafety.uncertain(tag);
        } else {
          setZerodhaBasketError(normalizeError(error));
        }
      } finally {
        setZerodhaBasketPlacing(false);
      }
      return;
    }

    const publisherStepOrders = mixedPublisherSides ? selectedOrders.filter((order) => order.side === "SELL") : publisherOrdersForThisStep;
    if (!publisherStepOrders.length) {
      setZerodhaBasketPlacing(false);
      setZerodhaBasketError(isPublisherBuySecondStep ? "No selected BUY rows remain for the second-step buy basket." : "No selected rows to open in Kite.");
      return;
    }
    const kiteTargetPrefix = `zerodha-basket-${Date.now()}`;
    const kiteWindows = orderChunks.map((_, index) => {
      const targetName = `${kiteTargetPrefix}-${index + 1}`;
      return {
        targetName,
        win: window.open("about:blank", targetName),
      };
    });
    if (kiteWindows.some((entry) => !entry.win)) {
      kiteWindows.forEach((entry) => entry.win?.close());
      setZerodhaBasketPlacing(false);
      setZerodhaBasketError(`Your browser blocked one or more Kite basket popups. Allow popups for this site, then try the protected LIMIT basket again. ${orderChunks.length} popup${orderChunks.length === 1 ? "" : "s"} required for the selected rows.`);
      return;
    }
    kiteWindows.forEach((entry) => {
      if (entry.win) entry.win.opener = null;
    });

    try {
      const login = await apiService.zerodhaLoginUrl();
      const apiKey = login.configured ? getZerodhaPublisherApiKey(login.login_url) : null;
      if (!apiKey) {
        kiteWindows.forEach((entry) => entry.win?.close());
        setZerodhaBasketError("Zerodha Kite Publisher is not configured. Add ZERODHA_API_KEY on the backend and try again.");
        return;
      }

      let preparedOrders = await prepareZerodhaBasketOrdersForKite(publisherStepOrders, scoreRevision?.finalId);
      if (isPublisherBuySecondStep) {
        const overview = await apiService.zerodhaPortfolioOverview();
        const refreshedMargin = overview.latest?.available_margin ?? null;
        let remaining = refreshedMargin === null ? 0 : Math.max(0, refreshedMargin - Math.max(50, preparedOrders.reduce((sum, order) => sum + (order.amount ?? 0), 0) * 0.01));
        preparedOrders = preparedOrders.map((order) => {
          if (order.side !== "BUY" || !order.price || order.price <= 0) return order;
          const affordableUnits = Math.min(order.units ?? 0, Math.floor(remaining / order.price));
          remaining -= Math.max(0, affordableUnits) * order.price;
          return { ...order, units: affordableUnits > 0 ? affordableUnits : null, amount: calculateZerodhaBasketAmount(affordableUnits > 0 ? affordableUnits : null, order.price) };
        }).filter((order) => order.side !== "BUY" || ((order.units ?? 0) > 0));
        setZerodhaBasketDetailsData((current) => ({ ...current, portfolioSnapshot: overview.latest }));
      }
      if (!preparedOrders.length) {
        kiteWindows.forEach((entry) => entry.win?.close());
        setZerodhaBasketError("No affordable BUY rows remain after refreshed margin and safety buffer.");
        return;
      }
      setZerodhaBasketOrders((current) => mergePreparedZerodhaBasketOrders(current, preparedOrders));
      setZerodhaBasketLtpRefreshedAt(new Date().toISOString());
      const preparedChunks = chunkZerodhaBasketOrders(preparedOrders);

      let clipboardCopied = false;
      try {
        clipboardCopied = await copyZerodhaKiteBasketToClipboard(preparedOrders, marketStatus.open);
      } catch {
        clipboardCopied = false;
      }

      preparedChunks.forEach((chunk, index) => {
        postZerodhaKiteBasket(apiKey, chunk, marketStatus.open, kiteWindows[index].targetName);
      });

      setZerodhaBasketSubmission({
        executionMode: "publisher_limit",
        redirected: preparedOrders.length,
        basketCount: preparedChunks.length,
        clipboardCopied,
        orders: preparedOrders,
        phase: mixedPublisherSides ? "sell_first" : isPublisherBuySecondStep ? "buy_after_sell" : "single_side",
        messages: mixedPublisherSides ? ["Sell phase opened. After you place the sell basket in Kite, click Refresh & Open Buy Basket."] : isPublisherBuySecondStep ? ["Buy phase opened after refreshed margin sizing."] : [],
      });
    } catch (error) {
      kiteWindows.forEach((entry) => entry.win?.close());
      setZerodhaBasketError(`Could not open the Kite order basket: ${normalizeError(error)}`);
    } finally {
      setZerodhaBasketPlacing(false);
    }
  }, [runtimeOwner, apiService, basketSafety, zerodhaBasketPlacing, zerodhaBasketLtpRefreshing, zerodhaBasketDetailsData.portfolioSnapshot, zerodhaOrderSubmissionBlockedReason, selectedZerodhaBasketIds, zerodhaBasketOrders, zerodhaBasketSubmission?.phase, zerodhaExecutionMode, scoreRevision?.finalId, staleAfterBasketReconciliation]);

  const savedStageReadGeneration = useRef(0);
  const technicalReadScope = useRef<Partial<Record<WorkflowPortfolio, { sequence: number; resultGeneration: number }>>>({});
  const loadLatestIdleStageInfo = useCallback(async () => {
    const generation = ++savedStageReadGeneration.current;
    const latestHistory = (items: AutoRebalanceHistoryItemResponse[]) =>
      items.reduce<AutoRebalanceHistoryItemResponse | null>(
        (latest, item) => !latest || item.sequence > latest.sequence ? item : latest, null);
    const currentRead = () => isCurrentWorkflowOwner(runtimeOwner) && generation === savedStageReadGeneration.current;
    // Run controls need the authoritative latest workflow, not the slower
    // portfolio, threat, recent-run and coverage evidence used by the tiles.
    // Publish each market independently; a slow opposite-market read cannot
    // hold up Run/Pause/Kill. Preserve the owner and pre-start generation fence.
    const publishHistoryStatus = async (portfolio: WorkflowPortfolio, read: ReturnType<typeof apiService.getAutoRebalanceHistory>) => {
      const setReady = portfolio === "zerodha" ? setIndiaHistoryReady : setUsHistoryReady;
      const setLatest = portfolio === "zerodha" ? setLatestIndiaWorkflow : setLatestUsWorkflow;
      try {
        const result = await read;
        if (currentRead()) {
          setLatest(latestHistory(result.items));
          setReady(true);
        }
        return result;
      } catch (error) {
        if (currentRead()) {
          // Do not authorize a new run from a failed status read or erase the
          // last confirmed active workflow's pause/kill controls.
          setReady(false);
          const detail = normalizeError(error).replace(/(?:^|\s+)Please retry[.!]?$/i, "");
          setWorkflowHistoryError(detail ? `Saved workflow history unavailable: ${detail}` : "Saved workflow history unavailable.");
        }
        throw error;
      }
    };
    const historyReads = {
      zerodha: publishHistoryStatus("zerodha", apiService.getAutoRebalanceHistory("india", { limit: 1 })),
      indmoneyUs: publishHistoryStatus("indmoneyUs", apiService.getAutoRebalanceHistory("indmoney_us", { limit: 1 })),
    };
    // Clear a previous read error only when both authoritative reads succeed.
    // Do not wait for unrelated evidence, and do not clear it on a failed poll.
    void Promise.allSettled([historyReads.zerodha, historyReads.indmoneyUs]).then(results => {
      if (currentRead() && results.every(result => result.status === "fulfilled")) setWorkflowHistoryError(null);
    });
    const technicalPatch = (sequence: number, revision: number | null, output: AvailableOutput): Partial<StageInfo> => {
      const counts = output.technical_counts;
      const complete = !output.preview && output.expected > 0 &&
        (counts ? counts.complete : output.covered) === output.expected;
      const evidenceOnly = output.run_id == null || counts?.jobs_dispatched === 0;
      return {
        published: output,
        workflowSequence: sequence,
        sourceRevision: revision ?? undefined,
        evidenceCoverage: `${output.covered}/${output.expected} stocks scored`,
        recommendedStocks: output.covered,
        ...(complete && evidenceOnly ? { runStatus: "completed", partialNotice: null, error: null, errorDetails: undefined } : {}),
      };
    };
    const showTechnical = (portfolio: WorkflowPortfolio, sequence: number, stage: Partial<StageInfo>, patch: Partial<StageInfo>) => {
      const scope = technicalReadScope.current[portfolio];
      if (!isCurrentWorkflowOwner(runtimeOwner) || scope?.sequence !== sequence || generation < scope.resultGeneration) return;
      scope.resultGeneration = generation;
      setStates(current => {
        if (!isCurrentWorkflowOwner(runtimeOwner) || technicalReadScope.current[portfolio] !== scope || generation < scope.resultGeneration) return current;
        const existing = current[portfolio].technical;
        if ((existing.workflowSequence ?? 0) > sequence) return current;
        const executing = workflowExecution.current[portfolio].executing || runningPortfolios[portfolio];
        if (executing && (existing.workflowSequence !== sequence || existing.state === "running" || existing.state === "queued")) return current;
        return { ...current, [portfolio]: { ...current[portfolio], technical: executing
          ? { ...existing, ...patch }
          : { ...stage, ...patch, state: "idle" } } };
      });
    };
    // Recovery publishes after stage history is recorded, and must display even if other reads are slow.
    const readTechnical = async (portfolio: WorkflowPortfolio) => {
      const history = latestHistory((await historyReads[portfolio]).items);
      if (!history || !isCurrentWorkflowOwner(runtimeOwner)) return null;
      const scope = technicalReadScope.current[portfolio];
      if (scope && scope.sequence > history.sequence) return null;
      if (scope?.sequence !== history.sequence) {
        technicalReadScope.current[portfolio] = { sequence: history.sequence, resultGeneration: 0 };
      }
      const api = scorecardApi(apiService, portfolio === "zerodha" ? "india" : "indmoney_us");
      const saved = await api.technicalCoverage(history.sequence);
      if (!isCurrentWorkflowOwner(runtimeOwner)) return null;
      const output = saved.cards.technical;
      if (!output) {
        const current = technicalReadScope.current[portfolio];
        if (current?.sequence === history.sequence) current.resultGeneration = Math.max(current.resultGeneration, generation);
        return { sequence: history.sequence, patch: null, revision: saved.revision_id };
      }
      const stage = summarizeAutoRebalanceHistoryStage(history, "technical", usdInrRate);
      const patch = technicalPatch(history.sequence, saved.revision_id, output);
      showTechnical(portfolio, history.sequence, stage, patch);
      return { sequence: history.sequence, patch, revision: saved.revision_id };
    };
    const technicalReads = {
      zerodha: readTechnical("zerodha").catch(() => null),
      indmoneyUs: readTechnical("indmoneyUs").catch(() => null),
    };
    const [
      zerodhaOverviewResult,
      indmoneyOverviewResult,
      zerodhaThreatResult,
      indmoneyThreatResult,
      runsResult,
      zerodhaHistoryResult,
      indmoneyHistoryResult,
    ] = await Promise.allSettled([
      apiService.zerodhaPortfolioOverview(),
      apiService.indmoneyUsPortfolioOverview(),
      apiService.zerodhaThreatsLatest(),
      apiService.indmoneyUsThreatsLatest(),
      fetchDashboardRecentFullRuns(),
      historyReads.zerodha,
      historyReads.indmoneyUs,
    ]);

    if (!isCurrentWorkflowOwner(runtimeOwner) || generation !== savedStageReadGeneration.current) return;
    const zerodhaOverview =
      zerodhaOverviewResult.status === "fulfilled"
        ? zerodhaOverviewResult.value
        : null;
    const indmoneyOverview =
      indmoneyOverviewResult.status === "fulfilled"
        ? indmoneyOverviewResult.value
        : null;
    const zerodhaThreat =
      zerodhaThreatResult.status === "fulfilled" ? zerodhaThreatResult.value : null;
    const indmoneyThreat =
      indmoneyThreatResult.status === "fulfilled"
        ? indmoneyThreatResult.value
        : null;
    const runs = runsResult.status === "fulfilled" ? runsResult.value : [];
    // A failed history read cannot establish a newer stage result. The other
    // portfolio may still refresh, and the latest holdings count is independent.
    const historyByPortfolio: Record<
      WorkflowPortfolio,
      AutoRebalanceHistoryItemResponse[]
    > = {
      zerodha:
        zerodhaHistoryResult.status === "fulfilled"
          ? zerodhaHistoryResult.value.items
          : [],
      indmoneyUs:
        indmoneyHistoryResult.status === "fulfilled"
          ? indmoneyHistoryResult.value.items
          : [],
    };

    const latestIndia = latestHistory(historyByPortfolio.zerodha);
    const latestUs = latestHistory(historyByPortfolio.indmoneyUs);
    setSavedRunCosts(current => {
      const next = { ...current };
      for (const portfolio of ["zerodha", "indmoneyUs"] as const) {
        const latest = historyByPortfolio[portfolio].reduce<AutoRebalanceHistoryItemResponse | null>(
          (entry, item) => !entry || item.sequence > entry.sequence ? item : entry, null);
        if (!latest) continue;
        const stages = latest.stages.filter(item => COST_BEARING_STAGES.includes(item.stage) &&
          item.status !== "skipped" && (item.provider_count > 0 || item.estimated_cost > 0 ||
            knownCost(item.summary?.cost_usd) || knownCost(item.summary?.cost_inr)));
        next[portfolio] = {
          ...sumRebalanceCosts(stages.map(item => summarizeAutoRebalanceHistoryStage(latest, item.stage, usdInrRate)), usdInrRate),
          sequence: latest.sequence,
        };
      }
      return next;
    });

    const nextByPortfolio = (
      ["zerodha", "indmoneyUs"] as WorkflowPortfolio[]
    ).reduce(
      (acc, portfolio) => {
        const latest = portfolio === "zerodha" ? latestIndia : latestUs;
        if (latest) {
          acc[portfolio] = {} as Record<WorkflowStageKey, Partial<StageInfo>>;
          for (const stage of STAGE_ORDER) {
            const row = latest.stages.find(entry => entry.stage === stage);
            const info: Partial<StageInfo> = row ? summarizeAutoRebalanceHistoryStage(latest, stage, usdInrRate)
              : { workflowSequence: latest.sequence, runStatus: portfolio === "zerodha" ? "not started" : "no saved stage record" };
            if (row?.status === "interrupted" && !row.run_id && !row.job_id && !row.provider_count) info.runStatus = "interrupted before launch";
            if (row?.run_id && stage === "swing") {
              const run = runs.find(run => run.id === row.run_id && run.auto_rebalance_sequence === latest.sequence && run.auto_rebalance_portfolio === latest.portfolio);
              if (run && run.run_jobs?.length) {
                const counts = swingRecommendationCounts(run);
                if (counts.recommendedStocks != null) Object.assign(info, counts);
                info.distinctModels ??= summarizeRun(run).distinctModels;
              }
            }
            if (row && stage === "sync") {
              if (portfolio === "zerodha") {
                const captured = zerodhaOverview?.latest;
                const time = parseTimestampMs(captured?.captured_at);
                const swingStart = latest.stages.find(entry => entry.stage === "swing")?.started_at;
                if (captured && time >= parseTimestampMs(latest.created_at) && time <= parseTimestampMs(swingStart ?? row.completed_at)) {
                  info.portfolioStockCount ??= captured.holdings_count;
                  info.portfolioSnapshotAt ??= captured.captured_at;
                }
              } else if (row.status === "completed" && row.completed_at) {
                const matches = indmoneyOverview?.history.filter(snapshot => snapshot.captured_at === row.completed_at);
                if (matches?.length === 1) {
                  info.portfolioStockCount ??= matches[0].holdings_count;
                  info.portfolioSnapshotAt ??= matches[0].captured_at;
                }
              }
            }
            acc[portfolio][stage] = info;
          }
          return acc;
        }
        const market: SwingTradeMarket =
          portfolio === "zerodha" ? "india" : "us";
        const latestSwingRun = getLatestStageRun(runs, "swing", market);
        const latestRebalanceRun = getLatestStageRun(runs, "rebalance", market);
        const latestTechnicalRun = getLatestStageRun(runs, "technical", market);
        const latestRebalanceRuns = latestRebalanceRun
          ? getLatestMatchingRebalanceRuns(runs, market)
          : [];
        const latestActionablesTimestamp = [
          latestTechnicalRun,
          latestRebalanceRun,
        ]
          .map((run) => (run ? getLatestRunTimestamp(run) : null))
          .filter(Boolean)
          .sort((a, b) => parseTimestampMs(b) - parseTimestampMs(a))[0];
        const latestActionableStocks = latestRebalanceRuns.length
          ? buildConsensusRows(latestRebalanceRuns, market)
          : [];

        const overview =
          portfolio === "zerodha" ? zerodhaOverview : indmoneyOverview;
        const threatResponse =
          portfolio === "zerodha" ? zerodhaThreat : indmoneyThreat;
        const threat = threatResponse?.analysis ?? null;
        const syncStatus =
          portfolio === "zerodha"
            ? "last synced portfolio"
            : (indmoneyOverview?.latest?.parse_status ?? "last snapshot");

        const historyInfo = (stage: WorkflowStageKey) =>
          summarizeAutoRebalanceHistoryStage(
            getLatestAutoRebalanceHistoryItem(historyByPortfolio[portfolio], stage),
            stage,
            usdInrRate,
          );
        const latestHistoryRebalance = historyInfo("rebalance");
        const latestHistoryTechnical = historyInfo("technical");
        const latestHistoryActionables = historyInfo("actionables");
        const historyActionablesTimestamp = [
          latestHistoryActionables.completedAt,
          latestHistoryTechnical.completedAt,
          latestHistoryRebalance.completedAt,
        ]
          .filter((value): value is string => Boolean(value))
          .sort((a, b) => parseTimestampMs(b) - parseTimestampMs(a))[0] ?? null;

        const sync = mergeStageEvidence<Partial<StageInfo>>({
          completedAt: overview?.latest?.captured_at ?? null,
          portfolioSnapshotAt: overview?.latest?.captured_at ?? null,
          runStatus: overview?.latest ? syncStatus : null,
          evidence: overview?.latest ? { kind: "saved", references: [`Portfolio snapshot · ${overview.latest.captured_at}`] } : undefined,
        }, historyInfo("sync"), true);
        sync.portfolioStockCount ??= overview?.latest?.holdings_count;

        acc[portfolio] = {
          pairwise: historyInfo("pairwise"),
          sync,
          swing: mergeStageEvidence(
            { ...summarizeRunForIdleTile(latestSwingRun, usdInrRate),
              ...(latestSwingRun ? swingRecommendationCounts(latestSwingRun) : {}) },
            historyInfo("swing"),
            true,
          ),
          threats: mergeStageEvidence(
            threat
              ? withInrCost(
                  {
                    ...summarizeThreat(threat),
                    evidence: { kind: "saved", references: [`Threat analysis · ${threat.status} · ${threat.updated_at ?? threat.created_at}`, ...(threat.job_id ? [`Job #${threat.job_id}`] : [])] },
                    completedLlms:
                      (threat.status || "").toLowerCase() === "completed" ? 1 : 0,
                    passedLlms:
                      (threat.status || "").toLowerCase() === "completed" ? 1 : 0,
                    failedLlms:
                      (threat.status || "").toLowerCase() === "failed" ? 1 : 0,
                    totalLlms: 1,
                  },
                  usdInrRate,
                )
              : {},
            historyInfo("threats"),
            true,
          ),
          rebalance: mergeStageEvidence(
            summarizeRunForIdleTile(
              latestRebalanceRun,
              usdInrRate,
              latestRebalanceRuns.length
                ? buildConsensusRows(latestRebalanceRuns, market).length
                : null,
            ),
            latestHistoryRebalance,
            true,
          ),
          technical: mergeStageEvidence(
            summarizeRunForIdleTile(
              latestTechnicalRun,
              usdInrRate,
              latestTechnicalRun
                ? countUniqueStocksFromRun(latestTechnicalRun)
                : null,
            ),
            latestHistoryTechnical,
            true,
          ),
          actionables: mergeStageEvidence({
            evidence: latestActionablesTimestamp || historyActionablesTimestamp ? { kind: "derived", references: [
              ...(latestActionablesTimestamp
                ? [latestTechnicalRun, latestRebalanceRun].filter(run => run && getLatestRunTimestamp(run) === latestActionablesTimestamp).map(run => `Timestamp source: run #${run!.id} · ${run!.status} · ${latestActionablesTimestamp}`)
                : [latestHistoryActionables, latestHistoryTechnical, latestHistoryRebalance].filter(info => info.completedAt === historyActionablesTimestamp).flatMap(info => (info.evidence?.references ?? []).map(reference => `Timestamp source: ${reference}`))),
              ...(latestActionableStocks.length
                ? latestRebalanceRuns.map(run => `Stock-count source: run #${run.id} · ${run.status} · ${getLatestRunTimestamp(run) ?? run.created_at}`)
                : ((latestHistoryRebalance.recommendedStocks ? latestHistoryRebalance : latestHistoryTechnical.recommendedStocks ? latestHistoryTechnical : {}).evidence?.references ?? []).map(reference => `Stock-count source: ${reference}`)),
              ...(latestRebalanceRuns.length
                ? latestRebalanceRuns.map(run => `Rebalance-input source: run #${run.id} · ${run.status}`)
                : latestHistoryRebalance.completedAt ? (latestHistoryRebalance.evidence?.references ?? []).map(reference => `Rebalance-input source: ${reference}`) : []),
            ] } : undefined,
            completedAt:
              latestActionablesTimestamp ?? historyActionablesTimestamp,
            runStatus:
              latestActionablesTimestamp || historyActionablesTimestamp
                ? "derived from latest rebalance/technical scan"
                : null,
            rebalanceInputs:
              latestRebalanceRuns.length ||
              (latestHistoryRebalance.completedAt ? 1 : null),
            recommendedStocks:
              latestActionableStocks.length ||
              latestHistoryRebalance.recommendedStocks ||
              latestHistoryTechnical.recommendedStocks ||
              null,
          }, latestHistoryActionables, true),
        };
        return acc;
      },
      {} as Record<
        WorkflowPortfolio,
        Record<WorkflowStageKey, Partial<StageInfo>>
      >,
    );

    await Promise.all((["zerodha","indmoneyUs"] as const).map(async portfolio => {
      const sequence = Math.max(0,...historyByPortfolio[portfolio].map(item=>item.sequence));
      if (!sequence) return;
      const api = scorecardApi(apiService, portfolio === "zerodha" ? "india" : "indmoney_us");
      const latest = portfolio === "zerodha" ? latestIndia : latestUs;
      const [saved, savedTechnical] = await Promise.all([
        api.coverage(sequence).catch(() => null), technicalReads[portfolio],
      ]);
      const technicalStage = nextByPortfolio[portfolio].technical;
      if (!technicalStage.workflowSequence || technicalStage.workflowSequence === sequence) {
        if (savedTechnical?.sequence === sequence) {
          technicalStage.sourceRevision = savedTechnical.revision ?? undefined;
          if (savedTechnical.patch) Object.assign(technicalStage, savedTechnical.patch);
        } else if (saved?.cards.technical) {
          const patch = technicalPatch(sequence, saved.revision_id, saved.cards.technical);
          showTechnical(portfolio, sequence, technicalStage, patch);
          Object.assign(technicalStage, patch);
        }
      }
      if (saved?.merge_error && !saved.revision_id) Object.assign(nextByPortfolio[portfolio].swing, {
        workflowSequence:sequence, sourceMergeError:saved.merge_error,
      });
      if (saved?.revision_id) {
        const swing = nextByPortfolio[portfolio].swing;
        Object.assign(swing, {workflowSequence:sequence, sourceRevision:saved.revision_id, sourceListingCount:saved.listing_count,
          sourceMergeError:null, stage2Partial:saved.stage2_coverage});
        if (!workflowExecution.current[portfolio].executing && !runningPortfolios[portfolio]) {
          const [readiness, pending] = await Promise.all([
            api.parameterReadiness(saved.revision_id).catch(() => null),
            latest?.sequence === sequence && (activeExecution(latest.status) || saved.stage2_coverage)
              ? api.pendingParameterRuns().catch(() => [])
              : [],
          ]);
          if (readiness) {
            swing.sourceMergeRevision = readiness.base_revision_id;
            if (latest?.sequence === sequence && readiness.holdings_as_of) {
              nextByPortfolio[portfolio].sync.portfolioSnapshotAt = readiness.holdings_as_of;
            }
          }
          if (readiness?.uploaded) {
            swing.parameterCsv = { sequence, status: "accepted", revision: readiness.revision_id,
              startedAt: readiness.requested_at, endedAt: readiness.uploaded_at, missing: readiness.coverage?.unavailable.length,
              ruleRecovery: readiness.rule_recovery,
              ...(readiness.listing_breakdown ? {listingBreakdown: readiness.listing_breakdown} : {}) };
          } else if (saved.stage2_coverage && readiness?.requested_at && latest?.sequence === sequence) {
            swing.parameterCsv = { sequence, status: "waiting", startedAt: readiness.requested_at,
              ruleRecovery: readiness.rule_recovery };
          } else if (readiness?.input_state === "recovering" && latest?.sequence === sequence && activeExecution(latest.status)) {
            swing.parameterCsv = { sequence, status: "recovering", startedAt: readiness.requested_at,
              ruleRecovery: readiness.rule_recovery };
          } else if (pending.some(run => run.sequence === sequence && run.base_revision_id === saved.revision_id)) {
            swing.parameterCsv = { sequence, status: "waiting", startedAt: readiness?.requested_at };
          }
        }
      }
      if(saved?.final_summary){
        const f=saved.final_summary;
        const finalSources = Object.fromEntries(Object.entries(saved.cards)
          .filter(([,out]) => out.final_id === f.id).map(([card,out]) => [card,out.used_output_id]));
        const scorecardBoard = portfolio === "zerodha" ? indiaBoard : usBoard;
        const waiting = f.pending_cards?.map(card => scorecardBoard ? cardLabel(scorecardBoard, card) : card).join(", ");
        Object.assign(nextByPortfolio[portfolio].actionables, {
          workflowSequence: sequence, finalSummary: f, finalSources, rebalanceInputs: f.rebalance_inputs,
          recommendedStocks: saved.stage2_coverage ? 0 : f.eligible,
          frozenFinal: {schema: "independent-scorecards-v1", final_id: f.id, workflow_sequence: sequence},
          ...(saved.stage2_coverage ? {runStatus:"PARTIAL / ANALYSIS-ONLY", partialNotice:saved.stage2_coverage.reason,
            stage2Partial:saved.stage2_coverage} : waiting ? {runStatus: "Results updating", partialNotice: `Results available. Waiting for ${waiting}.`} : {}),
        });
      }
      for(const card of ["pairwise","rebalance","threats"] as const){
        const output=saved?.cards[card];
        if(!output) continue;
        const stage=nextByPortfolio[portfolio][card];
        if(stage.workflowSequence && stage.workflowSequence!==sequence) continue;
        stage.published=output;
        if(card==="threats") {
          if (portfolio === "indmoneyUs" && output.run_id != null) {
            const run = await apiService.getRun(output.run_id).catch(() => null);
            if (run?.id === output.run_id) Object.assign(stage, getRunProgress(run), { lastRunId: run.id });
          }
          stage.threatCounts={diagnostics:output.threat_diagnostics,expected:output.expected,returned:output.threat_returned??0,scored:output.covered,complete:output.threat_complete??0,...output.threat_counts,status:output.threat_status??"unassessed"};
        }
        stage.evidenceCoverage=`${output.covered}/${output.expected} ${card==="pairwise"?"pairs judged":"stocks scored"}`;
        stage.workflowSequence=sequence;
      }
    }));
    setStates((current) => {
      if (!isCurrentWorkflowOwner(runtimeOwner) || generation !== savedStageReadGeneration.current) return current;
      const next = { ...current };
      (["zerodha", "indmoneyUs"] as WorkflowPortfolio[]).forEach((portfolio) => {
        next[portfolio] = { ...current[portfolio] };
        STAGE_ORDER.forEach((stage) => {
          const existing = current[portfolio][stage];
          const incoming = nextByPortfolio[portfolio][stage];
          if (workflowExecution.current[portfolio].executing || runningPortfolios[portfolio]) {
            // Older US runs kept the snapshot capture time but omitted the count.
            if (portfolio === "indmoneyUs" && stage === "sync" && existing.state === "completed"
                && existing.portfolioStockCount == null && existing.completedAt) {
              const matches = indmoneyOverview?.history.filter(snapshot => snapshot.captured_at === existing.completedAt);
              if (matches?.length === 1) {
                next[portfolio].sync = { ...existing, portfolioStockCount: matches[0].holdings_count };
              }
            }
            return;
          }
          const latest = portfolio === "zerodha" ? latestIndia : latestUs;
          if (latest) {
            if ((existing.workflowSequence ?? 0) <= latest.sequence) {
              if (stage === "technical" && !incoming.published && existing.published && existing.workflowSequence === latest.sequence &&
                  (!incoming.sourceRevision || incoming.sourceRevision === existing.sourceRevision)) return;
              next[portfolio][stage] = { ...incoming, state: "idle" };
            }
            return;
          }
          if (portfolio === "zerodha") return;
          if (existing.state === "running" || existing.state === "queued") return;
          const existingAt = parseTimestampMs(existing.completedAt ?? existing.endedAt);
          const incomingAt = parseTimestampMs(incoming.completedAt);
          const knownStockCount = incoming.portfolioStockCount ?? existing.portfolioStockCount;
          const snapshotCount = stage === "sync" && knownStockCount != null
            ? { portfolioStockCount: knownStockCount }
            : {};
          // Replace one run's evidence atomically: spreading the prior stage leaks
          // old errors and partial counts into a new successful result.
          const historyAvailable = indmoneyHistoryResult.status === "fulfilled";
          next[portfolio][stage] = historyAvailable && incoming.evidence && incomingAt > 0 && incomingAt >= existingAt
            ? { ...incoming, ...snapshotCount, state: "idle" }
            : { ...existing, ...snapshotCount };
        });
      });
      return next;
    });
  }, [apiService, runtimeOwner, usdInrRate, runningPortfolios]);

  useEffect(() => {
    const refreshSavedEvidence = () => {
      if (document.visibilityState === "visible") {
        void loadLatestIdleStageInfo().catch(() => {
          // Do not turn unavailable history into blank or successful output.
        });
      }
    };
    const timeoutId = window.setTimeout(refreshSavedEvidence, 0);
    window.addEventListener("focus", refreshSavedEvidence);
    window.addEventListener(boardEvent("india"), refreshSavedEvidence);
    window.addEventListener(boardEvent("indmoney_us"), refreshSavedEvidence);
    return () => {
      window.clearTimeout(timeoutId);
      window.removeEventListener("focus", refreshSavedEvidence);
      window.removeEventListener(boardEvent("india"), refreshSavedEvidence);
      window.removeEventListener(boardEvent("indmoney_us"), refreshSavedEvidence);
    };
  }, [loadLatestIdleStageInfo]);

  const technicalRecoveryActive = [states.zerodha, states.indmoneyUs].some(({ technical }) =>
    ["scheduled", "recovering"].includes(technical.published?.technical_recovery?.state ?? ""));
  const pairRecoveryActive = (["zerodha", "indmoneyUs"] as const).some(portfolio => {
    const pair = states[portfolio].pairwise.published;
    return pair?.preview || activePairRecovery(pair?.recovery);
  });
  useEffect(() => {
    const activeSaved = (latestIndiaWorkflow && activeExecution(latestIndiaWorkflow.status)) ||
      (surface?.market !== "zerodha" && latestUsWorkflow && activeExecution(latestUsWorkflow.status));
    if (!activeSaved && !technicalRecoveryActive && !pairRecoveryActive) return;
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadLatestIdleStageInfo().catch(() => {});
    }, 15000);
    return () => window.clearInterval(interval);
  }, [latestIndiaWorkflow?.status, latestUsWorkflow?.status, surface?.market, technicalRecoveryActive, pairRecoveryActive, loadLatestIdleStageInfo]);

  useEffect(() => {
    if (!runningPortfolios.zerodha && !runningPortfolios.indmoneyUs) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (workflowExecution.current.zerodha.executing || workflowExecution.current.indmoneyUs.executing) { event.preventDefault(); event.returnValue = ""; }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [runningPortfolios]);

  const updateStage = useCallback(
    (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      info: Partial<StageInfo>,
    ) => {
      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
      setStates((current) => {
        if (!isCurrentWorkflowOwner(runtimeOwner)) return current;
        const next = {
          ...current,
          [portfolio]: {
            ...current[portfolio],
            [stage]: { ...current[portfolio][stage], evidence: undefined, ...info,
              workflowSequence: info.workflowSequence ?? activeAutoRebalanceMetadataRef.current[portfolio]?.auto_rebalance_sequence ?? current[portfolio][stage].workflowSequence },
          },
        };
        return next;
      });
    },
    [runtimeOwner, ],
  );

  const getAuditSession = useCallback((
    portfolio: WorkflowPortfolio,
    metadata: AutoRebalanceRunMetadata,
  ) => {
    const key = autoRebalanceAuditKey(metadata);
    const existing = auditSessionsRef.current[portfolio];
    if (existing?.key === key) return existing;
    // These closures retain this run's identity through retries and teardown.
    const captured = { ...metadata };
    const session = new AutoRebalanceAuditSession(captured, {
      persist: (stage, payload) => apiService.updateAutoRebalanceStage(
        captured.auto_rebalance_portfolio,
        captured.auto_rebalance_sequence,
        stage,
        payload,
      ),
      read: () => apiService.getAutoRebalanceHistoryDetail(
        captured.auto_rebalance_portfolio,
        captured.auto_rebalance_sequence,
      ),
      delay: sleep,
      onFailure: (stage, error) => {
        console.error("Could not persist auto-rebalance stage audit", key, stage, error);
      },
      onChange: (state) => {
        if (auditSessionsRef.current[portfolio]?.key !== key) return;
        setAuditStates((current) => ({ ...current, [portfolio]: state }));
      },
    });
    auditSessionsRef.current[portfolio] = session;
    return session;
  }, [apiService, ]);

  const recordAutoRebalanceStage = useCallback(
    async (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      status:
        | "processing"
        | "completed"
        | "partial"
        | "failed"
        | "skipped"
        | "paused"
        | "cancelled"
        | "interrupted",
      info: Partial<StageInfo> = {},
      links?: { runId?: number | null; jobId?: number | null },
    ) => {
      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
      const metadata = activeAutoRebalanceMetadataRef.current[portfolio];
      if (!metadata) return;
      const payload = {
        status,
        run_id: links?.runId ?? info.lastRunId ?? null,
        job_id: links?.jobId ?? null,
        summary: {
          run_status: info.runStatus ?? null,
          provider: info.provider ?? null,
          model: info.model ?? null,
          completed_llms: info.completedLlms ?? null,
          total_llms: info.totalLlms ?? null,
          passed_llms: info.passedLlms ?? null,
          partial_llms: info.partialLlms ?? null,
          partial_notice: info.partialNotice ?? null,
          failed_llms: info.failedLlms ?? null,
          recommended_stocks: info.recommendedStocks ?? null,
          ...(info.commonStocks != null ? { common_stocks: info.commonStocks } : {}),
          rebalance_inputs: info.rebalanceInputs ?? null,
          ...(info.portfolioStockCount != null ? { portfolio_stock_count: info.portfolioStockCount } : {}),
          ...(info.portfolioSnapshotAt ? { portfolio_snapshot_at: info.portfolioSnapshotAt } : {}),
          ...(info.finalInputs ? { final_inputs: info.finalInputs } : {}),
          ...(info.evidenceCoverage ? { evidence_coverage: info.evidenceCoverage } : {}),
          ...(info.distinctModels != null ? { distinct_models: info.distinctModels } : {}),
          ...(info.pairCoverage ? { pair_coverage: info.pairCoverage } : {}),
          ...(info.portfolioThreat ? { portfolio_threat: info.portfolioThreat } : {}),
          ...(info.frozenFinal ? { frozen_final: info.frozenFinal } : {}),
          cost_incomplete: info.costIncomplete ?? false,
          cost_usd: info.costUsd ?? null,
          cost_inr: info.costInr ?? null,
        },
        error_message: info.error ?? null,
        started_at: stage === "sync" || stage === "actionables" ? undefined : info.startedAt ?? undefined,
        completed_at: stage === "sync" || stage === "actionables" ? undefined : info.completedAt ?? info.endedAt ?? undefined,
      };
      return getAuditSession(portfolio, metadata).record(stage as AutoRebalanceStageKey, payload);
    },
    [runtimeOwner, getAuditSession],
  );

  const resetPortfolio = useCallback((portfolio: WorkflowPortfolio) => {
    // Invalidate reads started before the Run click, including before reservation.
    savedStageReadGeneration.current += 1;
    setWorkflowHistoryError(null);
    setStates((current) => ({
      ...current,
      [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
        // Saved evidence remains in audit/history, never in a new run's cells.
        acc[stage] = { state: "idle" };
        return acc;
      }, {} as WorkflowState),
    }));
  }, []);

  const completeSkippedStage = useCallback(
    (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      note = "Using latest saved output",
    ) => {
      const timestamp = new Date().toISOString();
      updateStage(portfolio, stage, {
        state: specificMode[portfolio] ? "idle" : "completed",
        ...(specificMode[portfolio]
          ? {}
          : {
              startedAt: timestamp,
              endedAt: timestamp,
              completedAt: timestamp,
            }),
        runStatus: note,
        error: null,
      });
      void recordAutoRebalanceStage(
        portfolio,
        stage,
        "skipped",
        {
          startedAt: timestamp,
          endedAt: timestamp,
          completedAt: timestamp,
          runStatus: note,
        },
      );
    },
    [recordAutoRebalanceStage, specificMode, updateStage],
  );

  const markRunning = useCallback(
    (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      extra?: Partial<StageInfo>,
    ) => {
      const timestamp = new Date().toISOString();
      updateStage(portfolio, stage, {
        state: "running",
        startedAt: timestamp,
        endedAt: null,
        completedAt: null,
        error: null,
        errorDetails: [],
        lastRunId: null, activeRunId: null, recommendedStocks: null, commonStocks: null, jobId: null, workflowSequence: null,
        passedLlms: 0, partialLlms: 0, failedLlms: 0, completedLlms: 0,
        partialNotice: null, exportStatus: null, costUsd: null, costInr: null, costIncomplete: false,
        provider: null, model: null, runStatus: "processing", totalLlms: null,
        rebalanceInputs: null, frozenFinal: undefined,
        ...extra,
      });
      void recordAutoRebalanceStage(portfolio, stage, "processing", {
        startedAt: timestamp,
        ...extra,
      });
    },
    [recordAutoRebalanceStage, updateStage],
  );

  const markCompleted = useCallback(
    (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      info: Partial<StageInfo>,
    ) => {
      const timestamp = new Date().toISOString();
      const infoWithInrCost = withInrCost(info, verifiedRate);
      updateStage(portfolio, stage, {
        state: "completed",
        endedAt: timestamp,
        completedAt: infoWithInrCost.completedAt ?? timestamp,
        activeRunId: null,
        ...infoWithInrCost,
      });
      return recordAutoRebalanceStage(
        portfolio,
        stage,
        infoWithInrCost.runStatus?.toLowerCase() === "partial"
          ? "partial"
          : "completed",
        {
        ...infoWithInrCost,
        startedAt: infoWithInrCost.startedAt,
        endedAt: infoWithInrCost.endedAt ?? timestamp,
        completedAt: infoWithInrCost.completedAt ?? timestamp,
        },
      );
    },
    [recordAutoRebalanceStage, updateStage, verifiedRate],
  );

  // Poll ownership changes only with execution identity, never progress/cost/display updates.
  const runningPortfolio = runningPortfolios.indmoneyUs ? "indmoneyUs" : null;
  const restoredUsSequence = activeAutoRebalanceMetadata.indmoneyUs?.auto_rebalance_sequence;
  const restoredUsCanPoll = restoredUsSequence != null && latestUsWorkflow?.sequence === restoredUsSequence
    && activeExecution(latestUsWorkflow.status);
  const restoredPollingIdentity = JSON.stringify([restoredUsCoordinatorReady, usHistoryReady, restoredUsCanPoll, restoredUsSequence, runningPortfolio, runningPortfolio ? STAGE_ORDER.map(stage => [stage, states[runningPortfolio][stage].state, states[runningPortfolio][stage].activeRunId ?? null]) : null]);
  const restoredPollingContext = useRef({ states, updateStage, usdInrRate: verifiedRate });
  restoredPollingContext.current = { states, updateStage, usdInrRate: verifiedRate };
  useEffect(() => {
    const { states, updateStage } = restoredPollingContext.current;
    if (!runningPortfolio) return;
    // The visible workflow is driven by runWorkflow while this tab is open.
    // Its stages briefly hand off from a completed job to the next queued job;
    // treating that normal gap as a restored/abandoned session clears the run
    // controls and strands the remaining stages.
    const execution = workflowExecution.current[runningPortfolio];
    if (execution.executing || !usHistoryReady || !restoredUsCoordinatorReady) return;
    if (!restoredUsCanPoll) {
      execution.jobs = [];
      setRunningPortfolio(runningPortfolio, false);
      return;
    }
    const runningEntries = STAGE_ORDER.flatMap((stage) => {
      const info = states[runningPortfolio][stage];
      return info.state === "running" && info.activeRunId
        ? [{ stage, runId: info.activeRunId }]
        : [];
    });
    if (runningEntries.length === 0) {
      // A second tab, route navigation, or a restored document owns no
      // execution authority. The parent remains active until an authoritative
      // worker/coordinator result or an explicit user cancellation. In
      // particular, queued rule-screen workers may have no AI run ID at all.
      const waiting = STAGE_ORDER.find(stage =>
        ["queued", "running"].includes(states[runningPortfolio][stage].state));
      if (waiting) updateStage(runningPortfolio, waiting, {
        partialNotice: "Observing a saved workflow. The execution coordinator is not attached to this tab; no new stage has been launched here. Existing worker results remain available. Use the original coordinator or explicitly cancel the workflow.",
      });
    }

    if (!runningEntries.length) return;
    execution.jobs = runningEntries.map(({ stage, runId }) => ({
      kind: stage === "threats" ? "job" : "run",
      id: runId,
    }));

    let cancelled = false;
    let inFlight = false;
    const poll = async () => {
      if (cancelled || inFlight || !isCurrentWorkflowOwner(runtimeOwner)) return;
      inFlight = true;
      const { updateStage, usdInrRate } = restoredPollingContext.current;
      try {
      await Promise.allSettled(
        runningEntries.map(async ({ stage, runId }) => {
          if (stage === "threats") {
            const analysis = await apiService.indmoneyUsThreatJob(runId);
            if (cancelled) return;
            const status = (analysis.status || "").toLowerCase();
            updateStage(runningPortfolio, stage, {
              ...withInrCost(summarizeThreat(analysis), usdInrRate),
              completedLlms: ["completed", "partial", "failed"].includes(status) ? 1 : 0,
              passedLlms: status === "completed" ? 1 : 0,
              partialLlms: status === "partial" ? 1 : 0,
              failedLlms: status === "failed" ? 1 : 0,
              totalLlms: 1,
            });
            if (status === "completed") {
              updateStage(runningPortfolio, stage, {
                state: "completed", activeRunId: null,
                ...summarizeThreat(analysis),
                completedLlms: 1,
                passedLlms: 1,
                failedLlms: 0,
                totalLlms: 1,
              });
            } else if (status === "failed") {
              updateStage(runningPortfolio, stage, {
                state: "failed",
                endedAt: new Date().toISOString(),
                error: analysis.error_message ?? "Threats scan failed.",
                runStatus: analysis.status,
              });
            }
            return;
          }

          const run = await apiService.getRun(runId);
          if (cancelled) return;
          const status = (run.status || "").toLowerCase();
          const market: SwingTradeMarket = "us";
          const runSummary = withInrCost(
            {
              ...summarizeRun(run),
              ...getRunProgress(run),
              lastRunId: run.id,
              recommendedStocks:
                stage === "technical"
                  ? countUniqueStocksFromRun(run)
                  : stage === "rebalance"
                    ? buildConsensusRows(
                        getLatestMatchingRebalanceRuns([run], market),
                        market,
                      ).length || null
                    : undefined,
              ...(stage === "swing" ? swingRecommendationCounts(run) : {}),
            },
            usdInrRate,
          );
          updateStage(runningPortfolio, stage, runSummary);
          if (status === "completed" || status === "partial") {
            updateStage(runningPortfolio, stage, {
              state: "completed", activeRunId: null,
              ...runSummary,
            });
          } else if (status === "failed") {
            updateStage(runningPortfolio, stage, {
              ...runSummary,
              state: "failed",
              endedAt: new Date().toISOString(),
              error: summarizeRun(run).error ?? `Run #${run.id} failed.`,
            });
          }
        }),
      );
      } finally { inFlight = false; }
    };

    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  // Execution identity is the only restart trigger; current callbacks live in the ref above.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restoredPollingIdentity]);

  const loadInputCandidates = useCallback(
    async (portfolio: WorkflowPortfolio, stage: InputSelectionStage) => {
      setInputCandidatesLoading(true);
      setInputCandidatesError(null);
      try {
        const market: SwingTradeMarket =
          portfolio === "zerodha" ? "india" : "us";
        const nextCandidate = buildNextCandidate(stage, market);
        let candidates: InputSelectionCandidate[] = [nextCandidate];

        if (stage === "threats") {
          const overview =
            portfolio === "zerodha"
              ? await apiService.zerodhaPortfolioOverview()
              : await apiService.indmoneyUsPortfolioOverview();
          if (overview.latest) {
            candidates.push({
              id: `portfolio:${portfolio}:latest`,
              source: "run-job",
              label:
                portfolio === "zerodha"
                  ? "Latest Zerodha portfolio snapshot"
                  : "Latest INDmoney US snapshot",
              jobNo: "Latest snapshot",
              timestamp: overview.latest.captured_at ?? null,
              status:
                portfolio === "zerodha"
                  ? "synced"
                  : (("parse_status" in overview.latest
                      ? overview.latest.parse_status
                      : null) ?? "parsed"),
              costUsd: null,
              error: null,
              content: JSON.stringify(overview.latest, null, 2),
              market,
            });
          }
        } else if (stage === "swing") {
          candidates = [{...nextCandidate, content: swingPrompts[portfolio]}];
        } else if (stage !== "actionables") {
          const runs = await fetchDashboardRecentFullRuns();
          if (stage === "rebalance") {
            candidates = candidates.concat(
              buildRunJobCandidates(
                sortRunsByLatestTimestamp(
                  runs
                    .filter((run) =>
                      isAnalysisRunForStage(run, "swing", market),
                    ),
                ),
                "Swing Scan",
                market,
              ),
            );
          } else if (stage === "technical") {
            candidates = candidates.concat(
              buildRunJobCandidates(
                sortRunsByLatestTimestamp(
                  runs.filter((run) => isCompletedRebalanceRun(run, market)),
                ),
                "Rebalance Scan",
                market,
              ),
            );
          }
        }

        setInputCandidates(candidates);
        // Loading options is read-only: retain Next, explicit jobs, and empty selections.

      } finally {
        setInputCandidatesLoading(false);
      }
    },
    [apiService, swingPrompts],
  );

  const openInputSelection = useCallback(
    (portfolio: WorkflowPortfolio, stage: WorkflowStageKey) => {
      if (
        stage !== "threats" &&
        stage !== "swing" &&
        stage !== "rebalance" &&
        stage !== "technical" &&
        stage !== "actionables"
      )
        return;
      const inputStage = stage as InputSelectionStage;
      setInputDialog({ portfolio, stage: inputStage });
      void loadInputCandidates(portfolio, inputStage).catch((error) => {
        setInputCandidates([]);
        setInputCandidatesError(normalizeError(error));
        window.alert(
          `Could not load selectable inputs: ${normalizeError(error)}`,
        );
      });
    },
    [loadInputCandidates],
  );

  const toggleInputCandidate = useCallback(
    (id: string) => {
      if (!inputDialog) return;
      setSelectedInputs((current) => {
        const nextSet = new Set(
          current[inputDialog.portfolio][inputDialog.stage],
        );
        if (nextSet.has(id)) nextSet.delete(id);
        else nextSet.add(id);
        return {
          ...current,
          [inputDialog.portfolio]: {
            ...current[inputDialog.portfolio],
            [inputDialog.stage]: nextSet,
          },
        };
      });
    },
    [inputDialog],
  );

  const toggleAllInputCandidates = useCallback(() => {
    if (!inputDialog) return;
    setSelectedInputs((current) => {
      const allSelected = inputCandidates.every((candidate) =>
        current[inputDialog.portfolio][inputDialog.stage].has(candidate.id),
      );
      return {
        ...current,
        [inputDialog.portfolio]: {
          ...current[inputDialog.portfolio],
          [inputDialog.stage]: allSelected
            ? new Set()
            : new Set(inputCandidates.map((candidate) => candidate.id)),
        },
      };
    });
  }, [inputDialog, inputCandidates]);

  const resetDefaultInputCandidates = useCallback(() => {
    if (!inputDialog) return;
    const nextCandidateId = `${inputDialog.stage}:next`;
    const defaultIds = [nextCandidateId];
    setSelectedInputs((current) => ({
      ...current,
      [inputDialog.portfolio]: {
        ...current[inputDialog.portfolio],
        [inputDialog.stage]: new Set(defaultIds),
      },
    }));
  }, [inputCandidates, inputDialog]);

  const waitForRunWithStageHandling = useCallback(
    async (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
      runId: number,
      backendScored = false,
      onProgress?: (run: RunResponse) => void,
    ) => {
      const execution = workflowExecution.current[portfolio];
      execution.jobs = [
        ...execution.jobs.filter(
          (entry) => !(entry.kind === "run" && entry.id === runId),
        ),
        { kind: "run", id: runId },
      ];
      updateStage(portfolio, stage, { activeRunId: runId });
      void recordAutoRebalanceStage(
        portfolio,
        stage,
        "processing",
        { activeRunId: runId },
        { runId },
      );

      let run: RunResponse;
      try {
        run = await waitForRunCompletion(
          runId,
          (progressRun) => {
            updateStage(portfolio, stage, getRunProgress(progressRun));
            onProgress?.(progressRun);
          },
          () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner),
        );
      } catch (error) {
        if (error instanceof APIError && error.status === 401) {
          updateStage(portfolio, stage, {
            state: "failed",
            endedAt: new Date().toISOString(),
            runStatus: "auth expired",
            error:
              "Dashboard authentication expired while polling. The worker job may still have completed and saved output in the background; refresh/sign in again before verifying the result.",
          });
          throw new Error(
            "Dashboard authentication expired while polling. The worker job may still complete in the background; refresh/sign in again and open View Output or the stage screen to verify saved results.",
          );
        }
        throw error;
      }
      const status = (run.status || "").toLowerCase();
      if (status === "completed" || status === "partial" || (backendScored && status === "failed")) return run;

      const progress = getRunProgress(run);
      const failureSummary = summarizeRun(run);
      // The progress poll intentionally carries only counters. Before throwing
      // a terminal failure, copy the full saved job/provider diagnostics into
      // the stage so the modal never has to reconstruct them from a generic
      // JavaScript Error.
      updateStage(portfolio, stage, {
        ...failureSummary,
        ...progress,
        state: "failed",
        activeRunId: null,
        lastRunId: run.id,
        endedAt: getLatestRunTimestamp(run),
      });
      const error = failureSummary.error;
      throw new Error(
        `Run #${runId} ended with status "${run.status}". Completed so far: ${progress.completedLlms}/${progress.totalLlms} LLMs.${error ? ` Error: ${error}` : ""}`,
      );
    },
    [runtimeOwner, recordAutoRebalanceStage, updateStage],
  );

  const showStageLlmInfo = useCallback(async (portfolio: WorkflowPortfolio, stage: WorkflowStageKey) => {
    if (!isModelStage(stage)) return;
    const requestId = ++llmDialogRequestRef.current;
    const prompt = swingPrompts[portfolio];

    setLegacyKeys(null);
    setModelSaveError(null);
    setLlmDialogStage(stage);
    setLlmDialogPortfolio(portfolio);
    setLlmDialogProviders([]);
    setLlmDialogSelectedKeys(new Set());
    setLlmDialogMultipliers({});
    setLlmDialogHistoricalCosts({});
    setLlmDialogError(null);
    setLlmDialogLoading(true);

    // Cost history is optional display data. It must never prevent a user from
    // choosing models, even when the history endpoint is temporarily unavailable.
    const historicalCostsPromise = loadStageHistoricalCostMapInr(
      stage,
      portfolio,
      usdInrRate,
    );

    let lastProviderError: unknown = null;
    try {
      let providers: ProviderInfo[] | null = null;
      for (let attempt = 0; attempt < 2 && !providers; attempt += 1) {
        try {
          providers = await apiService.getProviders({ prompt });
        } catch (error) {
          lastProviderError = error;
          if (attempt === 0) await sleep(350);
        }
      }
      if (!providers) throw lastProviderError ?? new Error("Provider models are unavailable.");

      const saved = await loadModelPreferences();
      if (requestId !== llmDialogRequestRef.current) return;
      const targetKeys = resolveStageModelKeys(stage, saved, portfolio);
      const previous = saved[stage] === undefined ? previousBrowserSelection(stage) : null;
      const compatible = new Set(getCompatibleTargets(providers).map(targetKey));
      if (previous && previous.every(key => compatible.has(key)) && JSON.stringify(previous) !== JSON.stringify(targetKeys)) {
        setLegacyKeys(previous);
      }
      setLlmDialogProviders(providers);
      setLlmDialogSelectedKeys(new Set(targetKeys));
      setLlmDialogMultipliers(getSelectionMultipliers(targetKeys));

      void historicalCostsPromise
        .then((historicalCosts) => {
          if (requestId === llmDialogRequestRef.current) {
            setLlmDialogHistoricalCosts(historicalCosts);
          }
        })
        .catch(() => {
          // Historical cost estimates are best-effort only.
        });
    } catch (error) {
      if (requestId === llmDialogRequestRef.current) {
        setLlmDialogError(normalizeError(error));
      }
    } finally {
      if (requestId === llmDialogRequestRef.current) {
        setLlmDialogLoading(false);
      }
    }
  }, [apiService, loadModelPreferences, usdInrRate, swingPrompts]);

  const showStageOutput = useCallback(
    async (portfolio: WorkflowPortfolio, stage: WorkflowStageKey, requestedRunId?: number) => {
      const title = `${portfolio === "zerodha" ? "Zerodha India" : "INDmoney US"} · ${STAGE_METADATA[stage].idle} Output`;
      const requestId = ++outputRequestRef.current;
      const routeUrl = getStageOutputRoute(portfolio, stage);
      setOutputDialog({
        portfolio,
        stage,
        requestedRunId,
        title,
        body: "",
        loading: stage !== "actionables",
        error: null,
        routeUrl,
        run: null,
      });
      try {
        const market: SwingTradeMarket =
          portfolio === "zerodha" ? "india" : "us";
        let body = "No saved output is available yet.";
        let savedAt: string | null = null;
        let provenance: string | null = null;
        let savedError: string | null = null;
        let selectedRun: RunResponse | null = null;
        if (stage === "sync") {
          const overview =
            portfolio === "zerodha"
              ? await apiService.zerodhaPortfolioOverview()
              : await apiService.indmoneyUsPortfolioOverview();
          body = overview.latest ? JSON.stringify(overview.latest, null, 2) : "No saved portfolio snapshot is available yet.";
          savedAt = overview.latest?.captured_at ?? null;
          provenance = overview.latest ? `Portfolio snapshot · ${overview.latest.snapshot_date} · ${overview.latest.source}` : null;
        } else if (stage === "threats") {
          const latest = requestedRunId ? (portfolio === "zerodha"
            ? await apiService.zerodhaThreatJob(requestedRunId) : await apiService.indmoneyUsThreatJob(requestedRunId))
            : (portfolio === "zerodha" ? await apiService.zerodhaThreatsLatest() : await apiService.indmoneyUsThreatsLatest()).analysis;
          savedAt = latest?.updated_at ?? latest?.created_at ?? null;
          provenance = latest ? `Job #${latest.job_id} · ${latest.provider}/${latest.model} · ${latest.status}` : null;
          if (latest?.error_message && !latest.report) savedError = latest.error_message;
          body = latest?.report?.raw_markdown?.trim() ||
            (latest?.report ? JSON.stringify(latest.report, null, 2) :
              latest ? `Saved job status: ${latest.status}. No report text has been saved for this job.` :
              "No saved threat output is available yet.");
        } else if (stage === "actionables") {
          body =
            "Final Actionables are rendered in the dashboard output tables below. Use the section anchor to inspect the latest India and US actionable rows.";
        } else {
          const runs = await fetchAllFullRuns();
          selectedRun = sortRunsByLatestTimestamp(
            runs.filter((run) => {
              if (requestedRunId !== undefined && run.id !== requestedRunId) return false;
              if (stage === "swing")
                return isAnalysisRunForStage(run, "swing", market);
              if (stage === "rebalance")
                return isCompletedRebalanceRun(run, market);
              if (stage === "technical")
                return isTechnicalScanRun(run, market);
              return false;
            }),
          )[0];
          savedAt = selectedRun ? getLatestRunTimestamp(selectedRun) : null;
          provenance = selectedRun ? `Run #${selectedRun.id}` : null;
          const jobs =
            selectedRun?.run_jobs?.map((link) => link.job).filter(Boolean) ?? [];
          body = jobs.length
            ? [
                `## Last run summary\n${selectedRun ? getRunOutputSummary(selectedRun, usdInrRate) : "Not available"}`,
                jobs
                  .map(
                    (job) =>
                      `# ${selectedRun ? getRunOutputDisplayLabel(selectedRun) : "Run"} / Job ${job?.id} · ${job?.provider ?? "LLM"}/${job?.model ?? "model"}\n\n${job?.response?.trim() || job?.error_message || "No response text saved."}`,
                  )
                  .join("\n\n---\n\n"),
              ].join("\n\n---\n\n")
            : "No saved LLM output is available yet.";
        }
        if (requestId !== outputRequestRef.current) return;
        setOutputDialog({
          portfolio,
          stage,
          requestedRunId,
          title,
          body,
          loading: false,
          error: savedError,
          routeUrl,
          savedAt,
          provenance,
          run: selectedRun,
        });
      } catch (error) {
        if (requestId !== outputRequestRef.current) return;
        setOutputDialog({
          portfolio,
          stage,
          requestedRunId,
          title,
          body: "",
          loading: false,
          error: normalizeError(error),
          routeUrl,
          run: null,
        });
      }
    },
    [apiService, usdInrRate],
  );

  useEffect(() => {
    const handleOpenStageOutput = (event: Event) => {
      const payload = (event as CustomEvent<{ runId?: number; stage?: WorkflowStageKey; portfolio?: WorkflowPortfolio }>).detail;
      if (!Number.isSafeInteger(payload?.runId) || (payload.runId ?? 0) <= 0) return;
      if (payload.stage !== "rebalance" && payload.stage !== "technical") return;
      if (payload.portfolio !== "zerodha" && payload.portfolio !== "indmoneyUs") return;
      event.preventDefault();
      void showStageOutput(payload.portfolio, payload.stage, payload.runId);
    };
    window.addEventListener("final-actionables:open-stage-output", handleOpenStageOutput);
    return () => {
      outputRequestRef.current += 1;
      window.removeEventListener("final-actionables:open-stage-output", handleOpenStageOutput);
    };
  }, [showStageOutput]);

  function saveModelKeys(keys: string[]) {
    if (!llmDialogStage || llmDialogLoading || llmDialogError || pendingModelSave.current) return;
    if (usesSingleScorecardJob(llmDialogStage, llmDialogPortfolio) && keys.length !== 1) {
      setModelSaveError("Choose exactly one model for this scorecard.");
      return;
    }
    if (keys.length > 8) {
      setModelSaveError("A stage can run up to eight model calls, including repeats. Reduce the selection and try again.");
      return;
    }
    const requestId = llmDialogRequestRef.current;
    const stage = llmDialogStage;
    setModelSaveError(null);
    setSavingModels(true);
    const write = apiService.saveWorkflowModels(stage, keys);
    pendingModelSave.current = write;
    void write.then(() => {
      if (requestId !== llmDialogRequestRef.current) return;
      setLlmDialogSelectedKeys(new Set(keys));
      setLlmDialogMultipliers(getSelectionMultipliers(keys));
      setLegacyKeys(null);
    }).catch(error => {
      if (isCurrentWorkflowOwner(runtimeOwner)) setModelSaveError(`Could not save ${getStageTileLabel(stage)} models. ${normalizeError(error)}`);
    }).finally(() => {
      pendingModelSave.current = null;
      setSavingModels(false);
    });
  }

  function persistLlmDialogSelection(keys: Set<string>) {
    saveModelKeys(expandSelectionKeys(keys, llmDialogMultipliers));
  }

  function toggleLlmTarget(key: string) {
    if (llmDialogStage === "threats" || llmDialogStage === "technical" || usesSingleScorecardJob(llmDialogStage ?? "", llmDialogPortfolio)) {
      saveModelKeys([key]);
      return;
    }
    const next = new Set(llmDialogSelectedKeys);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    persistLlmDialogSelection(next);
  }

  function changeLlmMultiplier(key: string, count: number) {
    const next = new Set(llmDialogSelectedKeys);
    if (count > 0) next.add(key);
    else next.delete(key);
    saveModelKeys(expandSelectionKeys(next, { ...llmDialogMultipliers, [key]: count }));
  }

  const navigateForStage = useCallback(
    (
      portfolio: WorkflowPortfolio,
      stage: WorkflowStageKey,
    ) => {
      const zerodha = portfolio === "zerodha";
      const hrefByStage: Record<WorkflowStageKey, string> = {
        pairwise: URLs.routes.console.dashboard(),
        sync: zerodha
          ? URLs.routes.console.zerodha()
          : URLs.routes.console.indmoneyUs(),
        swing: zerodha
          ? `${URLs.routes.console.zerodhaSwingTrade()}#recent-jobs`
          : `${URLs.routes.console.indmoneyUsSwingTrade()}#recent-jobs`,
        threats: zerodha
          ? URLs.routes.console.zerodhaThreats()
          : URLs.routes.console.indmoneyUsThreats(),
        rebalance: zerodha
          ? URLs.routes.console.zerodhaRebalance()
          : URLs.routes.console.indmoneyUsRebalance(),
        technical: `${URLs.routes.console.dashboard()}#final-actionables`,
        actionables: `${URLs.routes.console.dashboard()}#final-actionables`,
      };
      if ((stage === "technical" || stage === "actionables") && window.location.pathname === URLs.routes.console.dashboard()) {
        document.getElementById("final-actionables")?.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      window.open(hrefByStage[stage], "_blank", "noopener,noreferrer");
    },
    [],
  );

  const showStagePrompt = useCallback(
    (portfolio: WorkflowPortfolio, stage: PromptPreviewStage) => {
      const portfolioLabel = portfolio === "zerodha" ? "Zerodha" : "INDmoney US";
      setPromptDialog({
        portfolio,
        stage,
        title: `${portfolioLabel} ${getStageTileLabel(stage)} prompt`,
      });
    },
    [],
  );

  const buildZerodhaPopupFeatures = useCallback(() => {
    const width = 560;
    const height = 760;
    const left = Math.max(window.screenX + (window.outerWidth - width) / 2, 0);
    const top = Math.max(window.screenY + (window.outerHeight - height) / 2, 0);
    return `popup=yes,width=${width},height=${height},left=${Math.round(left)},top=${Math.round(top)}`;
  }, []);

  const ensureZerodhaConnectedForSync = useCallback(async (preOpenedPopup?: Window | null) => {
    let releaseLogin: (() => void) | null = null;
    try {
      const status = await apiService.zerodhaStatus();
      if (status.connected) {
        preOpenedPopup?.close();
        return;
      }

      releaseLogin = acquireZerodhaLogin();
      if (!releaseLogin) throw new Error("Another Zerodha sign-in is already open. Complete or close it before retrying.");
      const login = await apiService.zerodhaLoginUrl();
      if (!login.configured || !login.login_url) {
        preOpenedPopup?.close();
        throw new Error("Zerodha is not configured on this server.");
      }

      const canReusePreOpenedPopup = Boolean(preOpenedPopup && !preOpenedPopup.closed);
      const popup = canReusePreOpenedPopup
        ? preOpenedPopup
        : window.open(
            login.login_url,
            "zerodha-workflow-connect",
            buildZerodhaPopupFeatures(),
          );

      if (!popup) {
        throw new Error(
          "Zerodha login popup was blocked. Allow popups for CredX and try again.",
        );
      }

      if (canReusePreOpenedPopup) {
        popup.location.href = login.login_url;
      }
      popup.focus();

      await new Promise<void>((resolve, reject) => {
        let settled = false;
        let releaseOwner: () => void = () => {};
        let statusCheckInFlight = false;
        let popupClosedAt: number | null = null;
        const finish = (error?: Error) => {
          if (settled) return;
          settled = true;
          releaseOwner();
          window.removeEventListener("message", handleMessage);
          window.clearInterval(popupPoll);
          window.clearTimeout(timeout);
          if (!popup.closed) popup.close();
          if (error) reject(error);
          else resolve();
        };
        const confirmConnection = async () => {
          if (settled || statusCheckInFlight) return;
          statusCheckInFlight = true;
          try {
            const latestStatus = await apiService.zerodhaStatus();
            if (latestStatus.connected) finish();
          } catch (error) {
            // The callback may still be committing or a gateway read may be
            // transiently unavailable. Keep polling until the bounded deadline.
            console.warn("Waiting for Cred-X to confirm the Zerodha login.", error);
          } finally {
            statusCheckInFlight = false;
          }
        };
        const handleMessage = (event: MessageEvent) => {
          if (event.origin !== window.location.origin) return;
          if (event.source !== popup) return;
          const data = event.data as
            | { type?: string; message?: string }
            | null
            | undefined;
          if (data?.type === "zerodha_connected") {
            void confirmConnection();
          } else if (data?.type === "zerodha_error") {
            finish(new Error(data.message || "Zerodha connection failed."));
          }
        };
        const popupPoll = window.setInterval(() => {
          void confirmConnection();
          if (popup.closed && popupClosedAt === null) {
            popupClosedAt = Date.now();
          }
          if (
            popupClosedAt !== null &&
            Date.now() - popupClosedAt >= ZERODHA_AUTH_CLOSE_GRACE_MS
          ) {
            finish(
              new Error(
                "The Kite login window closed, but Cred-X could not confirm that the Zerodha token was saved. Please retry the login.",
              ),
            );
          }
        }, ZERODHA_AUTH_STATUS_POLL_MS);
        const timeout = window.setTimeout(() => {
          finish(new Error("Zerodha login timed out before connection completed."));
        }, ZERODHA_AUTH_TIMEOUT_MS);
        window.addEventListener("message", handleMessage);
        releaseOwner = onWorkflowOwnerInvalidated(() => finish(new Error("Account changed before Zerodha sign-in completed.")));
        void confirmConnection();
      });
    } finally {
      releaseLogin?.();
      // Preflight may fail before the login URL or polling cleanup exists.
      if (preOpenedPopup && !preOpenedPopup.closed) preOpenedPopup.close();
    }
  }, [apiService, buildZerodhaPopupFeatures]);

  const runWorkflow = useCallback(
    async (
      portfolio: WorkflowPortfolio,
      indmoneyPayload?: IndMoneyUsPortfolioSnapshotCreateRequest,
      savedSnapshot?: IndMoneyUsPortfolioSnapshotDetail,
      recovery?: { sequence: number; revision: number; analysisOnly: boolean; maxCostInr?: number | null },
      resume?: IndiaWorkflowCheckpoint,
    ) => {
      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
      // Kill may clear the visible running portfolio before its asynchronous
      // work has unwound. Do not let a new run steal that work's identity.
      const execution = workflowExecution.current[portfolio];
      const savedWorkflow = portfolio === "zerodha" ? latestIndiaWorkflow : latestUsWorkflow;
      if (execution.executing || runningPortfolios[portfolio] ||
          (!resume && savedWorkflow && activeExecution(savedWorkflow.status))) return;
      const market: SwingTradeMarket = portfolio === "zerodha" ? "india" : "us";
      let maxCostInr: number | undefined;
      let pairBudget = resume?.pairPlanningBudget;
      try {
        maxCostInr = resume?.budget?.max_cost_inr ?? recovery?.maxCostInr ?? parseWorkflowSpendLimit(runSpendLimit[portfolio] ?? "");
      } catch (error) {
        setPreflightErrors(current => ({ ...current, [portfolio]: [normalizeError(error)] }));
        return;
      }
      const runSpecificMode = Boolean(resume || recovery) || specificMode[portfolio];
      const stagesToRun = new Set<WorkflowStageKey>(resume?.stages ?? (recovery ? [...cards, "actionables"] : selectedStages[portfolio]));
      const board = market === "india" ? indiaBoard : usBoard;
      if (!board) {
        setPreflightErrors(current=>({...current,[portfolio]:[(market === "india" ? boardIssue : usBoardIssue) || "The Stage 3 board is loading. Try again when it is ready."]}));
        (market === "india" ? reloadBoard : reloadUsBoard)();
        return;
      }
      const excluded = excludedExtras[portfolio];
      const mergeSelected = resume?.merge ?? (!recovery && !excluded.includes("merge"));
      const waitForParameters = resume?.waitForParameters ?? ((mergeSelected || Boolean(recovery)) && parameterWaitSelection[portfolio]);
      const screeners = market === "india" ? screenLibrary : usScreenLibrary;
      const assignedScreens = resume?.screens ?? (recovery ? [] : screeners
        ?.assigned.og.filter(id => id !== "swing" && !excluded.includes("screen/" + id)));
      if (!assignedScreens) {
        const issue = market === "india" ? screenLibraryIssue : usScreenLibraryIssue;
        setPreflightErrors(current=>({...current,[portfolio]:[issue || "Loading assigned screeners. Try again when they appear."]}));
        if (market === "us" && issue) reloadUsScreeners();
        return;
      }
      const customToRun = (board ? additionalBoardCards(board) : []).filter(d=>resume ? resume.custom.includes(d.id) : recovery || !excluded.includes("card/"+d.id));
      if (board && !board.enabled.length && (!runSpecificMode || stagesToRun.has("actionables"))) {
        setPreflightErrors(current=>({...current,[portfolio]:["Add a scorecard in Stage 3 before running Final Actionables."]}));
        return;
      }
      const shouldRunCurrentStage = (stage: WorkflowStageKey) => {
        if (stage === "swing" && !resume && !recovery && !screeners?.assigned.og.includes("swing")) return false;
        return (!runSpecificMode || stagesToRun.has(stage)) && (!isCard(stage) || board.enabled.includes(stage));
      };
      if (runSpecificMode && !STAGE_ORDER.some(shouldRunCurrentStage) && !customToRun.length && !assignedScreens.length && !mergeSelected) {
        window.alert("Select at least one stage to run.");
        return;
      }
      let currentStage: WorkflowStageKey = "sync";
      let preflightSyncError: unknown = null;
      let swingAdmissionError: unknown = null;

      // Zerodha authentication must be opened synchronously from the Run click.
      // Waiting for the run-label reservation first loses the browser user gesture
      // and Chrome/Safari can block the popup, making Run appear to do nothing.
      const zerodhaPopup =
        portfolio === "zerodha" && !resume && shouldRunCurrentStage("sync")
          ? window.open("about:blank", "zerodha-workflow-connect", buildZerodhaPopupFeatures())
          : null;

      execution.executing = true;
      let releaseCoordinator: (() => void) | null = null;
      setPreflightPortfolio(portfolio, true);
      if (runtimeOwner) {
        const claim = portfolio === "zerodha" ? claimIndiaCoordinator : claimIndmoneyCoordinator;
        releaseCoordinator = await claim(runtimeOwner.id);
        if (!releaseCoordinator) {
          zerodhaPopup?.close();
          execution.executing = false;
          setPreflightPortfolio(portfolio, false);
          setPreflightErrors(current => ({...current, [portfolio]: ["Another tab controls this workflow, or the browser could not acquire its execution lock."]}));
          return;
        }
      }
      setPreflightErrors(previous => ({ ...previous, [portfolio]: [] }));
      const targets: Partial<Record<WorkflowStageKey, ProviderModelTarget[]>> = resume?.targets ?? {};
      const cardModelErrors: Partial<Record<CardKey,string>> = resume?.modelErrors ?? {};
      const checks: PreflightCheck[] = [
        { label: "LLM configuration", run: async () => {
          if (resume) return;
          try {
          const modelStages = (["swing", ...cards] as const).filter(stage =>
            shouldRunCurrentStage(stage) && (stage !== "technical" || portfolio === "zerodha"));
          if (!modelStages.length) return;
          let providers, saved;
          try {
            [providers, saved] = await Promise.all([
              apiService.getProviders({ prompt: swingPrompts[portfolio] }),
              loadModelPreferences(),
            ]);
          } catch (error) {
            if (modelStages.includes("swing")) throw error;
            for (const stage of modelStages) {
              if (stage !== "swing" && stage !== "technical") cardModelErrors[stage] = normalizeError(error);
            }
            return;
          }
          const issues: string[] = [];
          const compatible = new Map(getCompatibleTargets(providers).map(target => [targetKey(target), target]));
          for (const stage of modelStages) {
            const keys = resolveStageModelKeys(stage, saved, portfolio);
            targets[stage] = keys.flatMap(key => compatible.get(key) ?? []);
            const unavailable = [...new Set(keys.filter(key => !compatible.has(key)))];
            const modelIssue = unavailable.length ? `${stage} has unavailable selected models (${unavailable.join(", ")}). Open its LLM selector and update the selection.`
              : !targets[stage]?.length ? `${stage} has no compatible model. Open its LLM selector and choose a configured model.` : null;
            if (modelIssue) {
              if (stage === "swing") issues.push(modelIssue);
              else if (stage !== "technical") cardModelErrors[stage] = modelIssue;
            }
          }
          if (issues.length) throw new Error(issues.join("\n"));
          if (maxCostInr !== undefined && targets.swing?.length) {
            checkSwingRequestBudget(providers, targets.swing, maxCostInr);
          }
          } catch (error) {
            if (!mergeSelected || !assignedScreens.length) throw error;
            // Independent rule screeners may still produce verified data.
            // Never turn an unavailable model or budget refusal into a launch.
            swingAdmissionError = error;
          }
        } },
      ];
      if (board) checks.push({label:"Stage 3 board",run:async()=>{
        const fresh=await boardApi(apiService, market === "india" ? "india" : "indmoney_us").read();
        if (fresh.version!==(resume?.boardVersion ?? board.version) || fresh.enabled.join()!==board.enabled.join()) {
          (market === "india" ? reloadBoard : reloadUsBoard)();throw new Error("Your scorecard board changed. Review the updated board and run again.");
        }
      }});
      const planningBudgetInput = pairPlanningBudget[portfolio];
      if (!resume && shouldRunCurrentStage("pairwise") && planningBudgetInput) {
        checks.push({ label: "Pairwise budget", run: async () => {
          pairBudget = parsePairwiseBudget(planningBudgetInput);
        } });
      }
      if (!mergeSelected && (customToRun.length || cards.some(shouldRunCurrentStage) || shouldRunCurrentStage("actionables"))) {
        checks.push({label:"Stage 2 publication", run:async()=>{
          const id=resume?.revision ?? recovery?.revision ?? sourceSelections[portfolio];
          if (id) { await scorecardApi(apiService, portfolio==="zerodha"?"india":"indmoney_us").read(id); return; }
          throw new Error("Select a saved Stage 2 revision or check Merge contenders.");
        }});
      }
      if (portfolio === "indmoneyUs" && shouldRunCurrentStage("sync")) {
        checks.push({ label: "INDmoney snapshot", run: async () => {
          if (indmoneyPayload) {
            if (!indmoneyPayload.raw_text.trim()) throw new Error("Paste the INDmoney holdings snapshot before running.");
            return;
          }
          try {
            const snapshot = await readIndmoneySnapshotSource(readLatestIndmoneySnapshot, savedSnapshot);
            assertIndmoneyHoldingsSnapshot(snapshot);
          } catch (error) {
            if (!mergeSelected || !assignedScreens.length) throw error;
            preflightSyncError = error;
          }
        } });
      }
      let errors: string[];
      try {
        errors = await collectPreflightErrors(checks);
        if (!errors.length && portfolio === "zerodha" && !resume && shouldRunCurrentStage("sync")) {
          await ensureZerodhaConnectedForSync(zerodhaPopup);
        }
        requireWorkflowOwner(runtimeOwner);
      } catch (error) {
        errors = [normalizeError(error)];
      }
      setPreflightPortfolio(portfolio, false);
      if (errors.length || !isCurrentWorkflowOwner(runtimeOwner)) {
        releaseCoordinator?.();
        zerodhaPopup?.close();
        execution.executing = false;
        if (isCurrentWorkflowOwner(runtimeOwner)) setPreflightErrors(previous => ({ ...previous, [portfolio]: errors }));
        return;
      }
      const swingTargets = targets.swing ?? [];

      setRunningPortfolio(portfolio, true);
      resetPortfolio(portfolio);
      execution.jobs = [];
      execution.cancelled = false;
      execution.paused = false;
      setWorkflowPaused(portfolio, false);

      const startingStage =
        STAGE_ORDER.find((stage) => shouldRunCurrentStage(stage)) ?? "sync";
      currentStage = startingStage;
      if (shouldRunCurrentStage(startingStage)) updateStage(portfolio, startingStage, {
        state: "running",
        startedAt: new Date().toISOString(),
        runStatus:
          portfolio === "zerodha"
            ? "Starting Zerodha auto-rebalance"
            : "Starting INDmoney auto-rebalance",
        error: null,
      });

      const suppressRunOutputs = resume?.analysisOnly ?? recovery?.analysisOnly ?? analysisOnlyRuns[portfolio];
      let runMetadata: AutoRebalanceRunMetadata;
      let confirmedBudget: WorkflowSpendLimit | undefined = resume?.budget;
      let reservationStartedAt = resume?.reservationStartedAt;
      let checkpoint = resume;
      let auditSession: AutoRebalanceAuditSession;
      try {
        runMetadata = resume?.metadata ?? await reserveAutoRebalanceRunMetadata(portfolio, suppressRunOutputs, maxCostInr, recovery?.sequence,
          budget => { confirmedBudget = budget; }, timestamp => { reservationStartedAt = timestamp; });
        assertAutoRebalanceRunMetadata(runMetadata, portfolio === "zerodha" ? "india" : "indmoney_us");
        setCustomStatuses(old => ({
          ...old, [portfolio]: {
            sequence: runMetadata.auto_rebalance_sequence,
            cards: Object.fromEntries(customToRun.map(item => [item.id, "queued"])),
            screens: Object.fromEntries(assignedScreens.map(id => [id, "queued"])),
          },
        }));
        if (board && runtimeOwner && (portfolio === "zerodha" ||
            isUsRuleOnlyPlan(STAGE_ORDER.filter(shouldRunCurrentStage), assignedScreens,
              customToRun.map(item => item.id), mergeSelected, waitForParameters))) {
          checkpoint ??= {
            owner: runtimeOwner.id, metadata: runMetadata, reservationStartedAt, boardVersion: board.version,
            stages: STAGE_ORDER.filter(shouldRunCurrentStage), screens: assignedScreens, merge: mergeSelected, waitForParameters,
            custom: customToRun.map(item => item.id), selectedInputs: [...selectedInputs[portfolio].rebalance],
            revision: recovery?.revision ?? sourceSelections[portfolio], targets, modelErrors: cardModelErrors,
            swingPrompt: swingPrompts[portfolio], analysisOnly: suppressRunOutputs, budget: confirmedBudget,
            pairPlanningBudget: pairBudget, policy: cardPolicies[portfolio],
          };
          if (portfolio === "zerodha") saveIndiaCheckpoint(checkpoint);
          else saveUsRuleCheckpoint(checkpoint);
        }
        auditSession = getAuditSession(portfolio, runMetadata);
      } catch (error) {
        zerodhaPopup?.close();
        releaseCoordinator?.();
        const failedAt = new Date().toISOString();
        const message = `Could not start ${
          portfolio === "zerodha" ? "Zerodha" : "INDmoney"
        } auto-rebalance: ${normalizeError(error)}`;
        updateStage(portfolio, startingStage, {
          state: "failed",
          endedAt: failedAt,
          runStatus: "start failed",
          error: message,
        });
        execution.executing = false;
        setRunningPortfolio(portfolio, false);
        window.alert(message);
        return;
      }

      setAuditStates((current) => ({
        ...current,
        [portfolio]: {
          key: auditSession.key,
          label: runMetadata.auto_rebalance_label,
          status: "pending",
          pending: 0,
          message: null,
        },
      }));
      setCompletionEmailWarnings((current) => ({ ...current, [portfolio]: undefined }));
      activeAutoRebalanceMetadataRef.current[portfolio] = runMetadata;
      const traceRetry = (stage: WorkflowRetryObservation["stage"], operation: WorkflowRetryObservation["operation"]) =>
        (attempt: number, delay_ms: number) => recordWorkflowObservation(
          runtimeOwner, runMetadata.auto_rebalance_portfolio, runMetadata.auto_rebalance_sequence,
          { kind: "retry", stage, operation, attempt, delay_ms },
        );
      setActiveAutoRebalanceMetadata((current) => ({
        ...current,
        [portfolio]: { ...runMetadata, reservationStartedAt, notificationSuppressionConfirmed: suppressRunOutputs, confirmedBudget },
      }));
      const finishedStages = new Set<WorkflowStageKey>();
      const stopIfRequested = async () => {
        if (checkpoint || (portfolio === "indmoneyUs" && runtimeOwner)) {
          const key = workflowControlKey(checkpoint?.owner ?? runtimeOwner!.id, runMetadata.auto_rebalance_sequence, runMetadata.auto_rebalance_portfolio);
          while (isCurrentWorkflowOwner(runtimeOwner) && !execution.cancelled) {
            const signal = localStorage.getItem(key);
            if (signal === "kill") { execution.cancelled = true; break; }
            if (signal !== "pause") break;
            execution.paused = true;
            setWorkflowPaused(portfolio, true);
            await sleep(500);
          }
          if (!isCurrentWorkflowOwner(runtimeOwner)) return true;
          execution.paused = false;
          setWorkflowPaused(portfolio, false);
        }
        const wasCancelled = execution.cancelled;
        if (!execution.paused && !wasCancelled) return false;
        const stoppedStage = STAGE_ORDER.find((stage) => !finishedStages.has(stage) && (wasCancelled || shouldRunCurrentStage(stage)));
        if (!stoppedStage) {
          // The last selected stage has already finished. Only metadata for
          // skipped stages remains, so finish saving it without a false pause.
          execution.paused = false;
          setWorkflowPaused(portfolio, false);
          return false;
        }
        const timestamp = new Date().toISOString();
        setStates((current) => ({
          ...current,
          [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
            const info = current[portfolio][stage];
            acc[stage] =
              info.state === "queued"
                ? {
                    ...info,
                    state: "idle",
                    endedAt: timestamp,
                    runStatus: "Paused before this stage",
                  }
                : info;
            return acc;
          }, {} as WorkflowState),
        }));
        updateStage(portfolio, stoppedStage, {
          state: wasCancelled ? "failed" : "idle",
          activeRunId: null,
          endedAt: timestamp,
          runStatus: wasCancelled ? "cancelled" : "Paused before this stage",
          error: wasCancelled ? "Auto-rebalance flow was killed by user." : null,
        });
        void recordAutoRebalanceStage(portfolio, stoppedStage, wasCancelled ? "cancelled" : "paused", {
          endedAt: timestamp,
          runStatus: wasCancelled ? "cancelled" : "paused",
          error: wasCancelled
            ? "Auto-rebalance flow was killed by user."
            : "Auto-rebalance was paused before this stage could be launched.",
        });
        execution.paused = false;
        return true;
      };
      const continueAfterStageFailure = (
        stage: WorkflowStageKey,
        error: unknown,
      ) => {
        if (execution.cancelled) throw error;
        const message = normalizeError(error);
        updateStage(portfolio, stage, {
          state: "failed",
          endedAt: new Date().toISOString(),
          activeRunId: null,
          error: message,
          runStatus: "failed",
        });
        void recordAutoRebalanceStage(
          portfolio,
          stage,
          "failed",
          {
            endedAt: new Date().toISOString(),
            error: message,
            runStatus: "failed",
          },
        );
        // Never run a later trading stage from stale output after a genuine
        // stage failure. Transient API failures are retried below/inside the
        // polling layer; a failure that reaches here is actionable and fully
        // recorded in the run history.
        throw new RecordedWorkflowStageFailure(message, error);
      };
      let generatedSwingRun: RunResponse | null = null;
      let workflowSnapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null = null;
      let syncFailure: unknown = null;
      let recoverAfterSourceFailure = false;

      try {
        if (await stopIfRequested()) {
          zerodhaPopup?.close();
          return;
        }
        currentStage = "sync";
        try {
        if (preflightSyncError !== null) throw preflightSyncError;
        if (portfolio === "indmoneyUs" && savedSnapshot && !indmoneyPayload) {
          workflowSnapshot = await readIndmoneySnapshotSource(readLatestIndmoneySnapshot, savedSnapshot);
        }
        if (shouldRunCurrentStage("sync")) {
          markRunning(portfolio, "sync");
          if (portfolio === "zerodha") {
            let snapshot = checkpoint?.snapshot;
            if (!snapshot && checkpoint) {
              // Record the baseline before sending the sync. A reload during the
              // response polls the same snapshot transition without submitting twice.
              if (checkpoint.syncBaseline === undefined) {
                checkpoint.syncBaseline = (await apiService.zerodhaPortfolioOverview()).latest?.captured_at ?? null;
                saveIndiaCheckpoint(checkpoint);
                await queueZerodhaPortfolioSyncWithAuthRetry(runtimeOwner);
              }
              const overview = await waitForZerodhaPortfolioSync(
                checkpoint.syncBaseline,
                () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner),
                runtimeOwner,
              );
              if (!overview.latest) throw new Error("The confirmed Zerodha snapshot is missing.");
              snapshot = { captured_at: overview.latest.captured_at, holdings_count: overview.latest.holdings_count };
              checkpoint.snapshot = snapshot;
              saveIndiaCheckpoint(checkpoint);
            }
            if (!snapshot) throw new Error("The saved Zerodha snapshot is missing.");
            await markCompleted(portfolio, "sync", {
              completedAt: snapshot.captured_at,
              portfolioStockCount: snapshot.holdings_count,
              portfolioSnapshotAt: snapshot.captured_at,
              finalInputs: { snapshot_at: snapshot.captured_at },
              runStatus: "synced",
            });
          } else {
            const snapshot = indmoneyPayload
              ? await apiService.indmoneyUsCreatePortfolioSnapshot(indmoneyPayload)
              : workflowSnapshot ?? await retryWorkflowRead(
                () => readIndmoneySnapshotSource(readLatestIndmoneySnapshot),
                "IndMoney portfolio overview",
                () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner),
              );
            assertIndmoneyHoldingsSnapshot(snapshot);
            workflowSnapshot = snapshot;
            const receipt = await markCompleted(portfolio, "sync", {
              completedAt: snapshot.captured_at,
              portfolioStockCount: snapshot.holdings_count,
              portfolioSnapshotAt: snapshot.captured_at,
              runStatus: snapshot.parse_status ?? "last snapshot",
              partialNotice: snapshot.parse_status === "partial" ? snapshot.parse_warnings?.join("\n") || null : null,
            });
            if (!receipt?.saved) {
              throw new Error(receipt?.error ?? "Could not confirm the saved INDmoney sync receipt.");
            }
          }
        } else {
          completeSkippedStage(
            portfolio,
            "sync",
            recovery ? `Using holdings from workflow #${recovery.sequence}` : "Using last synced portfolio",
          );
        }

        } catch (error) {
          if (!mergeSelected || execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner)) throw error;
          // Defer the terminal audit write until the independent screeners
          // have settled. Do not use a newer snapshot or launch a paid Swing.
          syncFailure = error;
          recoverAfterSourceFailure = true;
          updateStage(portfolio, "sync", {state:"failed", endedAt:new Date().toISOString(),
            error:normalizeError(error), runStatus:"failed"});
        }
        finishedStages.add("sync");
        const nextStageAfterSync = STAGE_ORDER.find(
          (stage) => stage !== "sync" && shouldRunCurrentStage(stage),
        );
        if (nextStageAfterSync) {
          // Show the upcoming stage before any ancillary refresh or provider
          // lookup. These requests can be slow, but the user should never be
          // left guessing whether the sequence will continue.
          currentStage = nextStageAfterSync;
          markRunning(portfolio, nextStageAfterSync);
        }
        if (shouldRunCurrentStage("sync")) {
          void onDashboardRefresh().catch((error) => {
            console.error("Failed to refresh dashboard after portfolio sync", error);
          });
        }

        if (await stopIfRequested()) return;

        currentStage = "swing";
        if (shouldRunCurrentStage("swing") || assignedScreens.length || mergeSelected) {
          try {
            if (shouldRunCurrentStage("swing")) markRunning(portfolio, "swing", {
              totalLlms: swingTargets.length,
              completedLlms: 0,
              runStatus: "Checking Swing admission",
            });
            const stopped = () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner);
            const runAssignedScreens = async () => {
              if (market === "us" && !assignedScreens.length && !mergeSelected) return {blocked: false, error: null};
              const url = screenerApi(market) + "/workflow/" + runMetadata.auto_rebalance_sequence;
              const showScreens = (outputs: WorkflowScreens) => {
                if (stopped()) return;
                setCustomStatuses(old => {
                  const current = old[portfolio];
                  if (current?.sequence !== runMetadata.auto_rebalance_sequence) return old;
                  const screens = Object.fromEntries(Object.entries(outputs).map(([id, output]) => [id, output.status]));
                  return {...old, [portfolio]: {...current, screens}};
                });
              };
              const start = () => retryWorkflowRead(
                () => apiService.post<WorkflowScreens>(url, {screen_ids:assignedScreens, ...(mergeSelected ? {auto_partial_merge:true} : {}), ...(market === "us" ? {us_rule_capture:true} : {})}),
                "Stage 2 screeners", stopped,
                undefined, traceRetry("screeners", "screener_dispatch"),
              );
              let outputs = await start();
              showScreens(outputs);
              while (Object.values(outputs).some(screen => ["queued", "running"].includes(screen.status))) {
                const waitingForFreshScan = Object.values(outputs).some(screen => screen.waiting_for_fresh_scan);
                await sleep(waitingForFreshScan ? 10_000 : POLL_INTERVAL_MS);
                if (stopped()) return {blocked:true, error:"Workflow stopped"};
                outputs = waitingForFreshScan ? await start()
                  : await retryWorkflowRead(() => apiService.get<WorkflowScreens>(url), "Stage 2 results", stopped,
                    undefined, traceRetry("screeners", "screener_results"));
                showScreens(outputs);
              }
              // Missing or incomplete receipts qualify the merge, never Swing admission.
              // Full executable merges still require every selected source.
              const mandatory = assignedScreens.filter(key => market === "india" || (key !== "bottom" && key !== "bottom-bulk"));
              const requireComplete = mergeSelected;
              const incomplete = (mergeSelected ? assignedScreens : mandatory).filter(key =>
                !["completed", ...(requireComplete ? [] : ["partial"])].includes(outputs[key]?.status));
              return {blocked: incomplete.length > 0,
                error: incomplete.length ? incomplete.map(key => key + ": " + (outputs[key]?.error || outputs[key]?.status || "missing receipt")).join("\n") : null};
            };
            const runSwing = async () => {
              const launch = () => apiService.createRun({
                ...buildRunPayload({
                  prompt: checkpoint?.swingPrompt ?? swingPrompts[portfolio], targets: swingTargets,
                  sheetName: getSwingTradeDefaultExportSheetName(market), runMetadata, scanLabel: "Swing Scan",
                }),
                workflow_swing: true, workflow_screen_ids: assignedScreens,
              }).catch(error => {
                // A definitive containment refusal is not an ambiguous
                // transport failure. Do not keep retrying admission.
                if (error instanceof Error && "status" in error && error.status === 503 &&
                    (/analysis-only recovery/i.test(error.message) ||
                     ("details" in error && (error.details as {code?: string} | undefined)?.code === "RECOVERY_CONTAINMENT"))) {
                  throw new Error(error.message);
                }
                throw error;
              });
              const swingRun = checkpoint?.swingRunId ? {id:checkpoint.swingRunId}
                : checkpoint ? await retryWorkflowRead(launch, "Swing start confirmation", stopped, undefined,
                  traceRetry("swing", "swing_dispatch")) : await launch();
              if (checkpoint) { checkpoint.swingRunId = swingRun.id; saveIndiaCheckpoint(checkpoint); }
              const run = await waitForRunWithStageHandling(portfolio, "swing", swingRun.id, false,
                progress => updateStage(portfolio, "swing", { startedAt: progress.created_at }));
              await markCompleted(portfolio, "swing", {
                ...summarizeRun(run), ...getRunProgress(run), lastRunId: run.id, ...swingRecommendationCounts(run),
                startedAt: run.created_at,
              });
              return run;
            };
            // Both branches own their own admission. Do not wait for a
            // rule capture or listing directory before submitting admitted Swing.
            if (await stopIfRequested() || stopped()) return;
            const mayLaunchSwing = shouldRunCurrentStage("swing") && (Boolean(checkpoint?.swingRunId) ||
              (syncFailure === null && swingAdmissionError === null));
            const admissionError = syncFailure ?? swingAdmissionError;
            const showSwingFailure = (error: unknown, notLaunched: boolean) => {
              if (!stopped()) updateStage(portfolio, "swing", {state:"failed", endedAt:new Date().toISOString(),
                runStatus:notLaunched ? "Not launched" : "failed",
                error:(notLaunched ? "Paid Swing not launched: " : "") + normalizeError(error)});
            };
            if (shouldRunCurrentStage("swing") && !mayLaunchSwing) showSwingFailure(admissionError, true);
            const [swing, screens] = await Promise.allSettled([
              mayLaunchSwing ? runSwing().catch(error => { showSwingFailure(error, false); throw error; }) : Promise.resolve(null),
              runAssignedScreens(),
            ]);
            if (swing.status === "fulfilled") generatedSwingRun = swing.value;
            if (stopped()) {
              if (generatedSwingRun) finishedStages.add("swing");
              await stopIfRequested();
              return;
            }
            if (!shouldRunCurrentStage("swing")) completeSkippedStage(portfolio,"swing","Swing not selected");
            const sourceError = screens.status === "rejected" ? normalizeError(screens.reason) : screens.value.error;
            if (syncFailure !== null || swingAdmissionError !== null || sourceError || swing.status === "rejected") {
              recoverAfterSourceFailure = mergeSelected;
              const explanation = sourceError || (swing.status === "rejected" ? normalizeError(swing.reason) : normalizeError(syncFailure ?? swingAdmissionError));
              if (shouldRunCurrentStage("swing") && !mayLaunchSwing) {
                const admissionExplanation = normalizeError(admissionError);
                showSwingFailure(admissionError, true);
                if (syncFailure !== null) {
                  await recordAutoRebalanceStage(portfolio, "swing", "failed", {
                    runStatus:"Not launched", endedAt:new Date().toISOString(), error:"Paid Swing not launched: " + admissionExplanation,
                  });
                } else continueAfterStageFailure("swing", new Error("Paid Swing not launched: " + admissionExplanation));
              }
              if (syncFailure !== null) continueAfterStageFailure("sync", syncFailure);
              if (swing.status === "rejected") continueAfterStageFailure("swing", swing.reason);
              continueAfterStageFailure("actionables", new Error(mergeSelected ? explanation : "Merge contenders blocked. " + explanation));
            }
          } catch (error) {
            if (error instanceof RecordedWorkflowStageFailure) throw error;
            recoverAfterSourceFailure = mergeSelected;
            continueAfterStageFailure("swing", error);
          }
        } else {
          completeSkippedStage(
            portfolio,
            "swing",
            recovery ? `Using Swing from workflow #${recovery.sequence}` : "Using latest completed swing scan",
          );
        }

        finishedStages.add("swing");
        if (await stopIfRequested()) return;

        const broker = runMetadata.auto_rebalance_portfolio;
        const sequence = runMetadata.auto_rebalance_sequence;
        const api = scorecardApi(apiService, broker);
        const selectedCards = cards.filter(shouldRunCurrentStage);
        if (mergeSelected || selectedCards.length || customToRun.length || shouldRunCurrentStage("actionables")) {
          if (selectedCards.length) currentStage = selectedCards[0];
          else if (shouldRunCurrentStage("actionables")) currentStage = "actionables";
          let revision = checkpoint?.revision ?? recovery?.revision ?? sourceSelections[portfolio];
          // Selecting a saved Stage 2 publication never re-reads holdings or Swing.
          if (checkpoint?.publishedRevision) {
            revision = checkpoint.publishedRevision;
          } else if (mergeSelected) {
            recoverAfterSourceFailure = true;
            const currentJobs = generatedSwingRun?.run_jobs ?? [];
            const usableIds = currentJobs
              .filter(link => isUsableStageJob(link.job) && link.job?.response?.trim())
              .map(link => link.job_id);
            const selectedIds = [...new Set(usableIds)];
            if (generatedSwingRun && !selectedIds.length) {
              throw new Error("The Swing scan has no completed or partial job with saved output. Review its diagnostics before scoring.");
            }
            if (generatedSwingRun && (generatedSwingRun.status !== "completed" || currentJobs.some(link =>
                link.job?.status !== "completed" || !link.job?.response?.trim()))) {
              throw new Error("Swing contains failed or incomplete same-run job receipts; qualify the saved roster for PARTIAL / ANALYSIS-ONLY recovery.");
            }
            const snapshot = portfolio === "indmoneyUs" ? workflowSnapshot ?? savedSnapshot : undefined;
            // All preceding exact Stage 1/2 audit receipts must be durable
            // before the server admits a full same-run merge.
            recoverAfterSourceFailure = true;
            await auditSession.drain();
            const plannedRules = customToRun.filter(card => isCsvScorecard(card.id)).map(card => card.id);
            const publication = await retryWorkflowRead(
              () => api.publish({sequence, request_key:"workflow-"+sequence, strategy:"og",
                ...(snapshot ? {snapshot_id:snapshot.id, captured_at:snapshot.captured_at} : {}),
                workflow_screen_batch:true, workflow_swing_id:generatedSwingRun?.id, include_run_parameters:true,
                strict_workflow_merge:true,
                ...(plannedRules.length ? {parameter_plan:{cards:plannedRules, board_version:board.version}} : {}),
                swing_job_ids:selectedIds}),
              "Merge contenders", () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner),
            );
            recoverAfterSourceFailure = false;
            revision = publication.id;
            if (checkpoint) { checkpoint.publishedRevision = revision; saveIndiaCheckpoint(checkpoint); }
            setSourceSelections(prev=>({...prev,[portfolio]:revision}));
          }
          if (!revision) throw new Error("Select a saved Stage 2 revision in Merge contenders, or run Swing to publish a new one.");
          if (await stopIfRequested()) return;
          let source = await api.read(checkpoint?.scoringRevision ?? revision, undefined,
            !checkpoint?.scoringRevision && !resume?.publishedRevision && !recovery);
          if (await stopIfRequested()) return;
          const parameters = source.manifest.run_parameters;
          updateStage(portfolio, "swing", {
            sourceRevision: source.id,
            sourceListingCount: source.manifest.stocks.length,
            parameterCsv: parameters?.csv ? {sequence, status: "accepted", revision: source.id} : undefined,
          });
          const ruleCards = customToRun.filter(card => isCsvScorecard(card.id)).map(card => card.id);
          if (source.manifest.sequence === sequence && waitForParameters && parameters?.eligible &&
              (selectedCards.length || customToRun.length) && (!parameters.csv || ruleCards.length)) {
            let startedAt = new Date().toISOString();
            updateStage(portfolio, "swing", {parameterCsv: {sequence, status: "requesting", startedAt}});
            const stopped = () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner);
            let parameterCsv: StageInfo["parameterCsv"];
            try {
              const plan = ruleCards.length ? {cards: ruleCards, board_version: board.version} : undefined;
              let ready = await retryWorkflowRead(() => api.requestParameters(source.id, plan), "Request run parameters", stopped,
                undefined, traceRetry("parameters", "parameters_request"));
              startedAt = ready.requested_at ?? startedAt;
              updateStage(portfolio, "swing", {sourceMergeRevision: ready.base_revision_id});
              let displayedStatus: "recovering" | "waiting" | undefined;
              while (!ready.uploaded) {
                const status = ready.input_state === "recovering" ? "recovering" : "waiting";
                if (displayedStatus !== status) {
                  displayedStatus = status;
                  updateStage(portfolio, "swing", {parameterCsv: {sequence, startedAt, status}});
                }
                if (await stopIfRequested()) return;
                await sleep(10_000);
                if (await stopIfRequested()) return;
                ready = await retryWorkflowRead(() => api.parameterReadiness(source.id), "Run parameters CSV", stopped,
                  undefined, traceRetry("parameters", "parameters_readiness"));
              }
              parameterCsv = {sequence, status: "accepted", revision: ready.revision_id,
                startedAt: ready.requested_at, endedAt: ready.uploaded_at ?? new Date().toISOString(),
                ...(ready.listing_breakdown ? {listingBreakdown: ready.listing_breakdown} : {}),
                ...(ready.coverage ? {missing: ready.coverage.unavailable.length} : {})};
            } catch (error) {
              if (!parameterCsv && !stopped()) parameterCsv = {sequence, status: "failed",
                startedAt, endedAt: new Date().toISOString()};
              throw error;
            } finally {
              if (parameterCsv) updateStage(portfolio, "swing", {parameterCsv});
            }
            if (parameterCsv.revision !== source.id) source = await api.read(parameterCsv.revision);
          } else if (parameters?.csv) {
            const ready = await api.parameterReadiness(source.id).catch(() => null);
            if (ready?.uploaded && (source.manifest.sequence === sequence || ready.revision_id === source.id)) {
              updateStage(portfolio, "swing", { sourceMergeRevision: ready.base_revision_id, parameterCsv: {
                sequence, status: "accepted", revision: ready.revision_id,
                startedAt: ready.requested_at, endedAt: ready.uploaded_at, missing: ready.coverage?.unavailable.length,
                ...(ready.listing_breakdown ? {listingBreakdown: ready.listing_breakdown} : {}),
              } });
            }
          }
          if (await stopIfRequested()) return;
          if (checkpoint) { checkpoint.scoringRevision = source.id; saveIndiaCheckpoint(checkpoint); }
          if (source.id !== revision) setSourceSelections(prev=>({...prev,[portfolio]:source.id}));
          updateStage(portfolio, "swing", {sourceRevision: source.id, sourceListingCount: source.manifest.stocks.length});
          const chosen: BoardRunChoices = {};
          const requestedCards = [...cards.filter(shouldRunCurrentStage), ...customToRun.map(card => card.id)];
          const progressive = requestedCards.length > 0 && shouldRunCurrentStage("actionables");
          if (!progressive) {
            for (const item of source.attempts) if (item.terminal !== false && board.enabled.includes(item.card) && !chosen[item.card]) chosen[item.card]=item.id;
          }
          const pendingCards = new Set(requestedCards);
          const scoredCards = new Set<string>();
          let finalStarted = false;
          let publication: Promise<void> = Promise.resolve();
          let finalPolicy: Promise<CardPolicy> | undefined;
          const loadFinalPolicy = () => finalPolicy ??= (async () => {
            const priorPolicy = checkpoint?.policy ?? cardPolicies[portfolio] ?? await api.savedPolicy() ??
              (source.finals[0] ? (await api.final(source.finals[0].id)).policy : migratedPolicy(scoreMatrixFormulaConfig));
            if (checkpoint) { checkpoint.policy = priorPolicy; saveIndiaCheckpoint(checkpoint); }
            return broker === "indmoney_us" ? {...priorPolicy,weights:boardWeights(board),investor_profile:board.investor_profile ?? null,formula_version:"coverage-adjusted-v1"}
              : board.version ? {...priorPolicy,weights:boardWeights(board),investor_profile:board.investor_profile ?? null} : priorPolicy;
          })();
          function updateActionables(final: CardFinal, pending: string[], savedSummary?: FinalCounts) {
            const finalSummary = savedSummary ?? {
              id: final.id, scored: final.rows.filter(row => row.final != null).length,
              assessed: final.rows.length,
              complete: final.rows.filter(row => row.status === "Complete").length,
              holds: final.rows.filter(row => row.action === "Hold").length,
              eligible: final.rows.filter(row => row.trade_eligible).length,
              blocked: final.rows.filter(row => !row.trade_eligible && row.action !== "Hold").length,
              rebalance_output: final.attempts.rebalance ?? null,
              rebalance_inputs: final.attempts.rebalance ? final.rows.filter(row => row.scores?.rebalance != null).length : null,
              action_signals: final.rows.filter(row => row.status === "Complete" && row.action && row.action !== "Hold").length,
              pending_cards: pending,
            };
            const labels = pending.map(card => board ? cardLabel(board, card) : card).join(", ");
            const partialNotice = pending.length
              ? `Results available. Waiting for ${labels}.`
              : final.rows.some(row => row.status !== "Complete")
                ? `Final saved with ${final.rows.filter(row => row.status === "Complete").length}/${final.rows.length} complete listings.`
                : undefined;
            const info = {
              workflowSequence:sequence,
              runStatus: pending.length ? "Results updating" : final.rows.every(row => row.status === "Complete") ? "saved calculation" : "partial",
              partialNotice,
              recommendedStocks:finalSummary.eligible,
              finalSummary, finalSources:final.attempts, rebalanceInputs:finalSummary.rebalance_inputs,
              frozenFinal:{schema:final.schema,final_id:final.id,workflow_sequence:sequence},
            };
            updateStage(portfolio, "actionables", info);
            recordWorkflowObservation(runtimeOwner, broker, sequence, {
              kind: "actionables", stage: "actionables", status: pending.length ? "provisional" : "ready",
              final_id: final.id, revision_id: source.id, listings: final.rows.length, pending: pending.length,
            });
            window.dispatchEvent(new CustomEvent("final-actionables-refresh",{detail:{market,sequence,revision:source.id,finalId:final.id,completedAt:new Date().toISOString()}}));
            return info;
          }
          const publishAvailable = () => {
            if (!progressive || !scoredCards.size || execution.cancelled) return;
            const attempts = {...chosen};
            const pending = [...pendingCards].filter(card => !attempts[card]);
            publication = publication.then(async () => {
              if (execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner)) return;
              const config = await loadFinalPolicy();
              const equalScores = source.manifest.strategy === "og" && (market === "india" || source.manifest.us_og_rule_capture);
              if (!Object.keys(attempts).some(card => scoredCards.has(card) && (equalScores || config.weights[card] > 0))) return;
              if (!finalStarted) { finalStarted = true; markRunning(portfolio,"actionables"); }
              const final = await api.finalize(source.id,sequence,attempts,config,true,pending,requestedCards);
              if (!execution.cancelled && isCurrentWorkflowOwner(runtimeOwner)) {
                updateActionables(final, final.pending_cards ?? pending);
              }
            }).catch(error => {
              if (!execution.cancelled && isCurrentWorkflowOwner(runtimeOwner)) updateStage(portfolio, "actionables", {
                partialNotice:`Could not refresh available scores: ${normalizeError(error)}. Will retry when the workflow finishes.`,
              });
            });
          };
          const retainOutput = (card: string, result: CardResult) => {
            if (!["completed","partial","unassessed"].includes(result.status)) return;
            const scored = card === "technical" && result.technical_counts?.stage4_scored != null
              ? result.technical_counts.stage4_scored > 0
              : result.rows.some(row => {
                const score = card === "technical" && row.technical_v3 && result.stage4_method === "legacy" ? row.legacy_score : row.score;
                return typeof score === "number" && Number.isFinite(score);
              });
            if (scored) scoredCards.add(card);
            if (!progressive || scored || (card === "bottom" && result.rows.some(row => row.setup_state === "no_setup"))) chosen[card]=result.id;
            publishAvailable();
          };
          const runCard = async (card:CardKey) => {
            if (!shouldRunCurrentStage(card)) { completeSkippedStage(portfolio,card,"Using selected Stage 2 revision"); finishedStages.add(card); return; }
            markRunning(portfolio,card,{totalLlms:targets[card]?.length});
            // Never substitute a previous output when the explicitly requested rerun fails.
            delete chosen[card];
            let technicalEvidence: CardResult | undefined;
            let recoveringPairwise = false;
            try {
              if (execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner)) return;
              if (cardModelErrors[card]) throw new Error(cardModelErrors[card]);
              const scoreSupported = card === "rebalance" && (broker === "india" || board?.shared_cards?.includes(card)) && scoreSupportedFactors;
              const pairwise = card === "pairwise";
              const stopped = () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner);
              const confirming = (waiting:boolean) => {
                if (!stopped()) updateStage(portfolio,card,{runStatus:waiting ? "confirming execution" : "processing"});
              };
              const readSavedResult = async (id:number, onProgress?: (output: CardResult) => void) => {
                const read = async () => {
                  const saved = await retryWorkflowRead(() => api.result(id), card+" saved output", stopped,confirming,
                    traceRetry("scorecards", "scorecard_result"));
                  onProgress?.(saved);
                  return saved;
                };
                let saved = await read();
                while (["pending", "queued", "processing", "running"].includes(saved.status) && !stopped()) {
                  await sleep(POLL_INTERVAL_MS);
                  saved = await read();
                }
                return saved;
              };
              let queued=await retryWorkflowRead(() => api.start(source.id,card,{sequence, request_key:"workflow-"+sequence,targets:targets[card] ?? [],
                ...(card === "rebalance" && (!source.manifest.strategy || source.manifest.strategy === "og") ? {strategy:"og" as const} : {}),
                ...(card === "technical" ? {technical_mode:"auto" as const} : {}),
                ...(scoreSupported ? {score_supported_factors:true} : {}),
                ...(pairwise ? { pair_mode: "balanced", ...(pairBudget !== undefined ? { estimated_budget_inr: pairBudget } : {}) } : {})}),
                card+" start confirmation", stopped,confirming, traceRetry("scorecards", "scorecard_dispatch"));
              const technicalPublication = (result: CardResult, runId: number | null) => {
                const counts = result.technical_counts;
                return counts ? {
                  output_id: result.id, run_id: runId, covered: counts.complete + counts.provisional, expected: counts.expected,
                  technical_counts: { ...counts, bullish: result.technical_bullish },
                  technical_recovery: result.recovery && "state" in result.recovery ? result.recovery : undefined,
                  used_output_id: null, final_id: null,
                } : undefined;
              };
              if (card === "technical" && queued.evidence_id != null) {
                technicalEvidence = await api.result(queued.evidence_id).catch(() => undefined);
                if (stopped()) return;
                if (technicalEvidence) {
                  const published = technicalPublication(technicalEvidence, null);
                  updateStage(portfolio, card, {
                    ...(published ? { published, evidenceCoverage:`${published.covered}/${published.expected} scored` } : {}),
                    workflowSequence: sequence,
                  });
                  if (progressive) retainOutput(card, technicalEvidence);
                }
              }
              const publishPairwiseCoverage = (output: CardResult) => {
                const published = pairwiseOutputSummary(output, queued.run_id);
                if (published && !stopped()) updateStage(portfolio, card, {
                  published, evidenceCoverage: `${published.covered}/${published.expected} pairs judged`,
                  finalInputs: { stage2_revision: source.id, attempt: output.id },
                });
              };
              let observing = true;
              let pairwiseRead: Promise<void> | undefined;
              const observePairwise = () => {
                if (pairwiseRead || stopped()) return;
                pairwiseRead = api.result(queued.id).then(output => {
                  if (observing) publishPairwiseCoverage(output);
                }).catch(() => {
                  // The next run poll or the terminal fetch can recover this read.
                }).finally(() => { pairwiseRead = undefined; });
              };
              let run: RunResponse | null;
              try {
                run=queued.run_id==null?null:await waitForRunWithStageHandling(portfolio,card,queued.run_id,
                  queued.scoring_version===3 || card==="rebalance" || pairwise || (broker==="indmoney_us" && card==="technical"),
                  card==="pairwise" ? observePairwise : undefined);
              } finally {
                observing = false;
              }
              let result=await readSavedResult(queued.id, pairwise ? publishPairwiseCoverage : undefined);
              if (stopped()) return;
              if (progressive && card==="rebalance") retainOutput(card, result);
              if (card==="rebalance" && result.rebalance_readiness && result.status!=="completed" &&
                  (result.rebalance_readiness.awaiting || result.rebalance_readiness.provisional) && !(await stopIfRequested())) {
                // The preflight can finish after the initial cohort. Score only newly ready listings.
                const original=result;
                const priorQueued=queued;
                const priorRun=run;
                try {
                  const refreshed=await api.recover(result.id);
                  if (await stopIfRequested() || !isCurrentWorkflowOwner(runtimeOwner)) return;
                  if ((refreshed.rebalance_readiness?.repairable ?? 0)>0) {
                    queued=await api.start(source.id,card,{sequence,request_key:"workflow-"+sequence+"-ready-"+refreshed.id,
                      retry_attempt_id:refreshed.id,targets:targets[card]??[],score_supported_factors:Boolean(scoreSupported)});
                    run=queued.run_id==null?null:await waitForRunWithStageHandling(portfolio,card,queued.run_id,true);
                    const repaired = await readSavedResult(queued.id);
                    if (stopped()) return;
                    if (["failed", "cancelled"].includes(repaired.status)) throw new Error("Recovery output unavailable");
                    result=repaired;
                  }
                } catch (error) {
                  if (execution.cancelled) throw error;
                  // A failed follow-up does not invalidate the pinned original output.
                  result=original;queued=priorQueued;run=priorRun;
                }
              }
              if (stopped()) return;
              if (card === "threats" && !run && result.run_id != null) {
                run = await apiService.getRun(result.run_id).catch(() => null);
              }
              recoveringPairwise = card === "pairwise" && pairwiseIsActive(result);
              if (!recoveringPairwise) pendingCards.delete(card);
              retainOutput(card, result);
              const publishedTechnical = card === "technical" ? technicalPublication(result, queued.run_id) : undefined;
              const expectedListings = publishedTechnical?.expected ?? source.manifest.stocks.length;
              const scoredListings = publishedTechnical?.covered ?? result.scored ?? 0;
              await markCompleted(portfolio,card,{...(run?{...summarizeRun(run),...getRunProgress(run),lastRunId:run.id}:{
                totalLlms:0,completedLlms:0,...(broker === "india" || card === "technical" ? {runStatus:result.status === "completed" ? "completed" : "partial"} : {})}),
                ...(result.status !== "completed" ? {partialNotice:`Scorecard ${result.status}. ${scoredListings} of ${expectedListings} listings have verified scores.`} : {}),
                ...(card==="threats" && result.threat_counts ? {threatCounts:{...result.threat_counts,diagnostics:result.threat_diagnostics,status:result.status}} : {}),
                recommendedStocks:scoredListings,evidenceCoverage:result.pair_counts ? `${result.pair_counts.judged}/${result.pair_counts.expected} pairs judged` : `${scoredListings}/${expectedListings} scored`,
                ...(publishedTechnical ? { published:publishedTechnical } : {}),
                ...(result.pair_counts ? { published: pairwiseOutputSummary(result, queued.run_id) } : {}),
                ...(result.rebalance_audit?{published:{output_id:result.id,run_id:run?.id??null,covered:result.rebalance_audit.coverage.assessed,
                  expected:result.rows.length,used_output_id:null,final_id:null,counts:result.rebalance_audit.coverage,actions:result.rebalance_audit.actions,
                  leading_factor:result.rebalance_readiness?.leading_factor,affected:result.rebalance_readiness?.affected}}:{}),
                finalInputs:{stage2_revision:source.id,attempt:result.id}});
            } catch (error) {
              if (execution.cancelled) throw error;
              if (technicalEvidence && isCurrentWorkflowOwner(runtimeOwner)) {
                const notice = `Scores saved in output #${technicalEvidence.id}. Model processing was interrupted.`;
                pendingCards.delete(card);
                retainOutput(card, technicalEvidence);
                await markCompleted(portfolio, card, {
                  runStatus:"partial", activeRunId:null, partialNotice:notice,
                  finalInputs:{stage2_revision:source.id,attempt:technicalEvidence.id},
                });
                return;
              }
              const endedAt = new Date().toISOString();
              updateStage(portfolio,card,{state:"failed",runStatus:"failed",endedAt,error:normalizeError(error),activeRunId:null});
              await recordAutoRebalanceStage(portfolio,card,"failed",{runStatus:"failed",endedAt,error:normalizeError(error),finalInputs:{stage2_revision:source.id}});
            } finally {
              if (!recoveringPairwise && pendingCards.delete(card)) publishAvailable();
              finishedStages.add(card);
            }
          };
          const runCustom = async (definition: {id:string;name:string}) => {
            const id = definition.id;
            delete chosen[id];
            const setStatus = (text:string) => {
              if (isCurrentWorkflowOwner(runtimeOwner)) setCustomStatuses(old => {
                const current = old[portfolio];
                if (current?.sequence !== sequence) return old;
                return {...old, [portfolio]: {...current, cards: {...current.cards, [id]: text}}};
              });
            };
            try {
              if (!board || execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner)) return;
              setStatus("running");
              const launch = () => boardApi(apiService,broker).start(source.id,id,sequence,board.version);
              const queued = await launch();
              let checkedAt = Date.now();
              const stopped = () => execution.cancelled || !isCurrentWorkflowOwner(runtimeOwner);
              const read = () => retryWorkflowRead(()=>api.result(queued.id),definition.name+" output",stopped);
              let result = await read();
              while(["pending","queued","processing","running"].includes(result.status) && !stopped()) {
                await sleep(POLL_INTERVAL_MS);
                if(id==="bottom" && Date.now()-checkedAt >= 300000 && !stopped()) { await launch(); checkedAt=Date.now(); }
                result=await read();
              }
              if(stopped()) return;
              if (result.status==="failed") throw new Error(result.error ?? definition.name+" failed");
              pendingCards.delete(id);
              retainOutput(id, result);
              setStatus(result.status+" · "+(result.scored??0)+" listings scored");
            } catch(error) {setStatus(normalizeError(error));}
            finally { if (pendingCards.delete(id)) publishAvailable(); }
          };
          await Promise.allSettled([...cards.map(runCard),...customToRun.map(runCustom)]);
          if (customToRun.length) (broker === "india" ? reloadBoard : reloadUsBoard)();
          if (await stopIfRequested()) return;
          currentStage="actionables";
          if (shouldRunCurrentStage("actionables")) {
            await publication;
            if (await stopIfRequested()) return;
            if (!finalStarted) markRunning(portfolio,"actionables");
            const config = await loadFinalPolicy();
            const stillPending = [...pendingCards].filter(card => !chosen[card]);
            const final=await api.finalize(source.id,sequence,chosen,{...config,redistribute_unavailable:progressive},true,progressive ? stillPending : undefined,requestedCards);
            const frozenCoverage = await api.coverage?.(sequence).catch(() => null);
            const finalSummary=frozenCoverage?.final_summary?.id===final.id?frozenCoverage.final_summary:undefined;
            const saved=await markCompleted(portfolio,"actionables",updateActionables(final, final.pending_cards ?? stillPending, finalSummary));
            if (saved?.saved===false && /Final calculation could not be verified/i.test(saved.error)) throw new Error(saved.error);
          } else completeSkippedStage(portfolio,"actionables","Stage 4 not selected");
        } else {
          for (const stage of [...cards,"actionables"] as const) completeSkippedStage(portfolio,stage,"Stage not selected");
        }
        // Computation is complete, but history and completion notifications
        // must wait for every metadata write and matching durable server truth.
        const historySaved = await auditSession.verifyCompletion(STAGE_ORDER);
        if (!historySaved || execution.cancelled) return;
        if (shouldRunCurrentStage("actionables") && !suppressRunOutputs) {
          try {
            await apiService.queueAutoRebalanceCompletionEmail({
              portfolio: runMetadata.auto_rebalance_portfolio,
              sequence: runMetadata.auto_rebalance_sequence,
              label: runMetadata.auto_rebalance_label,
              completed_at: new Date().toISOString(),
              stages_completed: STAGE_ORDER.filter(shouldRunCurrentStage).map(
                getStageTileLabel,
              ),
            });
          } catch (emailError) {
            setCompletionEmailWarnings((current) => ({
              ...current,
              [portfolio]: `Completion email was not confirmed: ${normalizeError(emailError)}`,
            }));
            console.error("Failed to queue auto-rebalance success email", emailError);
          }
        }
        if (execution.paused) execution.paused = false;
        setWorkflowPaused(portfolio, false);
        window.setTimeout(() => {
          if (execution.executing || auditSessionsRef.current[portfolio]?.key !== auditSession.key) return;
          setStates((current) => {
            return {
              ...current,
              [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
                const info = current[portfolio][stage];
                acc[stage] =
                  info.state === "completed"
                    ? { ...info, state: "idle" }
                    : info;
                return acc;
              }, {} as WorkflowState),
            };
          });

          setSelectedInputs((current) => ({
            ...current,
            [portfolio]: {
              threats: new Set(["threats:next"]),
              swing: new Set(["swing:next"]),
              rebalance: new Set(["rebalance:next"]),
              technical: new Set(["technical:next"]),
              actionables: new Set(["actionables:next"]),
            },
          }));
        }, WORKFLOW_COMPLETION_RESET_DELAY_MS);
      } catch (error) {
        const wasCancelled = execution.cancelled;
        const message = wasCancelled
          ? "Auto-rebalance flow was killed by user."
          : normalizeError(error);
        const failedAt = new Date().toISOString();
        // Stage-level catches already persist actionable failures. Do not
        // write the same failure a second time from this workflow boundary.
        if (!(error instanceof RecordedWorkflowStageFailure)) {
          updateStage(portfolio, currentStage, {
            state: "failed",
            endedAt: failedAt,
            error: message,
            runStatus: wasCancelled ? "cancelled" : "failed",
          });
          void recordAutoRebalanceStage(
            portfolio,
            currentStage,
            wasCancelled ? "cancelled" : "failed",
            {
              endedAt: failedAt,
              error: message,
              runStatus: wasCancelled ? "cancelled" : "failed",
            },
          );
        }
        window.setTimeout(() => {
          if (execution.executing || auditSessionsRef.current[portfolio]?.key !== auditSession.key) return;
          setStates((current) => ({
            ...current,
            [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
              const info = current[portfolio][stage];
              acc[stage] =
                info.state === "failed" ? { ...info, state: "idle" } : info;
              return acc;
            }, {} as WorkflowState),
          }));

        }, WORKFLOW_COMPLETION_RESET_DELAY_MS);
      } finally {
        // Pauses, cancellations and genuine model failures also retain their
        // pending audit writes until bounded persistence attempts finish.
        try {
          await auditSession.drain();
          // The terminal audit update is now persisted; only now may the
          // containment-safe endpoint admit same-run saved partial evidence.
          if (recoverAfterSourceFailure && !execution.cancelled && isCurrentWorkflowOwner(runtimeOwner)) {
            try {
              const api = scorecardApi(apiService, runMetadata.auto_rebalance_portfolio);
              const sequence = runMetadata.auto_rebalance_sequence;
              const partial = await api.degradedMerge(sequence);
              if (!execution.cancelled && isCurrentWorkflowOwner(runtimeOwner)) {
                const ready = await api.parameterReadiness(partial.revision_id).catch(() => null);
                updateStage(portfolio, "swing", {workflowSequence:sequence, sourceRevision:partial.revision_id,
                  sourceMergeRevision:partial.revision_id, sourceListingCount:partial.coverage.admitted, sourceMergeError:null,
                  stage2Partial:partial.coverage, ...(ready?.requested_at ? {parameterCsv:ready.uploaded ?
                    {sequence, status:"accepted", startedAt:ready.requested_at, revision:ready.revision_id, endedAt:ready.uploaded_at} :
                    {sequence, status:"waiting", startedAt:ready.requested_at}} : {})});
                updateStage(portfolio, "actionables", {workflowSequence:sequence, partialNotice:partial.coverage.reason,
                  recommendedStocks:0, stage2Partial:partial.coverage, frozenFinal:{schema:"independent-scorecards-v1",
                    final_id:partial.final_id, workflow_sequence:sequence}});
              }
            } catch (error) {
              updateStage(portfolio, "swing", {workflowSequence:runMetadata.auto_rebalance_sequence,
                sourceMergeError:normalizeError(error)});
              setCompletionEmailWarnings(current => ({...current, [portfolio]:
                "Saved-source merge not yet available: " + normalizeError(error)}));
            }
          }
          if (checkpoint) {
            if (portfolio === "zerodha") clearIndiaCheckpoint(checkpoint);
            else clearUsRuleCheckpoint(checkpoint);
          }
        } catch (error) {
          setCompletionEmailWarnings(current => ({ ...current, [portfolio]: normalizeError(error) }));
        } finally {
          releaseCoordinator?.();
          execution.executing = false;
          setRunningPortfolio(portfolio, false);
        }
        setAnalysisOnlyRuns(current => ({ ...current, [portfolio]: false }));
        const wasCancelled = execution.cancelled;
        execution.jobs = [];
        delete activeAutoRebalanceMetadataRef.current[portfolio];
        setActiveAutoRebalanceMetadata((current) => {
          const next = { ...current };
          delete next[portfolio];
          return next;
        });
        if (wasCancelled) {
          const timestamp = new Date().toISOString();
          setStates((current) => ({
            ...current,
            [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
              const info = current[portfolio][stage];
              acc[stage] = ["running", "queued"].includes(info.state)
                ? {
                    ...info,
                    state: "failed",
                    endedAt: timestamp,
                    runStatus: "killed",
                    error: "Auto-rebalance flow was killed by user.",
                  }
                : info;
              return acc;
            }, {} as WorkflowState),
          }));
          window.setTimeout(() => {
            if (execution.executing || auditSessionsRef.current[portfolio]?.key !== auditSession.key) return;
            setStates((current) => ({
              ...current,
              [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
                const info = current[portfolio][stage];
                acc[stage] =
                  info.state === "failed" ? { ...info, state: "idle" } : info;
                return acc;
              }, {} as WorkflowState),
            }));

          }, WORKFLOW_COMPLETION_RESET_DELAY_MS);
        }
      }
    },
    [runtimeOwner, apiService, loadModelPreferences, scoreMatrixFormulaConfig, swingPrompts,
      analysisOnlyRuns,
      buildZerodhaPopupFeatures,
      completeSkippedStage,
      getAuditSession,
      markCompleted,
      markRunning,
      ensureZerodhaConnectedForSync,
      onDashboardRefresh,
      recordAutoRebalanceStage,
      resetPortfolio,
      selectedInputs,
      selectedStages, sourceSelections, cardPolicies, indiaBoard, boardIssue, reloadBoard, usBoard, usBoardIssue, reloadUsBoard, excludedExtras, parameterWaitSelection, screenLibrary, screenLibraryIssue, usScreenLibrary, usScreenLibraryIssue, reloadUsScreeners, pairPlanningBudget, scoreSupportedFactors, runSpendLimit,
      specificMode,
      updateStage,
      usdInrRate,
      waitForRunWithStageHandling, latestIndiaWorkflow, latestUsWorkflow, runningPortfolios, setRunningPortfolio, setPreflightPortfolio, setWorkflowPaused,
    ],
  );

  const restoredIndia = useRef<number | null>(null);
  useEffect(() => {
    if (!runtimeOwner || !indiaHistoryReady || !indiaBoard || !latestIndiaWorkflow || workflowExecution.current.zerodha.executing) return;
    const plan = readIndiaCheckpoint(runtimeOwner.id);
    if (!plan || restoredIndia.current === plan.metadata.auto_rebalance_sequence) return;
    if (latestIndiaWorkflow.sequence !== plan.metadata.auto_rebalance_sequence || !activeExecution(latestIndiaWorkflow.status)) {
      clearIndiaCheckpoint(plan);
      return;
    }
    restoredIndia.current = latestIndiaWorkflow.sequence;
    void runWorkflow("zerodha", undefined, undefined, undefined, plan);
  }, [runtimeOwner, indiaHistoryReady, indiaBoard, latestIndiaWorkflow, runWorkflow]);

  const restoredUsRule = useRef<number | null>(null);
  useEffect(() => {
    if (!runtimeOwner || !usHistoryReady || !usBoard || !latestUsWorkflow || workflowExecution.current.indmoneyUs.executing) return;
    const plan = readUsRuleCheckpoint(runtimeOwner.id);
    if (!plan || restoredUsRule.current === plan.metadata.auto_rebalance_sequence) return;
    if (latestUsWorkflow.sequence !== plan.metadata.auto_rebalance_sequence || !activeExecution(latestUsWorkflow.status)) {
      clearUsRuleCheckpoint(plan);
      return;
    }
    restoredUsRule.current = latestUsWorkflow.sequence;
    void runWorkflow("indmoneyUs", undefined, undefined, undefined, plan);
  }, [runtimeOwner, usHistoryReady, usBoard, latestUsWorkflow, runWorkflow]);

  const syncPortfolioNow = useCallback(
    async (
      portfolio: WorkflowPortfolio,
      payload?: IndMoneyUsPortfolioSnapshotCreateRequest,
      savedSnapshot?: IndMoneyUsPortfolioSnapshotDetail,
    ) => {
      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
      const zerodhaPopup =
        portfolio === "zerodha"
          ? window.open("about:blank", "zerodha-workflow-connect", buildZerodhaPopupFeatures())
          : null;
      try {
        markRunning(portfolio, "sync");
        if (portfolio === "zerodha") {
          await ensureZerodhaConnectedForSync(zerodhaPopup);
          const previousOverview = await apiService.zerodhaPortfolioOverview();
          await queueZerodhaPortfolioSyncWithAuthRetry(runtimeOwner);
          const overview = await waitForZerodhaPortfolioSync(
            previousOverview.latest?.captured_at,
            () => !isCurrentWorkflowOwner(runtimeOwner),
            runtimeOwner,
          );
          markCompleted(portfolio, "sync", {
            completedAt: overview.latest?.captured_at,
            portfolioStockCount: overview.latest?.holdings_count ?? null,
            runStatus: "synced",
          });
        } else if (payload) {
          const snapshot =
            await apiService.indmoneyUsCreatePortfolioSnapshot(payload);
          assertIndmoneyHoldingsSnapshot(snapshot);
          markCompleted(portfolio, "sync", {
            completedAt: snapshot.captured_at,
            runStatus: snapshot.parse_status,
            portfolioStockCount: snapshot.holdings_count,
          });
        } else {
          const overview = { latest: await readIndmoneySnapshotSource(readLatestIndmoneySnapshot, savedSnapshot) };
          markCompleted(portfolio, "sync", {
            completedAt: overview.latest?.captured_at,
            runStatus: overview.latest?.parse_status ?? "last snapshot",
            portfolioStockCount: overview.latest?.holdings_count ?? null,
          });
        }
        await onDashboardRefresh();
      } catch (error) {
        updateStage(portfolio, "sync", {
          state: "failed",
          endedAt: new Date().toISOString(),
          error: normalizeError(error),
          runStatus: "failed",
        });
      }
    },
    [runtimeOwner, apiService,
      buildZerodhaPopupFeatures,
      ensureZerodhaConnectedForSync,
      markCompleted,
      markRunning,
      onDashboardRefresh,
      updateStage,
    ],
  );

  useEffect(() => {
    const handleZerodhaDashboardSync = () => {
      if (runningPortfolios.zerodha || workflowExecution.current.zerodha.executing || (latestIndiaWorkflow && activeExecution(latestIndiaWorkflow.status))) return;
      void syncPortfolioNow("zerodha");
    };
    const handleIndmoneyDashboardSync = () => {
      if (runningPortfolios.indmoneyUs || workflowExecution.current.indmoneyUs.executing || (latestUsWorkflow && activeExecution(latestUsWorkflow.status))) return;
      setIndMoneySyncOnly(true);
      setDialogError(null);
      setDialogOpen(true);
    };
    window.addEventListener(
      ZERODHA_DASHBOARD_SYNC_NOW_EVENT,
      handleZerodhaDashboardSync,
    );
    window.addEventListener(
      INDMONEY_DASHBOARD_SYNC_NOW_EVENT,
      handleIndmoneyDashboardSync,
    );
    return () => {
      window.removeEventListener(
        ZERODHA_DASHBOARD_SYNC_NOW_EVENT,
        handleZerodhaDashboardSync,
      );
      window.removeEventListener(
        INDMONEY_DASHBOARD_SYNC_NOW_EVENT,
        handleIndmoneyDashboardSync,
      );
    };
  }, [runningPortfolios, latestIndiaWorkflow, latestUsWorkflow, syncPortfolioNow]);

  const handleIndMoneyContinue = useCallback(
    (
      mode: IndMoneySyncMode,
      payload?: IndMoneyUsPortfolioSnapshotCreateRequest,
      savedSnapshot?: IndMoneyUsPortfolioSnapshotDetail,
    ) => {
      setDialogError(null);
      setDialogOpen(false);
      if (indMoneySyncOnly) {
        setIndMoneySyncOnly(false);
        void syncPortfolioNow(
          "indmoneyUs",
          mode === "paste" ? payload : undefined,
          mode === "reuse" ? savedSnapshot : undefined,
        );
        return;
      }
      void runWorkflow("indmoneyUs", mode === "paste" ? payload : undefined, mode === "reuse" ? savedSnapshot : undefined);
    },
    [indMoneySyncOnly, runWorkflow, syncPortfolioNow],
  );

  const getBrokerStatus = useCallback(() => apiService.zerodhaStatus(), [apiService]);
  const connectBroker = useCallback(() => {
    const popup = window.open("about:blank", "zerodha-workflow-connect", buildZerodhaPopupFeatures());
    return ensureZerodhaConnectedForSync(popup);
  }, [buildZerodhaPopupFeatures, ensureZerodhaConnectedForSync]);

  const sections = useMemo(
    () => [
      {
        portfolio: "zerodha" as const,
        title: "OG Strategy",
        buttonLabel: "Run",
      },
      {
        portfolio: "indmoneyUs" as const,
        title: stageLedger ? "OG Strategy" : "IndMoney US Auto-Rebalance",
        buttonLabel: "Run",
      },
    ],
    [],
  );

  const renderSectionCard = (section: (typeof sections)[number]) => {
    const portfolio = section.portfolio;
    const runningPortfolio = runningPortfolios[portfolio] ? portfolio : null;
    const execution = workflowExecution.current[portfolio];
    const isBusy = preflightPortfolios[portfolio] || runningPortfolios[portfolio] || execution.executing;
    const audit = auditStates[portfolio];
    const savedWorkflowSequences = STAGE_ORDER.map(
      (stage) => states[section.portfolio][stage].workflowSequence,
    ).filter((sequence): sequence is number =>
      typeof sequence === "number" && Number.isSafeInteger(sequence) && sequence > 0,
    );
    const isUs = section.portfolio === "indmoneyUs";
    const broker = isUs ? "indmoney_us" : "india";
    const latestWorkflow = isUs ? latestUsWorkflow : latestIndiaWorkflow;
    const displayedWorkflowSequence =
      (runningPortfolio === section.portfolio ? activeAutoRebalanceMetadata[section.portfolio]?.auto_rebalance_sequence : null) ??
      (isUs ? latestWorkflow?.sequence : undefined) ??
      (savedWorkflowSequences.length ? Math.max(...savedWorkflowSequences) : null);
    const workflowStartedAt = workflowStartTimestamp(broker, displayedWorkflowSequence, latestWorkflow, activeAutoRebalanceMetadata[section.portfolio]);
    const recoverable = section.portfolio === "zerodha" && latestIndiaWorkflow?.sequence === displayedWorkflowSequence &&
      ["interrupted", "failed"].includes(latestIndiaWorkflow.status) &&
      latestIndiaWorkflow.stages.some(row => row.stage === "sync" && row.status === "completed") &&
      latestIndiaWorkflow.stages.some(row => row.stage === "swing" && (["completed", "partial"].includes(row.status) ||
        (row.provider_count > 0 && row.completed_provider_count === row.provider_count))) &&
      !latestIndiaWorkflow.stages.some(row => row.stage !== "sync" && row.stage !== "swing" &&
        (row.run_id || row.job_id || row.provider_count || ["completed", "partial"].includes(row.status)));
    const prepared = preparedSwing?.sequence === displayedWorkflowSequence ? preparedSwing : null;
    const openCard = (card: CardKey, tab?: ScorecardTab) => {
      const sequence = states[section.portfolio][card].workflowSequence ?? displayedWorkflowSequence;
      if (tab && sequence) setCardEvidence({market:section.portfolio, card, sequence, tab});
      else router.push(scorecardHref(section.portfolio, card, sequence, tab));
    };
    const openStage = (stage: WorkflowStageKey) => {
      if (isCard(stage)) openCard(stage);
      else if (stage === "actionables") setCardReview({portfolio:section.portfolio,stage,
        sequence:displayedWorkflowSequence ?? undefined, revision:states[section.portfolio].swing.sourceRevision ?? undefined});
      else if (isUs && stage === "sync") router.push(URLs.routes.console.indmoneyUs()+"#broker-portfolio");
      else navigateForStage(section.portfolio, stage);
    };
    const finalStage = states[section.portfolio].actionables;
    const llmElapsed = getWorkflowRunDuration(states[section.portfolio], displayedWorkflowSequence, now);
    const board = isUs ? usBoard : indiaBoard;
    const screenerSettings = isUs ? usScreeners : indiaScreeners;
    const {library: screeners} = screenerSettings;
    const swingAssigned = screeners?.assigned.og.includes("swing");
    const scorecards = isUs ? usScorecardRemoval : indiaScorecardRemoval;
    const customStatus = customStatuses[section.portfolio];
    const basketRevision = section.portfolio === "zerodha" ? scoreRevision : usRevision;
    const preparedOrders = section.portfolio === "zerodha" ? zerodhaBasketOrders : indmoneyAllocationUniverse;
    const basketReady = displayedWorkflowSequence !== null && (!finalStage.error || Boolean(finalStage.stage2Partial)) &&
      finalStage.frozenFinal?.workflow_sequence === displayedWorkflowSequence &&
      (Boolean(finalStage.stage2Partial) || (finalStage.frozenFinal.schema === "independent-scorecards-v1" && ((finalStage.finalSummary?.scored ?? 0) > 0 || (finalStage.recommendedStocks ?? 0) > 0)) ||
       Number(finalStage.frozenFinal.basket_order_count) > 0 ||
       (basketRevision?.sequence === displayedWorkflowSequence && preparedOrders.length > 0));
    const emailWarning = completionEmailWarnings[section.portfolio];
    const isSectionRunning = runningPortfolio === section.portfolio;
    const hasActiveStage = hasActiveWorkflowStage(section.portfolio, states);
    const showPauseKillControls = isSectionRunning || hasActiveStage;
    const savedActive = !isSectionRunning && latestWorkflow &&
      activeExecution(latestWorkflow.status) ? latestWorkflow : null;
    const controlSequence = savedActive?.sequence ?? (isSectionRunning
      ? activeAutoRebalanceMetadata[portfolio]?.auto_rebalance_sequence : null);
    const queuedStages = getQueuedStages(
      section.portfolio,
      states,
      runningPortfolio,
      specificMode,
      selectedStages,
    );
    const onActivityBoard = (stage: WorkflowStageKey) =>
      !isUs || !isCard(stage) || !board || board.enabled.includes(stage);
    const activeStages: {name: string; status: string}[] = savedActive
      ? savedActive.stages.filter(row => onActivityBoard(row.stage) && activeExecution(row.status)).map(row => ({name:getStageTileLabel(row.stage),status:row.status}))
      : STAGE_ORDER.flatMap(stage => {
        if (!onActivityBoard(stage)) return [];
        const state = queuedStages.has(stage) ? "queued" : states[section.portfolio][stage].state;
        return activeExecution(state) ? [{name:getStageTileLabel(stage),status:state}] : [];
      });
    const customActivity = isSectionRunning && customStatus && customStatus.sequence === displayedWorkflowSequence ? [
      ...Object.entries(customStatus.screens).filter(([,status]) => activeExecution(status))
        .map(([id,status]) => ({name:screeners?.screeners.find(screen => screen.id === id)?.name ?? id,status})),
      ...Object.entries(customStatus.cards).filter(([,status]) => activeExecution(status))
        .map(([id,status]) => ({name:board ? cardLabel(board,id) : id,status})),
    ] : [];
    const workflowWork = [...activeStages, ...customActivity];
    const parameterCsv = states[portfolio].swing.parameterCsv;
    const waitingForParameterCsv = parameterCsv?.sequence === displayedWorkflowSequence &&
      (parameterCsv?.status === "requesting" || parameterCsv?.status === "waiting" || parameterCsv?.status === "recovering");
    const ruleRecovery = parameterCsv?.ruleRecovery;
    const recoveredRules = Boolean(ruleRecovery?.legacy && ruleRecovery.planned > 0 && ruleRecovery.saved === ruleRecovery.planned);
    const upstreamCards = recoveredRules ? cards.filter(card => board?.enabled.includes(card)) : cards;
    const upstreamReceiptsConfirmed = ["sync", "swing", ...upstreamCards].every(stage => {
      const receipt = savedActive?.stages.find(row => row.stage === stage);
      return receipt !== undefined && !activeExecution(receipt.status);
    });
    const savedStage4Receipt = savedActive?.stages.find(row => row.stage === "actionables");
    const canPublishSaved = savedActive?.sequence === displayedWorkflowSequence && !waitingForParameterCsv &&
      upstreamReceiptsConfirmed && (!savedStage4Receipt || activeExecution(savedStage4Receipt.status)) &&
      (recoveredRules || workflowWork.every(item => item.name === getStageTileLabel("actionables"))) &&
      Boolean(states[section.portfolio].swing.sourceRevision);
    const stageConfirmationNotice = parameterCsv?.sequence === displayedWorkflowSequence &&
      parameterCsv?.status === "accepted" && !upstreamReceiptsConfirmed
      ? "Stage 3 inputs accepted. Waiting for saved scorecard receipts."
      : "Waiting for workflow stage confirmation";
    const recoveryKey = `${broker}:${displayedWorkflowSequence}`;
    const legacyRuleCards = board ? additionalBoardCards(board)
      .filter(card => isCsvScorecard(card.id) && !excludedExtras[portfolio].includes("card/" + card.id))
      .map(card => card.id) : [];
    const canResumeRules = savedActive?.sequence === displayedWorkflowSequence && parameterCsv?.status === "accepted" &&
      parameterCsv.sequence === displayedWorkflowSequence && !ruleRecovery && !workflowExecution.current[portfolio].executing &&
      legacyRuleCards.length > 0;
    const runningTiles = workflowWork.filter(({status}) => status === "running" || status === "processing").map(({name}) => name);
    const queuedTiles = workflowWork.filter(({status}) => status !== "running" && status !== "processing").map(({name}) => name);
    const usRecovery = isUs ? states.indmoneyUs.technical.published?.technical_recovery : undefined;
    const usPairs = isUs ? states.indmoneyUs.pairwise.published?.recovery : undefined;
    const backgroundWork = [
      ...(usRecovery?.next_retry ? [`Technical Scan evidence retry ${formatCompactStageTime(usRecovery.next_retry)} IST`] : []),
      ...(usPairs?.next_at ? [`Pairwise next check ${formatCompactStageTime(new Date(usPairs.next_at * 1000).toISOString())} IST`] : []),
    ];
    const showQuotaLlmSwitchWarning = shouldShowQuotaLlmSwitchWarning(
      states[section.portfolio],
    );

    const preferences = isUs ? usSelection : indiaSelection;
    const checked = (id:string) => id === "parameters" ? preferences.waitForParameters : STAGE_ORDER.includes(id as WorkflowStageKey)
      ? selectedStages[section.portfolio].has(id as WorkflowStageKey) : !excludedExtras[section.portfolio].includes(id);
    const basketHistoryReady = isUs ? usHistoryReady : indiaHistoryReady;
    const basketSequence = (isSectionRunning
      ? activeAutoRebalanceMetadata[portfolio]?.auto_rebalance_sequence : latestWorkflow?.sequence) ?? undefined;
    const basketUnavailable = !runtimeOwner || !basketHistoryReady || (isSectionRunning && !basketSequence) ||
      (!isUs && (!board || !preferences.ready)) ? "Waiting for saved workflow evidence" : undefined;
    // A presentation choice is not a preparation or trading action. Both entry
    // buttons invoke the same existing opener with identical native arguments.
    const launchFinalBasket = (presentation: BasketPresentation) => {
      if (basketUnavailable) return;
      if (section.portfolio === "zerodha") {
        setZerodhaBasketPresentation(presentation);
        void openZerodhaBasketPreview({
          selectedCards: indiaBoard?.enabled.filter(card => checked(isCard(card) ? card : "card/" + card)) ?? [],
          liveSequence: basketSequence,
          workflowActive: Boolean(showPauseKillControls || savedActive),
        });
      } else {
        setIndmoneyBasketPresentation(presentation);
        void openIndmoneyBasketPreview(basketSequence);
      }
    };
    const selectionDisabled = isBusy || !preferences.ready;
    const toggle = (id:string) => preferences.select([id], !checked(id));
    const tileIds = [...STAGE_ORDER.filter(stage=>stage === "swing" ? swingAssigned !== false : !isCard(stage) || board?.enabled.includes(stage)),"merge",
      ...(screeners?.assigned.og ?? []).filter(id=>id!=="swing").map(id=>"screen/"+id),
      ...(board?.enabled ?? []).filter(id=>!isCard(id)).map(id=>"card/"+id)];
    const runButton = (
      <Button
        type="button"
        disabled={selectionDisabled || !tileIds.some(checked)}
        onClick={() => {
          if (isBusy) return;
          if (section.portfolio === "indmoneyUs") {
            if (!checked("sync")) { void runWorkflow("indmoneyUs"); return; }
            setDialogError(null);
            setIndMoneySyncOnly(false);
            setDialogOpen(true);
            return;
          }
          void runWorkflow("zerodha");
        }}
        className="h-11 w-full justify-center gap-3 rounded-full bg-slate-950 px-7 text-xs font-extrabold uppercase tracking-[0.18em] text-white shadow-lg shadow-slate-950/15 hover:bg-slate-900 disabled:opacity-50 xl:w-auto"
      >
        <Play className="size-4" />
        {preflightPortfolios[portfolio] ? "Checking…" : section.buttonLabel.toUpperCase()}
      </Button>
    );

    return (
      <div
        key={section.portfolio}
        className={stageLedger ? "min-w-0 rounded-2xl border border-indigo-200 bg-indigo-50/50 p-4" : "rounded-[28px] border border-slate-200 bg-white p-6 shadow-md shadow-slate-200/70"}
      >
        <div className="flex flex-col gap-4 md:flex-row md:flex-wrap md:items-start md:justify-between">
          <div className="min-w-0 md:flex-[1_1_12rem]">
            <div className="flex items-center gap-2">
              <h2 className="text-xl font-medium text-slate-950">
                {section.title}
              </h2>
              <Link
                href={URLs.routes.console.autoRebalanceRuns(section.portfolio)}
                className="inline-flex size-8 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-600 shadow-sm transition hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                aria-label={`Open ${section.title} run history`}
                title="Open auto-rebalance run history"
              >
                <History className="size-4" />
              </Link>
            </div>
            <p className="mt-2 text-base leading-6 text-slate-500">
              Last/Current run{displayedWorkflowSequence !== null ? ` #${displayedWorkflowSequence}` : ""}: Start time (IST){" "}
              {formatCompactStageTime(workflowStartedAt)}
            </p>
            {(showPauseKillControls || savedActive || isUs) &&
              <div role="status" aria-label="Workflow activity" className="mt-2 space-y-1 text-sm text-slate-700">
                {runningTiles.length > 0 && <p><strong>Running</strong> · {runningTiles.join(", ")}</p>}
                {queuedTiles.length > 0 && <p><strong>Queued</strong> · {queuedTiles.join(", ")}</p>}
                {waitingForParameterCsv ? <p>{parameterCsv?.status === "recovering" ? "Recovering verified Stage 3 inputs" : "Waiting for the Stage 3 parameter CSV"}</p> :
                  workflowWork.length === 0 && <p>{showPauseKillControls || savedActive ? stageConfirmationNotice : "No workflow stages running"}</p>}
                {backgroundWork.length > 0 && <p><strong>Background work</strong> · {backgroundWork.join(" · ")}</p>}
              </div>}
            <RunSideEffectPolicyNotice policy={
              isSectionRunning && activeAutoRebalanceMetadata[section.portfolio]?.notificationSuppressionConfirmed
                ? { version: 1, mode: "analysis_only" }
                : !isSectionRunning && latestWorkflow?.sequence === displayedWorkflowSequence
                  ? latestWorkflow.side_effect_policy
                  : null
            } />
            {canResumeRules && board && parameterCsv?.status === "accepted" && <Button type="button" variant="outline"
              className="mt-2" disabled={actionablesRecovery?.busy} onClick={async () => {
                setActionablesRecovery({key:recoveryKey,busy:true});
                try {
                  const api = scorecardApi(apiService, broker);
                  let resumed = await api.requestParameters(parameterCsv.revision, {
                    cards: legacyRuleCards, board_version: board.version, resume_saved: true,
                  });
                  const stopped = () => !isCurrentWorkflowOwner(runtimeOwner);
                  while (!stopped()) {
                    updateStage(portfolio, "swing", {parameterCsv: resumed.uploaded ? {
                      ...parameterCsv, revision:resumed.revision_id, endedAt:resumed.uploaded_at,
                      missing:resumed.coverage?.unavailable.length, ruleRecovery:resumed.rule_recovery,
                      listingBreakdown:resumed.listing_breakdown,
                    } : {sequence:parameterCsv.sequence,status:"recovering",startedAt:resumed.requested_at,
                      ruleRecovery:resumed.rule_recovery}});
                    if (resumed.dispatch_error) throw new Error(resumed.dispatch_error);
                    if (!resumed.rule_recovery || resumed.rule_recovery.saved === resumed.rule_recovery.planned) break;
                    await sleep(10_000);
                    if (stopped()) return;
                    resumed = await retryWorkflowRead(() => api.parameterReadiness(parameterCsv.revision), "Saved rule scorecards", stopped);
                  }
                  if (!stopped()) {
                    await loadLatestIdleStageInfo();
                    setActionablesRecovery(null);
                  }
                } catch (error) {
                  setActionablesRecovery({key:recoveryKey,busy:false,error:normalizeError(error)});
                }
              }}>Resume saved rule scorecards</Button>}
            {canPublishSaved && savedActive && <div className="mt-2 text-sm">
              <Button type="button" variant="outline" disabled={actionablesRecovery?.busy} onClick={async () => {
                setActionablesRecovery({key:recoveryKey,busy:true});
                try {
                  await scorecardApi(apiService, broker).publishSavedActionables(savedActive.sequence);
                  await loadLatestIdleStageInfo();
                  setActionablesRecovery(null);
                } catch (error) {
                  setActionablesRecovery({key:recoveryKey,busy:false,error:normalizeError(error)});
                }
              }}>{actionablesRecovery?.key === recoveryKey && actionablesRecovery.busy ? "Publishing…" : "Publish Stage 4 from saved scorecards"}</Button>
              {actionablesRecovery?.key === recoveryKey && actionablesRecovery.error && <p role="alert">{actionablesRecovery.error}</p>}
            </div>}
            {recoverable && latestIndiaWorkflow && !isBusy && <div className="mt-3 space-y-1 text-sm">
              {prepared ? <>
                <p role="status">Stage 2 revision #{prepared.id} · {prepared.listings} merged listings · holdings snapshot #{prepared.snapshot_id} · Swing jobs {prepared.swing_job_ids.map(id => "#"+id).join(", ")}</p>
                <Button type="button" onClick={() => void runWorkflow("zerodha", undefined, undefined, {
                  revision: prepared.id, sequence: prepared.sequence, analysisOnly: latestIndiaWorkflow.side_effect_policy?.mode === "analysis_only",
                  maxCostInr: latestIndiaWorkflow.max_cost_inr,
                })}>Run scorecards from these inputs</Button>
              </> : <Button type="button" disabled={preparingSwing} onClick={async () => {
                setPreparingSwing(true); setRecoveryIssue("");
                try {
                  const saved = await scorecardApi(apiService, "india").prepareSwingSource(latestIndiaWorkflow.sequence);
                  setPreparedSwing(saved);
                  setSourceSelections(prev => ({...prev, zerodha: saved.id}));
                  await loadLatestIdleStageInfo();
                } catch (error) { setRecoveryIssue(normalizeError(error)); }
                finally { setPreparingSwing(false); }
              }}>{preparingSwing ? "Preparing…" : "Prepare saved Swing inputs"}</Button>}
              {!prepared && <p>Uses the latest portfolio snapshot and this run’s saved screeners. No model charge.</p>}
              {recoveryIssue && <p role="alert" className="text-red-700">{recoveryIssue}</p>}
            </div>}
            {stageLedger && !surface ? <WorkflowRunBoundary historyHref={URLs.routes.console.autoRebalanceRuns(section.portfolio)} /> : null}

          </div>
          {stageLedger && <StrategyRiskHorizon market={broker} strategy="OG Strategy" board={board} />}
          <div aria-label={stageLedger ? "Run controls" : undefined} className="flex w-full min-w-0 flex-col items-start gap-3 md:w-auto md:max-w-full md:items-end">
            <div
              className={
                showPauseKillControls
                  ? "grid w-full min-w-0 grid-cols-2 gap-2 md:w-60"
                  : "flex w-full min-w-0 flex-col gap-2 sm:flex-row sm:flex-wrap sm:justify-end md:w-auto"
              }
            >
              {controlSequence && runtimeOwner
                ? <SavedWorkflowControls key={broker + controlSequence} owner={runtimeOwner.id}
                    workflow={{portfolio: broker, sequence: controlSequence}} client={apiService}
                    onPause={paused => { execution.paused = paused; setWorkflowPaused(portfolio, paused); }}
                    onKill={() => { execution.cancelled = true; execution.paused = false; setWorkflowPaused(portfolio, false); }}
                    onStopped={() => {
                      if (!isCurrentWorkflowOwner(runtimeOwner)) return;
                      if (!execution.executing) setRunningPortfolio(portfolio, false);
                      setStates(current => {
                        const next = { ...current[portfolio] };
                        for (const stage of STAGE_ORDER) {
                          if (["running", "queued"].includes(next[stage].state)) {
                            next[stage] = { ...next[stage], state: "failed", endedAt: new Date().toISOString(),
                              runStatus: "cancelled", error: "Auto-rebalance flow was killed by user." };
                          }
                        }
                        return { ...current, [portfolio]: next };
                      });
                    }}
                    refresh={loadLatestIdleStageInfo}/>
              : !showPauseKillControls && !(isUs ? usHistoryReady : indiaHistoryReady) ?
                workflowHistoryError ? null : <span role="status">Checking workflow status…</span>
              : showPauseKillControls ? (
                <>
                  <Button
                    type="button"
                    disabled={execution.cancelled}
                    onClick={() => {
                      execution.paused = !execution.paused;
                      const sequence = activeAutoRebalanceMetadata[section.portfolio]?.auto_rebalance_sequence;
                      if (sequence && runtimeOwner) {
                        window.localStorage.setItem(workflowControlKey(runtimeOwner.id, sequence, broker), execution.paused ? "pause" : "resume");
                      }
                      setWorkflowPaused(portfolio, execution.paused);
                    }}
                    className={cn(
                      "h-auto w-full shrink-0 justify-center whitespace-normal rounded-full px-6 py-2 text-center leading-5 text-white shadow-sm transition",
                      workflowPaused[portfolio]
                        ? "bg-emerald-600 hover:bg-emerald-700"
                        : "bg-orange-500 hover:bg-orange-600",
                    )}
                  >
                    {workflowPaused[portfolio] ? (
                      <Play className="mr-2 size-4 fill-current" />
                    ) : (
                      <Pause className="mr-2 size-4 fill-current" />
                    )}
                    {workflowPaused[portfolio] ? "Resume" : "Pause"}
                  </Button>
                  <Button
                    type="button"
                    disabled={execution.cancelled}
                    onClick={() => {
                      const timestamp = new Date().toISOString();

                      const sequence = activeAutoRebalanceMetadata[portfolio]?.auto_rebalance_sequence;
                      if (runtimeOwner && sequence) {
                        localStorage.setItem(workflowControlKey(runtimeOwner.id, sequence, broker), "kill");
                      }
                      execution.cancelled = true;
                      execution.paused = false;
                      setWorkflowPaused(portfolio, false);
                      if (!execution.executing) setRunningPortfolio(portfolio, false);
                      setStates((current) => ({
                        ...current,
                        [portfolio]: STAGE_ORDER.reduce((acc, stage) => {
                          const info = current[portfolio][stage];
                          acc[stage] = ["running", "queued"].includes(info.state)
                            ? {
                                ...info,
                                state: "failed",
                                endedAt: timestamp,
                                runStatus: "killed",
                                error: "Auto-rebalance flow was killed by user.",
                              }
                            : info;
                          return acc;
                        }, {} as WorkflowState),
                      }));
                      void Promise.allSettled(
                        STAGE_ORDER.filter((stage) =>
                          ["running", "queued"].includes(
                            states[portfolio][stage].state,
                          ),
                        ).map((stage) =>
                          recordAutoRebalanceStage(portfolio, stage, "cancelled", {
                            endedAt: timestamp,
                            runStatus: "cancelled",
                            error: "Auto-rebalance flow was killed by user.",
                          }),
                        ),
                      );
                      void Promise.allSettled(
                        execution.jobs.map((job) =>
                          job.kind === "job" ? apiService.cancelJob(job.id) : apiService.cancelRun(job.id),
                        ),
                      );
                    }}
                    className="h-auto w-full shrink-0 justify-center whitespace-normal rounded-full bg-red-600 px-6 py-2 text-center leading-5 text-white hover:bg-red-700"
                  >
                    <X className="mr-2 size-4" />
                    {execution.cancelled ? "Stopping…" : "Kill"}
                  </Button>
                </>
              ) : section.portfolio === "zerodha" && checked("sync") ? (
                <ZerodhaRunGate getStatus={getBrokerStatus} connect={connectBroker} disabled={isBusy}>{runButton}</ZerodhaRunGate>
              ) : runButton}
            </div>
            {!isBusy && <details className="w-full rounded-lg border border-slate-200 p-2 text-sm">
              <summary className="cursor-pointer">Run budget</summary>
              <div className="mt-2 grid gap-2">
                <label className="grid gap-1">Run LLM spending limit (₹)
                  <input type="number" min="0" max="100000" step="0.01" className="rounded border border-slate-300 px-2 py-1"
                    value={runSpendLimit[portfolio] ?? ""} placeholder="No limit set"
                    onChange={event => setRunSpendLimit(current => ({ ...current, [portfolio]: event.target.value }))} />
                </label>
                {board?.enabled.includes("pairwise") && (broker === "india" || board.shared_cards?.includes("pairwise")) &&
                  <label className="grid gap-1">Pairwise planning budget (₹)
                    <input type="number" min="0.01" max="100000" step="0.01" className="rounded border border-slate-300 px-2 py-1"
                      value={pairPlanningBudget[portfolio] ?? ""} placeholder="No budget set"
                      onChange={event => setPairPlanningBudget(current => ({ ...current, [portfolio]: event.target.value }))} />
                    <span className="text-xs text-slate-600">Balanced schedule. The planning estimate applies to Pairwise only.</span>
                  </label>}
              </div>
            </details>}
            <AnalysisOnlyRunControl
              checked={analysisOnlyRuns[portfolio]}
              disabled={isBusy || Boolean(savedActive)}
              onChange={checked => setAnalysisOnlyRuns(current => ({ ...current, [portfolio]: checked }))}
            />

          </div>
        </div>

        {preflightPortfolios[portfolio] && <p role="status" className="mt-4 text-sm text-blue-800">Checking configuration, stage dependencies and saved inputs before starting…</p>}
        {Boolean(preflightErrors[section.portfolio]?.length) && (
          <div role="alert" className="my-4 rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-950">
            <h3 className="font-semibold">Pre-run checks found issues</h3>
            <p className="mt-1">Resolve these issues, then press Run to check again.</p>
            <ul className="mt-2 list-disc space-y-2 pl-5">
              {preflightErrors[section.portfolio]?.map((error, index) => <li key={index} className="whitespace-pre-line">{error}</li>)}
            </ul>
          </div>
        )}

        {preferences.error && <p role="alert" className="my-2 text-sm text-rose-800">{preferences.error}{" "}
          <button type="button" className="underline" onClick={preferences.retry}>Retry</button></p>}
        {preferences.saving && <p role="status" className="my-2 text-xs text-slate-600">Saving run selections…</p>}
        {(screenerSettings.removeError || scorecards.removeError) && <p role="alert" className="my-2 text-sm text-rose-800">{screenerSettings.removeError || scorecards.removeError}</p>}
        <TileRunSelection.Provider value={{checked,toggle,select:preferences.select,disabled:selectionDisabled}}><WorkflowStageLedger workflowSequence={displayedWorkflowSequence} onOpenStage={openStage} scorecardBoard={board}
          recoverPartial={displayedWorkflowSequence != null && canRecoverSavedStage2(latestWorkflow, broker, displayedWorkflowSequence,
            Boolean(states[section.portfolio].swing.sourceRevision), Boolean(isBusy || hasActiveStage || savedActive)) ? async () => {
            const partial = await scorecardApi(apiService, broker).degradedMerge(displayedWorkflowSequence);
            updateStage(section.portfolio, "swing", {workflowSequence:displayedWorkflowSequence, sourceRevision:partial.revision_id, sourceMergeRevision:partial.revision_id,
              sourceListingCount:partial.coverage.admitted, stage2Partial:partial.coverage});
            updateStage(section.portfolio, "actionables", {workflowSequence:displayedWorkflowSequence, stage2Partial:partial.coverage,
              partialNotice:partial.coverage.reason, recommendedStocks:0});
            await loadLatestIdleStageInfo();
          } : undefined}
          resumePartialThreat={displayedWorkflowSequence != null && canResumeSavedPartialNative(latestWorkflow, broker, displayedWorkflowSequence,
            states[section.portfolio].swing.sourceMergeRevision ?? states[section.portfolio].swing.sourceRevision, states[section.portfolio].swing.workflowSequence,
            states[section.portfolio].swing.stage2Partial?.status, Boolean(isBusy || hasActiveStage || savedActive)) ? async revisionId => {
            const receipt = await scorecardApi(apiService, broker).resumePartialNative(displayedWorkflowSequence, revisionId);
            await loadLatestIdleStageInfo();
            return "Native Threat receipt " + receipt.native_request_id + " · " + receipt.native_status + " · saved analysis only";
          } : undefined}
          swingAssigned={swingAssigned} swingRemoval={swingAssigned ? {onSelect: () => void screenerSettings.remove("swing", "og"), disabled: isBusy || Boolean(savedActive) || screenerSettings.removing} : undefined}
          scorecardRemoval={id => ({onSelect: () => void scorecards.remove(id), disabled: !board || isBusy || Boolean(savedActive) || scorecards.removing})}
          renderScorecards={tiles => <CustomBoardTiles board={board} market={isUs ? "indmoney_us" : "india"}
            issue={isUs ? usBoardIssue : boardIssue} reload={isUs ? reloadUsBoard : reloadBoard}
            client={apiService} finalSummary={finalStage.finalSummary}
            removal={id => ({onSelect: () => void scorecards.remove(id), disabled: isBusy || Boolean(savedActive) || scorecards.removing})}
            sequence={displayedWorkflowSequence} active={showPauseKillControls || Boolean(savedActive)}
            selected={id => isSectionRunning && customStatus ? Object.hasOwn(customStatus.cards, id) : checked("card/" + id)}
            status={customStatus?.sequence === displayedWorkflowSequence ? customStatus?.cards ?? {} : {}}>{tiles}</CustomBoardTiles>} basketReady={basketReady} active={runningPortfolio === section.portfolio} market={section.portfolio} board enabled={stageLedger} view={ledgerView} historyHref={URLs.routes.console.autoRebalanceRuns(section.portfolio)} onStockFlowClick={() => setStockFlowPortfolio(section.portfolio)} onManageSource={() => setCardReview({portfolio:section.portfolio,stage:"source"})} onManageCard={stage => setCardReview({portfolio:section.portfolio,stage})}>
          {STAGE_ORDER.map((stage) => (
            <WorkflowStageTile
              key={stage}
              stage={stage}
              info={
                queuedStages.has(stage)
                  ? { ...states[section.portfolio][stage], state: "queued" }
                  : states[section.portfolio][stage]
              }
              now={now}
              selectable={specificMode[section.portfolio] && !selectionDisabled}
              selected={selectedStages[section.portfolio].has(stage)}
              onClick={
                specificMode[section.portfolio] && !selectionDisabled
                  ? () => toggle(stage)
                  : () => openStage(stage)
              }
              onInfoClick={stage !== "sync" && stage !== "actionables"
                  ? () => void showStageLlmInfo(section.portfolio, stage)
                  : undefined
              }
              onInputClick={isCard(stage) ? () => openCard(stage,"inputs") : stage==="actionables" ? ()=>setCardReview({portfolio:section.portfolio,stage}) :
                stage==="swing" ? ()=>openInputSelection(section.portfolio,stage):undefined}
              onPromptClick={isCard(stage) ? () => openCard(stage,"prompts") :
                stage==="swing" ? ()=>showStagePrompt(section.portfolio,stage):undefined}
              onOutputClick={() => {
                  if (isCard(stage)) { openCard(stage, "output"); return; }
                  if(stage==="actionables"){openStage(stage);return;}
                setActionablesCalculationsPortfolio(null);
                void showStageOutput(section.portfolio,stage,states[section.portfolio][stage].lastRunId ?? undefined);
              }}
              onSyncNowClick={
                stage === "sync"
                  ? () => {
                      if (section.portfolio === "indmoneyUs") {
                        setDialogError(null);
                        setIndMoneySyncOnly(true);
                        setDialogOpen(true);
                        return;
                      }
                      void syncPortfolioNow("zerodha");
                    }
                  : undefined
              }
              onPlaceOrderClick={stage === "actionables" ? () => launchFinalBasket("v1") : undefined}
              onPlaceOrderV2Click={basketV2Enabled && stage === "actionables" ? () => launchFinalBasket("v2") : undefined}
              placeOrderLabel="View Final Basket"
              placeOrderUnavailable={stage === "actionables" ? basketUnavailable : undefined}
              onCalculationsClick={
                stage === "actionables"
                  ? () => {
                      if (finalStage.frozenFinal?.schema === "independent-scorecards-v1" || !finalStage.frozenFinal) {
                        openStage("actionables");
                        return;
                      }
                      window.location.hash = "final-actionables";
                      setActionablesCalculationsPortfolio(section.portfolio);
                      void showStageOutput(section.portfolio, "actionables");
                    }
                  : undefined
              }
            />
          ))}
        </WorkflowStageLedger></TileRunSelection.Provider>
        {showQuotaLlmSwitchWarning ? (
          <div className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 px-5 py-4 text-sm leading-6 text-amber-950 shadow-sm">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex min-w-0 gap-3">
                <AlertCircle className="mt-0.5 size-5 shrink-0 text-amber-600" />
                <div>
                  <p className="font-extrabold">Threat Scan quota exceeded.</p>
                  <p className="mt-1">
                    Choose another model for Threats and rerun it against the same Stage 2 revision.
                  </p>
                </div>
              </div>
              <div className="flex shrink-0 flex-col gap-2 sm:flex-row">
                <Button
                  type="button"
                  variant="outline"
                  className="h-9 rounded-full border-amber-300 bg-white px-4 text-xs font-extrabold text-amber-950 hover:bg-amber-100"
                  onClick={() =>
                    void showStageLlmInfo(section.portfolio,"threats")
                  }
                >
                  Switch Threats LLMs
                </Button>
              </div>
            </div>
          </div>
        ) : null}
        {audit?.status === "pending" ? (
          <p role="status" className="mt-2 flex items-center gap-2 text-sm text-amber-800">
            <Loader2 className="size-4 shrink-0 animate-spin" />
            {audit.label}: run history confirmation pending. Completed outputs remain available.
          </p>
        ) : null}
        {emailWarning ? <p role="alert" className="mt-2 text-sm text-amber-800">{emailWarning}</p> : null}
        <div className="mt-5 flex items-center justify-between gap-3 rounded-2xl border border-emerald-100 bg-emerald-50 px-5 py-4 text-base font-normal text-emerald-950">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <RebalanceStockFlowTrigger
              portfolio={section.portfolio}
              onClick={() => setStockFlowPortfolio(section.portfolio)}
            />
            <div>
              {llmElapsed ? `LLM stage elapsed time: ${llmElapsed} · ` : ""}
              <span title={costRateLabel}>Total cost incurred in last Auto-rebalance:{" "}
              {formatRebalanceCost(
                !isSectionRunning && savedRunCosts[section.portfolio]?.sequence === displayedWorkflowSequence
                  ? savedRunCosts[section.portfolio]!
                  : getWorkflowRunCost(states[section.portfolio], displayedWorkflowSequence, usdInrRate), usdInrRate
              )}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void openAutoRebalanceCostHistory(section.portfolio)}
            className="inline-flex size-10 shrink-0 items-center justify-center rounded-full border border-emerald-200 bg-white text-emerald-700 shadow-sm transition hover:border-emerald-300 hover:bg-emerald-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
            aria-label={`Open ${section.title} cost history`}
            title="Open previous scan cost history"
          >
            <History className="size-5" />
          </button>
        </div>
      </div>
    );
  };

  useEffect(() => {
    setLedgerView("ledger");
    setCardEvidence(null);
    setCardReview(null);
    setDialogOpen(false);
    setIndMoneySyncOnly(false);
    setStockFlowPortfolio(null);
    closeAutoRebalanceCostHistory();
    setLlmDialogStage(null);
    setPromptDialog(null);
    closeOutputDialog();
    setInputDialog(null);
    setZerodhaBasketOpen(false);
    setIndmoneyBasketOpen(false);
    outputRequestRef.current += 1;
    llmDialogRequestRef.current += 1;
  }, [surface?.target, surface?.market, surface?.scorecards?.sequence, surface?.scorecards?.card, closeAutoRebalanceCostHistory, closeOutputDialog]);

  const publishedActionables = stockFlowPortfolio ? states[stockFlowPortfolio].actionables : null;
  const stockFlowSequence = surface?.scorecards?.sequence ?? (stockFlowPortfolio
    ? activeAutoRebalanceMetadata[stockFlowPortfolio]?.auto_rebalance_sequence ??
      (stockFlowPortfolio === "zerodha" ? latestIndiaWorkflow?.sequence : latestUsWorkflow?.sequence)
    : undefined);
  const zerodhaSection = sections[0];
  const indmoneySection = sections[1];

  const content = (
    <AutomatedRebalanceReliabilityBridge>
      {cardReview && <ScorecardReview key={cardReview.portfolio+cardReview.stage} portfolio={cardReview.portfolio} stage={cardReview.stage}
        workflowSequence={cardReview.sequence} launchMode={cardReview.launchMode}
        initialAttempt={cardReview.attempt} revisionId={cardReview.revision ?? sourceSelections[cardReview.portfolio]} previousFormula={scoreMatrixFormulaConfig} fallbackPolicy={migratedPolicy(scoreMatrixFormulaConfig)}
        onRevision={id=>setSourceSelections(previous=>({...previous,[cardReview.portfolio]:id}))}
        onPolicy={policy=>setCardPolicies(previous=>({...previous,[cardReview.portfolio]:policy}))}
        onFinalRefresh={()=>void loadLatestIdleStageInfo().catch(()=>{})}
        onClose={()=>setCardReview(null)} />}
      {cardEvidence && <ScorecardEvidenceDialog key={cardEvidence.market+cardEvidence.card+cardEvidence.sequence}
        {...cardEvidence} client={apiService} onClose={() => setCardEvidence(null)}
        renderOutput={(run, card) => <RunOutputDetails run={run} pairwise={card === "pairwise"} />}
        onInputs={() => { const {market,card}=cardEvidence; setCardEvidence(null); if (card === "pairwise") setCardReview({portfolio:market,stage:"source"}); else openInputSelection(market,card); }}
        onTemplate={cardEvidence.card === "pairwise" ? undefined : () => { const {market,card}=cardEvidence; setCardEvidence(null); if (card !== "pairwise") showStagePrompt(market,card); }} />}
      {surface?.scorecards ? <ScorecardScreen key={[surface.market,surface.scorecards.card,surface.scorecards.sequence].join("/")}
        market={surface.market} screen={surface.scorecards} client={apiService}
        account={basketOwner?.full_name || basketOwner?.username || "Account"}
        renderOutput={(run, card) => <RunOutputDetails run={run} pairwise={card === "pairwise"} />}
        onModels={card => void showStageLlmInfo(surface.market,card)}
        onInputs={card => card === "pairwise" ? setCardReview({portfolio:surface.market,stage:"source"}) : openInputSelection(surface.market,card)}
        onTemplate={card => showStagePrompt(surface.market,card)}
        onStockFlow={() => setStockFlowPortfolio(surface.market)}
        onManage={(stage,revision,attempt,launchMode) => setCardReview({portfolio:surface.market,stage,revision,attempt,launchMode})} /> : <>
      {stageLedger ? <WorkflowStageLedgerViews market={surface?.market ?? ledgerMarket} portfolioOnly={Boolean(surface)} view={ledgerView} onChange={(market, view) => { setLedgerMarket(market); setLedgerView(view); }} /> : null}
      <section className={stageLedger ? "min-w-0" : "grid gap-6 xl:grid-cols-2"}>
        {(!stageLedger || (surface?.market ?? ledgerMarket) === "zerodha") && renderSectionCard(zerodhaSection)}
        {(!stageLedger || (surface?.market ?? ledgerMarket) === "indmoneyUs") && renderSectionCard(indmoneySection)}
      </section>
      </>}
      {!llmDialogStage && modelSaveError && <p role="alert" className="text-sm text-red-800">{modelSaveError}</p>}
      {workflowHistoryError ? (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded border border-amber-500 p-3">
          <p role="alert">{workflowHistoryError}</p>
          <Button type="button" variant="outline" onClick={() => void loadLatestIdleStageInfo()}>
            Retry workflow history
          </Button>
        </div>
      ) : null}

      <RebalanceStockFlowDialog
        portfolio={stockFlowPortfolio}
        workflowSequence={stockFlowSequence}
        publishedFlow={stockFlowPortfolio && publishedActionables?.finalSummary?.id && publishedActionables.workflowSequence &&
          stockFlowSequence === publishedActionables.workflowSequence
          ? <PublishedStockFlow key={stockFlowPortfolio+":"+publishedActionables.finalSummary.id} client={apiService}
            portfolio={stockFlowPortfolio === "zerodha" ? "india" : "indmoney_us"}
            sequence={publishedActionables.workflowSequence} finalId={publishedActionables.finalSummary.id}/> : undefined}
        formulaConfig={scoreMatrixFormulaConfig}
        buyThresholds={{
          zerodha: zerodhaBasketBuyThreshold,
          indmoneyUs: indmoneyBasketBuyThreshold,
        }}
        buyThresholdDrafts={{
          zerodha: zerodhaBasketBuyThresholdDraft,
          indmoneyUs: indmoneyBasketBuyThresholdDraft,
        }}
        onBuyThresholdDraftChange={(portfolio, value) => {
          if (portfolio === "zerodha") updateZerodhaBasketBuyThresholdDraft(value);
          else updateIndmoneyBasketBuyThresholdDraft(value);
        }}
        buyThresholdSaveError={buyThresholdSaveError}
          buyThresholdPersistence={buyThresholdPersistence}
        onClose={() => setStockFlowPortfolio(null)}
      />

      <AutoRebalanceCostHistoryDialog
        open={Boolean(costHistoryPortfolio)}
        portfolio={costHistoryPortfolio}
        groups={costHistoryGroups}
        loading={costHistoryLoading}
        limited={costHistoryLimited}
        error={costHistoryError}
        onRetry={() => { if (costHistoryPortfolio) void openAutoRebalanceCostHistory(costHistoryPortfolio); }}
        usdInrRate={usdInrRate}
        selectedGroup={selectedCostGroup}
        onSelectGroup={setSelectedCostGroup}
        onClose={closeAutoRebalanceCostHistory}
        onCloseBreakdown={() => setSelectedCostGroup(null)}
      />

      <StageLlmSelectorDialog
        open={Boolean(llmDialogStage)}
        stage={llmDialogStage}
        portfolio={llmDialogPortfolio}
        providers={llmDialogProviders}
        selectedKeys={llmDialogSelectedKeys}
        historicalEstimatedCostInrByTarget={llmDialogHistoricalCosts}
        loading={llmDialogLoading}
        error={llmDialogError}
        onRetry={() => {
          if (llmDialogStage && llmDialogPortfolio) {
            void showStageLlmInfo(llmDialogPortfolio, llmDialogStage);
          }
        }}
        onToggle={toggleLlmTarget}
        saving={savingModels}
        saveError={modelSaveError}
        onImportPrevious={legacyKeys ? () => saveModelKeys(legacyKeys) : undefined}
        onSelectAll={() => saveModelKeys(getCompatibleTargets(llmDialogProviders).map(targetKey))}
        onClear={() => saveModelKeys([])}
        onResetDefaults={() => llmDialogStage && saveModelKeys(defaultStageModelKeys(llmDialogStage))}
        onReplaceSelection={persistLlmDialogSelection}
        selectedMultipliers={llmDialogMultipliers}
        onMultiplierChange={changeLlmMultiplier}
        lastRunCostInr={
          llmDialogStage && llmDialogPortfolio
            ? getStageCostInr(
                states[llmDialogPortfolio][llmDialogStage],
                usdInrRate,
              )
            : null
        }
        onClose={() => {
          llmDialogRequestRef.current += 1;
          setLlmDialogStage(null);
          setLlmDialogPortfolio(null);
          setLlmDialogError(null);
          setLlmDialogLoading(false);
        }}
      />

      <InputSelectionDialog
        open={Boolean(inputDialog)}
        stage={inputDialog?.stage ?? null}
        candidates={inputCandidates}
        selectedIds={
          inputDialog
            ? selectedInputs[inputDialog.portfolio][inputDialog.stage]
            : new Set()
        }
        usdInrRate={usdInrRate}
        loading={inputCandidatesLoading}
        error={inputCandidatesError}
        onToggle={toggleInputCandidate}
        onToggleAll={toggleAllInputCandidates}
        onResetDefaults={resetDefaultInputCandidates}
        onClose={() => setInputDialog(null)}
      />

      <ZerodhaBasketPreviewDialog
        open={zerodhaBasketOpen}
        presentation={zerodhaBasketPresentation}
        onPresentationChange={setZerodhaBasketPresentation}
        captureEvidence={basketEvidenceMarket === "india"}
        onEvidenceCaptured={finishBasketEvidence}
        loading={zerodhaBasketLoading}
        error={zerodhaBasketError}
        orders={zerodhaBasketOrders}
        allocationUniverse={zerodhaAllocationUniverse}
        scoreSourceRuns={zerodhaBasketHistoryRuns}
        selectedIds={selectedZerodhaBasketIds}
        onClose={() => {
          zerodhaPreparation.current += 1;
          setZerodhaBasketOpen(false);
          setZerodhaBasketPreparation("idle");
        }}
        onToggle={toggleZerodhaBasketOrder}
        onDefaultSelection={setSelectedZerodhaBasketIds}
        onToggleAll={toggleAllZerodhaBasketOrders}
        onToggleSection={toggleZerodhaBasketSection}
        onOrderKindChange={updateZerodhaBasketOrderKind}
        onPercentChange={updateZerodhaBasketPercent}
        onUnitsChange={updateZerodhaBasketUnits}
        onWholeShareChoice={reviewZerodhaWholeShareChoice}
        onPlaceOrder={placeSelectedZerodhaBasketOrders}
        placing={zerodhaBasketPlacing}
        showSubmissionNotice={Boolean(basketAttemptNotice || brokerOrderBlock || verificationIssue || verifiedBasketFormula || scoreRevision?.differences.length)}
        orderSubmissionBlockedReason={basketAttemptNotice ?? zerodhaOrderSubmissionBlockedReason}
        selectionLocked={Boolean(pendingBasketAttempt || staleAfterBasketReconciliation)}
        receiptReview={pendingBasketAttempt ? {
          startedAt: pendingBasketAttempt.startedAt,
          receipt: brokerReceipt,
          error: receiptCheck.error,
          checking: receiptCheck.checking,
          recheck: openAttemptTag ? receiptCheck.recheck : undefined,
        } : undefined}
        directMarketAvailable={zerodhaDirectMarketAvailable}
        executionMode={zerodhaExecutionMode}
        onExecutionModeChange={changeZerodhaExecutionMode}
        onRefreshLtp={refreshZerodhaBasketLtp}
        ltpRefreshing={zerodhaBasketLtpRefreshing}
        ltpRefreshedAt={zerodhaBasketLtpRefreshedAt}
        weightBoard={indiaBoard}
        refreshWeights={async (weights,version,profile,edit)=>{
          const owner = requireWorkflowOwner(runtimeOwner);
          if (!scoreRevision?.finalId && !scoreRevision?.preview) throw new Error("Reopen the current workflow basket.");
          const generation = zerodhaPreparation.current;
          const api = boardApi(apiService);
          const change = {version, weights, investor_profile:profile, package_edit:edit};
          const result = scoreRevision.preview
            ? await api.refreshBasketPreview(change, scoreRevision.scorecards?.map(card => card.id) ?? [])
            : await api.refresh(change, scoreRevision.finalId);
          requireWorkflowOwner(owner);
          const updated = result.board;
          const published = "preview" in result ? result.preview : result.final;
          setIndiaBoard(updated);
          notifyWeightRefresh(owner.id,updated.version,published?.sequence);
          if (generation !== zerodhaPreparation.current) return {message:"Strategy Risk & Horizon updated.",version:updated.version};
          const snapshot = zerodhaBasketDetailsData.portfolioSnapshot as ZerodhaPortfolioSnapshotDetail|null;
          const final=routeIndiaFinal(published,snapshot?.holdings ?? []);
          if (!final) throw new Error("No saved workflow final is available.");
          const scans = buildTechnicalScanMap(zerodhaBasketHistoryRuns);
          const stocks = buildConsensusRows(getLatestMatchingRebalanceRuns(zerodhaBasketHistoryRuns,"india"),"india",snapshot);
          const bound = bindIndependentBasket(buildDashboardActionRows(includeFinalListings(stocks,final),"india",scans,basketFormula),final,basketFormula,published?.rows);
          setZerodhaAllocationUniverse(bound.rows);
          setScoreRevision({...bound.revision, sourceNotice: indiaBasketSourceNotice(final, card => cardLabel(updated, card))});
          setZerodhaBasketOrders(final.id == null ? [] : buildZerodhaBasketPreviewOrders(bound.rows,scans,snapshot));
          setSelectedZerodhaBasketIds(new Set());
          return {message: final.id == null ? "Strategy profile and basket preview updated." : "Final scores and place-order basket updated for workflow #"+final.sequence+".",
            finalId: final.id ?? undefined, version:updated.version};
        }}
        scoreRevision={scoreRevision}
        compareCurrentSettings={scoreRevision?.formula && canonicalBasketInputs(scoreRevision.formula) === canonicalBasketInputs(basketFormula) && canonicalBasketInputs(basketFormula) !== canonicalBasketInputs(scoreMatrixFormulaConfig)
          ? () => void openZerodhaBasketPreview({sequence: scoreRevision.sequence, formula: scoreMatrixFormulaConfig}) : undefined}
        openSavedBasket={scoreRevision?.formula && canonicalBasketInputs(scoreRevision.formula) !== canonicalBasketInputs(basketFormula)
          ? () => void openZerodhaBasketPreview({sequence: scoreRevision.sequence, formula: scoreRevision.formula!}) : undefined}
        scoreScanCompletedAt={zerodhaBasketScoreScanCompletedAt}
        submission={zerodhaBasketSubmission ?? (brokerReceipt?.resolved && zerodhaExecutionMode === "direct_market"
          ? kiteBasketSubmission(brokerReceipt, zerodhaBasketOrders) : null)}
        detailsData={zerodhaBasketDetailsData}
        historicalRows={zerodhaBasketHistoricalRows}
        formulaConfig={basketFormula}
        onFormulaConfigChange={handleScoreMatrixFormulaConfigChange}
        buyThreshold={zerodhaBasketBuyThreshold}
        buyThresholdDraft={zerodhaBasketBuyThresholdDraft}
        onBuyThresholdDraftChange={updateZerodhaBasketBuyThresholdDraft}
      />

      <ZerodhaBasketPreviewDialog
        open={indmoneyBasketOpen}
        presentation={indmoneyBasketPresentation}
        onPresentationChange={setIndmoneyBasketPresentation}
        captureEvidence={basketEvidenceMarket === "indmoney_us"}
        onEvidenceCaptured={finishBasketEvidence}
        loading={indmoneyBasketLoading}
        error={indmoneyBasketError}
        orders={[]}
        allocationUniverse={indmoneyAllocationUniverse}
        scoreSourceRuns={indmoneyBasketHistoryRuns}
        selectedIds={selectedIndmoneyBasketIds}
        onClose={() => { indmoneyPreparation.current += 1; setIndmoneyBasketOpen(false); }}
        onToggle={toggleIndmoneyBasketOrder}
        onToggleAll={toggleAllIndmoneyBasketOrders}
        onToggleSection={toggleIndmoneyBasketSection}
        onDefaultSelection={setSelectedIndmoneyBasketIds}
        onOrderKindChange={() => undefined}
        onPercentChange={() => undefined}
        onUnitsChange={() => undefined}
        onPlaceOrder={() => undefined}
        placing={false}
        directMarketAvailable={false}
        executionMode="publisher_limit"
        onExecutionModeChange={() => undefined}
        onRefreshLtp={() => undefined}
        ltpRefreshing={false}
        ltpRefreshedAt={null}
        submission={null}
        detailsData={indmoneyBasketDetailsData}
        historicalRows={indmoneyBasketHistoricalRows}
        scoreScanCompletedAt={usScanAt}
        scoreRevision={usRevision}
        weightBoard={usBoard}
        refreshWeights={async (weights,version,profile,edit) => {
          const owner = requireWorkflowOwner(runtimeOwner);
          const result = await boardApi(apiService, "indmoney_us").refresh(
            {version,weights,investor_profile:profile,package_edit:edit}, usRevision?.finalId, !usRevision?.finalId,
          );
          requireWorkflowOwner(owner);
          setUsBoard(result.board);
          notifyWeightRefresh(owner.id,result.board.version,result.final?.sequence,"indmoney_us");
          await openIndmoneyBasketPreview(usRevision?.sequence ?? activeUsBasketSequence.current);
          return {message:"IndMoney profile and basket updated.",finalId:result.final?.id,version:result.board.version};
        }}
        formulaConfig={scoreMatrixFormulaConfig}
        onFormulaConfigChange={() => undefined}
        viewPreviousBasket={() => void openIndmoneyBasketPreview(undefined, true)}
        buyThreshold={indmoneyBasketBuyThreshold}
        buyThresholdDraft={indmoneyBasketBuyThresholdDraft}
        onBuyThresholdDraftChange={updateIndmoneyBasketBuyThresholdDraft}
        previewLabel="IndMoney Basket Preview"
        basketTitle="IndMoney US Place Order Basket"
        basketBrokerLabel="IndMoney"
        tradingViewMarket="us"
        tradingViewTitle="IndMoney Basket TradingView URLs"
        tradingViewAriaLabel="Open IndMoney basket TradingView URL list"
        loadingLabel="Preparing IndMoney basket…"
        primaryButtonLabel="Review Final Order"
        basketCurrency="USD"
        basketInfoText="All rows remain visible. Review the IndMoney basket before final execution."
      />

      {promptDialog ? (
        <PromptTemplateDialog
          title={promptDialog.title}
          body={getStagePromptPreview(promptDialog.portfolio, promptDialog.stage, swingPrompts[promptDialog.portfolio])}
          swingSettings={promptDialog.stage === "swing" ? swingSettings[promptMarket] : undefined}
          swingMarket={promptMarket}
          ogProfile={promptDialog.stage === "swing" ? (promptMarket === "us" ? usBoard?.investor_profile : indiaBoard?.investor_profile) : undefined}
          usdInrQuote={promptMarket === "us" ? swingUsdInrQuote : undefined}
          onSaveSwingSettings={settings => {
            const owner = requireWorkflowOwner(runtimeOwner);
            window.localStorage.setItem(swingScanSettingsKey(promptMarket, owner.id), JSON.stringify(settings));
            setSwingSettings(current => ({ ...current, [promptMarket]: settings }));
          }}
          onReviewInputs={() => {
            const { portfolio, stage } = promptDialog;
            setPromptDialog(null);
            void openInputSelection(portfolio, stage);
          }}
          onClose={() => setPromptDialog(null)}
        />
      ) : null}

      {outputDialog ? (
        <SavedOutputDialog
          title={outputDialog.title}
          savedAt={outputDialog.savedAt}
          provenance={outputDialog.provenance}
          routeUrl={outputDialog.routeUrl ?? getStageOutputRoute(outputDialog.portfolio, outputDialog.stage)}
          onClose={closeOutputDialog}
          onRetry={() => void showStageOutput(outputDialog.portfolio, outputDialog.stage, outputDialog.requestedRunId)}
          loading={outputDialog.loading}
        >
            {outputDialog.stage === "threats" ? <p className="border-b border-slate-200 bg-white px-6 py-3 text-sm text-slate-600">{STAGE_METADATA[outputDialog.stage].tileDescription}</p> : null}
            <div className="max-h-[72vh] overflow-auto bg-white p-0 text-slate-900">
              {outputDialog.loading ? (
                <div role="status" className="flex items-center justify-center gap-2 py-16 text-sm text-slate-500">
                  <Loader2 className="size-4 animate-spin" /> Loading output…
                </div>
              ) : outputDialog.error ? (
                <div role="alert" className="m-5 rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
                  {outputDialog.error}
                </div>
              ) : outputDialog.stage === "actionables" ? (
                <div className="max-h-[72vh] overflow-auto bg-slate-50 p-4">
                  <FinalActionablesConsole
                    portfolio={outputDialog.portfolio}
                    market={outputDialog.portfolio === "zerodha" ? "india" : "us"}
                    openCalculationsOnMount={
                      actionablesCalculationsPortfolio === outputDialog.portfolio
                    }
                  />
                </div>
              ) : outputDialog.run ? (
                <RunOutputDetails run={outputDialog.run} pairwise={outputDialog.stage === "pairwise"} />
              ) : (
                <pre className="m-5 whitespace-pre-wrap break-words rounded-2xl bg-slate-950 p-5 text-xs leading-6 text-slate-100">
                  {outputDialog.body}
                </pre>
              )}
            </div>
        </SavedOutputDialog>
      ) : null}

      {dialogOpen ? (
        <IndMoneySnapshotDialog
          open={dialogOpen}
          saving={runningPortfolios.indmoneyUs}
          error={dialogError}
          loadSnapshot={readLatestIndmoneySnapshot}
          loadSessionSuggestion={readIndmoneySession}
          onClose={() => {
            if (runningPortfolios.indmoneyUs) return;
            setDialogOpen(false);
            setIndMoneySyncOnly(false);
          }}
          onContinue={handleIndMoneyContinue}
        />
      ) : null}
    </AutomatedRebalanceReliabilityBridge>
  );
  if (surface === null) return null;
  return surface ? createPortal(content, surface.target) : content;
}
