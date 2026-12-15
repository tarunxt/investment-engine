"use client";

import { useEffect, useId, useState } from "react";
import { screenerApi } from "@/lib/screenerLibrary";
import { csvDate, portfolioCsvApi, type CsvClient } from "./csvScreener";

type Scan = "trend-pullback" | "tight-base" | "base-reclaim";
type ChartFit = {
  capture: number;
  decision_at?: string;
  session?: string;
  source?: string;
  match_tier?: "strict" | "relaxed" | null;
  status: string;
  reasons: string[];
  metrics: Record<string, number | string | boolean | null>;
};

export function chartFitScan(scan: string): scan is Scan {
  return scan === "trend-pullback" || scan === "tight-base" || scan === "base-reclaim";
}

const metrics: Record<Scan, [string, string, string?][]> = {
  "trend-pullback": [
    ["swing_high", "Swing high", "currency"], ["swing_high_date", "Swing high date"],
    ["pullback_low", "Pullback low", "currency"], ["pullback_pct", "Pullback depth", "%"],
    ["decision_drawdown_pct", "Distance from swing high", "%"], ["sma50", "50 DMA", "currency"],
    ["volume_ratio", "Pullback volume", "×"], ["bounce", "Bounce"], ["higher_low", "Higher low"],
  ],
  "tight-base": [
    ["channel_position_pct", "Six-month channel position", "%"],
    ["channel_low", "Channel support", "currency"], ["channel_high", "Channel resistance", "currency"],
    ["width_pct", "7-session range", "%"], ["range_ratio", "Range ratio", "×"],
    ["true_range_ratio", "True range ratio", "×"], ["volume_ratio", "Base volume", "×"],
    ["support_stable", "Support stable"], ["base_support", "Base support", "currency"],
  ],
  "base-reclaim": [
    ["decision_close", "Chart close", "currency"], ["sma50", "50 DMA", "currency"],
    ["cross_date", "Cross date"], ["cross_level", "Reclaimed level", "currency"],
    ["cross_basis", "Cross basis"], ["follow_through_closes", "Later closes"],
    ["retest_date", "Retest"], ["higher_low_date", "Higher low"],
    ["resistance", "Nearest resistance", "currency"], ["extension_pct", "Extension above reclaim", "%"],
  ],
};

type Replay = {
  source_listings: number; sampled_listings: number; archive_listings: number; series_with_history: number;
  decisions: Record<string, Record<string, number>>;
  returns: Record<string, Record<string, { observations: number; mean_pct: number | null; median_pct: number | null; positive_pct: number | null }>>;
  limitations: string;
};

