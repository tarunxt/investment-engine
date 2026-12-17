"use client";

import { useContext, useEffect, useState } from "react";
import { AuthContext } from "@/hooks/useAuth";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";

type Group = {name: string; signals: number; measured: number; missing: number; mean_return_pct: number | null;
  median_return_pct: number | null; win_rate_pct: number | null; mean_excess_pct: number | null};
type Card = {name: string; scored: number; comparable_cohorts: number; top_mean_pct: number | null;
  bottom_mean_pct: number | null; spearman: number | null};
type Execution = {name: string; buy_fills: number; buy_notional: number; realised_cost: number;
  realised_pnl: number; realised_return_pct: number | null; matched_sell_lots: number};
type Report = {error?: string; start: string; end: string; horizon_sessions: number; benchmark: string;
  latest_archived_benchmark_session: string | null; workflow_cohorts: number; final_workflows: number;
  missing_pinned_revisions: number; screeners: Group[]; stages: Group[]; actions: Group[]; selection: Group[];
  scorecards: Card[]; combinations: (Omit<Group, "name"> & {screener: string; scorecard: string})[];
  execution: {error?: string; groups: Execution[]; verified_buy_fill_count: number; verified_sell_fill_count: number;
    explicitly_attributed_buy_fill_count: number; unmatched_or_ambiguous_sell_fills: number}; price_basis: string;
  recommendation_basis: string; execution_basis: string};
type Market = "india" | "indmoney_us";

const pct = (v: number | null) => v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(2) + "%";
const labels: Record<string, string> = {swing: "Swing Scan", "trend-pullback": "Trend & Pullback Scan",
  "tight-base": "Tight Base Scan", "base-reclaim": "Base & Reclaim Scan", csv: "CSV Screener",
  "csv-scorecard": "CSV Scorecard", "trend-pullback-scorecard": "Trend & Pullback Scorecard",
  "tight-base-scorecard": "Tight Base Scorecard", "base-reclaim-scorecard": "Base & Reclaim Scorecard",
  unattributed: "Unattributed", ALL: "Consolidated"};
const label = (name: string) => labels[name] ?? name;

function ResultsTable({title, headings, rows}: {title: string; headings: string[]; rows: (string | number)[][]}) {
  return <section className="min-w-0 rounded-xl border p-4">
    <h2 className="mb-3 text-lg font-semibold">{title}</h2>
    <div className="overflow-x-auto">
      <table className="min-w-full text-left text-sm" aria-label={title}>
        <thead className="bg-muted"><tr>{headings.map(h => <th key={h} scope="col" className="whitespace-nowrap p-2">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i} className="border-b last:border-b-0">{r.map((v, j) =>
          <td key={j} className="whitespace-nowrap p-2 tabular-nums">{v}</td>)}</tr>)}
          {rows.length === 0 && <tr><td colSpan={headings.length} className="p-4 text-muted-foreground">No saved evidence for this selection.</td></tr>}
        </tbody>
      </table>
    </div>
  </section>;
}

function SignalTable({title, rows}: {title: string; rows: Group[]}) {
  return <ResultsTable title={title} headings={["Source", "Signals", "Measured", "Missing / immature", "Average", "Median", "Win rate", "Excess"]}
    rows={rows.map(r => [label(r.name), r.signals, r.measured, r.missing, pct(r.mean_return_pct), pct(r.median_return_pct),
      pct(r.win_rate_pct), pct(r.mean_excess_pct)])}/>;
}

export function StrategyPerformance({market}: {market: Market}) {
  const owner = useContext(AuthContext)?.user?.id;
  return owner ? <StrategyReport key={String(owner) + market} market={market}/> : null;
}

