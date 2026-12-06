"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Table, scorecardButton, scorecardTab } from "@/components/scorecards/ScorecardPresentation";
import { SavedOutputDialog } from "@/components/shared/SavedOutputDialog";
import { stageSectionLabels, stageSections } from "@/lib/workflowStageNavigation";
import {
  capFields, isScreen, names, scanRules, scorecardName, value, weights,
  type Board, type RiskBudget, type Run, type RunResult, type Settings, type Stage,
} from "./model";

const portfolio = "Portfolio & Risk";
const evidence = "AI Evidence Review";
const final = "Final Actionables";
const extra = { settings: "Settings", sync: "Sync Now", run: "Run This Stage", calculation: "Calculation" };
type Section = keyof typeof stageSectionLabels | keyof typeof extra;
export type Selection = { stage: Stage; section: Section };
export const sectionName = (section: Section) =>
  section in extra ? extra[section as keyof typeof extra] : stageSectionLabels[section as keyof typeof stageSectionLabels];

export function detailSections(stage: Stage): readonly Section[] {
  if (stage === portfolio) return ["output", "flow", "history", "settings", "sync"];
  if (stage === final) return ["inputs", "output", "calculation", "flow", "history"];
  return [...stageSections[isScreen(stage) ? "rule-screener" : stage === evidence ? "ai-scorecard" : "rule-scorecard"], "run"];
}

const empty = "No rows in this saved stage output.";
const inputClass = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2";
const money = (amount?: number | null) =>
  amount == null ? "—" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(amount);
export const time = (date?: string | null) =>
  date && Number.isFinite(Date.parse(date)) ? new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
  }).format(new Date(date)) + " IST" : "—";

function SettingsForm({ settings, result, save }: {
  settings: Settings; result: RunResult | null; save: (data: Settings) => Promise<void>;
}) {
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const holdings = result?.portfolio.holdings ?? [];
  const listingKeys = Array.from(new Set([
    ...holdings.map(row => row.market + ":" + row.instrument), ...Object.keys(settings.holdingStops ?? {}),
  ])).sort();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const budget = Object.fromEntries(capFields.map(([key]) => [key, Number(form.get(key))])) as Omit<RiskBudget, "shares">;
    const shares = Object.fromEntries(names.map(name => [name, Number(form.get(name))])) as RiskBudget["shares"];
    const holdingStops = Object.fromEntries(listingKeys
      .filter(listing => form.get("stop-" + listing))
      .map(listing => [listing, Number(form.get("stop-" + listing))]));
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      if (Math.abs(names.reduce((total, name) => total + shares[name], 0) - 100) >= 0.0001) {
        throw new Error("Playbook shares must add up to 100%.");
      }
      await save({ ...settings, riskBudget: { ...budget, shares }, holdingStops });
      setSaved(true);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setSaving(false);
    }
  }

  return <form onSubmit={submit} className="space-y-4">
    <div>
      <h4 className="font-semibold">Strategy Risk &amp; Horizon</h4>
      <p className="text-sm text-slate-700">The {settings.horizon} horizon sets the playbooks’ lookbacks and setup rules. Risk settings control the sizing of eligible drafts. Swing Rank Scorecard contributes 100% of rank in every run. AI Evidence Review contributes 0% and can hold back a draft.</p>
    </div>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {capFields.map(([key, label]) => <label key={key} className="space-y-1 text-sm">
        <span>{label} (₹)</span>
        <input type="number" name={key} min={0} step="0.01" required className={inputClass} defaultValue={settings.riskBudget?.[key]} />
      </label>)}
      {names.map((name, index) => <label key={name} className="space-y-1 text-sm">
        <span>{name} risk share (%)</span>
        <input type="number" name={name} min={0} max={100} step="0.01" required className={inputClass} defaultValue={settings.riskBudget?.shares[name] ?? [40, 30, 30][index]} />
      </label>)}
    </div>
    {listingKeys.length > 0 && <fieldset className="space-y-2 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-semibold">Existing holding stops</legend>
      <p className="text-sm text-slate-700">Enter the planned stop for each holding so portfolio risk can be calculated from verified broker data.</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {listingKeys.map(listing => <label key={listing} className="space-y-1 text-sm">
          <span>{listing} stop (₹)</span>
          <input name={"stop-" + listing} type="number" min={0.000001} step="any" className={inputClass} defaultValue={settings.holdingStops?.[listing]} />
        </label>)}
      </div>
    </fieldset>}
    <button className={scorecardButton} type="submit" disabled={saving}>{saving ? "Saving…" : "Save risk settings"}</button>
    {saved && <p role="status" className="text-sm text-emerald-800">Saved. The next run applies these settings.</p>}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
  </form>;
}

