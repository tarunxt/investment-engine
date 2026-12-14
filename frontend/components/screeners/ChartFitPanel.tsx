"use client";

import { useEffect, useId, useState } from "react";
import { screenerApi } from "@/lib/screenerLibrary";
import { csvDate, portfolioCsvApi, type CsvClient } from "./csvScreener";

type Scan = "tight-base" | "base-reclaim";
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
  return scan === "tight-base" || scan === "base-reclaim";
}

const metrics: Record<Scan, [string, string, string?][]> = {
  "tight-base": [
    ["channel_position_pct", "Six-month channel position", "%"],
    ["channel_low", "Channel support", "currency"], ["channel_high", "Channel resistance", "currency"],
    ["width_pct", "7-session range", "%"], ["range_ratio", "Range ratio", "×"],
    ["true_range_ratio", "True range ratio", "×"], ["volume_ratio", "Base volume", "×"],
  ],
  "base-reclaim": [
    ["decision_close", "Chart close", "currency"], ["sma50", "50 DMA", "currency"],
    ["cross_date", "Cross date"], ["cross_level", "Reclaimed level", "currency"],
    ["cross_basis", "Cross basis"], ["follow_through_closes", "Later closes"],
    ["retest_date", "Retest"], ["higher_low_date", "Higher low"],
    ["resistance", "Nearest resistance", "currency"],
  ],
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
  const base = market === "us" ? `${screenerApi("us")}/capture/${scan}/chart-fit`
    : `${portfolioCsvApi("india")}/${record}/chart-fit`;
  const query = new URLSearchParams(market === "us" ? { record: String(record), listing } : { scan, listing });
  if (chartRevision != null) query.set("chart_revision", String(chartRevision));
  const path = listing ? base + "?" + query.toString() : "";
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
    if (value === null || value === undefined || typeof value === "boolean") return "Unavailable";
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
    {data && <div role="status" className="space-y-2">
      <p><strong>{data.status}</strong>
        {market === "us" && " · " + (data.match_tier === "strict" ? "Strict discovery"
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
