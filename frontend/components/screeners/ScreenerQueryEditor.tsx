"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Dialog } from "radix-ui";
import { screenerApi, type ScreenerInScan } from "@/lib/screenerLibrary";
import { scorecardButton } from "@/components/scorecards/ScorecardPresentation";
import type { CsvClient } from "./csvScreener";

type Query = { query: string; version: number; name: string; required_query?: string; relaxed_query?: string | null };

export function ScreenerQueryEditor({ scan, market = "india", client, open, onOpenChange }: {
  scan: ScreenerInScan; market?: "india" | "us"; client: CsvClient; open: boolean; onOpenChange: (open: boolean) => void;
}) {
  const path = screenerApi(market) + "/query/" + scan;
  const [saved, setSaved] = useState<Query>();
  const [draft, setDraft] = useState("");
  const [relaxed, setRelaxed] = useState("");
  const [issue, setIssue] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setSaved(undefined);
    setIssue("");
    setNotice("");
    client.get<Query>(path).then(query => {
      if (active) { setSaved(query); setDraft(query.query); setRelaxed(query.relaxed_query ?? ""); }
    }).catch(error => { if (active) setIssue(String(error)); });
    return () => { active = false; };
  }, [open, client, path, reload]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!saved || busy) return;
    setBusy(true);
    setIssue("");
    setNotice("");
    try {
      const result = await client.post<Query>(path, { version: saved.version, query: draft.trim(),
        ...(saved.required_query ? { relaxed_query: relaxed.trim() || null } : {}) });
      setSaved(result);
      setDraft(result.query);
      setRelaxed(result.relaxed_query ?? "");
      setNotice("Query saved for the next run.");
    } catch (error) {
      setIssue(String(error));
    } finally {
      setBusy(false);
    }
  }

  return <Dialog.Root open={open} onOpenChange={next => { if (!busy) onOpenChange(next); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[55] bg-slate-950/40"/>
      <Dialog.Content className="fixed left-1/2 top-1/2 z-[60] max-h-[90vh] w-[calc(100%-2rem)] max-w-xl -translate-x-1/2 -translate-y-1/2 space-y-3 overflow-y-auto rounded-xl bg-white p-5 text-slate-900 shadow-xl">
        <Dialog.Title className="text-lg font-semibold">{saved ? saved.name + " query" : market === "us" ? "US screener query" : "Screener.in query"}</Dialog.Title>
        <Dialog.Description className="text-sm text-slate-600">{market === "us"
          ? "New runs use this query on completed US sessions. Enter monetary amounts in USD millions and percentages as whole numbers."
          : "The scheduler uses the saved query for new runs."}</Dialog.Description>
        {!saved && !issue && <p role="status" className="text-sm">Loading query…</p>}
        {saved?.required_query && <div className="rounded-md bg-slate-50 p-3 text-sm">
          <p className="font-medium">Required chart filter</p>
          <p className="text-slate-600">Mandatory verified setup conditions apply to strict and relaxed candidates.
            {market === "india" && " Cred-X applies this filter to the Screener.in results."}</p>
          <pre className="mt-1 whitespace-pre-wrap break-words">{saved.required_query}</pre>
        </div>}
        {saved && <form onSubmit={submit} className="space-y-3">
          <label className="block text-sm font-medium">
            Query
            <textarea className="mt-1 block w-full rounded-md border border-slate-300 p-3 font-mono text-sm"
              rows={11} value={draft} required maxLength={4000} autoFocus disabled={busy} onChange={event => setDraft(event.target.value)}/>
          </label>
          {saved.required_query && <label className="block text-sm font-medium">
            Explicit relaxed query (optional)
            <textarea className="mt-1 block w-full rounded-md border border-slate-300 p-3 font-mono text-sm"
              rows={6} value={relaxed} maxLength={4000} disabled={busy} onChange={event => setRelaxed(event.target.value)}/>
            <span className="block mt-1 text-xs font-normal text-slate-600">Blank uses the existing built-in fallback only for the default query. A custom fallback is constrained by the built-in broader playbook and verified chart gates; validate it before saving. It applies only to new runs.</span>
          </label>}
          <button className={scorecardButton} type="submit" disabled={busy || !draft.trim() ||
            (draft.trim() === saved.query && relaxed.trim() === (saved.relaxed_query ?? ""))}>Save Query</button>
        </form>}
        {issue && <p role="alert" className="text-sm text-rose-800">{issue}{" "}
          <button type="button" onClick={() => setReload(value => value + 1)} className="underline">Reload query</button></p>}
        {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
        <Dialog.Close className={scorecardButton} disabled={busy}>Close</Dialog.Close>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
