"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { scorecardApi, type ScorecardAttempt } from "@/lib/independentScorecards";
import type { BoardMarket } from "@/lib/scorecardBoard";
import type { apiService } from "@/services/api";
import { scorecardPanel, Status } from "./ScorecardPresentation";
import { StageRunComparison } from "@/components/shared/StageRunComparison";

const time = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
});

export function formatScorecardTime(value: string) {
  return time.format(new Date(/(?:Z|[+-]\d\d:\d\d)$/i.test(value) ? value : value + "Z")) + " IST";
}

export function useScorecardHistory(client: typeof apiService, market: BoardMarket, card: string) {
  const [runs, setRuns] = useState<ScorecardAttempt[]>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setRuns(undefined);
    setError("");
    scorecardApi(client, market).history(card).then(data => { if (active) setRuns(data); })
      .catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, market, card, retry]);
  return { runs, error, reload: () => setRetry(n => n + 1),
    readListings: async (id: number) => (await scorecardApi(client,market).result(id)).rows };
}

export function ScorecardAttemptHistory({ history, href }: {
  history: ReturnType<typeof useScorecardHistory>;
  href: (id: number) => string;
}) {
  const { runs, error, reload } = history;
  return <section className={scorecardPanel}>
    <h2 className="mb-3 text-lg font-semibold">History</h2>
    {error ? <p role="alert">{error} <button onClick={reload} className="underline">Retry</button></p>
    : !runs ? <p role="status">Loading scorecard history…</p>
    : !runs.length ? <p>No saved attempts yet.</p>
    : <><StageRunComparison runs={runs.map(run => ({id:run.id,facts:{
        Status:run.status,Workflow:run.sequence,Models:run.targets.length,
        "Input revision":run.revision_id,Date:formatScorecardTime(run.started_at ?? run.created_at),
      }}))} readListings={history.readListings}/>
      <div className="overflow-x-auto"><table className="w-full text-left text-sm">
      <thead><tr>{["Attempt", "Workflow", "Status", "Recorded"].map(label => <th key={label} className="px-2 py-2" scope="col">{label}</th>)}</tr></thead>
      <tbody>{runs.map(run => <tr key={run.id} className="border-t">
        <td className="p-2"><Link href={href(run.id)} className="font-medium text-indigo-700 underline">#{run.id}</Link></td>
        <td className="p-2">#{run.sequence}</td>
        <td className="p-2"><Status value={run.status}/></td>
        <td className="p-2">{formatScorecardTime(run.started_at ?? run.created_at)}</td>
      </tr>)}</tbody>
    </table></div></>}
  </section>;
}
