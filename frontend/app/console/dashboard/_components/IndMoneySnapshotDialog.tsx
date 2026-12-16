"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { AlertCircle, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { workbookBase64 } from "@/components/BasketBuyHistory";
import { pasteIndmoneyWithDirections } from "@/lib/indmoneyPaste";
import { cn } from "@/lib/utils";
import { formatApiTimestamp } from "@/lib/datetime";
import { readIndmoneySnapshotSource, sameIndmoneySnapshotSource, type ReadIndmoneySnapshot } from "@/lib/indmoneySnapshotSource";
import type { IndMoneyUsPortfolioSnapshotCreateRequest, IndMoneyUsPortfolioSnapshotDetail } from "@/types/api";
import { IndMoneySessionDate, type ReadIndMoneySession } from "../../indmoney-us/_components/IndMoneySessionDate";

type IndMoneySyncMode = "paste" | "reuse";
const formatTimestamp = (value: string) => formatApiTimestamp(value, { emptyValue: "Not available", locale: "en-IN", timeZone: "Asia/Kolkata", timeZoneName: "short" });

type SnapshotDialogProps = {
  context?: "dashboard" | "rebalance";
  open: boolean;
  saving: boolean;
  error: string | null;
  loadSnapshot: ReadIndmoneySnapshot;
  loadSessionSuggestion?: ReadIndMoneySession;
  onClose: () => void;
  onContinue: (
    mode: IndMoneySyncMode,
    payload?: IndMoneyUsPortfolioSnapshotCreateRequest,
    savedSnapshot?: IndMoneyUsPortfolioSnapshotDetail,
  ) => void;
};

export function IndMoneySnapshotDialog(props: SnapshotDialogProps) {
  return props.open ? <SnapshotDialogContent {...props} /> : null;
}