function RunHistory({ load, select }: { load: () => Promise<Run[]>; select: (id: string) => Promise<void> }) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(false);
  useEffect(() => {
    let current = true;
    void load().then(rows => { if (current) setRuns(rows); }, reason => { if (current) setError(String(reason)); });
    return () => { current = false; };
  }, [load]);
  if (error) return <p role="alert" className="text-red-700">{error}</p>;
  return <Table columns={["Run", "Status", "Created", "Decision cutoff", "Scored", "Drafts", "Open"]}
    empty={runs ? "No Swing Playbooks runs have been saved." : "Loading run history…"}
    rows={(runs ?? []).map(row => ({ key: row.id, cells: [
      row.id, row.status, time(row.createdAt), time(row.cutoff), value(row.summary?.scored), value(row.summary?.buyNew),
      <button type="button" className={scorecardButton} disabled={opening} onClick={async () => {
        setOpening(true);
        try { await select(row.id); } catch (reason) { setError(String(reason)); } finally { setOpening(false); }
      }}>View saved run</button>,
    ] }))} />;
}

function Sources({ board, result }: { board: Board; result: RunResult | null }) {
  return <div className="space-y-3">
    <Table columns={["Input", "Availability"]} empty={empty}
      rows={Object.entries(board.capabilities).map(([key, availability]) => ({
        key, cells: [key.replace(/([A-Z])/g, " $1"), typeof availability === "boolean" ? (availability ? "Available" : "Unavailable") : availability],
      }))} />
    {!!result?.sourceIssues?.length && <ul className="list-inside list-disc text-sm text-amber-900">
      {result.sourceIssues.map(issue => <li key={issue}>{issue}</li>)}
    </ul>}
    {result?.sourceLineage && <details>
      <summary className="cursor-pointer text-sm font-semibold">Saved source lineage</summary>
      <Table columns={["Field", "Saved input"]} empty={empty} rows={Object.entries(result.sourceLineage).map(([key, item]) => ({
        key, cells: [key, item == null ? "—" : Array.isArray(item) ? <pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(item, null, 2)}</pre> : String(item)],
      }))} />
    </details>}
  </div>;
}

function Calculation({ stage, settings }: { stage: Stage; settings: Settings }) {
  const budget = settings.riskBudget;
  if (stage === evidence) return <p>AI Evidence Review has 0% weight. Clear primary evidence can pass the evidence gate. Pending or material evidence keeps new buys on hold.</p>;
  return <div className="space-y-3 text-sm">
    <Table columns={["Playbook", "Setup", "Entry", "Quality", "Formula", "Risk share"]} empty={empty}
      rows={names.map(name => {
        const [setup, entry, quality] = weights[name];
        return { key: name, cells: [name, setup, entry, quality, `(${setup} × setup + ${entry} × entry + ${quality} × quality) ÷ 90`, budget ? budget.shares[name] + "%" : "—"] };
      })}/>
    <p>Entry quality combines ATR-adjusted distance from the trigger (40%), upside versus risk (35%) and stop quality (25%). A new draft needs rank ≥67, entry quality ≥60, a confirmed setup, primary evidence clear, and a fresh price between the trigger and the entry ceiling.</p>
    {stage === final && <>
      <p>Per-share risk is executable price less stop. Quantity is the smallest permitted lot-adjusted quantity across available cash, cash reserve, issuer exposure, sector exposure, trade risk, playbook risk, and total portfolio risk. Existing holdings consume applicable capacity. Candidates are considered in descending score order.</p>
      <Table columns={["Risk limit", "Applied value"]} empty={empty} rows={capFields.map(([key, label]) =>
        ({ key, cells: [label, money(budget?.[key])] }))} />
    </>}
  </div>;
}

