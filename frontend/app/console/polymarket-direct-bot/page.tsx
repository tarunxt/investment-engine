"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { BotStateReadError } from "@/components/console/BotStateReadError";

import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Check,
  ExternalLink,
  Info,
  Loader2,
  RefreshCw,
  TrendingUp,
  Wallet,
  X,
} from "lucide-react";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { apiService, APIError } from "@/services/api";
import { parseApiTimestamp } from "@/lib/datetime";
import type {
  PolymarketBalanceState,
  PolymarketBotState,
  PolymarketBullpenRedeemedTrade,
  PolymarketPaperTrade,
  PolymarketPosition,
  PolymarketTrackedAccount,
  PolymarketSourceTradeDecision,
} from "@/types/api";

import { MetricGrid, type MetricItem } from "./_components/MetricGrid";
import {
  ManualWalletsTable,
  TrackedAccountsTable,
  TrackedTradersTable,
  type TrackedAccountDraft,
} from "./_components/TraderTables";

function stringifyErrorDetail(detail: unknown): string | null {
  if (!detail) return null;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => stringifyErrorDetail(item))
      .filter(Boolean);
    return parts.length > 0 ? parts.join("; ") : null;
  }
  if (typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    const message =
      stringifyErrorDetail(record.detail) ||
      stringifyErrorDetail(record.message) ||
      stringifyErrorDetail(record.error);
    if (message) return message;

    const entries = Object.entries(record)
      .map(([key, value]) => {
        const valueText = stringifyErrorDetail(value);
        return valueText ? `${key}: ${valueText}` : null;
      })
      .filter(Boolean);
    return entries.length > 0 ? entries.join("; ") : null;
  }
  return String(detail);
}

function normalizeError(error: unknown) {
  if (error instanceof APIError) {
    const details = stringifyErrorDetail(error.details);
    const statusText = `HTTP ${error.status}`;
    const baseMessage = error.message || "API request failed";
    return details && details !== baseMessage
      ? `${statusText}: ${baseMessage}. Details: ${details}`
      : `${statusText}: ${baseMessage}`;
  }
  if (error instanceof Error) return `${error.name}: ${error.message}`;
  return `Unexpected error: ${String(error)}`;
}

function formatTs(iso?: string | null) {
  const date = parseApiTimestamp(iso);
  if (!date) return iso || "—";

  return date.toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

function getIstDateKey(date: Date) {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
}

function getApiTimestampIstDateKey(iso?: string | null) {
  const date = parseApiTimestamp(iso);
  return date ? getIstDateKey(date) : null;
}

function isApiTimestampTodayIst(iso?: string | null) {
  return getApiTimestampIstDateKey(iso) === getIstDateKey(new Date());
}

function formatEventEnd(iso?: string | null, fallbackText?: string | null) {
  const candidate = iso || fallbackText?.match(/20\d{2}-\d{2}-\d{2}/)?.[0];
  if (!candidate) return "Today";

  const endDate = new Date(candidate);
  if (Number.isNaN(endDate.getTime())) return "Today";

  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const endDay = new Date(
    endDate.getFullYear(),
    endDate.getMonth(),
    endDate.getDate(),
  );
  const daysAway = Math.round(
    (endDay.getTime() - today.getTime()) / (24 * 60 * 60 * 1000),
  );
  const dateLabel = endDate.toLocaleDateString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
  });

  if (daysAway === 0) return `Today, ${dateLabel}`;
  if (daysAway === 1) return `Tomorrow, ${dateLabel}`;
  if (daysAway === -1) return `Yesterday, ${dateLabel}`;
  return dateLabel;
}

function formatCountdown(iso?: string | null) {
  if (!iso) return "0s";
  const diff = Math.max(
    0,
    Math.ceil((new Date(iso).getTime() - Date.now()) / 1000),
  );
  return `${diff}s`;
}

function formatRuntime(from?: string | null, to?: string | null) {
  if (!from) return "—";
  const endTime = to ? new Date(to).getTime() : Date.now();
  const diff = Math.max(
    0,
    Math.floor((endTime - new Date(from).getTime()) / 1000),
  );
  const hours = Math.floor(diff / 3600);
  const minutes = Math.floor((diff % 3600) / 60);
  const seconds = diff % 60;
  if (hours > 0) return `${hours}h ${minutes}m ${seconds}s`;
  if (minutes > 0) return `${minutes}m ${seconds}s`;
  return `${seconds}s`;
}

function parseUsdFromBalanceMessage(message?: string | null) {
  if (!message) return 0;
  const match = message.match(/(-?\d[\d,]*(?:\.\d+)?)/);
  if (!match) return 0;
  return Number.parseFloat(match[1].replace(/,/g, "")) || 0;
}

function isDirectPolymarketBalanceUnrefreshed(
  message?: string | null,
  status?: string | null,
) {
  const normalized = `${message || ""} ${status || ""}`.toLowerCase();
  return (
    normalized.includes("balance has not been refreshed") ||
    normalized.includes("balance has not refreshed") ||
    normalized.includes("not refreshed yet")
  );
}

function isDirectPolymarketLoginRequired(
  message?: string | null,
  status?: string | null,
) {
  const normalized = `${message || ""} ${status || ""}`.toLowerCase();
  return (
    normalized.includes("direct execution not configured") ||
    normalized.includes("login required") ||
    normalized.includes("direct execution not configured")
  );
}

function getLiveCriticalBanner(state: PolymarketBotState) {
  const issues: string[] = [];
  const doctorMessage =
    state.live.doctor.message || "No doctor details returned.";
  const doctorNeedsLogin = isDirectPolymarketLoginRequired(doctorMessage, null);

  if (!state.live.doctor.ok) {
    issues.push(
      doctorNeedsLogin
        ? "Doctor failed: Direct execution is not configured."
        : `Doctor failed: ${doctorMessage}`,
    );
  }

  if (!state.live.unlocked) {
    issues.push(
      `Live mode locked: ${state.live.locked_reason || "unlock required"}`,
    );
  }

  if (state.live.emergency_stopped) {
    issues.push("Emergency stop is active.");
  }

  if (issues.length === 0) return null;

  return issues.join(" ");
}

function trackedAccountKey(value?: string | null) {
  return normalizeTrackedAccountTarget(value).toLowerCase();
}

const COPIED_TRADER_DEFAULT_NET_WORTH_USD: Record<string, number> = {
  rn1: 400_000,
  "0x29b52d98ac9ef9414b04164246c95bc63d7": 60_000,
  "0x6db5...e279": 1_000_000,
  swisstony: 2_700_000,
  zzzz87: 500_000,
  uptheblues: 20_000,
  tradecraft: 30_000,
  rainbowlilies: 50_000,
  mooseborzoi: 150_000,
};

function getCopiedTraderDefaultNetWorth(
  ...values: Array<string | null | undefined>
) {
  for (const value of values) {
    const key = trackedAccountKey(value);
    if (key && COPIED_TRADER_DEFAULT_NET_WORTH_USD[key] !== undefined) {
      return COPIED_TRADER_DEFAULT_NET_WORTH_USD[key];
    }
  }

  return 0;
}

function normalizeTrackedAccountTarget(value?: string | null) {
  const raw = (value || "").trim().replace(/\?+$/, "");
  if (!raw) return "";

  try {
    const parsed = new URL(raw);
    const segment = parsed.pathname.replace(/\/+$/, "").split("/").pop();
    if (segment) {
      return segment.replace(/^@/, "").replace(/\/+$/, "").trim();
    }
  } catch {
    // Not a URL; continue with plain Polymarket handle/address cleanup.
  }

  return raw.replace(/^@/, "").replace(/\/+$/, "").split("?", 1)[0].trim();
}

function findTrackedAccountForCopiedTrader(
  trader: CopiedTraderAnalysisRow,
  accounts: PolymarketTrackedAccount[],
) {
  if (trader.accountId) {
    const account = accounts.find((item) => item.id === trader.accountId);
    if (account) return account;
  }

  const traderKeys = [trader.traderName, trader.key].map(trackedAccountKey);
  return accounts.find((account) =>
    [account.handle, account.target, account.address, account.proxy_wallet]
      .map(trackedAccountKey)
      .some((key) => key && traderKeys.includes(key)),
  );
}

function isPersistedNetWorthValue(
  account: PolymarketTrackedAccount | undefined,
  netWorth: number,
) {
  return (
    Boolean(account) &&
    Number.isFinite(netWorth) &&
    Math.abs((account?.net_worth_usd ?? Number.NaN) - netWorth) < 0.005
  );
}

function getTradeIdentityKeys(trade: PolymarketSourceTradeDecision) {
  return [
    trade.trader_handle,
    trade.trader_name,
    trade.trader_address,
    trade.trader_id,
  ]
    .map(trackedAccountKey)
    .filter(Boolean);
}

function getTrackedAccountForTrade(
  trade: PolymarketSourceTradeDecision,
  accounts: PolymarketBotState["tracked_accounts"],
) {
  const tradeKeys = new Set(getTradeIdentityKeys(trade));
  return accounts.find((account) =>
    [account.handle, account.target, account.address, account.proxy_wallet]
      .map(trackedAccountKey)
      .some((key) => key && tradeKeys.has(key)),
  );
}

function getTradeNetWorth(
  trade: PolymarketSourceTradeDecision,
  account?: PolymarketBotState["tracked_accounts"][number],
  copiedTrader?: CopiedTraderAnalysisRow,
) {
  return (
    account?.net_worth_usd ||
    copiedTrader?.netWorth ||
    trade.trader_net_worth_usd ||
    0
  );
}

function getNetWorthMissingReason(
  trade: PolymarketSourceTradeDecision,
  account?: PolymarketBotState["tracked_accounts"][number],
  copiedTrader?: CopiedTraderAnalysisRow,
) {
  if (!account && !copiedTrader) return "No matching tracked account found";
  if (copiedTrader?.netWorth) return "—";
  if (
    account?.net_worth_source === "pending_refresh" ||
    (account && !account.net_worth_checked_at)
  ) {
    return "Net worth refresh pending";
  }
  return account?.net_worth_usd || trade.trader_net_worth_usd
    ? "—"
    : "Net worth unavailable from provider";
}

function getCopiedTraderAnalysisForTrade(
  trade: PolymarketSourceTradeDecision,
  copiedTraders: CopiedTraderAnalysisRow[],
) {
  const tradeKeys = new Set(getTradeIdentityKeys(trade));
  return copiedTraders.find((trader) =>
    [trader.traderName, trader.key]
      .map(trackedAccountKey)
      .some((key) => key && tradeKeys.has(key)),
  );
}

function getPositionsValueMissingReason(
  account?: PolymarketBotState["tracked_accounts"][number],
  copiedTrader?: CopiedTraderAnalysisRow,
) {
  if (!account && !copiedTrader) return "No matching tracked account found";
  if (copiedTrader?.positionsValueUsd != null) return "—";
  if (!account) return "No matching tracked account found";
  if (
    account?.net_worth_source === "pending_refresh" ||
    (account && !account.net_worth_checked_at)
  ) {
    return "Positions refresh pending";
  }
  return account.positions_value_usd == null
    ? "Positions value unavailable from Direct Polymarket"
    : "—";
}

function isBelowTrackedNetWorthThreshold(
  trade: PolymarketSourceTradeDecision,
  accounts: PolymarketBotState["tracked_accounts"],
) {
  const account = getTrackedAccountForTrade(trade, accounts);
  if (!account) return false;
  const netWorth = getTradeNetWorth(trade, account);
  if (netWorth <= 0) return true;
  return (
    (trade.trader_invested_usd || 0) <
    netWorth * (account.threshold_percent / 100)
  );
}

function formatPercent(value: number) {
  return `${value.toFixed(2)}%`;
}

function formatMoney(value: number, digits = 2) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: digits,
  }).format(value || 0);
}

function formatCompactMoney(value: number) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value || 0);
}

const BULLPEN_ACCOUNT_URL = "https://polymarket.com";
const AWS_EC2_TERMINAL_URL =
  "https://ap-south-1.console.aws.amazon.com/ec2-instance-connect/ssh/home?addressFamily=ipv4&connType=standard&instanceId=i-0b8ad0aebce8510cb&osUser=ubuntu&region=ap-south-1&sshPort=22";
const TABLE_PAGE_SIZE = 10;
const STATE_REFRESH_INTERVAL_MS = 60_000;
const COPIED_TRADERS_ANALYSIS_PAGE_SIZE = 10;
const PAST_TRADES_PAGE_SIZE = 10;

function formatRefreshInterval(ms: number) {
  const seconds = Math.round(ms / 1000);
  if (seconds >= 60 && seconds % 60 === 0) {
    const minutes = seconds / 60;
    return `${minutes} min`;
  }
  return `${seconds}s`;
}

