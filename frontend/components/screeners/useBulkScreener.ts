"use client";

import { useEffect, useState } from "react";
import type { ClosingStatus } from "@/components/scorecards/bottomFishing/model";
import { bulkScreenerId, screenerApi } from "@/lib/screenerLibrary";
import type { apiService } from "@/services/api";

export type BulkClient = typeof apiService;
export type BulkMarket = "india" | "us";
export type BulkStatus = "awaiting_data" | "queued" | "running" | "completed" | "partial" | "unavailable" | "failed";
type BulkSelection = { sequence?: number; record?: number };
type BulkRow = { exchange: string; symbol: string; name: string; close?: number | null; qualified?: boolean };
export type PrivateWatchlist = {
  symbols: string[];
  max_symbols: number;
  can_run: boolean;
  ready_at?: string;
  available_symbols?: string[];
};

export type BulkHistoryItem = {
  id: number;
  status: BulkStatus;
  sequence?: number | null;
  market_as_of?: string;
  finished_at?: string;
  total?: number | null;
  unknown?: number | null;
  private?: true;
};

export type BulkResult = {
  status: BulkStatus;
  id?: number;
  market_as_of?: string;
  started_at?: string;
  finished_at?: string;
  duration_seconds?: number;
  enabled?: boolean;
  can_run?: boolean;
  error?: string | null;
  report?: ClosingStatus & { rows?: BulkRow[]; total?: number; source?: string };
  inputs?: { query?: string; latest_results?: boolean; discovery?: string; rule_version?: string; source?: string };
  private?: PrivateWatchlist;
};

export function bulkEndpoint(market: BulkMarket, action: "history" | "result" | "run" | "watchlist") {
  return `${screenerApi(market)}/${bulkScreenerId}/${action}`;
}

export function bulkBusy(status?: BulkStatus) {
  return status === "queued" || status === "running";
}

const bulkStatusLabels: Readonly<Record<string, string>> = {
  awaiting_data: "Awaiting verified data",
  queued: "Queued",
  running: "Running",
  completed: "Verified close",
  partial: "Closing evidence pending",
  unavailable: "Bulk data unavailable",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function bulkStatusLabel(status: string) {
  return bulkStatusLabels[status] ?? status;
}

export function bulkMatchCount(result?: BulkResult) {
  return result?.status === "completed" && result.report?.edition?.ready === true
    ? result.report?.total ?? result.report?.rows?.length
    : undefined;
}

export function bulkCanRun(result?: BulkResult) {
  return result?.private?.can_run ?? result?.can_run ?? false;
}

export function useBulkScreener(client: BulkClient, market: BulkMarket, { record, sequence }: BulkSelection = {}) {
  const params = new URLSearchParams();
  if (record != null) params.set("record", String(record));
  else if (sequence != null) params.set("sequence", String(sequence));
  const endpoint = bulkEndpoint(market, "result") + (params.size ? "?" + params.toString() : "");
  const [revision, setRevision] = useState(0);
  const [saved, setSaved] = useState<{ endpoint: string; result?: BulkResult; error?: string }>({ endpoint });
  const [launching, setLaunching] = useState(false);
  const [savingWatchlist, setSavingWatchlist] = useState(false);

  const result = saved.endpoint === endpoint ? saved.result : undefined;
  const error = saved.endpoint === endpoint ? saved.error : undefined;
  const refresh = () => setRevision(value => value + 1);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      try {
        const data = await client.get<BulkResult | null>(endpoint);
        if (!active) return;
        setSaved({ endpoint, result: data ?? undefined });
        if (bulkBusy(data?.status)) timer = setTimeout(read, 3000);
        else if (record == null && sequence == null && (data?.private
          ? data.private.symbols.length > 0 && data.status === "awaiting_data"
          : data?.enabled && !data.can_run)) {
          timer = setTimeout(read, 30_000);
        }
      } catch (reason) {
        if (active) setSaved(previous => ({
          endpoint, result: previous.endpoint === endpoint ? previous.result : undefined, error: String(reason),
        }));
      }
    }
    void read();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [client, endpoint, record, revision, sequence]);

  async function run(requestEvaluation = false) {
    const allowed = bulkCanRun(result) || (!result?.private && requestEvaluation && market === "india" && result?.enabled);
    if (launching || savingWatchlist || !allowed || record != null || sequence != null) return;
    setLaunching(true);
    try {
      const data = await client.post<BulkResult>(bulkEndpoint(market, "run"), {});
      setSaved({ endpoint, result: data });
      if (requestEvaluation || bulkBusy(data.status)) refresh();
      return data;
    } catch (reason) {
      setSaved({ endpoint, result, error: String(reason) });
    } finally {
      setLaunching(false);
    }
  }

  async function saveWatchlist(symbols: string[]) {
    if (!result?.private || record != null || sequence != null) {
      throw new Error("Watchlist editing is available only for your current private screen.");
    }
    setSavingWatchlist(true);
    try {
      const data = await client.put<BulkResult>(bulkEndpoint(market, "watchlist"), { symbols });
      setSaved({ endpoint, result: data });
      refresh();
    } finally {
      setSavingWatchlist(false);
    }
  }

  return { result, error, launching, refresh, run, saveWatchlist, savingWatchlist };
}