function Output({ stage, result, coverage }: { stage: Stage; result: RunResult; coverage: boolean }) {
  if (stage === portfolio) return <div className="space-y-3">
    <p className="text-sm">Cash {money(result.portfolio.availableCash)} · {value(result.portfolio.source)} · {time(result.portfolio.asOf)}</p>
    {!!result.portfolio.issues.length && <p className="text-sm text-amber-900">{result.portfolio.issues.join(" · ")}</p>}
    <Table columns={["Listing", "Name", "Units", "Market value", "Issuer", "Sector", "Open risk", "Snapshot"]}
      empty={empty} rows={result.portfolio.holdings.map(row => ({
        key: row.market + ":" + row.instrument, cells: [row.market + ":" + row.instrument, value(row.name), row.quantity, money(row.marketValue), value(row.issuer), value(row.sector), money(row.openRisk), time(result.portfolio.asOf)],
      }))}/>
  </div>;
  if (stage === evidence && !coverage) return <Table
    columns={["Listing", "Outcome", "Evidence", "Published", "Excerpt", "Reviewer", "Rank weight", "Reason"]}
    empty={empty} rows={Object.entries(result.evidence).map(([listing, row]) => ({
      key: listing, cells: [listing, row.status, value(row.document), time(row.publishedAt), value(row.excerpt), value(row.reviewedBy), (row.rankWeight ?? 0) + "%", value(row.reason)],
    }))}/>;
  if (stage === final && !coverage) return <Table
    columns={["Listing", "Playbook", "Source", "Score", "Entry", "Setup", "Trigger", "Entry ceiling", "Stop", "Observed price", "Eligible quote", "Quote time", "Last trade", "Ask depth", "Quote source", "Evidence", "Decision", "Draft units", "Amount", "Risk", "Sizing limits", "Reason"]}
    empty={empty} rows={result.actionables.map(row => ({
      key: row.listing, cells: [
        row.listing, row.strategy, row.sourceTags.join(" · "), value(row.score), value(row.entry), row.setupStatus,
        money(row.trigger), money(row.entryCeiling), money(row.stop), money(row.observedPrice), money(row.nextPrice), time(row.quoteSource?.asOf),
        time(row.quoteSource?.lastTradeAt), value(row.quoteSource?.availableQuantity),
        value(row.quoteSource?.source), row.evidenceOutcome, row.action, row.quantity, money(row.cost), money(row.risk),
        Object.entries(row.sizingLimits ?? {}).map(([limit, units]) => limit + " " + units).join(" · ") || "—", row.reason,
      ],
    }))}/>;
  const scan = isScreen(stage) ? result.screeners[stage] : null;
  const rows = scan ? result.ranked.filter(row => scan.candidates.includes(row.listing)) : result.ranked;
  if (coverage) return <Table
    columns={["Listing", "Playbook", "Status", "Completed bars", "Discarded bars", "Benchmark bars", "Rank factors", "Raw CSV fields", "CSV verified", "Publication row", "Input sources", "Issues"]}
    empty={empty} rows={rows.map(row => ({
      key: row.listing, cells: [
        row.listing, value(row.strategy), row.status, value(row.importChecks?.completedBars), value(row.importChecks?.discardedBars),
        value(row.importChecks?.benchmarkBars), value(row.importChecks?.rankFields ?? row.importChecks?.csvFields),
        row.importChecks?.rawCsvFields == null ? "—" : row.importChecks.rawCsvFields + " / " + value(row.importChecks.expectedRawCsvFields),
        row.importChecks?.verified ? "Yes" : "—",
        row.provenance?.factors?.uploadId ? String(row.provenance.factors.uploadId) + " · " + value(row.provenance.factors.line) : "—",
        Object.entries(row.provenance ?? {}).map(([key, source]) => `${key} · ${value(source?.source)} · ${time(source?.asOf)}`).join(" | "),
        row.issues?.join(" · ") || "—",
      ],
    }))}/>;
  return <Table
    columns={["Listing", "Name", "Playbook", "Sources", "Setup status", "Pattern", "Setup", "Entry", "Quality", "Score", "Trigger", "Entry ceiling", "Stop", "Issuer", "Sector", "Issues"]}
    empty={empty} rows={rows.map(row => ({
      key: row.listing, cells: [
        row.listing, row.name, value(row.strategy), row.sourceTags.join(" · "), row.setupStatus ?? row.status, String(row.setupDetails?.pattern ?? "—"),
        value(row.setup), value(row.entry), value(row.quality), row.rawScore == null ? "—" : row.rawScore.toFixed(2),
        money(row.plan?.trigger), money(row.plan?.entryCeiling), money(row.plan?.stop), value(row.issuer), value(row.sector), row.issues?.join(" · ") || "—",
      ],
    }))}/>;
}