export function ChartFitPanel({ client, market, scan, record, listings, chartRevision }: {
  client: CsvClient; market: "india" | "us"; scan: Scan; record: number; listings: readonly (string | null)[]; chartRevision?: number;
}) {
  const selector = useId();
  const [selection, setSelection] = useState<{ record: number; listing: string }>();
  const keys = [...new Set(listings.filter((listing): listing is string => Boolean(listing)))];
  const listing = selection?.record === record && keys.includes(selection.listing) ? selection.listing : "";
  const [response, setResponse] = useState<{ path: string; result?: ChartFit; issue?: boolean }>();
  const [retry, setRetry] = useState(0);
  const [replay, setReplay] = useState<{ record: number; result?: Replay; error?: string; pending?: boolean }>();
  const base = market === "us" ? `${screenerApi("us")}/capture/${scan}/chart-fit`
    : `${portfolioCsvApi("india")}/${record}/chart-fit`;
  const query = new URLSearchParams(market === "us" ? { record: String(record), listing } : { scan, listing });
  if (chartRevision != null) query.set("chart_revision", String(chartRevision));
  const path = listing ? base + "?" + query.toString() : "";
  const replayPath = base.replace("chart-fit", "chart-replay") + "?" +
    new URLSearchParams(market === "us" ? { record: String(record) } : { scan }).toString();
  const audit = replay?.record === record ? replay : undefined;
  async function runReplay() {
    setReplay({ record, pending: true });
    try {
      setReplay({ record, result: await client.get<Replay>(replayPath, { timeoutMs: 60_000 }) });
    } catch (error) { setReplay({ record, error: String(error) }); }
  }
  useEffect(() => {
    if (!path) return;
    let current = true;
    client.get<ChartFit>(path).then(result => {
      if (current) setResponse({ path, result });
    }, () => {
      if (current) setResponse({ path, issue: true });
    });
    return () => { current = false; };
  }, [client, path, retry]);
  const current = response?.path === path ? response : undefined;
  const data = current?.result;
  const locale = market === "india" ? "en-IN" : "en-US";
  const money = new Intl.NumberFormat(locale, { style: "currency", currency: market === "india" ? "INR" : "USD" });
  function format(value: ChartFit["metrics"][string], suffix?: string) {
    if (value === null || value === undefined) return "Unavailable";
    if (typeof value === "boolean") return value ? "Yes" : "No";
    if (typeof value === "string") return value;
    if (suffix === "currency") return money.format(value);
    return suffix ? value.toLocaleString(locale, { maximumFractionDigits: 2 }) + suffix : value.toLocaleString(locale);
  }
  return <section aria-label="Chart fit" className="space-y-3 rounded-lg border border-indigo-100 bg-indigo-50/30 p-3 text-sm">
    <h3 className="font-semibold">Chart fit</h3>
    <div className="flex flex-wrap items-center gap-2">
      <label className="font-medium" htmlFor={selector}>Saved result</label>
      <select id={selector} className="rounded-md border border-slate-300 bg-white px-2 py-1" value={listing}
        disabled={!keys.length} onChange={event => {
          setResponse(undefined);
          setSelection({ record, listing: event.target.value });
        }}>
        <option value="">Choose result</option>
        {keys.map(key => <option key={key} value={key}>{key}</option>)}
      </select>
    </div>
    {!keys.length && <p>No verified listing is available in this capture.</p>}
    {path && !current && <p role="status">Checking completed sessions…</p>}
    {current?.issue && <p role="status">Chart fit unverified. <button type="button" className="text-indigo-700 underline"
      onClick={() => { setResponse(undefined); setRetry(value => value + 1); }}>Retry</button></p>}
    <button type="button" className="text-indigo-700 underline disabled:opacity-60" disabled={audit?.pending}
      onClick={runReplay}>{audit?.pending ? "Replaying verified archive…" : "Replay chart gate (10 / 20 / 60 sessions)"}</button>
    {audit?.error && <p role="alert">{audit.error}</p>}
    {audit?.result && <div className="space-y-2">
      <p>{audit.result.series_with_history} of {audit.result.sampled_listings} sampled listings have enough verified history.</p>
      <p>Chart decisions: {Object.entries(audit.result.decisions[scan] ?? {}).map(([status, count]) => status + ": " + count).join(" · ")}</p>
      {Object.entries(audit.result.returns[scan] ?? {}).map(([sessions, value]) => <p key={sessions}>
        {sessions} sessions: {value.observations} observations · Mean {format(value.mean_pct, "%")} · Median {format(value.median_pct, "%")} · Positive {format(value.positive_pct, "%")}
      </p>)}
      <p className="text-slate-600">{audit.result.limitations}</p>
    </div>}
    {data && <div role="status" className="space-y-2">
      <p><strong>{data.status}</strong>
        {(market === "us" || data.match_tier) && " · " + (data.match_tier === "strict" ? "Strict discovery"
          : data.match_tier === "relaxed" ? "Relaxed discovery" : "Tier unavailable")}</p>
      {data.reasons.map(reason => <p key={reason}>{reason}</p>)}
      {!!Object.keys(data.metrics).length && <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {metrics[scan].filter(([key]) => key in data.metrics).map(([key, label, suffix]) => <div key={key}>
          <dt className="text-slate-600">{label}</dt><dd className="font-medium">{format(data.metrics[key], suffix)}</dd>
        </div>)}
      </dl>}
      {data.metrics.ma_window_verified === false && <p>Full 50 DMA crossover window unavailable.</p>}
      <p className="text-slate-600">Capture #{data.capture}
        {data.decision_at && " · Completed " + csvDate(data.decision_at, market === "india" ? "Asia/Kolkata" : "America/New_York")}
        {data.source && <> · <a className="text-indigo-700 underline" target="_blank" rel="noreferrer" href={data.source}>Daily source</a></>}</p>
    </div>}
  </section>;
}
