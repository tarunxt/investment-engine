"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { acquireZerodhaLogin } from "@/lib/zerodhaLoginArbitration";
import { apiService, APIError } from "@/services/api";
import type { IndMoneyUsPortfolioSnapshotCreateRequest } from "@/types/api";
import dynamic from "next/dynamic";

const IndMoneySnapshotDialog = dynamic(() => import("./IndMoneySnapshotDialog").then(module => module.IndMoneySnapshotDialog));

type Step = "idle" | "kite" | "login" | "connecting" | "indmoney" | "saving" | "reload";

export function RefreshBoard({ india, us, disabled, reload }: {
  india: boolean; us: boolean; disabled: boolean; reload: () => Promise<void>;
}) {
  const [step, setStep] = useState<Step>("idle");
  const [message, setMessage] = useState("");
  const [importError, setImportError] = useState("");
  const active = useRef(false);
  const pending = useRef(false);
  const stopLogin = useRef<(() => void) | null>(null);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; stopLogin.current?.(); };
  }, []);
  const loadSnapshot = useCallback(() => apiService.indmoneyUsPortfolioOverview(), []);

  async function finish(result: string) {
    if (!active.current) return;
    setStep("reload");
    setMessage("Updating dashboard figures…");
    try {
      await reload();
      if (active.current) setMessage(result);
    } catch {
      if (active.current) setMessage("Could not reload dashboard figures. Refresh Board to retry.");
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
      const before = (await apiService.zerodhaPortfolioOverview()).latest?.captured_at;
      if (!active.current) return;
      await apiService.zerodhaSyncPortfolio();
      for (let attempt = 0; attempt < 30; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        if (!active.current) return;
        const latest = (await apiService.zerodhaPortfolioOverview()).latest?.captured_at;
        if (!active.current) return;
        if (latest && (!before || Date.parse(latest) > Date.parse(before))) {
          afterKite();
          return;
        }
      }
      throw new Error("Kite accepted the sync. A newer snapshot has not arrived yet.");
    } catch (error) {
      if (!active.current) return;
      if (error instanceof APIError && error.status === 401) {
        setStep("login");
        setMessage("Kite sign-in is required to capture your portfolio.");
      } else {
        pending.current = false;
        setStep("idle");
        setMessage(error instanceof Error ? error.message : "Kite sync failed. Refresh Board to retry.");
      }
    }
  }
  async function reconnect() {
    const release = acquireZerodhaLogin();
    if (!release) { setMessage("Complete the other Kite sign-in, then retry."); return; }
    const popup = window.open("about:blank", "_blank", "popup,width=560,height=760");
    if (!popup) { release(); setMessage("Allow pop-ups for Cred-X, then reconnect Kite."); return; }
    setStep("connecting");
    setMessage("Complete sign-in in the Kite window.");
    const cleanup = () => {
      window.removeEventListener("message", receive);
      window.clearInterval(timer);
      stopLogin.current = null;
      release();
      popup.close();
    };
    function retry(reason: string) {
      cleanup();
      if (active.current) { setStep("login"); setMessage(reason); }
    }
    function receive(event: MessageEvent) {
      if (event.origin !== window.location.origin || event.source !== popup) return;
      if (event.data?.type === "zerodha_connected") {
        cleanup();
        if (active.current) void syncKite();
      } else if (event.data?.type === "zerodha_error") {
        retry("Kite sign-in failed. Reconnect to retry.");
      }
    }
    window.addEventListener("message", receive);
    const timer = window.setInterval(() => { if (popup.closed) retry("Kite sign-in closed. Reconnect to retry."); }, 500);
    stopLogin.current = cleanup;
    try {
      const login = await apiService.zerodhaLoginUrl();
      if (stopLogin.current !== cleanup) return;
      if (!login.configured || !login.login_url) throw new Error("Kite connection is not configured.");
      popup.location.replace(login.login_url);
    } catch (error) {
      if (stopLogin.current === cleanup) retry(error instanceof Error ? error.message : "Could not open Kite.");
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
  const busy = step !== "idle" && step !== "login";
  return <div className="ml-auto text-right">
    <Button type="button" disabled={disabled || busy}
      className="bg-[#21665e] text-white hover:bg-[#194e49]"
      onClick={() => {
        if (step === "login") { void reconnect(); return; }
        if (pending.current) return;
        pending.current = true;
        if (india) void syncKite(); else afterKite();
      }}>
      <RefreshCw className={busy ? "size-4 animate-spin" : "size-4"} />
      {step === "login" ? "Reconnect Kite" : "Refresh Board"}
    </Button>
    {message && <p role="status" className="mt-1 text-xs text-slate-600">{message}</p>}
    <div className="text-left">
      {(step === "indmoney" || step === "saving") && <IndMoneySnapshotDialog open saving={step === "saving"}
        error={importError} loadSnapshot={loadSnapshot} context="dashboard"
        onClose={() => { if (!saving.current) void finish("INDmoney import skipped. Dashboard reloaded with saved balances."); }}
        onContinue={(mode, payload) => void submit(mode, payload)} />}
    </div>
  </div>;
}
