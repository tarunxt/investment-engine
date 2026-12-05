"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { StageRun } from "@/components/shared/WorkflowStageNavigation";
import { scorecardApi, type SourceRevision } from "@/lib/independentScorecards";
import { boardApi, type BoardMarket } from "@/lib/scorecardBoard";
import type { apiService } from "@/services/api";

export function ScorecardStageLaunch({ client, market, card, revisionId, href }: {
  client: typeof apiService;
  market: BoardMarket;
  card: string;
  revisionId?: number | null;
  href: (attempt: number) => string;
}) {
  const router = useRouter();
  const [revision, setRevision] = useState<number>();
  const [options, setOptions] = useState<SourceRevision[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (revisionId) return;
    let active = true;
    scorecardApi(client, market).list().then(items => {
      if (active) setOptions(items);
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, market, revisionId]);

  const selected = revisionId ?? revision;
  return <StageRun disabled={!selected} run={async () => {
    if (!selected) return false;
    const api = boardApi(client, market);
    const [board, source] = await Promise.all([
      api.read(), scorecardApi(client, market).read(selected, card),
    ]);
    if (!board.enabled.includes(card)) throw new Error("Add this scorecard to the strategy before running it.");
    const next = await api.start(selected, card, source.manifest.sequence, board.version);
    router.push(href(next.id));
  }}>
    {revisionId ? <p className="text-sm">Stage 2 input revision #{revisionId}</p>
      : <label className="block text-sm">Stage 2 input revision{" "}
        <select className="rounded border bg-white px-2 py-1" value={revision ?? ""}
          onChange={event => setRevision(Number(event.target.value) || undefined)}>
          <option value="">{options ? "Select a saved revision" : "Loading saved revisions…"}</option>
          {options?.map(item => <option key={item.id} value={item.id}>#{item.id} · Workflow #{item.sequence}</option>)}
        </select>
      </label>}
    {error && <p role="alert" className="text-sm text-rose-800">{error}</p>}
  </StageRun>;
}
