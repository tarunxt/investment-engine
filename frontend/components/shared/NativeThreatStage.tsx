"use client";

import Link from "next/link";
import { useContext, useEffect, useState } from "react";
import { AuthContext } from "@/hooks/useAuth";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";

const labels = {
  waiting: "Awaiting Stage 2", blocked: "Blocked", queued: "Request queued", running: "Running (ChatGPT)",
  completed: "Completed", partial: "Partial", failed: "Failed", unverified: "Unverified", superseded: "Superseded",
};

export type NativeThreatReceipt = {
  status: keyof typeof labels;
  detail?: string | null;
  request_id?: string;
  sequence: number | null;
  revision_id?: number | null;
  assessed?: number;
  expected?: number;
  requested_at?: string | null;
  published_at?: string | null;
};

export function threatTime(value: string) {
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
  }).format(new Date(value)) + " IST";
}

export function NativeThreatStage({market, sequence}: {market: "india" | "us"; sequence?: number | null}) {
  const owner = useContext(AuthContext)?.user?.id;
  const scope = `${owner}:${market}:${sequence}`;
  const [state, setState] = useState<{scope: string; receipt: NativeThreatReceipt} | null>(null);

  useEffect(() => {
    if (!owner || !sequence) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      let receipt: NativeThreatReceipt;
      try {
        receipt = await apiService.get<NativeThreatReceipt>(`${URLs.dashboard.exitCoverage(market)}?threat_run=${sequence}`,
          {signal: controller.signal});
      } catch {
        receipt = {status: "unverified", detail: "Unable to read the private publication receipt.", sequence: sequence ?? null};
      }
      if (controller.signal.aborted) return;
      setState({scope, receipt});
      timer = setTimeout(read, ["waiting", "queued", "running"].includes(receipt.status) ? 15_000 : 60_000);
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [market, owner, scope, sequence]);

  const receipt = state?.scope === scope ? state.receipt : undefined;
  const label = receipt ? labels[receipt.status] : sequence ? "Checking request status" : "Awaiting Stage 2";
  const tone = receipt?.status === "completed" ? "border-emerald-300 bg-emerald-50 text-emerald-950"
    : receipt?.status === "running" || receipt?.status === "queued" ? "border-indigo-300 bg-indigo-50 text-indigo-950"
    : "border-amber-300 bg-amber-50 text-amber-950";
  return <section aria-label="Threat Analysis" className={`mt-4 rounded-lg border-t-2 p-3 text-sm ${tone}`}>
    <h4 className="font-semibold">Threat Analysis / Exit Analysis</h4>
    <p role="status">{label}{receipt?.detail && ` · ${receipt.detail}`}</p>
    <p className="text-xs">
      {sequence ? `Run ${sequence}` : "Native ChatGPT"}
      {receipt?.revision_id ? ` · Input #${receipt.revision_id}` : ""}
      {receipt?.published_at && ` · ${receipt.assessed}/${receipt.expected} verified · ${threatTime(receipt.published_at)}`}
      {receipt?.status === "running" && " · Awaiting verified publication"}
    </p>
    <Link className="underline" href={market === "india" ? "/console/zerodha#exit-scans" : "/console/indmoney-us#exit-scans"}>View Exit Scans</Link>
  </section>;
}