function SyncPortfolio({ sync }: { sync: () => Promise<{ task_id: string | null }> }) {
  const [receipt, setReceipt] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  return <div className="space-y-3 text-sm">
    <p>Refresh the account’s Kite holdings and delivery cash. Start a Swing Playbooks run after the sync completes. Swing can use an eligible cash receipt for up to 15 minutes after capture.</p>
    <button className={scorecardButton} disabled={sending} type="button" onClick={async () => {
      setSending(true);
      setError("");
      setReceipt("");
      try { setReceipt((await sync()).task_id ?? "Queued"); }
      catch (reason) { setError(String(reason)); }
      finally { setSending(false); }
    }}>{sending ? "Requesting sync…" : "Sync Kite Portfolio"}</button>
    {receipt && <p role="status">Portfolio sync queued · {receipt}</p>}
    {error && <p role="alert" className="text-red-700">{error}</p>}
  </div>;
}

export function SwingPlaybooksDetails({ view, onView, onClose, board, run, loading, refresh, start, history, getRun, save, syncPortfolio }: {
  view: Selection; onView: (view: Selection) => void; onClose: () => void; board: Board; run: Run | null; loading: boolean;
  refresh: () => Promise<void>; start: () => Promise<void>; history: () => Promise<Run[]>; getRun: (id: string) => Promise<Run>;
  save: (settings: Settings) => Promise<void>;
  syncPortfolio: () => Promise<{ task_id: string | null }>;
}) {
  const [savedRun, setSavedRun] = useState<Run | null>(null);
  const [reload, setReload] = useState(0);
  const displayed = savedRun ?? run;
  const result = displayed?.result ?? null;
  const { stage, section } = view;
  const noResult = <p className="text-sm text-slate-600">Run Swing Playbooks to generate saved outputs.</p>;
  let content;
  switch (section) {
    case "settings":
      content = <SettingsForm settings={board.settings} result={result} save={save} />;
      break;
    case "inputs":
      content = <Sources board={board} result={result} />;
      break;
    case "rules":
      content = isScreen(stage) && <p className="text-sm">{scanRules[stage]}</p>;
      break;
    case "scoring":
    case "calculation":
      content = <Calculation stage={stage} settings={displayed?.settings ?? board.settings} />;
      break;
    case "models": {
      const receipt = result?.evidenceReview;
      content = receipt ? <Table columns={["State", "Provider", "Model", "Assigned", "With documents", "Reviewed", "Calls", "Input tokens", "Output tokens", "Cost USD", "Latency (s)", "Request"]}
        empty={empty} rows={[{ key: "receipt", cells: [receipt.status, value(receipt.provider), value(receipt.model), receipt.assigned,
          value(receipt.listingsWithDocuments), receipt.reviewed, value(receipt.attempts), value(receipt.tokensIn), value(receipt.tokensOut),
          value(receipt.costUsd), value(receipt.latencySeconds), value(receipt.requestId)] }]} /> : noResult;
      break;
    }
    case "prompts":
      content = <p className="text-sm">Review shortlisted listings for material, current event risk using verified primary sources. Return the outcome, source, timestamp, excerpt and rationale. Unavailable evidence stays pending.</p>;
      break;
    case "history":
      content = <RunHistory key={reload} load={history} select={async id => {
        setSavedRun(await getRun(id));
        onView({ stage, section: "output" });
      }} />;
      break;
    case "flow": {
      const step = stage === portfolio ? "1." : isScreen(stage) ? "2." : stage === final ? "4." : "3.";
      const flow = (result?.audit ?? []).filter(row => row.stage.startsWith(step) &&
        (stage === evidence ? row.stage.includes("evidence") : stage === scorecardName ? row.stage.includes(scorecardName) : true));
      content = <>
        <p className="mb-3 text-sm text-slate-700">Broker holdings and cash → exchange-keyed listings and completed prices → three screeners and source tags → rank and shortlist evidence → sizing gates → saved native basket preview.</p>
        <Table columns={["Stage", "Listing", "State", "Detail"]} empty={empty} rows={flow.map((row, index) => ({
          key: index, cells: [row.stage, value(row.listing), row.status, row.detail],
        }))}/>
      </>;
      break;
    }
    case "sync":
      content = <SyncPortfolio sync={syncPortfolio} />;
      break;
    case "duration":
    case "run":
      content = <div className="space-y-3 text-sm">
        <p>Stage {value(displayed?.stage)} · Started {time(displayed?.createdAt)} · Updated {time(displayed?.updatedAt)} · Decision cutoff {time(displayed?.cutoff)}</p>
        {result?.inputHash && <p className="break-all">Input SHA-256 {result.inputHash}</p>}
        {displayed?.error && <p role="alert" className="text-red-700">{displayed.error}</p>}
        {section !== "duration" && <>
          <p>A new Swing Playbooks run refreshes the shared inputs and evaluates all four stages from the same snapshot.</p>
          <button type="button" className={scorecardButton} disabled={loading} onClick={() => {
            setSavedRun(null);
            void start();
          }}>{loading ? "Run in progress" : "Run Swing Playbooks"}</button>
        </>}
      </div>;
      break;
    default:
      content = result ? <Output stage={stage} result={result} coverage={section === "coverage"} /> : noResult;
  }

  return <SavedOutputDialog title={stage} sectionLabel={sectionName(section)} savedAt={displayed ? time(displayed.updatedAt) : null}
    provenance={displayed ? `Swing Playbooks run #${displayed.id} · ${displayed.status}` : undefined}
    onClose={onClose} loading={false} onRetry={() => {
      if (section === "history") setReload(value => value + 1);
      else if (savedRun) {
        void getRun(savedRun.id).then(setSavedRun, () => undefined);
      } else void refresh();
    }}>
    <div className="space-y-4 p-4 md:p-5">
      <nav aria-label={stage + " detail sections"} className="flex flex-wrap gap-2">
        {detailSections(stage).map(item => <button type="button" key={item} aria-current={section === item ? "page" : undefined}
          className={scorecardTab(section === item)} onClick={() => onView({ stage, section: item })}>{sectionName(item)}</button>)}
        {savedRun && <button type="button" className={scorecardButton} onClick={() => setSavedRun(null)}>Return to latest run</button>}
      </nav>
      {content}
    </div>
  </SavedOutputDialog>;
}