function formatRelativePollTime(iso?: string | null) {
  if (!iso) return "waiting for first poll";
  const diff = Math.max(
    0,
    Math.floor((Date.now() - new Date(iso).getTime()) / 1000),
  );
  if (diff < 5) return "just now";
  if (diff < 60) return `${diff}s ago`;
  const minutes = Math.floor(diff / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ago`;
}

function getActionLabel(pendingAction: string | null) {
  const labels: Record<string, string> = {
    "toggle-live": "live lock change",
    doctor: "doctor refresh",
    balance: "balance refresh",
    redeem: "redeem resolved",
    "emergency-stop": "emergency stop",
    "emergency-reset": "emergency stop reset",
    start: "bot start",
    stop: "bot stop",
    pause: "bot pause",
    resume: "bot resume",
    "update-live-limit": "live trade limit update",
  };
  return pendingAction ? labels[pendingAction] || pendingAction : null;
}

function getPendingActionDetail(pendingAction: string | null) {
  if (pendingAction === "redeem") {
    return "Submitting the claim to Direct Polymarket, waiting for resolved positions to close, then refreshing this table with the latest redeemed trades.";
  }
  if (pendingAction === "balance") {
    return "Requesting a fresh Direct Polymarket balance snapshot from the backend.";
  }
  if (pendingAction === "doctor") {
    return "Running backend health checks for the live Direct Polymarket integration.";
  }
  if (pendingAction) {
    return "Waiting for the backend action to finish before re-enabling controls.";
  }
  return null;
}

function getRedeemStatusMessage(
  elapsedSeconds: number,
  claimableRedeemedCount: number,
) {
  const elapsedLabel =
    elapsedSeconds > 0 ? ` Claim has been running for ${elapsedSeconds}s.` : "";
  const claimableLabel =
    claimableRedeemedCount > 0
      ? `${claimableRedeemedCount} resolved winning ${
          claimableRedeemedCount === 1 ? "position is" : "positions are"
        } being claimed.`
      : "Checking for resolved winning positions to claim.";

  return `${claimableLabel}${elapsedLabel}`;
}

function getActionStatusMessage(
  pendingAction: string | null,
  state: PolymarketBotState,
) {
  if (pendingAction === "start") {
    return "Starting bot… controls are disabled until the backend confirms it is running.";
  }
  if (pendingAction === "stop") {
    return "Stopping bot… waiting for the backend to shut down the poller.";
  }
  if (pendingAction === "pause") {
    return "Pausing proposals… existing reads may still finish.";
  }
  if (pendingAction === "resume") {
    return "Resuming proposals… new matches can be queued again.";
  }
  if (pendingAction === "update-live-limit") return "Saving live trade limit…";
  if (state.running) {
    return state.paused
      ? "Bot is running, but proposals are paused."
      : "Bot is running; the live poller checks for new trades automatically.";
  }
  return "Bot is stopped. Press Start to begin polling tracked traders.";
}

function getSkippedBreakup(state: PolymarketBotState) {
  const source = state.live.source_status;
  const filters = source.skipped_by_filters_last_poll;
  const limits = source.skipped_by_limits_last_poll;
  const duplicates = source.skipped_duplicates_last_poll;
  const knownSkipped = filters + limits + duplicates;
  const found = source.source_trades_found_last_poll;
  const processed = source.source_trades_after_filters_last_poll;
  const impliedSkipped = Math.max(0, found - processed);
  const others = Math.max(0, impliedSkipped - knownSkipped);

  return {
    filters,
    limits,
    duplicates,
    others,
    total: knownSkipped + others,
  };
}

function getLiveParsingStatusMessage(state: PolymarketBotState) {
  const source = state.live.source_status;
  if (!state.running) return "Trade parsing is idle until the bot starts.";
  if (source.last_live_read_error) {
    return `Live-read error: ${source.last_live_read_error}`;
  }
  const lastPoll = formatRelativePollTime(
    source.last_poll_time || state.last_poll_at,
  );
  const afterFilters = source.source_trades_after_filters_last_poll;
  const found = source.source_trades_found_last_poll;
  const proposals = source.new_live_proposals_created_last_poll;
  const skipped = getSkippedBreakup(state).total;
  return `Reading trades continuously · last poll ${lastPoll} · found ${found}, processed ${afterFilters}, queued ${proposals}, skipped ${skipped}.`;
}

type CopiedSortColumn =
  | "copiedAt"
  | "trader"
  | "event"
  | "eventEnd"
  | "side"
  | "outcome"
  | "amount"
  | "currentPnl"
  | "price"
  | "latestPrice"
  | "pnl"
  | "status";

type CopiedSortState = {
  column: CopiedSortColumn;
  direction: "asc" | "desc";
};

type CopiedPositionPnlFilter = "all" | "winning" | "losing";

type CopiedHistoryFilter =
  | "all"
  | "executed"
  | "skipped"
  | "failed"
  | "buy"
  | "sell"
  | "redeem"
  | "rewards"
  | "deposits"
  | "withdrawals";

type CopiedEventGroup = {
  key: string;
  copiedAt: string;
  marketId: string;
  marketTitle: string;
  eventEndAt?: string | null;
  outcome: string;
  side: PolymarketSourceTradeDecision["side"];
  amount: number;
  averagePrice: number;
  status: string;
  traders: PolymarketSourceTradeDecision[];
  currentPrice: number;
  currentPnl: number;
};

type RedeemedTradeRow = {
  key: string;
  timestamp: string;
  marketId: string;
  marketTitle: string;
  outcome: string;
  side:
    | PolymarketPaperTrade["side"]
    | PolymarketSourceTradeDecision["side"]
    | PolymarketBullpenRedeemedTrade["side"];
  amount: number;
  shares: number;
  price: number;
  profitLoss: number;
  status: string;
  source: string;
  detail: string;
};

type AnalysisTradeRow = {
  id: string;
  timestamp: string;
  traderKey: string;
  traderName: string;
  marketId: string;
  marketTitle: string;
  outcome: string;
  side: PolymarketSourceTradeDecision["side"];
  amount: number;
  price: number;
  shares: number;
  status: PolymarketSourceTradeDecision["status"];
  pnl: number;
  reason: string;
  traderNetWorth: number;
};

type CopiedTraderAnalysisRow = {
  key: string;
  traderName: string;
  accountId?: string;
  copiedTrades: number;
  tradesWon: number;
  totalWinnings: number;
  tradesLost: number;
  totalLosses: number;
  totalPnl: number;
  netWorth: number;
  positionsValueUsd?: number;
  trades: AnalysisTradeRow[];
};

function getAnalysisTradePnl(trade: PolymarketSourceTradeDecision) {
  if (typeof trade.realized_pnl === "number" && trade.realized_pnl !== 0) {
    return trade.realized_pnl;
  }
  if (trade.side === "SELL" && typeof trade.cost_basis_usd === "number") {
    return trade.amount - trade.cost_basis_usd;
  }
  if (trade.side === "SELL") return trade.amount;

  const eventEndMs = getEventEndTimeMs(trade);
  if (eventEndMs !== null) {
    const executedMs = getLiveDecisionTimeMs(trade);
    const nowMs = Date.now();
    const hasSettled = eventEndMs <= Math.max(executedMs, nowMs);
    if (hasSettled) {
      return Math.abs(trade.shares) - trade.amount;
    }
  }

  return 0;
}

function buildAnalysisTradeRows(
  trades: PolymarketSourceTradeDecision[],
): AnalysisTradeRow[] {
  return trades
    .filter((trade) => trade.status === "executed")
    .map((trade) => {
      const traderName = getTraderDisplayName(trade);
      const traderKey =
        trade.trader_id ||
        trade.trader_address ||
        trade.trader_handle ||
        trade.trader_name;
      return {
        id: trade.id,
        timestamp: trade.executed_at || trade.updated_at || trade.proposed_at,
        traderKey,
        traderName,
        marketId: trade.market_id,
        marketTitle: trade.market_title,
        outcome: trade.outcome,
        side: trade.side,
        amount: trade.amount,
        price: trade.price,
        shares: trade.shares,
        status: trade.status,
        pnl: getAnalysisTradePnl(trade),
        reason: trade.reason || trade.command || "Copied trade",
        traderNetWorth: trade.trader_net_worth_usd || 0,
      };
    })
    .sort(
      (a, b) =>
        (parseApiTimestamp(b.timestamp)?.getTime() ?? 0) -
        (parseApiTimestamp(a.timestamp)?.getTime() ?? 0),
    );
}

function getTrackedAccountForAnalysisRow(
  trade: AnalysisTradeRow,
  accounts: PolymarketTrackedAccount[],
) {
  const tradeKey = trackedAccountKey(trade.traderKey);
  const tradeName = trackedAccountKey(trade.traderName);
  return accounts.find((account) =>
    [account.handle, account.target, account.address, account.proxy_wallet]
      .map(trackedAccountKey)
      .some((key) => key && (key === tradeKey || key === tradeName)),
  );
}

function buildCopiedTraderAnalysisRows(
  trades: AnalysisTradeRow[],
  accounts: PolymarketTrackedAccount[],
): CopiedTraderAnalysisRow[] {
  const rows = new Map<string, CopiedTraderAnalysisRow>();

  for (const trade of trades) {
    const existing =
      rows.get(trade.traderKey) ||
      ({
        key: trade.traderKey,
        traderName: trade.traderName,
        copiedTrades: 0,
        tradesWon: 0,
        totalWinnings: 0,
        tradesLost: 0,
        totalLosses: 0,
        totalPnl: 0,
        netWorth: 0,
        trades: [],
      } satisfies CopiedTraderAnalysisRow);

    const account = getTrackedAccountForAnalysisRow(trade, accounts);
    if (account) {
      existing.accountId = account.id;
    }
    existing.netWorth =
      account?.net_worth_usd ||
      trade.traderNetWorth ||
      existing.netWorth ||
      getCopiedTraderDefaultNetWorth(trade.traderName, trade.traderKey);
    existing.positionsValueUsd =
      account?.positions_value_usd ?? existing.positionsValueUsd;
    existing.copiedTrades += 1;
    existing.trades.push(trade);
    if (trade.pnl >= 0) {
      existing.tradesWon += 1;
      existing.totalWinnings += trade.pnl;
    } else {
      existing.tradesLost += 1;
      existing.totalLosses += Math.abs(trade.pnl);
    }
    existing.totalPnl = existing.totalWinnings - existing.totalLosses;
    rows.set(trade.traderKey, existing);
  }

  return Array.from(rows.values()).sort((a, b) => {
    if (b.copiedTrades !== a.copiedTrades)
      return b.copiedTrades - a.copiedTrades;
    return b.totalPnl - a.totalPnl;
  });
}

function isRedeemedPaperTrade(trade: PolymarketPaperTrade) {
  const searchable =
    `${trade.reason || ""} ${trade.status || ""}`.toLowerCase();
  return (
    trade.status === "executed" &&
    (trade.side === "SELL" ||
      trade.realized_pnl !== 0 ||
      searchable.includes("redeem") ||
      searchable.includes("resolved"))
  );
}

function isRedeemedLiveDecision(trade: PolymarketSourceTradeDecision) {
  const searchable =
    `${trade.command || ""} ${trade.reason || ""} ${trade.status || ""}`.toLowerCase();
  return (
    trade.status === "executed" &&
    (trade.command === "sell" ||
      trade.side === "SELL" ||
      searchable.includes("redeem") ||
      searchable.includes("resolved") ||
      searchable.includes("auto-exit"))
  );
}

function getLiveDecisionTimeMs(trade: PolymarketSourceTradeDecision) {
  return (
    parseApiTimestamp(
      trade.executed_at || trade.updated_at || trade.proposed_at,
    )?.getTime() ?? 0
  );
}

function getEventEndTimeMs(trade: PolymarketSourceTradeDecision) {
  const explicitEnd = parseApiTimestamp(trade.event_end_at)?.getTime();
  if (explicitEnd) return explicitEnd;

  const titleDate = trade.market_title.match(/20\d{2}-\d{2}-\d{2}/)?.[0];
  return parseApiTimestamp(titleDate)?.getTime() ?? null;
}

function buildClaimableLiveRows(
  state: PolymarketBotState,
  redeemedKeys: Set<string>,
): RedeemedTradeRow[] {
  const nowMs = parseApiTimestamp(state.server_now)?.getTime() ?? Date.now();
  const latestByPosition = new Map<string, PolymarketSourceTradeDecision>();

  for (const trade of state.live.recent_decisions) {
    if (trade.status !== "executed") continue;

    const key = `${trade.market_id}::${trade.outcome}`;
    const existing = latestByPosition.get(key);
    if (
      !existing ||
      getLiveDecisionTimeMs(trade) > getLiveDecisionTimeMs(existing)
    ) {
      latestByPosition.set(key, trade);
    }
  }

  return Array.from(latestByPosition.values())
    .filter((trade) => {
      if (
        trade.side !== "BUY" ||
        redeemedKeys.has(`${trade.market_id}::${trade.outcome}`)
      ) {
        return false;
      }
      const eventEndMs = getEventEndTimeMs(trade);
      return eventEndMs !== null && eventEndMs <= nowMs;
    })
    .map((trade) => ({
      key: `claimable-${trade.id}`,
      timestamp: trade.executed_at || trade.updated_at || trade.proposed_at,
      marketId: trade.market_id,
      marketTitle: trade.market_title,
      outcome: trade.outcome,
      side: trade.side,
      amount: trade.shares,
      shares: Math.abs(trade.shares),
      price: 1,
      profitLoss: trade.shares - trade.amount,
      status: "claimable",
      source: "Available to claim",
      detail:
        "Resolved winning position still held in Direct Polymarket; redeem/claim has not posted as a sell decision yet.",
    }));
}

function buildRedeemedTradeRows(state: PolymarketBotState): RedeemedTradeRow[] {
  const paperRows: RedeemedTradeRow[] = state.trade_history
    .filter(isRedeemedPaperTrade)
    .map((trade) => ({
      key: `paper-${trade.id}`,
      timestamp: trade.timestamp,
      marketId: trade.market_id,
      marketTitle: trade.market_title,
      outcome: trade.outcome,
      side: trade.side,
      amount: trade.copied_usd,
      shares: Math.abs(trade.shares),
      price: trade.price,
      profitLoss: trade.realized_pnl,
      status: trade.status,
      source: "Trade history",
      detail: trade.reason || "Closed or redeemed trade",
    }));

  const liveRows: RedeemedTradeRow[] = state.live.recent_decisions
    .filter(isRedeemedLiveDecision)
    .map((trade) => ({
      key: `live-${trade.id}`,
      timestamp: trade.executed_at || trade.updated_at || trade.proposed_at,
      marketId: trade.market_id,
      marketTitle: trade.market_title,
      outcome: trade.outcome,
      side: trade.side,
      amount: trade.amount,
      shares: Math.abs(trade.shares),
      price: trade.price,
      profitLoss:
        trade.side === "SELL"
          ? trade.amount
          : trade.shares * trade.price - trade.amount,
      status: trade.status,
      source: trade.command === "sell" ? "Live sell/redeem" : "Live execution",
      detail: trade.reason || trade.command || "Redeemed live trade",
    }));

  const directRows: RedeemedTradeRow[] = state.live.redeemed_trades.map(
    (trade) => ({
      key: `direct-${trade.id}`,
      timestamp: trade.timestamp,
      marketId: trade.market_id,
      marketTitle: trade.market_title,
      outcome: trade.outcome,
      side: trade.side,
      amount: trade.amount,
      shares: Math.abs(trade.shares),
      price: trade.price,
      profitLoss: trade.profit_loss,
      status: trade.status,
      source: "Direct Polymarket wallet history",
      detail: trade.detail,
    }),
  );

  const redeemedKeys = new Set(
    [...directRows, ...liveRows, ...paperRows].map(
      (row) => `${row.marketId}::${row.outcome}`,
    ),
  );
  const claimableRows = buildClaimableLiveRows(state, redeemedKeys);
  const rows = [...claimableRows, ...directRows, ...liveRows, ...paperRows];

  return rows
    .filter((row) => isApiTimestampTodayIst(row.timestamp))
    .sort(
      (a, b) =>
        (parseApiTimestamp(b.timestamp)?.getTime() ?? 0) -
        (parseApiTimestamp(a.timestamp)?.getTime() ?? 0),
    );
}

function getTraderDisplayName(trade: PolymarketSourceTradeDecision) {
  return trade.trader_handle ? `@${trade.trader_handle}` : trade.trader_name;
}

function getTraderActivityUrl(trade: PolymarketSourceTradeDecision) {
  const handle = trade.trader_handle || trade.trader_name.replace(/^@/, "");
  if (!handle) return null;
  return `https://polymarket.com/@${encodeURIComponent(handle)}?tab=activity`;
}

function getCopiedEventKey(trade: PolymarketSourceTradeDecision) {
  return [trade.market_id, trade.market_title, trade.outcome, trade.side].join(
    "::",
  );
}

function getDirectPolymarketPositionKey(position: PolymarketPosition) {
  return [position.market_id, position.outcome].join("::");
}

function getCopiedTradePositionKey(trade: PolymarketSourceTradeDecision) {
  return [trade.market_id, trade.outcome].join("::");
}

function getTradeStatusReason(trade: PolymarketSourceTradeDecision) {
  if (trade.failure_reason) return trade.failure_reason;
  if (trade.status === "failed" || trade.status === "skipped") {
    return trade.reason || "No reason provided";
  }
  return trade.status;
}

function summarizeFailureReason(reason: string, maxLength = 72) {
  const cleaned = reason.replace(/\s+/g, " ").trim();
  if (!cleaned) return "No reason provided";
  if (cleaned.length <= maxLength) return cleaned;
  return `${cleaned.slice(0, maxLength - 1).trimEnd()}…`;
}

function getCopiedEventFailureTrades(event: CopiedEventGroup) {
  return event.traders.filter((trade) => trade.status === "failed");
}

function getCopiedEventFailureSummary(event: CopiedEventGroup) {
  const failedTrade = getCopiedEventFailureTrades(event)[0];
  if (!failedTrade) return null;
  return summarizeFailureReason(getTradeStatusReason(failedTrade));
}

function getCopiedEventStatus(event: CopiedEventGroup) {
  const problemTrade = event.traders.find((trade) =>
    ["failed", "skipped", "rejected"].includes(trade.status),
  );
  if (!problemTrade) return event.status;
  return `${problemTrade.status}: ${getTradeStatusReason(problemTrade)}`;
}

function buildCopiedEventGroups(trades: PolymarketSourceTradeDecision[]) {
  const groups = new Map<string, CopiedEventGroup>();

  for (const trade of trades) {
    const key = getCopiedEventKey(trade);
    const existing = groups.get(key);
    if (!existing) {
      groups.set(key, {
        key,
        copiedAt: trade.executed_at || trade.updated_at || trade.proposed_at,
        marketId: trade.market_id,
        marketTitle: trade.market_title,
        eventEndAt: trade.event_end_at,
        outcome: trade.outcome,
        side: trade.side,
        amount: trade.amount,
        averagePrice: trade.price,
        status: trade.status,
        traders: [trade],
        currentPrice: trade.price,
        currentPnl:
          trade.side === "BUY"
            ? trade.shares * trade.price - trade.amount
            : trade.amount - trade.shares * trade.price,
      });
      continue;
    }

    existing.amount += trade.amount;
    existing.traders.push(trade);
    const tradeTimestamp =
      trade.executed_at || trade.updated_at || trade.proposed_at;
    if (
      new Date(tradeTimestamp).getTime() > new Date(existing.copiedAt).getTime()
    ) {
      existing.copiedAt = tradeTimestamp;
      existing.currentPrice = trade.price;
    }
    existing.eventEndAt = existing.eventEndAt || trade.event_end_at;
    existing.status = existing.traders.some(
      (item) => item.status === "executed",
    )
      ? "executed"
      : existing.status;
    existing.averagePrice =
      existing.amount > 0
        ? existing.traders.reduce(
            (total, item) => total + item.amount * item.price,
            0,
          ) / existing.amount
        : existing.averagePrice;
    existing.currentPnl = existing.traders.reduce((total, item) => {
      const markValue = item.shares * existing.currentPrice;
      return (
        total +
        (item.side === "BUY"
          ? markValue - item.amount
          : item.amount - markValue)
      );
    }, 0);
  }

  return Array.from(groups.values()).sort(
    (a, b) => new Date(b.copiedAt).getTime() - new Date(a.copiedAt).getTime(),
  );
}

function getCopiedEventSortValue(
  event: CopiedEventGroup,
  column: CopiedSortColumn,
) {
  switch (column) {
    case "copiedAt":
      return parseApiTimestamp(event.copiedAt)?.getTime() ?? 0;
    case "trader":
      return event.traders.length > 1
        ? `multiple (${event.traders.length})`
        : getTraderDisplayName(event.traders[0]);
    case "event":
      return event.marketTitle;
    case "eventEnd":
      return event.eventEndAt ? new Date(event.eventEndAt).getTime() : 0;
    case "side":
      return event.side;
    case "outcome":
      return event.outcome;
    case "amount":
      return event.amount;
    case "currentPnl":
      return event.currentPnl;
    case "price":
      return event.averagePrice;
    case "latestPrice":
      return event.currentPrice;
    case "pnl":
      return event.currentPrice - event.averagePrice;
    case "status":
      return getCopiedEventStatus(event);
  }
}

function compareCopiedEventGroups(
  left: CopiedEventGroup,
  right: CopiedEventGroup,
  sortState: CopiedSortState,
) {
  const leftValue = getCopiedEventSortValue(left, sortState.column);
  const rightValue = getCopiedEventSortValue(right, sortState.column);
  const comparison =
    typeof leftValue === "number" && typeof rightValue === "number"
      ? leftValue - rightValue
      : String(leftValue).localeCompare(String(rightValue), undefined, {
          numeric: true,
          sensitivity: "base",
        });

  if (comparison !== 0) {
    return sortState.direction === "asc" ? comparison : -comparison;
  }

  return (
    (parseApiTimestamp(right.copiedAt)?.getTime() ?? 0) -
    (parseApiTimestamp(left.copiedAt)?.getTime() ?? 0)
  );
}

function SortIcon({ direction }: { direction: "asc" | "desc" | null }) {
  if (direction === "asc") return <ArrowUp className="size-3.5 shrink-0" />;
  if (direction === "desc") return <ArrowDown className="size-3.5 shrink-0" />;
  return <ArrowUpDown className="size-3.5 shrink-0 opacity-60" />;
}

function TablePaginationControl({
  total,
  page,
  pageSize = TABLE_PAGE_SIZE,
  onPageChange,
}: {
  total: number;
  page: number;
  pageSize?: number;
  onPageChange: (page: number) => void;
}) {
  if (total <= pageSize) return null;

  const pageCount = Math.ceil(total / pageSize);
  const safePage = Math.min(Math.max(page, 1), pageCount);
  const startRow = (safePage - 1) * pageSize + 1;
  const endRow = Math.min(safePage * pageSize, total);

  return (
    <div className="mt-4 flex flex-wrap items-center justify-end gap-3 text-sm text-slate-500">
      <span>
        Showing {startRow}-{endRow} of {total}
      </span>
      <div className="inline-flex items-center gap-2">
        <button
          type="button"
          className="rounded-full border border-slate-200 px-4 py-2 font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          disabled={safePage === 1}
          onClick={() => onPageChange(safePage - 1)}
        >
          Previous
        </button>
        <span className="rounded-full border border-slate-200 px-3 py-2 font-medium text-slate-600">
          Page {safePage} of {pageCount}
        </span>
        <button
          type="button"
          className="rounded-full border border-slate-200 px-4 py-2 font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          disabled={safePage === pageCount}
          onClick={() => onPageChange(safePage + 1)}
        >
          Next
        </button>
      </div>
    </div>
  );
}

function PaginationRowsControl({
  total,
  page,
  pageSize,
  onPageChange,
}: {
  total: number;
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
}) {
  if (total <= pageSize) return null;

  const pageCount = Math.ceil(total / pageSize);
  const currentPage = Math.min(Math.max(page, 1), pageCount);
  const firstVisible = (currentPage - 1) * pageSize + 1;
  const lastVisible = Math.min(currentPage * pageSize, total);

  return (
    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-slate-500">
      <span>
        Showing {firstVisible}-{lastVisible} of {total}
      </span>
      <div className="flex items-center gap-2">
        <button
          type="button"
          className="rounded-full border border-slate-200 px-4 py-2 font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          onClick={() => onPageChange(currentPage - 1)}
          disabled={currentPage === 1}
        >
          Previous
        </button>
        <span className="font-medium text-slate-600">
          Page {currentPage} of {pageCount}
        </span>
        <button
          type="button"
          className="rounded-full border border-slate-200 px-4 py-2 font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          onClick={() => onPageChange(currentPage + 1)}
          disabled={currentPage === pageCount}
        >
          Next
        </button>
      </div>
    </div>
  );
}

export default function PolymarketBotPage() {
  const [state, setState] = useState<PolymarketBotState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [autoDoctorRefreshing, setAutoDoctorRefreshing] = useState(false);
  const [activeCopyTradingTab, setActiveCopyTradingTab] = useState<
    "direct" | "polymarket"
  >("direct");
  const [activeScreen, setActiveScreen] = useState<
    "main" | "analysis" | "settings"
  >("main");
  const [lastSettledBalance, setLastSettledBalance] =
    useState<PolymarketBalanceState | null>(null);
  const [accountDrafts, setAccountDrafts] = useState<
    Record<string, TrackedAccountDraft>
  >({});
  const [newAccountDraft, setNewAccountDraft] = useState<TrackedAccountDraft>({
    target: "",
    threshold_percent: 5,
    net_worth_usd: 0,
    copy_trade_usd: 1,
    enabled: true,
  });
  const [busyAccountId, setBusyAccountId] = useState<string | null>(null);
  const [manualNetWorthDrafts, setManualNetWorthDrafts] = useState<
    Record<string, string>
  >({});
  const [selectedCopiedEvent, setSelectedCopiedEvent] =
    useState<CopiedEventGroup | null>(null);
  const [selectedFailedCopiedEvent, setSelectedFailedCopiedEvent] =
    useState<CopiedEventGroup | null>(null);
  const [selectedAnalyzedTrader, setSelectedAnalyzedTrader] =
    useState<CopiedTraderAnalysisRow | null>(null);
  const [pastTradesTab, setPastTradesTab] = useState<"won" | "lost">("won");
  const [wonPastTradesPage, setWonPastTradesPage] = useState(1);
  const [lostPastTradesPage, setLostPastTradesPage] = useState(1);
  const [copiedPositionsTab, setCopiedPositionsTab] = useState<
    "positions" | "history"
  >("positions");
  const [copiedPositionStatus, setCopiedPositionStatus] = useState<
    "active" | "closed"
  >("active");
  const [copiedPositionPnlFilter, setCopiedPositionPnlFilter] =
    useState<CopiedPositionPnlFilter>("all");
  const [copiedHistoryFilter, setCopiedHistoryFilter] =
    useState<CopiedHistoryFilter>("all");
  const [redeemedTradesTab, setRedeemedTradesTab] = useState<
    "claim-pending" | "redeemed"
  >("claim-pending");
  const [copiedSort, setCopiedSort] = useState<CopiedSortState>({
    column: "copiedAt",
    direction: "desc",
  });
  const [liveTradeLimitDraft, setLiveTradeLimitDraft] = useState("");
  const [traderInvestedThresholdDraft, setTraderInvestedThresholdDraft] =
    useState("");
  const [maxLiveExposureDraft, setMaxLiveExposureDraft] = useState("");
  const [copiedPage, setCopiedPage] = useState(1);
  const [copiedTraderAnalysisPage, setCopiedTraderAnalysisPage] = useState(1);
  const [skippedBreakupOpen, setSkippedBreakupOpen] = useState(false);
  const [pendingActionElapsedSeconds, setPendingActionElapsedSeconds] =
    useState(0);
  const lastMutationAt = useRef(0);
  const actionInFlight = useRef(false);
  const doctorAutoRefreshInFlight = useRef(false);
  const lastDoctorAutoRefreshAt = useRef(0);
  useEffect(() => {
    if (!pendingAction) return;

    const startedAt = Date.now();
    const interval = window.setInterval(() => {
      setPendingActionElapsedSeconds(
        Math.floor((Date.now() - startedAt) / 1000),
      );
    }, 1000);

    return () => window.clearInterval(interval);
  }, [pendingAction]);

  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      const requestedAt = Date.now();
      try {
        const nextState = await apiService.polymarketDirectState();
        if (
          cancelled ||
          actionInFlight.current ||
          requestedAt < lastMutationAt.current
        )
          return;
        setState(nextState);
        if (nextState.live.balance.status !== "loading") {
          setLastSettledBalance(nextState.live.balance);
        }
        setAccountDrafts((current) => {
          let changed = false;
          const next = { ...current };
          for (const account of nextState.tracked_accounts) {
            if (next[account.id]) continue;
            changed = true;
            next[account.id] = {
              target: account.target,
              threshold_percent: account.threshold_percent,
              net_worth_usd: account.net_worth_usd,
              copy_trade_usd: account.copy_trade_usd,
              enabled: account.enabled,
            };
          }
          return changed ? next : current;
        });
        setManualNetWorthDrafts((current) => {
          let changed = false;
          const next = { ...current };
          for (const account of nextState.tracked_accounts) {
            if (next[account.id] !== undefined) continue;
            changed = true;
            next[account.id] =
              account.net_worth_usd > 0 ? String(account.net_worth_usd) : "";
          }
          return changed ? next : current;
        });
        setLiveTradeLimitDraft(
          String(nextState.config.max_live_trades_per_day),
        );
        setTraderInvestedThresholdDraft(
          String(nextState.config.trader_invested_threshold_usd),
        );
        setMaxLiveExposureDraft(
          String(nextState.config.max_live_exposure_per_market),
        );
        setError(null);
      } catch (loadError) {
        if (cancelled) return;
        setError(normalizeError(loadError));
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    void load();

    const interval = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void load();
    }, STATE_REFRESH_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (!state) return;
    if (pendingAction !== null || actionInFlight.current) return;
    if (state.live.doctor.ok) return;
    if (!isDirectPolymarketLoginRequired(state.live.doctor.message, null))
      return;

    const now = Date.now();
    if (doctorAutoRefreshInFlight.current) return;
    if (now - lastDoctorAutoRefreshAt.current < STATE_REFRESH_INTERVAL_MS) return;

    doctorAutoRefreshInFlight.current = true;
    lastDoctorAutoRefreshAt.current = now;
    setAutoDoctorRefreshing(true);

    apiService
      .polymarketDirectLiveDoctor()
      .then((nextState) => {
        lastMutationAt.current = Date.now();
        setState(nextState);
        if (nextState.live.balance.status !== "loading") {
          setLastSettledBalance(nextState.live.balance);
        }
      })
      .catch((doctorError) => {
        setActionError(normalizeError(doctorError));
      })
      .finally(() => {
        doctorAutoRefreshInFlight.current = false;
        setAutoDoctorRefreshing(false);
      });
  }, [pendingAction, state]);

  async function runAction(
    label: string,
    action: () => Promise<PolymarketBotState>,
  ) {
    actionInFlight.current = true;
    lastMutationAt.current = Date.now();
    setPendingAction(label);
    setPendingActionElapsedSeconds(0);
    setActionError(null);
    try {
      let nextState = await action();

      if (label === "redeem") {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        nextState = await apiService.polymarketDirectState();
      }

      lastMutationAt.current = Date.now();
      setState(nextState);
      if (nextState.live.balance.status !== "loading") {
        setLastSettledBalance(nextState.live.balance);
      }
      setLiveTradeLimitDraft(String(nextState.config.max_live_trades_per_day));
      setTraderInvestedThresholdDraft(
        String(nextState.config.trader_invested_threshold_usd),
      );
      setMaxLiveExposureDraft(String(nextState.config.max_live_exposure_per_market));
    } catch (runError) {
      setActionError(normalizeError(runError));
    } finally {
      actionInFlight.current = false;
      setPendingAction(null);
      setPendingActionElapsedSeconds(0);
    }
  }

  const balanceRefreshDisabled = pendingAction !== null;

  function handleBalanceRefresh() {
    void runAction("balance", () =>
      apiService.polymarketDirectLiveBalanceRefresh(),
    );
  }

  function handleRedeemedTradesRefresh() {
    void runAction("redeem-refresh", () => apiService.polymarketDirectState());
  }

  function applyTrackedAccountState(nextState: PolymarketBotState) {
    setState(nextState);
    if (nextState.live.balance.status !== "loading") {
      setLastSettledBalance(nextState.live.balance);
    }
    setLiveTradeLimitDraft(String(nextState.config.max_live_trades_per_day));
    setTraderInvestedThresholdDraft(
      String(nextState.config.trader_invested_threshold_usd),
    );
    setMaxLiveExposureDraft(String(nextState.config.max_live_exposure_per_market));
    setAccountDrafts(
      Object.fromEntries(
        nextState.tracked_accounts.map((account) => [
          account.id,
          {
            target: account.target,
            threshold_percent: account.threshold_percent,
            net_worth_usd: account.net_worth_usd,
            copy_trade_usd: account.copy_trade_usd,
            enabled: account.enabled,
          },
        ]),
      ),
    );
    setManualNetWorthDrafts(
      Object.fromEntries(
        nextState.tracked_accounts.map((account) => [
          account.id,
          account.net_worth_usd > 0 ? String(account.net_worth_usd) : "",
        ]),
      ),
    );
  }

  async function saveLiveTradeLimit() {
    const nextLimit = Number.parseInt(liveTradeLimitDraft, 10);
    const nextTraderInvestedThreshold = Number.parseFloat(
      traderInvestedThresholdDraft,
    );
    const nextMaxLiveExposure = Number.parseFloat(maxLiveExposureDraft);
    if (!Number.isFinite(nextLimit) || nextLimit < 1) {
      setActionError("Max live trades per day must be at least 1.");
      return;
    }
    if (
      !Number.isFinite(nextTraderInvestedThreshold) ||
      nextTraderInvestedThreshold < 0
    ) {
      setActionError("Trader invested threshold must be at least $0.");
      return;
    }
    if (!Number.isFinite(nextMaxLiveExposure) || nextMaxLiveExposure <= 0) {
      setActionError("Maximum exposure per event must be greater than $0.");
      return;
    }
    await runAction("update-live-limit", () =>
      apiService.polymarketDirectUpdateLiveLimits({
        max_live_trades_per_day: nextLimit,
        trader_invested_threshold_usd: nextTraderInvestedThreshold,
        max_live_exposure_per_market: nextMaxLiveExposure,
      }),
    );
  }

  function toggleCopiedSort(column: CopiedSortColumn) {
    setCopiedSort((current) =>
      current.column === column
        ? {
            column,
            direction: current.direction === "asc" ? "desc" : "asc",
          }
        : {
            column,
            direction: column === "copiedAt" ? "desc" : "asc",
          },
    );
    setCopiedPage(1);
  }

  async function saveManualNetWorth(trader: CopiedTraderAnalysisRow) {
    const matchingAccount = state
      ? findTrackedAccountForCopiedTrader(trader, state.tracked_accounts)
      : null;
    const draftKey = matchingAccount?.id ?? trader.accountId ?? trader.key;
    const fallbackDraftKey = trader.accountId ?? trader.key;
    const draft =
      manualNetWorthDrafts[draftKey] ??
      manualNetWorthDrafts[fallbackDraftKey] ??
      "";
    const netWorth = Number.parseFloat(draft);
    if (!Number.isFinite(netWorth) || netWorth < 0) {
      setActionError("Manual net worth must be a valid amount of at least $0.");
      return;
    }
    const target = normalizeTrackedAccountTarget(
      trader.traderName || trader.key,
    );
    if (!target) {
      setActionError(
        "Manual net worth needs a trader handle or wallet address.",
      );
      return;
    }
    const busyKey = `net-worth-${draftKey}`;
    setManualNetWorthDrafts((current) => ({
      ...current,
      [draftKey]: String(netWorth),
      [fallbackDraftKey]: String(netWorth),
    }));
    setBusyAccountId(busyKey);
    setActionError(null);
    try {
      const nextState = matchingAccount
        ? await apiService.polymarketDirectUpdateTrackedAccount(
            matchingAccount.id,
            {
              net_worth_usd: netWorth,
            },
          )
        : await apiService.polymarketDirectAddTrackedAccount({
            target,
            threshold_percent: 5,
            net_worth_usd: netWorth,
            copy_trade_usd: 1,
            enabled: true,
          });
      applyTrackedAccountState(nextState);
      setManualNetWorthDrafts((current) => ({
        ...current,
        [draftKey]: String(netWorth),
        [fallbackDraftKey]: String(netWorth),
      }));
    } catch (accountError) {
      setActionError(normalizeError(accountError));
    } finally {
      setBusyAccountId(null);
    }
  }

  async function addTrackedAccount() {
    setBusyAccountId("new");
    setActionError(null);
    try {
      const nextState =
        await apiService.polymarketDirectAddTrackedAccount(newAccountDraft);
      applyTrackedAccountState(nextState);
      setNewAccountDraft({
        target: "",
        threshold_percent: 5,
        net_worth_usd: 0,
        copy_trade_usd: 1,
        enabled: true,
      });
    } catch (accountError) {
      setActionError(normalizeError(accountError));
    } finally {
      setBusyAccountId(null);
    }
  }

  async function saveTrackedAccount(accountId: string) {
    const draft = accountDrafts[accountId];
    if (!draft) return;
    setBusyAccountId(accountId);
    setActionError(null);
    try {
      const nextState = await apiService.polymarketDirectUpdateTrackedAccount(
        accountId,
        draft,
      );
      applyTrackedAccountState(nextState);
    } catch (accountError) {
      setActionError(normalizeError(accountError));
    } finally {
      setBusyAccountId(null);
    }
  }

  async function deleteTrackedAccount(accountId: string) {
    const previousState = state;
    const previousDrafts = accountDrafts;
    setBusyAccountId(accountId);
    setActionError(null);
    setState((current) =>
      current
        ? {
            ...current,
            tracked_accounts: current.tracked_accounts.filter(
              (account) => account.id !== accountId,
            ),
          }
        : current,
    );
    setAccountDrafts((current) => {
      const next = { ...current };
      delete next[accountId];
      return next;
    });
    try {
      const nextState =
        await apiService.polymarketDirectDeleteTrackedAccount(accountId);
      applyTrackedAccountState(nextState);
    } catch (accountError) {
      if (previousState) setState(previousState);
      setAccountDrafts(previousDrafts);
      setActionError(normalizeError(accountError));
    } finally {
      setBusyAccountId(null);
    }
  }

  if (loading && !state) {
    return (
      <div className="flex items-center gap-3 text-sm text-slate-500">
        <Loader2 className="size-4 animate-spin" />
        Loading Polymarket Direct Bot…
      </div>
    );
  }

  if (!state) {
    return (
      <BotStateReadError pageName="Polymarket Direct Bot" error={error} />
    );
  }

  const subtitle = `${state.running ? "Running" : "Stopped"} | ${state.paused ? "Paused" : "Active"} | ${state.mode} | Direct Polymarket direct-data trading`;
  const manualInvalid = state.live.source_status.manual_wallets_invalid;
  const isActionPending = pendingAction !== null;
  const startDisabled = state.running || isActionPending;
  const stopDisabled = !state.running || isActionPending;
  const stoppedWarning = !state.running
    ? "Warning: Bot is Stopped. It will only stay active after Start succeeds; press Start now if you did not intentionally stop it. If it stops while showing Running, the backend watchdog automatically restarts the poller and logs a warning in Recent Direct Polymarket Activity."
    : null;
  const actionStatusMessage = getActionStatusMessage(pendingAction, state);
  const pendingActionDetail = getPendingActionDetail(pendingAction);
  const liveParsingStatusMessage = getLiveParsingStatusMessage(state);
  const skippedBreakup = getSkippedBreakup(state);
  const liveCriticalBanner = getLiveCriticalBanner(state);
  const doctorLoginRequired = isDirectPolymarketLoginRequired(
    state.live.doctor.message,
    null,
  );
  const pendingActionLabel = getActionLabel(pendingAction);

  const visibleBalance =
    state.live.balance.status === "loading" && lastSettledBalance
      ? lastSettledBalance
      : state.live.balance;
  const balanceStatusDetail = [
    `Status: ${state.live.balance.status}`,
    state.live.balance.checked_at
      ? `Last checked: ${formatTs(state.live.balance.checked_at)}`
      : null,
    state.live.balance.next_refresh_at
      ? `Next refresh: ${formatTs(state.live.balance.next_refresh_at)}`
      : null,
    state.live.balance.status === "loading" && lastSettledBalance
      ? "Showing last settled Direct Polymarket values while the backend refresh is in progress."
      : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const directAccountValueUsd =
    visibleBalance.account_value_usd ??
    parseUsdFromBalanceMessage(visibleBalance.message);
  const directCashUsd = visibleBalance.available_balance_usd ?? 0;
  const directPnlUsd = visibleBalance.pnl_usd ?? state.metrics.total_pnl;
  const directUpnlUsd = visibleBalance.upnl_usd ?? null;
  const directValuesUpdatedAt = formatTs(visibleBalance.checked_at);
  const directBalanceUnrefreshed = isDirectPolymarketBalanceUnrefreshed(
    visibleBalance.message,
    visibleBalance.status,
  );
  const directExecutionUnavailable =
    isDirectPolymarketLoginRequired(
      visibleBalance.message,
      visibleBalance.status,
    ) || doctorLoginRequired;
  const copiedActiveStatuses = new Set(["executed", "confirmed"]);
  const thresholdEligibleRecentDecisions = state.live.recent_decisions.filter(
    (trade) => !isBelowTrackedNetWorthThreshold(trade, state.tracked_accounts),
  );
  const directOpenPositionKeys = new Set(
    state.open_positions.map(getDirectPolymarketPositionKey),
  );
  const executedLiveTrades = thresholdEligibleRecentDecisions.filter(
    (trade) =>
      copiedActiveStatuses.has(trade.status) &&
      directOpenPositionKeys.has(getCopiedTradePositionKey(trade)),
  );
  const copiedPositionTrades = thresholdEligibleRecentDecisions.filter(
    (trade) =>
      copiedPositionStatus === "active"
        ? copiedActiveStatuses.has(trade.status) &&
          directOpenPositionKeys.has(getCopiedTradePositionKey(trade))
        : !copiedActiveStatuses.has(trade.status),
  );
  const copiedHistoryTrades = thresholdEligibleRecentDecisions;
  const copiedHistoryFilterOptions: {
    key: CopiedHistoryFilter;
    label: string;
  }[] = [
    { key: "all", label: "All" },
    { key: "executed", label: "Executed" },
    { key: "skipped", label: "Skipped" },
    { key: "failed", label: "Failed" },
    { key: "buy", label: "Buy" },
    { key: "sell", label: "Sell" },
    { key: "redeem", label: "Redeem" },
    { key: "rewards", label: "Rewards" },
    { key: "deposits", label: "Deposits" },
    { key: "withdrawals", label: "Withdrawals" },
  ];
  const copiedFilteredHistoryTrades = copiedHistoryTrades.filter((trade) => {
    if (copiedHistoryFilter === "all") return true;
    if (["executed", "skipped", "failed"].includes(copiedHistoryFilter)) {
      return trade.status === copiedHistoryFilter;
    }
    if (copiedHistoryFilter === "buy" || copiedHistoryFilter === "sell") {
      return trade.side.toLowerCase() === copiedHistoryFilter;
    }
    const searchable =
      `${trade.command || ""} ${trade.reason || ""} ${trade.status || ""}`.toLowerCase();
    return searchable.includes(copiedHistoryFilter);
  });
  const copiedVisibleTrades =
    copiedPositionsTab === "positions"
      ? copiedPositionTrades
      : copiedFilteredHistoryTrades;
  const copiedPositionPnlFilterOptions: {
    key: CopiedPositionPnlFilter;
    label: string;
  }[] = [
    { key: "all", label: "All" },
    { key: "winning", label: "Winning" },
    { key: "losing", label: "Losing" },
  ];
  const copiedEventGroups = buildCopiedEventGroups(copiedVisibleTrades)
    .filter((event) => {
      if (
        copiedPositionsTab !== "positions" ||
        copiedPositionStatus !== "active" ||
        copiedPositionPnlFilter === "all"
      ) {
        return true;
      }
      return copiedPositionPnlFilter === "winning"
        ? event.currentPnl > 0
        : event.currentPnl < 0;
    })
    .sort((left, right) => compareCopiedEventGroups(left, right, copiedSort));
  const copiedPageCount = Math.max(
    1,
    Math.ceil(copiedEventGroups.length / TABLE_PAGE_SIZE),
  );
  const safeCopiedPage = Math.min(copiedPage, copiedPageCount);
  const visibleCopiedEventGroups = copiedEventGroups.slice(
    (safeCopiedPage - 1) * TABLE_PAGE_SIZE,
    safeCopiedPage * TABLE_PAGE_SIZE,
  );
  const activeCopiedEventGroups = buildCopiedEventGroups(executedLiveTrades);
  const copiedPositionEventCount =
    buildCopiedEventGroups(copiedPositionTrades).length;
  const redeemedTradeRows = buildRedeemedTradeRows(state);
  const claimPendingTradeRows = redeemedTradeRows.filter(
    (row) => row.status === "claimable",
  );
  const previouslyRedeemedTradeRows = redeemedTradeRows.filter(
    (row) => row.status !== "claimable",
  );
  const visibleRedeemedTradeRows =
    redeemedTradesTab === "claim-pending"
      ? claimPendingTradeRows
      : previouslyRedeemedTradeRows;
  const analysisTradeRows =
    activeScreen === "analysis"
      ? buildAnalysisTradeRows(state.live.recent_decisions)
      : [];
  const wonAnalysisTrades = analysisTradeRows.filter((trade) => trade.pnl >= 0);
  const lostAnalysisTrades = analysisTradeRows.filter((trade) => trade.pnl < 0);
  const pastAnalysisTrades =
    pastTradesTab === "won" ? wonAnalysisTrades : lostAnalysisTrades;
  const pastTradesPage =
    pastTradesTab === "won" ? wonPastTradesPage : lostPastTradesPage;
  const pastTradesPageCount = Math.max(
    1,
    Math.ceil(pastAnalysisTrades.length / PAST_TRADES_PAGE_SIZE),
  );
  const normalizedPastTradesPage = Math.min(
    pastTradesPage,
    pastTradesPageCount,
  );
  const pastTradesPageStart =
    (normalizedPastTradesPage - 1) * PAST_TRADES_PAGE_SIZE;
  const visiblePastAnalysisTrades = pastAnalysisTrades.slice(
    pastTradesPageStart,
    pastTradesPageStart + PAST_TRADES_PAGE_SIZE,
  );
  const setPastTradesPage =
    pastTradesTab === "won" ? setWonPastTradesPage : setLostPastTradesPage;
  const copiedTraderAnalysisRows =
    activeScreen === "analysis"
      ? buildCopiedTraderAnalysisRows(analysisTradeRows, state.tracked_accounts)
      : [];
  const copiedTraderAnalysisPageCount = Math.max(
    1,
    Math.ceil(
      copiedTraderAnalysisRows.length / COPIED_TRADERS_ANALYSIS_PAGE_SIZE,
    ),
  );
  const safeCopiedTraderAnalysisPage = Math.min(
    copiedTraderAnalysisPage,
    copiedTraderAnalysisPageCount,
  );
  const visibleCopiedTraderAnalysisRows = copiedTraderAnalysisRows.slice(
    (safeCopiedTraderAnalysisPage - 1) * COPIED_TRADERS_ANALYSIS_PAGE_SIZE,
    safeCopiedTraderAnalysisPage * COPIED_TRADERS_ANALYSIS_PAGE_SIZE,
  );
  const claimableRedeemedCount = claimPendingTradeRows.length;
  const redeemStatusMessage =
    pendingAction === "redeem"
      ? getRedeemStatusMessage(
          pendingActionElapsedSeconds,
          claimableRedeemedCount,
        )
      : claimableRedeemedCount > 0
        ? `${claimableRedeemedCount} resolved winning ${
            claimableRedeemedCount === 1 ? "position is" : "positions are"
          } ready to claim.`
        : "No resolved winning positions are currently waiting to be claimed.";
  const copiedPositionsRefreshLabel = formatRefreshInterval(
    STATE_REFRESH_INTERVAL_MS,
  );
  const visibleTrackedTraders = state.tracked_traders;
  const copiedSortHeader = (
    column: CopiedSortColumn,
    label: string,
    description?: string,
  ) => (
    <button
      type="button"
      className="inline-flex items-start gap-1.5 text-left transition hover:text-slate-800"
      onClick={() => toggleCopiedSort(column)}
      aria-label={`Sort copied Direct Polymarket rows by ${label}`}
    >
      <span>
        {label}
        {description ? (
          <span className="mt-1 block text-[10px] normal-case tracking-normal text-slate-400">
            {description}
          </span>
        ) : null}
      </span>
      <SortIcon
        direction={copiedSort.column === column ? copiedSort.direction : null}
      />
    </button>
  );

  const botStatusItems: MetricItem[] = [
    {
      label: "Bot Status",
      value: state.running ? "RUNNING" : "STOPPED",
      tone: state.running ? "positive" : "negative",
    },
    { label: "Mode", value: state.mode },
    {
      label: "Execution Mode",
      value: state.config.paper_trading
        ? "Sandbox mode active"
        : "Real money via Direct Polymarket",
      tone: state.config.paper_trading ? "warning" : "positive",
    },
    { label: "Last Poll Time", value: formatTs(state.last_poll_at) },
    {
      label: "Next Poll Countdown",
      value: `${state.seconds_until_next_poll}s`,
    },
    {
      label: "Session Runtime",
      value:
        state.running || state.started_at
          ? formatRuntime(
              state.session_started_at,
              state.running ? null : state.stopped_at,
            )
          : "—",
    },
    {
      label: "Bot Runtime",
      value: formatRuntime(
        state.started_at,
        state.running ? null : state.stopped_at,
      ),
    },
    {
      label: "Poll Interval",
      value: `${Math.round(state.config.poll_interval_ms / 1000)}s`,
    },
    { label: "Tracked Traders Count", value: visibleTrackedTraders.length },
  ];

  const liveControlItems: MetricItem[] = [
    {
      label: "Doctor Status",
      value: state.live.doctor.ok ? "Passed" : "Failed",
      helper: state.live.doctor.message,
      tone: state.live.doctor.ok ? "positive" : "negative",
    },
    {
      label: "Live Mode",
      value: state.live.unlocked
        ? `Unlocked (${state.live.unlock_mode})`
        : "Locked",
      helper: state.live.locked_reason || null,
      tone: state.live.unlocked ? "positive" : "negative",
    },
    {
      label: "Max Live Trade Size",
      value: formatMoney(state.live.max_live_trade_size),
    },
    { label: "Live Trades Today", value: state.live.live_trades_today },
    {
      label: "Last Doctor Refresh",
      value: formatTs(state.live.doctor.checked_at),
    },
    {
      label: "Direct Polymarket Available Balance",
      value: state.live.balance.message,
      tone: state.live.balance.status === "ready" ? "positive" : "default",
    },
    {
      label: "Last Balance Refresh",
      value: formatTs(state.live.balance.checked_at),
    },
    {
      label: "Next Balance Refresh",
      value: formatCountdown(state.live.balance.next_refresh_at),
    },
    {
      label: "Balance Refresh Status",
      value: state.live.balance.status.toUpperCase(),
    },
    {
      label: "Live Locked Status",
      value: state.live.unlocked ? "UNLOCKED" : "LOCKED",
      helper: state.live.emergency_stopped
        ? "Emergency stop active."
        : state.live.locked_reason,
      tone: state.live.unlocked ? "positive" : "negative",
    },
  ];

  const discoveryItems: MetricItem[] = [
    { label: "Discovery Mode", value: state.live.source_status.discovery_mode },
    {
      label: "Candidate Rows Considered",
      value: state.live.source_status.candidate_rows_considered,
    },
    {
      label: "Candidate Wallets Extracted",
      value: state.live.source_status.candidate_wallets_extracted,
    },
    {
      label: "Active Traders Found",
      value: state.live.source_status.active_traders_found,
    },
    {
      label: "Fallback Traders Selected",
      value: state.live.source_status.fallback_traders_selected,
    },
    {
      label: "Activity Source Used",
      value: state.live.source_status.activity_source_used || "—",
    },
    {
      label: "Rows Rejected Last Discovery",
      value: state.live.source_status.rows_rejected_last_discovery,
    },
    {
      label: "Accepted Activity Trades",
      value: state.live.source_status.accepted_activity_trades_last_discovery,
    },
    {
      label: "Manual Wallets Configured",
      value: state.live.source_status.manual_wallets_configured,
    },
    {
      label: "Manual Wallets Valid",
      value: state.live.source_status.manual_wallets_valid,
    },
    { label: "Manual Wallets Invalid", value: manualInvalid.length },
    {
      label: "Last Discovery Time",
      value: formatTs(
        state.live.source_status.last_active_trader_discovery_time,
      ),
    },
    {
      label: "Last Discovery Error",
      value: state.live.source_status.last_discovery_error || "—",
    },
    { label: "Tracked Traders Selected", value: visibleTrackedTraders.length },
  ];

  const liveSourceItems: MetricItem[] = [
    { label: "Source Mode", value: state.live.source_status.source_mode },
    { label: "Discovery Mode", value: state.live.source_status.discovery_mode },
    {
      label: "Active Traders Found",
      value: state.live.source_status.active_traders_found,
    },
    {
      label: "Live-Read Traders Count",
      value: state.live.source_status.live_read_traders_count,
    },
    {
      label: "Manual Wallets Configured",
      value: state.live.source_status.manual_wallets_configured,
    },
    {
      label: "Manual Wallets Valid",
      value: state.live.source_status.manual_wallets_valid,
    },
    {
      label: "Manual Wallets Invalid",
      value: state.live.source_status.manual_wallets_invalid.length,
    },
    {
      label: "Last Poll Time",
      value: formatTs(state.live.source_status.last_poll_time),
    },
    {
      label: "Last Active Trader Discovery",
      value: formatTs(
        state.live.source_status.last_active_trader_discovery_time,
      ),
    },
    {
      label: "Live Baseline Completed At",
      value: formatTs(state.live.source_status.live_baseline_completed_at),
    },
    {
      label: "Seen Live Trades Baseline Count",
      value: state.live.source_status.seen_live_trades_baseline_count,
    },
    {
      label: "Source Trades Found Last Poll",
      value: state.live.source_status.source_trades_found_last_poll,
    },
    {
      label: "Source Trades After Filters",
      value: state.live.source_status.source_trades_after_filters_last_poll,
    },
    {
      label: "New Live Proposals Created",
      value: state.live.source_status.new_live_proposals_created_last_poll,
    },
    {
      label: "Skipped By Filters",
      value: state.live.source_status.skipped_by_filters_last_poll,
    },
    {
      label: "Skipped By Limits",
      value: state.live.source_status.skipped_by_limits_last_poll,
    },
    {
      label: "Skipped Duplicates",
      value: state.live.source_status.skipped_duplicates_last_poll,
    },
    {
      label: "Last Live-Read Error",
      value: state.live.source_status.last_live_read_error || "—",
    },
    {
      label: "Trending Market Activity",
      value: state.live.source_status.trending_market_activity_enabled
        ? "Enabled"
        : "Disabled",
      helper:
        state.live.source_status.trending_market_activity_unavailable || null,
    },
  ];

  return (
    <div className="mx-auto flex flex-col gap-6 pb-8">
      <div className="flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-lg font-semibold tracking-tight text-slate-950">
              Copy trading Bots
            </h1>
            {liveCriticalBanner ? (
              <div
                className="inline-flex max-w-full items-center gap-2 rounded-full border border-rose-300 bg-rose-50 px-3 py-1 text-xs font-semibold uppercase tracking-[0.18em] text-rose-700 shadow-sm"
                title={liveCriticalBanner}
                role="alert"
              >
                <AlertTriangle
                  className="size-3.5 shrink-0"
                  aria-hidden="true"
                />
                <span className="truncate">{liveCriticalBanner}</span>
              </div>
            ) : null}
          </div>
          <p className="text-sm text-slate-500">{subtitle}</p>
        </div>
        {activeCopyTradingTab === "direct" ? (
          <div className="flex flex-wrap gap-2 xl:justify-end">
            <Button
              asChild
              size="sm"
              variant="outline"
              className="rounded-full border-emerald-300 bg-emerald-50 px-5 text-emerald-800 hover:border-emerald-400 hover:bg-emerald-100 hover:text-emerald-900"
            >
              <a href={BULLPEN_ACCOUNT_URL} target="_blank" rel="noreferrer">
                Direct execution not configured
                <ExternalLink className="ml-2 size-3.5" aria-hidden="true" />
              </a>
            </Button>
            <Button
              size="sm"
              variant={activeScreen === "main" ? "default" : "outline"}
              className={
                activeScreen === "main"
                  ? "rounded-full bg-slate-950 px-5 text-white hover:bg-slate-800"
                  : "rounded-full border-slate-300 px-5"
              }
              onClick={() => setActiveScreen("main")}
            >
              Main
            </Button>
            <Button
              size="sm"
              variant={activeScreen === "analysis" ? "default" : "outline"}
              className={
                activeScreen === "analysis"
                  ? "rounded-full bg-slate-950 px-5 text-white hover:bg-slate-800"
                  : "rounded-full border-slate-300 px-5"
              }
              onClick={() => setActiveScreen("analysis")}
            >
              Analysis
            </Button>
            <Button
              size="sm"
              variant={activeScreen === "settings" ? "default" : "outline"}
              className={
                activeScreen === "settings"
                  ? "rounded-full bg-slate-950 px-5 text-white hover:bg-slate-800"
                  : "rounded-full border-slate-300 px-5"
              }
              onClick={() => setActiveScreen("settings")}
            >
              Settings
            </Button>
          </div>
        ) : null}
      </div>

      <div className="flex flex-wrap gap-2 rounded-[24px] border border-slate-200 bg-white p-1 shadow-sm">
        {[
          { id: "direct", label: "Direct Polymarket" },
          { id: "polymarket", label: "Polymarket" },
        ].map((tab) => {
          const isActive = activeCopyTradingTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              className={
                isActive
                  ? "rounded-[18px] bg-slate-950 px-5 py-2 text-sm font-semibold text-white shadow-sm"
                  : "rounded-[18px] px-5 py-2 text-sm font-semibold text-slate-500 transition hover:bg-slate-100 hover:text-slate-950"
              }
              onClick={() =>
                setActiveCopyTradingTab(tab.id as "direct" | "polymarket")
              }
              aria-pressed={isActive}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {activeCopyTradingTab === "polymarket" ? (
        <div className="rounded-[28px] border border-dashed border-slate-300 bg-white px-6 py-12 text-center shadow-sm">
          <h2 className="text-xl font-semibold text-slate-950">
            Direct Polymarket
          </h2>
          <p className="mt-2 text-sm text-slate-500">
            This tab is intentionally empty and ready for a future Polymarket
            copy-trading workflow.
          </p>
        </div>
      ) : (
        <>
          {error ? (
            <BotStateReadError pageName="Polymarket Direct Bot" error={error} retained />
          ) : null}
          {actionError ? (
            <div className="rounded-[20px] border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              {actionError}
            </div>
          ) : null}

          {directExecutionUnavailable ? (
            <div
              className="rounded-[32px] border-2 border-amber-300 bg-amber-50 px-5 py-5 text-amber-950 shadow-lg shadow-amber-900/10 md:px-7 md:py-6"
              role="alert"
            >
              <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div className="flex gap-4">
                  <div className="flex size-14 shrink-0 items-center justify-center rounded-2xl bg-amber-200 text-amber-900">
                    <AlertTriangle className="size-8" aria-hidden="true" />
                  </div>
                  <div>
                    <div className="text-[11px] font-black uppercase tracking-[0.24em] text-amber-700">
                      Action required
                    </div>
                    <h2 className="mt-1 text-3xl font-black tracking-tight md:text-4xl">
                      Direct Polymarket execution is not configured
                    </h2>
                    <p className="mt-2 max-w-3xl text-base font-semibold text-amber-900 md:text-lg">
                      The bot cannot refresh wallet balance or place Direct
                      Polymarket real-money trades until direct execution
                      credentials are configured. Current status:{" "}
                      {state.live.doctor.message || visibleBalance.message}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    asChild
                    size="sm"
                    className="rounded-full bg-amber-950 px-5 text-white hover:bg-amber-900"
                  >
                    <a
                      href={AWS_EC2_TERMINAL_URL}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open AWS EC2 Terminal
                      <ExternalLink
                        className="ml-2 size-3.5"
                        aria-hidden="true"
                      />
                    </a>
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="rounded-full border-amber-400 bg-white px-5 text-amber-950 hover:bg-amber-100"
                    disabled={pendingAction !== null || autoDoctorRefreshing}
                    onClick={() =>
                      runAction("doctor", () =>
                        apiService.polymarketDirectLiveDoctor(),
                      )
                    }
                  >
                    {pendingAction === "doctor" || autoDoctorRefreshing ? (
                      <Loader2
                        className="mr-2 size-3.5 animate-spin"
                        aria-hidden="true"
                      />
                    ) : null}
                    Refresh Doctor
                  </Button>
                </div>
              </div>
              <ol className="mt-5 grid gap-3 text-sm font-semibold text-amber-950 md:grid-cols-2 xl:grid-cols-5">
                <li className="rounded-2xl border border-amber-200 bg-white/70 px-4 py-3">
                  <span className="mr-2 inline-flex size-6 items-center justify-center rounded-full bg-amber-200 text-xs font-black">
                    1
                  </span>
                  Open the AWS EC2 terminal for the bot server.
                </li>
                <li className="rounded-2xl border border-amber-200 bg-white/70 px-4 py-3">
                  <span className="mr-2 inline-flex size-6 items-center justify-center rounded-full bg-amber-200 text-xs font-black">
                    2
                  </span>
                  Run{" "}
                  <code className="rounded bg-amber-100 px-1.5 py-0.5">
                    Configure POLYMARKET_DIRECT_* credentials and restart the
                    backend.
                  </code>
                  .
                </li>
                <li className="rounded-2xl border border-amber-200 bg-white/70 px-4 py-3">
                  <span className="mr-2 inline-flex size-6 items-center justify-center rounded-full bg-amber-200 text-xs font-black">
                    3
                  </span>
                  Scan the QR code from your mobile device.
                </li>
                <li className="rounded-2xl border border-amber-200 bg-white/70 px-4 py-3">
                  <span className="mr-2 inline-flex size-6 items-center justify-center rounded-full bg-amber-200 text-xs font-black">
                    4
                  </span>
                  Sign in using{" "}
                  <span className="break-all">tarunindian007@gmail.com</span>.
                </li>
                <li className="rounded-2xl border border-amber-200 bg-white/70 px-4 py-3">
                  <span className="mr-2 inline-flex size-6 items-center justify-center rounded-full bg-amber-200 text-xs font-black">
                    5
                  </span>
                  After login succeeds, wait for auto-refresh or click Refresh
                  Doctor to update the Direct Polymarket execution configuration
                  status.
                </li>
              </ol>
            </div>
          ) : null}

          <Card className="overflow-hidden border border-slate-200 bg-gradient-to-br from-slate-950 via-slate-900 to-sky-950 py-0 text-white shadow-xl shadow-slate-950/10">
            <CardContent className="p-5 md:p-6">
              <div className="mb-3 flex justify-end text-xs font-medium text-slate-300">
                Last values update: {directValuesUpdatedAt}
              </div>
              <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
                <div>
                  <div className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-sky-100">
                    <Wallet className="size-3.5" />
                    Direct Polymarket Summary
                  </div>
                  <h2 className="mt-3 text-2xl font-semibold tracking-tight">
                    {formatMoney(directAccountValueUsd)} account value
                  </h2>
                  <p className="mt-1 text-sm text-slate-300">
                    Cash {formatMoney(directCashUsd)} · PnL{" "}
                    {formatMoney(directPnlUsd)}
                    {directUpnlUsd == null
                      ? ""
                      : ` · uPnL ${formatMoney(directUpnlUsd)}`}
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    {balanceStatusDetail}
                  </p>
                  {directBalanceUnrefreshed ? (
                    <div className="mt-3 rounded-2xl border border-amber-300/40 bg-amber-400/10 px-4 py-3 text-xs leading-5 text-amber-100">
                      <p className="font-semibold text-amber-50">
                        Balance has not been refreshed because the backend has
                        not completed a successful Direct Polymarket balance
                        check for the current session.
                      </p>
                      <p className="mt-1 text-amber-100/90">
                        Click Refresh Balance to ask the backend to refresh now.
                        If the refresh still reports login required, open Direct
                        Polymarket/AWS EC2, run the Direct Polymarket login,
                        then refresh again.
                      </p>
                    </div>
                  ) : (
                    <p className="mt-1 text-xs text-slate-400">
                      {visibleBalance.message ||
                        "Direct Polymarket balance has not refreshed yet."}
                    </p>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    className="mt-4 rounded-full border-sky-300/50 bg-sky-300/10 px-5 text-sky-100 hover:border-sky-200 hover:bg-sky-300/20 hover:text-white disabled:border-slate-500 disabled:bg-slate-700 disabled:text-slate-400"
                    disabled={balanceRefreshDisabled}
                    onClick={handleBalanceRefresh}
                  >
                    {pendingAction === "balance" ? (
                      <Loader2
                        className="mr-2 size-3.5 animate-spin"
                        aria-hidden="true"
                      />
                    ) : null}
                    Refresh Balance
                  </Button>
                </div>
                <div className="grid gap-3 sm:grid-cols-2 lg:min-w-[700px] lg:grid-cols-4 xl:grid-cols-5">
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      Cash
                    </div>
                    <div className="mt-2 text-xl font-semibold">
                      {formatMoney(directCashUsd)}
                    </div>
                  </div>
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      PnL
                    </div>
                    <div className="mt-2 text-xl font-semibold">
                      {formatMoney(directPnlUsd)}
                    </div>
                  </div>
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      uPnL
                    </div>
                    <div className="mt-2 text-xl font-semibold">
                      {directUpnlUsd == null ? "—" : formatMoney(directUpnlUsd)}
                    </div>
                  </div>
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      Active Trades
                    </div>
                    <div className="mt-2 flex items-center gap-2 text-xl font-semibold">
                      <Activity className="size-4 text-sky-300" />
                      {activeCopiedEventGroups.length}
                    </div>
                  </div>
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      Live Trades Today
                    </div>
                    <div className="mt-2 text-xl font-semibold">
                      {state.live.live_trades_today}
                    </div>
                  </div>
                  <div className="rounded-[20px] border border-white/10 bg-white/10 px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-slate-300">
                      Copied Trades
                    </div>
                    <div className="mt-2 flex items-center gap-2 text-xl font-semibold">
                      <TrendingUp className="size-4 text-emerald-300" />
                      {executedLiveTrades.length}
                    </div>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>

          {activeScreen === "main" ? (
            <>
              <div className="flex flex-wrap items-start gap-3 rounded-[24px] border border-slate-200 bg-white px-4 py-4 shadow-sm">
                <div className="w-full max-w-md rounded-[22px] border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700 shadow-sm">
                  <div className="mb-3 text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">
                    Risk guardrails
                  </div>
                  <div className="space-y-3">
                    <label className="grid gap-1 sm:grid-cols-[1fr_8rem] sm:items-center sm:gap-3">
                      <span>
                        <span className="font-medium">Max live trades/day:</span>{" "}
                        <span className="font-semibold text-slate-950">
                          {state.config.max_live_trades_per_day}
                        </span>
                      </span>
                      <input
                        className="h-9 rounded-full border border-slate-300 bg-white px-3 text-sm text-slate-950 outline-none focus:border-sky-500"
                        type="number"
                        min={1}
                        value={liveTradeLimitDraft}
                        onChange={(event) =>
                          setLiveTradeLimitDraft(event.target.value)
                        }
                        aria-label="Max live trades per day"
                      />
                    </label>
                    <label className="grid gap-1 sm:grid-cols-[1fr_8rem] sm:items-center sm:gap-3">
                      <span>
                        <span className="font-medium">Trader Invested Threshold:</span>{" "}
                        <span className="font-semibold text-slate-950">
                          {formatMoney(state.config.trader_invested_threshold_usd)}
                        </span>
                      </span>
                      <input
                        className="h-9 rounded-full border border-slate-300 bg-white px-3 text-sm text-slate-950 outline-none focus:border-sky-500"
                        type="number"
                        min={0}
                        step="0.01"
                        value={traderInvestedThresholdDraft}
                        onChange={(event) =>
                          setTraderInvestedThresholdDraft(event.target.value)
                        }
                        aria-label="Trader invested threshold"
                      />
                    </label>
                    <label className="grid gap-1 sm:grid-cols-[1fr_8rem] sm:items-center sm:gap-3">
                      <span>
                        <span className="font-medium">Maximum exposure per Event:</span>{" "}
                        <span className="font-semibold text-slate-950">
                          {formatMoney(state.config.max_live_exposure_per_market)}
                        </span>
                      </span>
                      <input
                        className="h-9 rounded-full border border-slate-300 bg-white px-3 text-sm text-slate-950 outline-none focus:border-sky-500"
                        type="number"
                        min={0.01}
                        step="0.01"
                        value={maxLiveExposureDraft}
                        onChange={(event) =>
                          setMaxLiveExposureDraft(event.target.value)
                        }
                        aria-label="Maximum exposure per event"
                      />
                    </label>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    className="mt-4 rounded-full border-slate-300"
                    disabled={pendingAction !== null}
                    onClick={() => void saveLiveTradeLimit()}
                  >
                    Change limit
                  </Button>
                </div>
                <Button
                  size="sm"
                  className="rounded-full bg-sky-300 px-5 text-slate-950 hover:bg-sky-200 disabled:border-slate-300 disabled:bg-slate-200 disabled:text-slate-500 disabled:opacity-100"
                  disabled={startDisabled}
                  aria-disabled={startDisabled}
                  onClick={() =>
                    runAction("start", () => apiService.polymarketDirectStart())
                  }
                >
                  Start
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className={
                    state.running
                      ? "rounded-full border-rose-600 bg-rose-600 px-5 text-white hover:border-rose-700 hover:bg-rose-700 hover:text-white disabled:border-slate-300 disabled:bg-slate-200 disabled:text-slate-500 disabled:opacity-100"
                      : "rounded-full border-slate-300 px-5 disabled:border-slate-300 disabled:bg-slate-200 disabled:text-slate-500 disabled:opacity-100"
                  }
                  disabled={stopDisabled}
                  aria-disabled={stopDisabled}
                  onClick={() =>
                    runAction("stop", () => apiService.polymarketDirectStop())
                  }
                >
                  Stop Bot
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="rounded-full border-slate-300 px-5"
                  disabled={pendingAction !== null}
                  onClick={() =>
                    runAction(state.paused ? "resume" : "pause", () =>
                      state.paused
                        ? apiService.polymarketDirectResume()
                        : apiService.polymarketDirectPause(),
                    )
                  }
                >
                  {state.paused ? "Resume proposals" : "Pause proposals"}
                </Button>
                <div
                  className="flex min-w-[280px] flex-1 flex-col gap-2 text-sm text-slate-600 lg:ml-2"
                  aria-live="polite"
                >
                  <div className="inline-flex w-fit items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-2 font-medium text-slate-700">
                    {isActionPending ? (
                      <Loader2
                        className="size-4 animate-spin text-sky-600"
                        aria-hidden="true"
                      />
                    ) : (
                      <span
                        className={
                          state.running
                            ? "size-2 rounded-full bg-emerald-500"
                            : "size-2 rounded-full bg-slate-400"
                        }
                        aria-hidden="true"
                      />
                    )}
                    {actionStatusMessage}
                  </div>
                  <div className="inline-flex w-fit items-center gap-2 rounded-full border border-sky-200 bg-sky-50 px-3 py-2 font-medium text-sky-900">
                    {state.running ? (
                      <Loader2
                        className="size-4 animate-spin text-sky-600"
                        aria-hidden="true"
                      />
                    ) : (
                      <Activity
                        className="size-4 text-slate-500"
                        aria-hidden="true"
                      />
                    )}
                    <span>{liveParsingStatusMessage}</span>
                    <button
                      type="button"
                      className="inline-flex size-5 items-center justify-center rounded-full border border-sky-300 bg-white text-sky-700 transition hover:border-sky-500 hover:bg-sky-100 focus:outline-none focus:ring-2 focus:ring-sky-400"
                      aria-label="Open skipped detail breakup"
                      title="Skipped detail breakup"
                      onClick={() => setSkippedBreakupOpen(true)}
                    >
                      <Info className="size-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </div>

              {stoppedWarning ? (
                <div className="rounded-2xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-900">
                  {stoppedWarning}
                </div>
              ) : null}

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Copied Direct Polymarket Positions
                  </CardTitle>
                  <CardDescription>
                    Aggregated by exact Event, outcome, and side so repeated $1
                    copies from multiple traders display as one Direct
                    Polymarket exposure.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <div className="mb-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                    <div className="inline-flex w-full rounded-2xl border border-slate-200 bg-slate-50 p-1 sm:w-auto">
                      <button
                        type="button"
                        className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                          copiedPositionsTab === "positions"
                            ? "bg-white text-slate-950 shadow-sm ring-1 ring-slate-200"
                            : "text-slate-500 hover:text-slate-900"
                        }`}
                        onClick={() => {
                          setCopiedPositionsTab("positions");
                          setCopiedPage(1);
                        }}
                      >
                        Positions ({copiedPositionEventCount})
                      </button>
                      <button
                        type="button"
                        className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                          copiedPositionsTab === "history"
                            ? "bg-white text-slate-950 shadow-sm ring-1 ring-slate-200"
                            : "text-slate-500 hover:text-slate-900"
                        }`}
                        onClick={() => {
                          setCopiedPositionsTab("history");
                          setCopiedPage(1);
                        }}
                      >
                        History ({copiedHistoryTrades.length})
                      </button>
                    </div>

                    {copiedPositionsTab === "positions" ? (
                      <div className="inline-flex w-full rounded-2xl border border-slate-200 bg-white p-1 sm:w-auto">
                        <button
                          type="button"
                          className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                            copiedPositionStatus === "active"
                              ? "bg-slate-950 text-white shadow-sm"
                              : "text-slate-500 hover:text-slate-900"
                          }`}
                          onClick={() => {
                            setCopiedPositionStatus("active");
                            setCopiedPage(1);
                          }}
                        >
                          Active
                        </button>
                        <button
                          type="button"
                          className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                            copiedPositionStatus === "closed"
                              ? "bg-slate-950 text-white shadow-sm"
                              : "text-slate-500 hover:text-slate-900"
                          }`}
                          onClick={() => {
                            setCopiedPositionStatus("closed");
                            setCopiedPage(1);
                          }}
                        >
                          Closed
                        </button>
                      </div>
                    ) : null}
                  </div>

                  {copiedPositionsTab === "positions" &&
                  copiedPositionStatus === "active" ? (
                    <div
                      className="mb-4 flex flex-wrap gap-2"
                      role="tablist"
                      aria-label="Active copied positions profit and loss filters"
                    >
                      {copiedPositionPnlFilterOptions.map((option) => (
                        <button
                          key={option.key}
                          type="button"
                          role="tab"
                          aria-selected={copiedPositionPnlFilter === option.key}
                          className={`rounded-xl border px-4 py-2 text-sm font-medium transition ${
                            copiedPositionPnlFilter === option.key
                              ? "border-slate-950 bg-slate-950 text-white shadow-sm"
                              : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-950"
                          }`}
                          onClick={() => {
                            setCopiedPositionPnlFilter(option.key);
                            setCopiedPage(1);
                          }}
                        >
                          {option.label}
                        </button>
                      ))}
                    </div>
                  ) : null}

                  {copiedPositionsTab === "history" ? (
                    <div className="mb-4 flex flex-wrap gap-2">
                      {copiedHistoryFilterOptions.map((option) => (
                        <button
                          key={option.key}
                          type="button"
                          className={`rounded-xl border px-4 py-2 text-sm font-medium transition ${
                            copiedHistoryFilter === option.key
                              ? "border-slate-950 bg-slate-950 text-white shadow-sm"
                              : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-950"
                          }`}
                          onClick={() => {
                            setCopiedHistoryFilter(option.key);
                            setCopiedPage(1);
                          }}
                        >
                          {option.label}
                        </button>
                      ))}
                    </div>
                  ) : null}

                  <div className="overflow-x-auto rounded-[24px] border border-slate-200 bg-white shadow-sm">
                    <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                      <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                        <tr>
                          <th className="px-4 py-3">
                            {copiedSortHeader("copiedAt", "Copied At")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("trader", "Trader")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("event", "Event")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("eventEnd", "Event Ends")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("side", "Side")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("outcome", "Outcome")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("amount", "Amount")}
                          </th>
                          {copiedPositionsTab === "positions" &&
                          copiedPositionStatus === "active" ? (
                            <th className="px-4 py-3">
                              {copiedSortHeader(
                                "currentPnl",
                                "Current PnL",
                                `refreshes every ${copiedPositionsRefreshLabel}`,
                              )}
                            </th>
                          ) : null}
                          <th className="px-4 py-3">
                            {copiedSortHeader("price", "Price bought")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("latestPrice", "Latest price")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("pnl", "PnL")}
                          </th>
                          <th className="px-4 py-3">
                            {copiedSortHeader("status", "Status")}
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {copiedEventGroups.length === 0 ? (
                          <tr>
                            <td
                              className="px-4 py-6 text-sm text-slate-500"
                              colSpan={
                                copiedPositionsTab === "positions" &&
                                copiedPositionStatus === "active"
                                  ? 12
                                  : 11
                              }
                            >
                              No copied Direct Polymarket rows for this tab yet.
                            </td>
                          </tr>
                        ) : (
                          visibleCopiedEventGroups.map((event) => {
                            const hasMultipleTraders = event.traders.length > 1;
                            const failedTrades =
                              getCopiedEventFailureTrades(event);
                            const failureSummary =
                              getCopiedEventFailureSummary(event);
                            return (
                              <tr key={event.key} className="align-top">
                                <td className="px-4 py-3 text-slate-700">
                                  {formatTs(event.copiedAt)}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {hasMultipleTraders ? (
                                    <button
                                      className="font-medium text-sky-700 underline underline-offset-2"
                                      onClick={() =>
                                        setSelectedCopiedEvent(event)
                                      }
                                    >
                                      multiple ({event.traders.length})
                                    </button>
                                  ) : (
                                    <button
                                      type="button"
                                      className="font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900"
                                      onClick={() =>
                                        setSelectedCopiedEvent(event)
                                      }
                                    >
                                      {getTraderDisplayName(event.traders[0])}
                                    </button>
                                  )}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  <div className="flex items-start gap-2">
                                    <div>
                                      <div className="font-medium text-slate-950">
                                        {event.marketTitle}
                                      </div>
                                      <div className="mt-1 text-xs text-slate-500">
                                        {event.marketId}
                                      </div>
                                    </div>
                                    <button
                                      className="mt-0.5 rounded-full p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                                      aria-label={`Show copied traders for ${event.marketTitle}`}
                                      onClick={() =>
                                        setSelectedCopiedEvent(event)
                                      }
                                    >
                                      <Info className="size-4" />
                                    </button>
                                  </div>
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {formatEventEnd(
                                    event.eventEndAt,
                                    `${event.marketId} ${event.marketTitle}`,
                                  )}
                                </td>
                                <td className="px-4 py-3 font-semibold text-slate-800">
                                  {event.side}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {event.outcome}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {formatMoney(event.amount)}
                                </td>
                                {copiedPositionsTab === "positions" &&
                                copiedPositionStatus === "active" ? (
                                  <td
                                    className={`px-4 py-3 font-semibold ${
                                      event.currentPnl >= 0
                                        ? "text-emerald-600"
                                        : "text-rose-600"
                                    }`}
                                  >
                                    {formatMoney(event.currentPnl)}
                                  </td>
                                ) : null}
                                <td className="px-4 py-3 text-slate-700">
                                  {formatMoney(event.averagePrice, 4)}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {formatMoney(event.currentPrice, 4)}
                                </td>
                                <td
                                  className={`px-4 py-3 font-semibold ${
                                    event.currentPrice - event.averagePrice >= 0
                                      ? "text-emerald-600"
                                      : "text-rose-600"
                                  }`}
                                >
                                  {formatMoney(
                                    event.currentPrice - event.averagePrice,
                                    4,
                                  )}
                                </td>
                                <td className="px-4 py-3 text-slate-700">
                                  {failureSummary ? (
                                    <div className="flex max-w-[18rem] items-start gap-2">
                                      <span className="leading-5 text-rose-700">
                                        failed ({failureSummary})
                                      </span>
                                      <button
                                        type="button"
                                        className="mt-0.5 rounded-full p-1 text-rose-500 transition hover:bg-rose-50 hover:text-rose-700 focus:outline-none focus:ring-2 focus:ring-rose-300"
                                        aria-label={`Show failure details for ${event.marketTitle}`}
                                        onClick={() =>
                                          setSelectedFailedCopiedEvent(event)
                                        }
                                      >
                                        <Info className="size-4" />
                                      </button>
                                      {failedTrades.length > 1 ? (
                                        <span className="mt-0.5 rounded-full bg-rose-50 px-2 py-0.5 text-xs font-medium text-rose-700">
                                          {failedTrades.length}
                                        </span>
                                      ) : null}
                                    </div>
                                  ) : copiedPositionsTab === "positions" &&
                                    copiedPositionStatus === "closed" ? (
                                    getCopiedEventStatus(event)
                                  ) : (
                                    event.status
                                  )}
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </SortableDataTable>
                  </div>
                  <TablePaginationControl
                    total={copiedEventGroups.length}
                    page={safeCopiedPage}
                    onPageChange={setCopiedPage}
                  />
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                    <div>
                      <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                        Redeemed Trades
                      </CardTitle>
                      <CardDescription className="mt-2">
                        Direct Polymarket trades completed through redeem today
                        plus resolved winning positions still available to
                        claim, with timestamp, profit and loss, execution price,
                        and market details.
                      </CardDescription>
                    </div>
                    <div className="flex max-w-sm flex-col items-start gap-2 sm:items-end">
                      <div className="flex items-center gap-2 self-start sm:self-end">
                        <Button
                          size="sm"
                          className="rounded-full bg-emerald-600 px-4 text-white hover:bg-emerald-700"
                          disabled={pendingAction !== null}
                          aria-label="Claim all available Direct Polymarket positions now"
                          onClick={() =>
                            runAction("redeem", () =>
                              apiService.polymarketDirectLiveRedeem(),
                            )
                          }
                        >
                          {pendingAction === "redeem"
                            ? "Claiming…"
                            : "Claim Now"}
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="outline"
                          className="size-9 rounded-full border-emerald-200 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800"
                          disabled={pendingAction !== null}
                          aria-label="Refresh current Direct Polymarket claim and redeem status"
                          title="Refresh claim/redeem status"
                          onClick={handleRedeemedTradesRefresh}
                        >
                          <RefreshCw
                            className={`size-4 ${
                              pendingAction === "redeem-refresh"
                                ? "animate-spin"
                                : ""
                            }`}
                            aria-hidden="true"
                          />
                        </Button>
                      </div>
                      <div
                        className="flex items-start gap-2 text-left text-xs leading-5 text-slate-500 sm:text-right"
                        aria-live="polite"
                      >
                        {pendingAction === "redeem" ? (
                          <>
                            <Loader2 className="mt-0.5 size-3.5 shrink-0 animate-spin text-emerald-600 sm:hidden" />
                            <span>
                              {redeemStatusMessage} The Redeemed Trades table
                              will refresh automatically when the claim
                              finishes.
                            </span>
                          </>
                        ) : (
                          <span>{redeemStatusMessage}</span>
                        )}
                      </div>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="pt-4">
                  <div
                    className="mb-4 flex flex-wrap gap-2"
                    role="tablist"
                    aria-label="Redeemed trades views"
                  >
                    {[
                      {
                        key: "claim-pending" as const,
                        label: "Claim Pending",
                        count: claimPendingTradeRows.length,
                      },
                      {
                        key: "redeemed" as const,
                        label: "Redeemed",
                        count: previouslyRedeemedTradeRows.length,
                      },
                    ].map((tab) => {
                      const isActive = redeemedTradesTab === tab.key;
                      return (
                        <button
                          key={tab.key}
                          type="button"
                          role="tab"
                          aria-selected={isActive}
                          className={`rounded-full border px-4 py-2 text-sm font-semibold transition ${
                            isActive
                              ? "border-emerald-600 bg-emerald-600 text-white shadow-sm"
                              : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:bg-slate-50"
                          }`}
                          onClick={() => setRedeemedTradesTab(tab.key)}
                        >
                          {tab.label}
                          <span
                            className={`ml-2 rounded-full px-2 py-0.5 text-xs ${
                              isActive
                                ? "bg-white/20 text-white"
                                : "bg-slate-100 text-slate-500"
                            }`}
                          >
                            {tab.count}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                  <div className="overflow-x-auto rounded-[24px] border border-slate-200 bg-white shadow-sm">
                    <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                      <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                        <tr>
                          <th className="px-4 py-3">
                            {redeemedTradesTab === "claim-pending"
                              ? "Claimable At"
                              : "Redeemed At"}
                          </th>
                          <th className="px-4 py-3">Event</th>
                          <th className="px-4 py-3">Outcome</th>
                          <th className="px-4 py-3">Side</th>
                          <th className="px-4 py-3">Amount</th>
                          <th className="px-4 py-3">Shares</th>
                          <th className="px-4 py-3">Price</th>
                          <th className="px-4 py-3">Profit / Loss</th>
                          <th className="px-4 py-3">Status</th>
                          <th className="px-4 py-3">Details</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {visibleRedeemedTradeRows.length === 0 ? (
                          <tr>
                            <td
                              className="px-4 py-6 text-sm text-slate-500"
                              colSpan={10}
                            >
                              {redeemedTradesTab === "claim-pending"
                                ? "No resolved winning positions are currently available to claim."
                                : "No previously redeemed trades are visible yet."}
                            </td>
                          </tr>
                        ) : (
                          visibleRedeemedTradeRows.map((trade) => (
                            <tr key={trade.key} className="align-top">
                              <td className="px-4 py-3 text-slate-700">
                                {formatTs(trade.timestamp)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                <div className="font-medium text-slate-950">
                                  {trade.marketTitle}
                                </div>
                                <div className="mt-1 text-xs text-slate-500">
                                  {trade.marketId}
                                </div>
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {trade.outcome}
                              </td>
                              <td className="px-4 py-3 font-semibold text-slate-800">
                                {trade.side}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(trade.amount)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {trade.shares.toFixed(4)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(trade.price, 4)}
                              </td>
                              <td
                                className={`px-4 py-3 font-semibold ${
                                  trade.profitLoss >= 0
                                    ? "text-emerald-600"
                                    : "text-rose-600"
                                }`}
                              >
                                {formatMoney(trade.profitLoss)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                <span className="rounded-full bg-emerald-50 px-2 py-1 text-xs font-semibold uppercase tracking-[0.14em] text-emerald-700">
                                  {trade.status}
                                </span>
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                <div className="max-w-[18rem]">
                                  <div>{trade.source}</div>
                                  <div className="mt-1 text-xs text-slate-500">
                                    {trade.detail}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </SortableDataTable>
                  </div>
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Top Tracked Traders
                  </CardTitle>
                  <CardDescription>
                    Tracked public trader identities selected for copy-read
                    monitoring. Legacy manually added handle-only rows are
                    hidden here; manage manual accounts from Settings.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <TrackedTradersTable
                    traders={visibleTrackedTraders}
                    decisions={state.live.recent_decisions}
                    paperTrades={state.trade_history}
                  />
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Recent Direct Polymarket Activity
                  </CardTitle>
                  <CardDescription>
                    Live-read, guard, balance, and execution events from the
                    Direct Polymarket bot.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <div className="rounded-[24px] border border-slate-200 bg-slate-50 px-4 py-4 shadow-sm">
                    <div className="text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                      Event Log
                    </div>
                    <div className="mt-3 space-y-3">
                      {state.recent_activity.length === 0 ? (
                        <div className="text-sm text-slate-500">
                          No Direct Polymarket activity yet.
                        </div>
                      ) : (
                        state.recent_activity.map((entry, index) => (
                          <div
                            key={`${entry.timestamp}-${index}-${entry.message}`}
                            className="rounded-[18px] bg-white px-3 py-3 shadow-sm ring-1 ring-slate-200"
                          >
                            <div className="text-xs font-medium uppercase tracking-[0.16em] text-slate-400">
                              {formatTs(entry.timestamp)}
                            </div>
                            <div className="mt-1 text-sm text-slate-700">
                              {entry.message}
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </CardContent>
              </Card>
            </>
          ) : activeScreen === "analysis" ? (
            <>
              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Past Trades
                  </CardTitle>
                  <CardDescription>
                    Closed copied trades split by winning and losing outcomes.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <div className="mb-4 inline-flex w-full rounded-2xl border border-slate-200 bg-slate-50 p-1 sm:w-auto">
                    <button
                      type="button"
                      className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                        pastTradesTab === "won"
                          ? "bg-white text-slate-950 shadow-sm ring-1 ring-slate-200"
                          : "text-slate-500 hover:text-slate-900"
                      }`}
                      onClick={() => {
                        setPastTradesTab("won");
                        setWonPastTradesPage(1);
                      }}
                    >
                      Won ({wonAnalysisTrades.length})
                    </button>
                    <button
                      type="button"
                      className={`flex-1 rounded-xl px-4 py-2 text-sm font-medium transition sm:flex-none ${
                        pastTradesTab === "lost"
                          ? "bg-white text-slate-950 shadow-sm ring-1 ring-slate-200"
                          : "text-slate-500 hover:text-slate-900"
                      }`}
                      onClick={() => {
                        setPastTradesTab("lost");
                        setLostPastTradesPage(1);
                      }}
                    >
                      Lost ({lostAnalysisTrades.length})
                    </button>
                  </div>
                  <div className="overflow-x-auto rounded-[24px] border border-slate-200 bg-white shadow-sm">
                    <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                      <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                        <tr>
                          <th className="px-4 py-3">Timestamp</th>
                          <th className="px-4 py-3">Trader</th>
                          <th className="px-4 py-3">Event</th>
                          <th className="px-4 py-3">Outcome</th>
                          <th className="px-4 py-3">Side</th>
                          <th className="px-4 py-3">Amount</th>
                          <th className="px-4 py-3">Price</th>
                          <th className="px-4 py-3">PnL</th>
                          <th className="px-4 py-3">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {visiblePastAnalysisTrades.length === 0 ? (
                          <tr>
                            <td
                              className="px-4 py-6 text-sm text-slate-500"
                              colSpan={9}
                            >
                              No {pastTradesTab} copied trades are available
                              yet.
                            </td>
                          </tr>
                        ) : (
                          visiblePastAnalysisTrades.map((trade) => (
                            <tr key={trade.id} className="align-top">
                              <td className="px-4 py-3 text-slate-700">
                                {formatTs(trade.timestamp)}
                              </td>
                              <td className="px-4 py-3 font-medium text-slate-950">
                                {trade.traderName}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                <div className="font-medium text-slate-950">
                                  {trade.marketTitle}
                                </div>
                                <div className="mt-1 text-xs text-slate-500">
                                  {trade.marketId}
                                </div>
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {trade.outcome}
                              </td>
                              <td className="px-4 py-3 font-semibold text-slate-800">
                                {trade.side}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(trade.amount)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(trade.price, 4)}
                              </td>
                              <td
                                className={`px-4 py-3 font-semibold ${trade.pnl >= 0 ? "text-emerald-600" : "text-rose-600"}`}
                              >
                                {formatMoney(trade.pnl)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {trade.status}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </SortableDataTable>
                  </div>
                  <PaginationRowsControl
                    total={pastAnalysisTrades.length}
                    page={normalizedPastTradesPage}
                    pageSize={PAST_TRADES_PAGE_SIZE}
                    onPageChange={setPastTradesPage}
                  />
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Copied Traders
                  </CardTitle>
                  <CardDescription>
                    Traders successfully copied so far, sorted by copied trades
                    in decreasing order. Click any row for a full trade breakup.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <div className="overflow-x-auto rounded-[24px] border border-slate-200 bg-white shadow-sm">
                    <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                      <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                        <tr>
                          <th className="px-4 py-3">Trader Name</th>
                          <th className="px-4 py-3">Net worth</th>
                          <th className="px-4 py-3">Copied Trades</th>
                          <th className="px-4 py-3">Trades Won</th>
                          <th className="px-4 py-3">Total Winnings</th>
                          <th className="px-4 py-3">Trades Lost</th>
                          <th className="px-4 py-3">Total Losses</th>
                          <th className="px-4 py-3">Total PnL</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {copiedTraderAnalysisRows.length === 0 ? (
                          <tr>
                            <td
                              className="px-4 py-6 text-sm text-slate-500"
                              colSpan={8}
                            >
                              No copied trader analysis is available yet.
                            </td>
                          </tr>
                        ) : (
                          visibleCopiedTraderAnalysisRows.map((trader) => (
                            <tr
                              key={trader.key}
                              className="cursor-pointer align-top transition hover:bg-slate-50"
                              onClick={() => setSelectedAnalyzedTrader(trader)}
                            >
                              <td className="px-4 py-3 font-medium text-sky-700 underline underline-offset-2">
                                {trader.traderName}
                              </td>
                              <td className="px-4 py-3 font-semibold text-slate-700">
                                <div
                                  className="flex min-w-56 flex-col gap-2"
                                  onClick={(event) => event.stopPropagation()}
                                >
                                  {(() => {
                                    const manualDraftKey =
                                      trader.accountId ?? trader.key;
                                    const rawManualDraft =
                                      manualNetWorthDrafts[manualDraftKey];
                                    const manualDraftNetWorth =
                                      rawManualDraft === undefined ||
                                      rawManualDraft.trim() === ""
                                        ? Number.NaN
                                        : Number.parseFloat(rawManualDraft);
                                    const displayedNetWorth = Number.isFinite(
                                      manualDraftNetWorth,
                                    )
                                      ? manualDraftNetWorth
                                      : trader.netWorth;
                                    const matchingNetWorthAccount = state
                                      ? findTrackedAccountForCopiedTrader(
                                          trader,
                                          state.tracked_accounts,
                                        )
                                      : undefined;
                                    const hasPersistedNetWorth =
                                      isPersistedNetWorthValue(
                                        matchingNetWorthAccount,
                                        displayedNetWorth,
                                      );
                                    const manualBusyKey = `net-worth-${manualDraftKey}`;
                                    return (
                                      <>
                                        <span className="inline-flex items-center gap-1.5 font-semibold text-slate-700">
                                          <span>
                                            {displayedNetWorth > 0
                                              ? formatMoney(displayedNetWorth)
                                              : "—"}
                                          </span>
                                          {hasPersistedNetWorth ? (
                                            <Check
                                              className="size-4 text-emerald-500"
                                              aria-label="Net worth saved in memory"
                                            />
                                          ) : null}
                                        </span>
                                      <div className="flex items-center gap-2">
                                        <input
                                          type="number"
                                          min="0"
                                          step="0.01"
                                          className="w-28 rounded-full border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 shadow-sm focus:border-sky-400 focus:outline-none focus:ring-2 focus:ring-sky-100"
                                          aria-label={`Manual net worth for ${trader.traderName}`}
                                          placeholder="Net worth"
                                          value={
                                            manualNetWorthDrafts[
                                              manualDraftKey
                                            ] ??
                                            (trader.netWorth > 0
                                              ? String(trader.netWorth)
                                              : "")
                                          }
                                          disabled={
                                            busyAccountId === manualBusyKey
                                          }
                                          onChange={(event) =>
                                            setManualNetWorthDrafts(
                                              (current) => ({
                                                ...current,
                                                [manualDraftKey]:
                                                  event.target.value,
                                              }),
                                            )
                                          }
                                        />
                                        <Button
                                          type="button"
                                          variant="outline"
                                          size="sm"
                                          className="h-7 rounded-full px-3 text-[11px]"
                                          disabled={
                                            busyAccountId === manualBusyKey
                                          }
                                          onClick={() =>
                                            void saveManualNetWorth(trader)
                                          }
                                        >
                                          {busyAccountId === manualBusyKey ? (
                                            <Loader2 className="mr-1 size-3 animate-spin" />
                                          ) : null}
                                          Save
                                        </Button>
                                      </div>
                                      </>
                                    );
                                  })()}
                                </div>
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {trader.copiedTrades}
                              </td>
                              <td className="px-4 py-3 text-emerald-700">
                                {trader.tradesWon}
                              </td>
                              <td className="px-4 py-3 font-semibold text-emerald-700">
                                {formatMoney(trader.totalWinnings)}
                              </td>
                              <td className="px-4 py-3 text-rose-700">
                                {trader.tradesLost}
                              </td>
                              <td className="px-4 py-3 font-semibold text-rose-700">
                                {formatMoney(trader.totalLosses)}
                              </td>
                              <td
                                className={`px-4 py-3 font-semibold ${trader.totalPnl >= 0 ? "text-emerald-700" : "text-rose-700"}`}
                              >
                                {formatMoney(trader.totalPnl)}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </SortableDataTable>
                    <PaginationRowsControl
                      total={copiedTraderAnalysisRows.length}
                      page={safeCopiedTraderAnalysisPage}
                      pageSize={COPIED_TRADERS_ANALYSIS_PAGE_SIZE}
                      onPageChange={setCopiedTraderAnalysisPage}
                    />
                  </div>
                </CardContent>
              </Card>
            </>
          ) : (
            <>
              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Bot Status
                  </CardTitle>
                  <CardDescription>
                    Current runtime and Direct Polymarket polling state for the
                    real-money copy bot.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <MetricGrid
                    items={botStatusItems}
                    columns="md:grid-cols-2 xl:grid-cols-5"
                  />
                </CardContent>
              </Card>
              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Live Trading Control
                  </CardTitle>
                  <CardDescription>
                    Sandbox execution is disabled. Real Polymarket orders route
                    through Direct Polymarket after live guards pass.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4 pt-4">
                  <MetricGrid
                    items={liveControlItems}
                    columns="md:grid-cols-2 xl:grid-cols-4"
                  />

                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      className="rounded-full border-slate-300"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("toggle-live", () =>
                          state.live.unlocked
                            ? apiService.polymarketDirectLiveLock()
                            : apiService.polymarketDirectLiveUnlock(),
                        )
                      }
                    >
                      {state.live.unlocked ? "Lock live" : "Unlock live"}
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="rounded-full border-slate-300"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("doctor", () =>
                          apiService.polymarketDirectLiveDoctor(),
                        )
                      }
                    >
                      {pendingAction === "doctor" ? (
                        <Loader2
                          className="mr-2 size-3.5 animate-spin"
                          aria-hidden="true"
                        />
                      ) : null}
                      {pendingAction === "doctor"
                        ? "Refreshing doctor…"
                        : "Refresh doctor"}
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="rounded-full border-slate-300"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("balance", () =>
                          apiService.polymarketDirectLiveBalanceRefresh(),
                        )
                      }
                    >
                      Refresh balance
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="rounded-full border-emerald-300 text-emerald-700 hover:bg-emerald-50"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("redeem", () =>
                          apiService.polymarketDirectLiveRedeem(),
                        )
                      }
                    >
                      Redeem resolved
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      className="rounded-full"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("emergency-stop", () =>
                          apiService.polymarketDirectLiveEmergencyStop(),
                        )
                      }
                    >
                      Emergency stop
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="rounded-full border-slate-300"
                      disabled={pendingAction !== null}
                      onClick={() =>
                        runAction("emergency-reset", () =>
                          apiService.polymarketDirectLiveResetEmergencyStop(),
                        )
                      }
                    >
                      Reset emergency stop
                    </Button>
                  </div>

                  <div className="rounded-[20px] border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">
                    {pendingAction ? (
                      <div className="flex flex-col gap-1">
                        <div className="flex items-center gap-2 font-semibold text-slate-950">
                          <Loader2
                            className="size-4 animate-spin text-sky-600"
                            aria-hidden="true"
                          />
                          Processing {pendingActionLabel}…
                        </div>
                        <p>{pendingActionDetail}</p>
                        <p className="text-xs text-slate-500">
                          Controls are temporarily disabled to prevent duplicate
                          live-trading actions. They will re-enable when the
                          backend responds.
                        </p>
                      </div>
                    ) : autoDoctorRefreshing ? (
                      <div className="flex items-center gap-2 font-semibold text-slate-950">
                        <Loader2
                          className="size-4 animate-spin text-sky-600"
                          aria-hidden="true"
                        />
                        Auto-refreshing Direct Polymarket doctor after
                        not-configured status…
                      </div>
                    ) : (
                      <p>
                        No control action is running. If you just completed
                        Direct Polymarket login, the page now automatically
                        retries the doctor check; you can also click Refresh
                        Doctor manually.
                      </p>
                    )}
                  </div>
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Trader Discovery Logic
                  </CardTitle>
                  <CardDescription>
                    Detection can be broad, but proposal creation is selective.
                    Tracked does not mean a trade will be copied.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4 pt-4">
                  <MetricGrid
                    items={discoveryItems}
                    columns="md:grid-cols-2 xl:grid-cols-4"
                  />
                  <div className="rounded-[20px] border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
                    New proposals appear only after a live-read trade is
                    detected after startup baseline. If manual wallets are
                    configured, they are preferred over auto-discovered traders.
                  </div>
                  {manualInvalid.length > 0 ? (
                    <div className="rounded-[20px] border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
                      Invalid manual wallet entries were ignored:{" "}
                      {manualInvalid.join(", ")}
                    </div>
                  ) : null}
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Live Source Status
                  </CardTitle>
                  <CardDescription>
                    Poll-level diagnostics for the live-read source, baseline
                    tracking, and proposal-control filters.
                  </CardDescription>
                </CardHeader>
                <CardContent className="pt-4">
                  <MetricGrid
                    items={liveSourceItems}
                    columns="md:grid-cols-2 xl:grid-cols-4"
                  />
                </CardContent>
              </Card>

              <Card className="border border-slate-200 bg-white py-6">
                <CardHeader className="pb-0">
                  <CardTitle className="text-base tracking-[0.18em] text-slate-950">
                    Manual Tracked Wallets
                  </CardTitle>
                  <CardDescription>
                    Add, delete, enable, and tune manual Polymarket accounts.
                    Environment-configured `MANUAL_TRACKED_WALLETS` entries
                    remain tracked even if not discovered by the active-trader
                    scan.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-6 pt-4">
                  <TrackedAccountsTable
                    accounts={state.tracked_accounts}
                    drafts={accountDrafts}
                    newDraft={newAccountDraft}
                    busyId={busyAccountId}
                    onDraftChange={(id, draft) =>
                      setAccountDrafts((current) => ({
                        ...current,
                        [id]: draft,
                      }))
                    }
                    onNewDraftChange={setNewAccountDraft}
                    onAdd={() => void addTrackedAccount()}
                    onSave={(accountId) => void saveTrackedAccount(accountId)}
                    onDelete={(accountId) =>
                      void deleteTrackedAccount(accountId)
                    }
                  />
                  <div>
                    <div className="mb-3 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                      Environment wallets
                    </div>
                    <ManualWalletsTable
                      wallets={state.live.source_status.manual_tracked_wallets}
                    />
                  </div>
                </CardContent>
              </Card>
            </>
          )}

          {selectedFailedCopiedEvent ? (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4"
              role="dialog"
              aria-modal="true"
              onClick={() => setSelectedFailedCopiedEvent(null)}
            >
              <div
                className="relative w-full max-w-3xl rounded-[28px] bg-white p-6 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                <button
                  type="button"
                  className="absolute right-4 top-4 rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-slate-400"
                  aria-label="Close failure details popup"
                  onClick={() => setSelectedFailedCopiedEvent(null)}
                >
                  <X className="size-5" />
                </button>
                <div className="pr-12">
                  <h2 className="text-lg font-semibold text-slate-950">
                    Failed copy details
                  </h2>
                  <p className="mt-1 text-sm text-slate-500">
                    {selectedFailedCopiedEvent.marketTitle}
                  </p>
                </div>
                <div className="mt-5 space-y-3">
                  {getCopiedEventFailureTrades(selectedFailedCopiedEvent).map(
                    (trade) => (
                      <div
                        key={trade.id}
                        className="rounded-[20px] border border-rose-100 bg-rose-50/60 p-4"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                          <span className="font-semibold text-slate-950">
                            {getTraderDisplayName(trade)}
                          </span>
                          <span className="text-xs font-medium uppercase tracking-[0.14em] text-slate-500">
                            {formatTs(
                              trade.executed_at ||
                                trade.updated_at ||
                                trade.proposed_at,
                            )}
                          </span>
                        </div>
                        <div className="mt-3 text-sm font-medium text-rose-800">
                          {getTradeStatusReason(trade)}
                        </div>
                        <dl className="mt-3 grid gap-2 text-xs text-slate-600 sm:grid-cols-3">
                          <div>
                            <dt className="font-semibold uppercase tracking-[0.12em] text-slate-400">
                              Outcome
                            </dt>
                            <dd>{trade.outcome}</dd>
                          </div>
                          <div>
                            <dt className="font-semibold uppercase tracking-[0.12em] text-slate-400">
                              Side
                            </dt>
                            <dd>{trade.side}</dd>
                          </div>
                          <div>
                            <dt className="font-semibold uppercase tracking-[0.12em] text-slate-400">
                              Amount
                            </dt>
                            <dd>{formatMoney(trade.amount)}</dd>
                          </div>
                        </dl>
                      </div>
                    ),
                  )}
                </div>
              </div>
            </div>
          ) : null}
          {selectedCopiedEvent ? (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4"
              role="dialog"
              aria-modal="true"
              onClick={() => setSelectedCopiedEvent(null)}
            >
              <div
                className="relative w-full max-w-6xl rounded-[28px] bg-white p-6 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                <button
                  type="button"
                  className="absolute right-4 top-4 rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-slate-400"
                  aria-label="Close copied traders popup"
                  onClick={() => setSelectedCopiedEvent(null)}
                >
                  <X className="size-5" />
                </button>
                <div className="flex items-start justify-between gap-4 pr-12">
                  <div>
                    <h2 className="text-lg font-semibold text-slate-950">
                      Copied traders
                    </h2>
                    <p className="mt-1 text-sm text-slate-500">
                      {selectedCopiedEvent.marketTitle}
                    </p>
                  </div>
                </div>
                <div className="mt-5 overflow-x-auto rounded-[20px] border border-slate-200">
                  <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                    <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                      <tr>
                        <th className="px-4 py-3">Trader</th>
                        <th className="px-4 py-3">Timestamp</th>
                        <th className="px-4 py-3">Amount</th>
                        <th className="px-4 py-3">Trader invested</th>
                        <th className="px-4 py-3">Positions Value</th>
                        <th className="px-4 py-3">Net worth</th>
                        <th className="px-4 py-3">% of net worth</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {selectedCopiedEvent.traders
                        .filter(
                          (trade) =>
                            (trade.trader_invested_usd || 0) >=
                            state.config.trader_invested_threshold_usd,
                        )
                        .map((trade) => {
                          const traderInvested = trade.trader_invested_usd || 0;
                          const traderAccount = getTrackedAccountForTrade(
                            trade,
                            state.tracked_accounts,
                          );
                          const copiedTrader = getCopiedTraderAnalysisForTrade(
                            trade,
                            copiedTraderAnalysisRows,
                          );
                          const netWorth = getTradeNetWorth(
                            trade,
                            traderAccount,
                            copiedTrader,
                          );
                          const positionsValue =
                            traderAccount?.positions_value_usd ??
                            copiedTrader?.positionsValueUsd;
                          const positionsValueMissingReason =
                            getPositionsValueMissingReason(
                              traderAccount,
                              copiedTrader,
                            );
                          const missingReason = getNetWorthMissingReason(
                            trade,
                            traderAccount,
                            copiedTrader,
                          );
                          const netWorthPercent =
                            netWorth > 0
                              ? (traderInvested / netWorth) * 100
                              : null;
                          const activityUrl = getTraderActivityUrl(trade);
                          return (
                            <tr key={trade.id}>
                              <td className="px-4 py-3 font-medium text-slate-950">
                                {activityUrl ? (
                                  <a
                                    className="text-sky-700 underline underline-offset-2 hover:text-sky-900"
                                    href={activityUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                  >
                                    {getTraderDisplayName(trade)}
                                  </a>
                                ) : (
                                  getTraderDisplayName(trade)
                                )}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatTs(
                                  trade.executed_at ||
                                    trade.updated_at ||
                                    trade.proposed_at,
                                )}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(trade.amount)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {formatMoney(traderInvested)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {positionsValue == null
                                  ? positionsValueMissingReason
                                  : formatCompactMoney(positionsValue)}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {netWorth > 0
                                  ? formatMoney(netWorth)
                                  : missingReason}
                              </td>
                              <td className="px-4 py-3 text-slate-700">
                                {netWorthPercent === null
                                  ? missingReason
                                  : formatPercent(netWorthPercent)}
                              </td>
                            </tr>
                          );
                        })}
                    </tbody>
                  </SortableDataTable>
                </div>
              </div>
            </div>
          ) : null}
          {selectedAnalyzedTrader ? (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4"
              role="dialog"
              aria-modal="true"
              onClick={() => setSelectedAnalyzedTrader(null)}
            >
              <div
                className="relative max-h-[85vh] w-full max-w-6xl overflow-y-auto rounded-[28px] bg-white p-6 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                <button
                  type="button"
                  className="absolute right-4 top-4 rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-slate-400"
                  aria-label="Close copied trader analysis popup"
                  onClick={() => setSelectedAnalyzedTrader(null)}
                >
                  <X className="size-5" />
                </button>
                <div className="flex flex-col gap-4 pr-12">
                  <div>
                    <h2 className="text-lg font-semibold text-slate-950">
                      {selectedAnalyzedTrader.traderName} trade breakup
                    </h2>
                    <p className="mt-1 text-sm text-slate-500">
                      {selectedAnalyzedTrader.copiedTrades} copied trades ·{" "}
                      {selectedAnalyzedTrader.tradesWon} won ·{" "}
                      {selectedAnalyzedTrader.tradesLost} lost · Total PnL{" "}
                      {formatMoney(selectedAnalyzedTrader.totalPnl)}
                    </p>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
                        Total Winnings
                      </div>
                      <div className="mt-2 text-lg font-semibold text-emerald-700">
                        {formatMoney(selectedAnalyzedTrader.totalWinnings)}
                      </div>
                    </div>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
                        Total Losses
                      </div>
                      <div className="mt-2 text-lg font-semibold text-rose-700">
                        {formatMoney(selectedAnalyzedTrader.totalLosses)}
                      </div>
                    </div>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
                        Trades Won
                      </div>
                      <div className="mt-2 text-lg font-semibold text-slate-950">
                        {selectedAnalyzedTrader.tradesWon}
                      </div>
                    </div>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
                        Trades Lost
                      </div>
                      <div className="mt-2 text-lg font-semibold text-slate-950">
                        {selectedAnalyzedTrader.tradesLost}
                      </div>
                    </div>
                  </div>
                </div>
                <div className="mt-5 overflow-x-auto rounded-[20px] border border-slate-200">
                  <SortableDataTable className="min-w-full divide-y divide-slate-200 text-left text-sm">
                    <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                      <tr>
                        <th className="px-4 py-3">Timestamp</th>
                        <th className="px-4 py-3">Event</th>
                        <th className="px-4 py-3">Outcome</th>
                        <th className="px-4 py-3">Side</th>
                        <th className="px-4 py-3">Amount</th>
                        <th className="px-4 py-3">Shares</th>
                        <th className="px-4 py-3">Price</th>
                        <th className="px-4 py-3">PnL</th>
                        <th className="px-4 py-3">Reason</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {selectedAnalyzedTrader.trades.map((trade) => (
                        <tr key={trade.id} className="align-top">
                          <td className="px-4 py-3 text-slate-700">
                            {formatTs(trade.timestamp)}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            <div className="font-medium text-slate-950">
                              {trade.marketTitle}
                            </div>
                            <div className="mt-1 text-xs text-slate-500">
                              {trade.marketId}
                            </div>
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {trade.outcome}
                          </td>
                          <td className="px-4 py-3 font-semibold text-slate-800">
                            {trade.side}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {formatMoney(trade.amount)}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {trade.shares.toFixed(4)}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {formatMoney(trade.price, 4)}
                          </td>
                          <td
                            className={`px-4 py-3 font-semibold ${
                              trade.pnl >= 0
                                ? "text-emerald-600"
                                : "text-rose-600"
                            }`}
                          >
                            {formatMoney(trade.pnl)}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {trade.reason}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </SortableDataTable>
                </div>
              </div>
            </div>
          ) : null}
          {skippedBreakupOpen ? (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4"
              role="dialog"
              aria-modal="true"
              aria-labelledby="skipped-breakup-title"
              onClick={() => setSkippedBreakupOpen(false)}
            >
              <div
                className="relative w-full max-w-xl rounded-[28px] bg-white p-6 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                <button
                  type="button"
                  className="absolute right-4 top-4 rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-slate-400"
                  aria-label="Close skipped detail breakup popup"
                  onClick={() => setSkippedBreakupOpen(false)}
                >
                  <X className="size-5" />
                </button>
                <div className="pr-12">
                  <h2
                    id="skipped-breakup-title"
                    className="text-lg font-semibold text-slate-950"
                  >
                    Skipped detail breakup
                  </h2>
                  <p className="mt-1 text-sm text-slate-500">
                    Last poll skipped {skippedBreakup.total} source trades
                    across filter, limit, duplicate, and uncategorized buckets.
                  </p>
                </div>
                <div className="mt-5 grid gap-3 sm:grid-cols-2">
                  {[
                    {
                      label: "Skipped By Filters",
                      value: skippedBreakup.filters,
                    },
                    {
                      label: "Skipped By Limits",
                      value: skippedBreakup.limits,
                    },
                    {
                      label: "Skipped Duplicates",
                      value: skippedBreakup.duplicates,
                    },
                    { label: "Others", value: skippedBreakup.others },
                  ].map((item) => (
                    <div
                      key={item.label}
                      className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3"
                    >
                      <div className="text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                        {item.label}
                      </div>
                      <div className="mt-2 text-2xl font-semibold tabular-nums text-slate-950">
                        {item.value}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-5 rounded-2xl border border-sky-100 bg-sky-50 px-4 py-3 text-sm text-sky-900">
                  Others captures any skipped source trades implied by the last
                  poll total that are not classified as filter, limit, or
                  duplicate skips.
                </div>
              </div>
            </div>
          ) : null}
          {pendingAction ? (
            <div className="flex flex-col gap-1 text-xs text-slate-500">
              <div className="flex items-center gap-2 uppercase tracking-[0.18em]">
                <Loader2 className="size-3.5 animate-spin" />
                Processing {pendingActionLabel}
              </div>
              {pendingActionDetail ? (
                <div className="pl-5 normal-case tracking-normal">
                  {pendingActionDetail}
                </div>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