function SnapshotDialogContent({
  open,
  context,
  saving,
  error,
  loadSnapshot,
  loadSessionSuggestion,
  onClose,
  onContinue,
}: SnapshotDialogProps) {
  const titleId = useId();
  const closeRef = useRef(onClose);
  useEffect(() => { closeRef.current = onClose; }, [onClose]);
  useEffect(() => {
    const trigger = document.activeElement;
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); closeRef.current(); } };
    window.addEventListener("keydown", closeOnEscape);
    return () => { window.removeEventListener("keydown", closeOnEscape); if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus(); };
  }, []);
  const [mode, setMode] = useState<IndMoneySyncMode>("paste");
  const [rawText, setRawText] = useState("");
  const [sessionDate, setSessionDate] = useState("");
  const [tradeCsv, setTradeCsv] = useState("");
  const [tradeReport, setTradeReport] = useState<File | null>(null);
  const tradeFileRef = useRef<HTMLInputElement | null>(null);
  const pasteInputRef = useRef<HTMLTextAreaElement | null>(null);

  const [source, setSource] = useState<IndMoneyUsPortfolioSnapshotDetail | null>(null);
  const [sourceLoading, setSourceLoading] = useState(true);
  const [sourceError, setSourceError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const lifecycle = useRef({ active: true });

  useEffect(() => {
    if (!open) return;
    const current = { active: true };
    lifecycle.current = current;
    void readIndmoneySnapshotSource(loadSnapshot).then((snapshot) => {
      if (current.active) setSource(snapshot);
    }).catch((cause: unknown) => {
      if (current.active) setSourceError(cause instanceof Error ? cause.message : "Unable to load saved snapshot.");
    }).finally(() => {
      if (current.active) setSourceLoading(false);
    });
    return () => { current.active = false; };
  }, [open, loadSnapshot]);

  const handleContinue = useCallback(async () => {
    if (saving || verifying) return;
    if (mode === "paste") {
      if (!rawText.trim()) return;
      setVerifying(true);
      setSourceError(null);
      try {
        if (tradeReport && tradeReport.size > 2_000_000) throw new Error("Choose a broker trades report under 2 MB");
        if (tradeReport && tradeCsv.trim()) throw new Error("Choose either the file or pasted trade CSV");
        const trade_history = tradeReport
          ? tradeReport.name.toLowerCase().endsWith(".xlsx")
            ? {xlsx: await workbookBase64(tradeReport)} : {csv: await tradeReport.text()}
          : tradeCsv.trim() ? {csv: tradeCsv.trim()} : undefined;
        onContinue(mode, {
          raw_text: rawText.trim(),
          captured_at: new Date().toISOString(),
          ...(sessionDate && { market_session_date: sessionDate }),
          ...(trade_history && {trade_history}),
        });
      } catch (cause) {
        setSourceError(cause instanceof Error ? cause.message : "Unable to read trades report");
      } finally { setVerifying(false); }
      return;
    }
    if (!source || sourceLoading) return;
    const current = lifecycle.current;
    setVerifying(true);
    setSourceError(null);
    try {
      const latest = await readIndmoneySnapshotSource(loadSnapshot);
      if (!current.active) return;
      if (!sameIndmoneySnapshotSource(source, latest)) {
        setSource(latest);
        setSourceError("The saved snapshot changed. Review the updated source and continue again to use it.");
        return;
      }
      onContinue("reuse", undefined, latest);
    } catch (cause: unknown) {
      if (!current.active) return;
      setSource(null);
      setSourceError(cause instanceof Error ? cause.message : "Unable to verify saved snapshot.");
    } finally {
      if (current.active) setVerifying(false);
    }
  }, [mode, onContinue, rawText, sessionDate, tradeCsv, tradeReport, source, sourceLoading, loadSnapshot, saving, verifying]);

  useEffect(() => {
    if (!open) return;

    window.requestAnimationFrame(() => {
      const pasteInput = pasteInputRef.current;
      pasteInput?.focus();
      pasteInput?.select();
    });
  }, [open]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} className="max-h-[calc(100dvh-2rem)] w-full max-w-2xl overflow-y-auto rounded-3xl bg-white p-5 shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 id={titleId} className="text-lg font-semibold text-slate-950">
              Sync INDmoney US Portfolio
            </h3>
            <p className="mt-1 text-sm text-slate-500">
              Continue with the last saved snapshot or paste the latest INDmoney
              screen {context === "dashboard" ? "to refresh dashboard figures." : "before the rebalance workflow runs."}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close snapshot review"
            className="rounded-full p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="mt-5 grid gap-3 sm:grid-cols-2">
          <label
            className={cn(
              "rounded-2xl border p-4 text-sm font-semibold",
              mode === "paste"
                ? "border-blue-200 bg-blue-50 text-blue-900"
                : "border-slate-200 text-slate-800",
            )}
          >
            <input
              className="mr-2"
              type="radio"
              disabled={verifying || saving}
              checked={mode === "paste"}
              onChange={() => setMode("paste")}
            />
            Paste latest INDmoney snapshot
          </label>
          <label
            className={cn(
              "rounded-2xl border p-4 text-sm font-semibold",
              mode === "reuse"
                ? "border-blue-200 bg-blue-50 text-blue-900"
                : "border-slate-200 text-slate-800",
            )}
          >
            <span className="flex items-start gap-2">
              <input
                className="mt-0.5"
                type="radio"
                disabled={verifying || saving || sourceLoading || !source}
                checked={mode === "reuse"}
                onChange={() => setMode("reuse")}
              />
              <span>
                Continue with latest snapshot
                <span className="mt-1 block text-xs font-medium text-slate-500">
                  {sourceLoading ? "Loading saved snapshot…" : source
                    ? `Snapshot #${source.id} · Captured: ${formatTimestamp(source.captured_at)}`
                    : "Saved snapshot unavailable"}
                  <span className="mt-1 block">The saved source is checked again when you continue. If it changes, review the updated snapshot before proceeding.</span>
                </span>
              </span>
            </span>
          </label>
        </div>

        {mode === "paste" ? (
          <div className="mt-4 space-y-3">
            <IndMoneySessionDate value={sessionDate} onChange={setSessionDate} disabled={saving} loadSuggestion={loadSessionSuggestion} />
            <textarea
              aria-label="Paste INDmoney data"
              ref={pasteInputRef}
              value={rawText}
              onPaste={event => pasteIndmoneyWithDirections(event, setRawText)}
              onChange={(event) => setRawText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.shiftKey || !rawText.trim() || saving) return;
                event.preventDefault();
                handleContinue();
              }}
              placeholder="Paste the copied INDmoney portfolio screen here..."
              className="min-h-64 w-full resize-y rounded-2xl border border-blue-200 bg-white p-3 text-sm outline-none focus:border-blue-400"
            />
            <details className="rounded-xl border border-amber-200 bg-amber-50 p-3" open>
              <summary className="cursor-pointer text-sm font-semibold">Verified execution history</summary>
              <p className="mt-2 text-xs text-slate-700">Include the latest INDmoney trade report when orders have executed. Holdings alone cannot establish purchase details. The report is imported atomically with this snapshot; missing ledger coverage is flagged even when omitted.</p>
              <input className="mt-2 block text-xs" aria-label="INDmoney execution report" ref={tradeFileRef} type="file" accept=".csv,.xlsx" disabled={saving || verifying}
                onChange={event => setTradeReport(event.currentTarget.files?.[0] ?? null)} />
              {tradeReport && <button type="button" onClick={() => { setTradeReport(null); if (tradeFileRef.current) tradeFileRef.current.value = ""; }} className="ml-2 text-xs underline">Clear file</button>}
              <textarea className="mt-2 w-full rounded border bg-white p-2 font-mono text-xs" rows={3} aria-label="INDmoney execution CSV" placeholder="Or paste verified symbol,trade_date,executed_at,side,quantity,price CSV"
                value={tradeCsv} onChange={event => setTradeCsv(event.target.value)} disabled={saving || verifying} />
            </details>
          </div>
        ) : null}

        {sourceError ? <p role="alert" className="mt-3 text-sm text-amber-800">{sourceError}</p> : null}

        {error ? (
          <div className="mt-4 flex items-start gap-2 rounded-2xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            <AlertCircle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
        ) : null}

        <div className="mt-5 flex justify-end gap-3">
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={saving}
          >
            Cancel
          </Button>
          <Button
            type="button"
            disabled={saving || verifying || (mode === "paste" ? !rawText.trim() : sourceLoading || !source)}
            onClick={() => { void handleContinue(); }}
            className="rounded-full bg-slate-950 px-7 font-extrabold uppercase tracking-[0.18em] text-white hover:bg-slate-800"
          >
            {saving ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
            {context === "dashboard" ? "Update dashboard" : "Continue Rebalance"}
          </Button>
        </div>
      </div>
    </div>
  );
}


