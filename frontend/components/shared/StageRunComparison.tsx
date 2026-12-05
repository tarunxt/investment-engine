"use client";

import { useState } from "react";
import { scorecardButton, scorecardPanel, Table } from "@/components/scorecards/ScorecardPresentation";

export type ComparableStageRun = {
  id: number;
  label?: string;
  facts: Record<string, string | number | null | undefined>;
};

type ComparedListing = { listing: string; score?: number | null };

export function StageRunComparison({ runs, readListings }: {
  runs: ComparableStageRun[]; readListings?: (id: number) => Promise<ComparedListing[]>;
}) {
  const [left, setLeft] = useState<number>();
  const [right, setRight] = useState<number>();
  const [busy,setBusy] = useState(false);
  const [comparison,setComparison] = useState<{key:string;message?:string;before?:ComparedListing[];after?:ComparedListing[]}>();
  if (runs.length < 2) return null;
  const older = runs.find(run => run.id === left) ?? runs[1];
  const newer = runs.find(run => run.id === right) ?? runs[0];
  const label = (run: ComparableStageRun) => run.label ?? "#" + run.id;
  const options = runs.map(run => <option key={run.id} value={run.id}>{label(run)}</option>);
  const fields = [...new Set([...Object.keys(older.facts), ...Object.keys(newer.facts)])];
  const key = older.id + "/" + newer.id;
  const saved = comparison?.key === key ? comparison : undefined;
  async function compare() {
    if (!readListings || busy) return;
    setBusy(true);
    setComparison(undefined);
    try {
      const [before,after] = await Promise.all([readListings(older.id),readListings(newer.id)]);
      setComparison({key,before,after});
    } catch (error) { setComparison({key,message:String(error)}); }
    finally { setBusy(false); }
  }
  const from = new Map(saved?.before?.map(row => [row.listing,row.score]));
  const to = new Map(saved?.after?.map(row => [row.listing,row.score]));
  const listings = [...new Set([...from.keys(),...to.keys()])].sort();
  return <details className={scorecardPanel + " space-y-3"}>
    <summary className="cursor-pointer font-semibold">Compare Runs</summary>
    <div className="flex flex-wrap gap-3 text-sm">
      <label>Base run <select className="rounded border bg-white p-1" value={older.id} onChange={event => setLeft(Number(event.target.value))}>{options}</select></label>
      <label>Comparison run <select className="rounded border bg-white p-1" value={newer.id} onChange={event => setRight(Number(event.target.value))}>{options}</select></label>
    </div>
    <Table columns={["Metric", "Base run", "Comparison run", "Change"]}
      empty="No comparable metrics were saved."
      rows={fields.map(field => {
        const base = older.facts[field], comparison = newer.facts[field];
        return { key: field, cells: [field, base ?? "—", comparison ?? "—",
          typeof base === "number" && typeof comparison === "number" ? Number((comparison - base).toFixed(2)) : "—"] };
      })}/>
    {readListings && <button className={scorecardButton} type="button" disabled={busy || older.id === newer.id}
      onClick={() => void compare()}>{busy ? "Loading listings…" : "Compare Listings"}</button>}
    {saved?.message && <p role="alert">{saved.message}</p>}
    {saved?.before && saved.after && <Table columns={["Listing","Base score","Comparison score","Change"]}
      empty="No listings were recorded on these runs." rows={listings.map(listing => {
        const base = from.get(listing), next = to.get(listing);
        return {key:listing,cells:[listing,base ?? "—",next ?? "—",
          !from.has(listing) ? "Added" : !to.has(listing) ? "Removed" :
          typeof base === "number" && typeof next === "number" ? Number((next-base).toFixed(2)) : "—"]};
      })}/>}
  </details>;
}