function StrategyReport({market}: {market: Market}) {
  const [days, setDays] = useState(7);
  const [horizon, setHorizon] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const money = new Intl.NumberFormat(market === "india" ? "en-IN" : "en-US",
    {style: "currency", currency: market === "india" ? "INR" : "USD", maximumFractionDigits: 2});
  useEffect(() => {
    const controller = new AbortController();
    setReport(null);
    setError("");
    const url = URLs.runs.create() + "/scorecards/" + market + "/strategy-performance?days=" + days + "&horizon=" + horizon;
    void apiService.get<Report>(url, {signal: controller.signal, timeoutMs: 60000}).then(data => {
      if (!controller.signal.aborted) setReport(data);
    }).catch((e: unknown) => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Strategy performance unavailable");
    });
    return () => controller.abort();
  }, [market, days, horizon, refresh]);
  const execution = report?.execution;
  return <main className="mx-auto max-w-[100rem] space-y-5 p-4 sm:p-6">
    <a className="text-sm underline" href={market === "india" ? "/console/zerodha#broker-portfolio" : "/console/indmoney-us#broker-portfolio"}>Back to portfolio</a>
    <h1 className="text-2xl font-semibold">{market === "india" ? "Zerodha India" : "INDmoney US"} · Strategy Analytics</h1>
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">Signal window
        <select value={days} onChange={e => setDays(Number(e.target.value))} className="rounded border bg-background p-2">
          {[7, 14, 30, 60, 90].map(n => <option key={n} value={n}>{n} calendar days</option>)}
        </select>
      </label>
      <label className="grid gap-1">Forward holding period
        <select value={horizon} onChange={e => setHorizon(Number(e.target.value))} className="rounded border bg-background p-2">
          <option value={0}>To last archived close (variable age)</option>
          {[1, 5, 10, 20, 40, 60].map(n => <option key={n} value={n}>{n} trading sessions</option>)}
        </select>
      </label>
      <button onClick={() => setRefresh(n => n + 1)} className="rounded border p-2">Refresh</button>
      <a className="p-2 underline" href={market === "india" ? "/console/indmoney-us/strategy-analytics" : "/console/zerodha/strategy-analytics"}>Switch market</a>
    </div>
    {(error || report?.error) && <p role="alert" className="rounded border p-3 text-red-700">{error || report?.error}</p>}
    {!error && !report && <p role="status">Loading saved evidence…</p>}
    {report && !report.error && <>
      <div className="rounded-xl border p-4 space-y-2">
        <p className="font-medium">{report.start} – {report.end} · {report.workflow_cohorts} archived workflow cohorts</p>
        <p className="text-sm">{report.price_basis}. Benchmark: {report.benchmark}. Last archived benchmark session: {report.latest_archived_benchmark_session ?? "unavailable"}.</p>
        <p className="text-sm">{report.recommendation_basis}. Repeated workflow signals and overlapping screener sources are not independent investments.</p>
        <p className="text-sm">Missing and immature observations are excluded, never treated as zero. {report.missing_pinned_revisions} final workflows have no readable pinned revision.</p>
      </div>
      <SignalTable title="Screener performance" rows={report.screeners}/>
      <ResultsTable title="Scorecard ranking — common complete universe" headings={["Scorecard", "Scored rows", "Comparable runs", "Top group", "Bottom group", "Spearman"]}
        rows={report.scorecards.map(r => [label(r.name), r.scored, r.comparable_cohorts, pct(r.top_mean_pct),
          pct(r.bottom_mean_pct), r.spearman == null ? "—" : r.spearman.toFixed(3)])}/>
      <SignalTable title="Stage funnel" rows={report.stages}/>
      <SignalTable title="Buy signals — execution linkage (not inferred rejection)" rows={report.selection}/>
      <SignalTable title="Action signals — underlying stock price return" rows={report.actions}/>
      <ResultsTable title="Screener × scorecard — ranked top five within each setup" headings={["Screener", "Scorecard", "Measured", "Average return", "Excess"]}
        rows={report.combinations.map(r => [label(r.screener), label(r.scorecard), r.measured, pct(r.mean_return_pct), pct(r.mean_excess_pct)])}/>
      {execution && <section className="space-y-3">
        <p className="font-medium">Verified fills: {execution.verified_buy_fill_count ?? "—"} buys · {execution.verified_sell_fill_count ?? "—"} sells · {execution.explicitly_attributed_buy_fill_count ?? "—"} explicitly attributed buys.</p>
        <p className="text-sm">{report.execution_basis} {execution.unmatched_or_ambiguous_sell_fills ?? "—"} sell fills have unmatched or ambiguous cost basis. Screener rows overlap; consolidated totals do not double count.</p>
        {execution.error && <p role="alert">{execution.error}</p>}
        <ResultsTable title="Actual executed trades — realised FIFO" headings={["Buy screener", "Buy fills", "Buy notional", "Matched sell lots", "Matched cost", "Gross P&L", "Gross return"]}
          rows={execution.groups.map(r => [label(r.name), r.buy_fills, money.format(r.buy_notional), r.matched_sell_lots,
            money.format(r.realised_cost), money.format(r.realised_pnl), pct(r.realised_return_pct)])}/>
      </section>}
    </>}
  </main>;
}
