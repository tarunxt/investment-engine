"use client";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { useEffect, useState } from "react";
import type { apiService } from "@/services/api";
import { screenerApi } from "@/lib/screenerLibrary";

type Run = {
  status: "queued" | "running" | "partial" | "completed" | "failed";
  market_as_of?: string;
  error?: string;
  report?: { total: number; universe_size: number; unknown: number; source?: string;
    rows: {symbol: string; exchange: string; name: string; close?: number; drawdown_percent?: number}[] };
};
export function ScreenerResults({ id, client, market = "india", sequence }: {
  id: string; client: typeof apiService; market?: "india" | "us"; sequence?: number;
}) {
  const base = screenerApi(market) + "/" + id;
  const resultUrl = base + "/result" + (sequence == null ? "" : "?sequence=" + sequence);
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [limit, setLimit] = useState(50);
  const pending = run?.status === "queued" || run?.status === "running";
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const result = await client.get<Run | null>(resultUrl);
        if (!current) return;
        setRun(result); setError("");
        if (result?.status === "queued" || result?.status === "running") timer = setTimeout(read, 4000);
      } catch (reason) { if (current) setError(String(reason)); }
      finally { if (current) setBusy(false); }
    }
    void read();
    return () => { current = false; clearTimeout(timer); };
  }, [resultUrl, client, retry]);
  async function start() {
    if (busy || pending) return;
    setBusy(true); setError(""); setLimit(50);
    try {
      setRun(await client.post<Run>(base + "/run", {}));
      setRetry(value => value + 1);
    } catch (reason) { setError(String(reason)); setBusy(false); }
  }
  const report = run?.report;
  return <section className="space-y-3 border-t pt-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold">Stage 2 matches</h2>
      {sequence == null && <button onClick={() => void start()} disabled={busy || pending} className="rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">{pending ? (run.status === "queued" ? "Queued" : "Running…") : "Run screener"}</button>}
      {sequence != null && pending && <p role="status">Workflow #{sequence} · {run.status}</p>}
    </div>
    {error && <p role="alert" className="text-rose-800">{error} <button className="underline" onClick={() => setRetry(n => n+1)}>Reload</button></p>}
    {run?.error && <p role="alert" className="text-rose-800">{run.error}</p>}
    {!error && !busy && !run && <p className="text-sm text-slate-600">{sequence != null
      ? "This workflow has no saved Bottom Fishing run."
      : market === "us" ? "Run this screener to see matching US stocks." : "Run this query to see matching NSE and BSE stocks."}</p>}
    {report && <><p className="text-sm">{report.total} matches across {report.universe_size} listings · {report.unknown} with incomplete data
      {run?.market_as_of && " · " + (market === "us" ? "US session " + run.market_as_of.slice(0, 10)
        : new Date(run.market_as_of).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"}) + " IST")}</p>
      {report.source && <p className="text-sm text-slate-600">{report.source}</p>}
      {report.rows.length > 0 && <div className="overflow-x-auto"><SortableDataTable className="w-full text-left text-sm"><thead><tr>
        <th scope="col">Listing</th><th scope="col">Company</th>{market === "us" && <><th scope="col">Close (USD)</th><th scope="col">Drawdown</th></>}</tr></thead><tbody>{report.rows.slice(0,limit).map(row =>
          <tr key={row.exchange+":"+row.symbol} className="border-t"><td className="py-2">{row.exchange}:{row.symbol}</td><td>{row.name}</td>
            {market === "us" && <><td>{row.close?.toFixed(2) ?? "—"}</td><td>{row.drawdown_percent == null ? "—" : row.drawdown_percent.toFixed(2) + "%"}</td></>}</tr>)}</tbody></SortableDataTable></div>}
      {report.rows.length > limit && <button className="text-sm text-indigo-700 underline" onClick={() => setLimit(n => n+50)}>Show more matches</button>}
    </>}
  </section>;
}
