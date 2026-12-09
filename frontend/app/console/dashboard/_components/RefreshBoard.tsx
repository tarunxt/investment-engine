"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { acquireZerodhaLogin } from "@/lib/zerodhaLoginArbitration";
import { apiService, APIError } from "@/services/api";
import type { IndMoneyUsPortfolioSnapshotCreateRequest } from "@/types/api";
import dynamic from "next/dynamic";

const IndMoneySnapshotDialog = dynamic(() => import("./IndMoneySnapshotDialog").then(module => module.IndMoneySnapshotDialog));
const loadIndMoneySession = (capturedAt?: string) => apiService.indmoneyUsSessionSuggestion(capturedAt);

type Step = "idle" | "kite" | "connecting" | "indmoney" | "saving" | "reload";
const KITE_LOGIN_TIMEOUT_MS = 5 * 60 * 1000;

export function RefreshBoard({ india, us, disabled, reload, onKiteSnapshotSaved }: {
  india: boolean; us: boolean; disabled: boolean; reload: () => Promise<void>;
  onKiteSnapshotSaved: (capturedAt: string) => void;
}) {
  const [step, setStep] = useState<Step>("idle");
  const [message, setMessage] = useState("");
  const [importError, setImportError] = useState("");
  const active = useRef(false);
  const pending = useRef(false);
  const kitePopup = useRef<Window | null>(null);
  const stopLogin = useRef<(() => void) | null>(null);
  const closeKitePopup = useCallback(() => {
    kitePopup.current?.close();
    kitePopup.current = null;
  }, []);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      stopLogin.current?.();
      closeKitePopup();
    };
  }, [closeKitePopup]);
  const loadSnapshot = useCallback(() => apiService.indmoneyUsPortfolioOverview(), []);

  async function finish(result: string) {
    if (!active.current) return;
    setStep("reload");
    setMessage("Updating dashboard figures…");
    try {
      await reload();
      if (active.current) setMessage(result);
    } catch {
      if (active.current) setMessage("Could not reload dashboard figures. Select Refresh Portfolios to retry.");
    } finally {
      pending.current = false;
      if (active.current) setStep("idle");
    }
  }
  function afterKite() {
    if (!active.current) return;
    if (us) {
      setImportError("");
      setMessage(india ? "Kite snapshot saved. Choose an INDmoney snapshot." : "Choose an INDmoney snapshot.");
      setStep("indmoney");
    } else {
      void finish(india ? "Kite snapshot saved. Dashboard reloaded." : "Dashboard reloaded.");
    }
  }
  async function syncKite() {
    setStep("kite");
    setMessage("Syncing Kite holdings and cash…");
    try {
      const before = (await apiService.zerodhaStatus()).last_portfolio_sync_at;
      if (!active.current) return;
      try {
        await apiService.zerodhaSyncPortfolio();
      } catch (error) {
        if (!(error instanceof APIError && error.status === 401)) throw error;
        if (!active.current) return;
        await reconnect();
        if (!active.current) return;
        setStep("kite");
        setMessage("Kite connected. Syncing holdings and cash…");
        await apiService.zerodhaSyncPortfolio();
      }
      closeKitePopup();
      for (let attempt = 0; attempt < 30; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        if (!active.current) return;
        const latest = (await apiService.zerodhaStatus()).last_portfolio_sync_at;
        if (!active.current) return;
        if (latest && (!before || Date.parse(latest) > Date.parse(before))) {
          onKiteSnapshotSaved(latest);
          afterKite();
          return;
        }
      }
      throw new Error("Kite accepted the sync. A newer snapshot has not arrived yet.");
    } catch (error) {
      if (!active.current) return;
      pending.current = false;
      setStep("idle");
      setMessage(error instanceof Error ? error.message : "Kite sync failed. Select Refresh Portfolios to retry.");
    } finally {
      closeKitePopup();
    }
  }
  async function reconnect() {
    const popup = kitePopup.current;
    if (!popup) throw new Error("Allow pop-ups for Cred-X, then select Refresh Portfolios again.");
    if (popup.closed) throw new Error("Kite sign-in window closed. Select Refresh Portfolios to retry.");
    const release = acquireZerodhaLogin();
    if (!release) throw new Error("Complete the other Kite sign-in, then select Refresh Portfolios again.");
    setStep("connecting");
    setMessage("Complete sign-in in the Kite window.");
    try {
      const login = await apiService.zerodhaLoginUrl();
      if (!active.current) return;
      const loginUrl = login.login_url;
      if (!login.configured || !loginUrl) throw new Error("Kite connection is not configured.");
      await new Promise<void>((resolve, reject) => {
        function settle(error?: Error) {
          window.removeEventListener("message", receive);
          window.clearInterval(closedCheck);
          window.clearTimeout(timeout);
          stopLogin.current = null;
          if (error) reject(error); else resolve();
        }
        function receive(event: MessageEvent) {
          if (event.origin !== window.location.origin || event.source !== popup) return;
          if (event.data?.type === "zerodha_connected") settle();
          else if (event.data?.type === "zerodha_error") {
            settle(new Error("Kite sign-in failed. Select Refresh Portfolios to retry."));
          }
        }
        const closedCheck = window.setInterval(() => {
          if (popup.closed) settle(new Error("Kite sign-in window closed. Select Refresh Portfolios to retry."));
        }, 500);
        const timeout = window.setTimeout(() => {
          settle(new Error("Kite sign-in timed out. Select Refresh Portfolios to retry."));
        }, KITE_LOGIN_TIMEOUT_MS);
        window.addEventListener("message", receive);
        stopLogin.current = () => settle(new Error("Kite sign-in cancelled."));
        try {
          popup.location.replace(loginUrl);
        } catch {
          settle(new Error("Could not open Kite sign-in. Select Refresh Portfolios to retry."));
        }
      });
    } finally {
      release();
      closeKitePopup();
    }
  }
  const saving = useRef(false);
  async function submit(mode: "paste" | "reuse", payload?: IndMoneyUsPortfolioSnapshotCreateRequest) {
    if (saving.current) return;
    saving.current = true;
    setStep("saving");
    setImportError("");
    try {
      if (mode === "paste" && payload) await apiService.indmoneyUsCreatePortfolioSnapshot(payload);
      await finish(mode === "paste" ? "INDmoney snapshot saved. Dashboard reloaded." : "Dashboard reloaded with the saved INDmoney snapshot.");
    } catch (error) {
      if (active.current) {
        setImportError(error instanceof Error ? error.message : "INDmoney import failed.");
        setStep("indmoney");
      }
    } finally { saving.current = false; }
  }
  const busy = step !== "idle";
  return <div className="ml-auto text-right">
    <Button type="button" disabled={disabled || busy}
      className="bg-[#21665e] text-white hover:bg-[#194e49]"
      onClick={() => {
        if (pending.current) return;
        pending.current = true;
        if (!india) { afterKite(); return; }
        // Reserve the window during the click so the browser allows it after the async sync check.
        kitePopup.current = window.open("about:blank", "_blank", "popup,width=560,height=760");
        if (kitePopup.current) {
          kitePopup.current.document.title = "Kite portfolio refresh";
          kitePopup.current.document.body.textContent = "Checking your Kite session…";
        }
        void syncKite();
      }}>
      <RefreshCw className={busy ? "size-4 animate-spin" : "size-4"} />
      Refresh Portfolios
    </Button>
    {message
      ? <p role="status" className="mt-1 text-xs text-slate-600">{message}</p>
      : (india || us) && <p className="mt-1 text-xs text-slate-600">Stats update when Cred-X saves a new snapshot.</p>}
    <div className="text-left">
      {(step === "indmoney" || step === "saving") && <IndMoneySnapshotDialog open saving={step === "saving"}
        error={importError} loadSnapshot={loadSnapshot} loadSessionSuggestion={loadIndMoneySession} context="dashboard"
        onClose={() => { if (!saving.current) void finish("INDmoney import skipped. Dashboard reloaded with saved balances."); }}
        onContinue={(mode, payload) => void submit(mode, payload)} />}
    </div>
  </div>;
}
