"use client";

import { useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import type { BasketChartEvidence } from "@/lib/ogBasketEntry";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";

const emptyRows: Record<string, BasketChartEvidence> = {};

export function useBasketChartReview(
  open: boolean,
  ownerId: number | null | undefined,
  portfolio: "india" | "indmoney_us",
  sequence?: number,
  revision?: number,
  finalId?: number,
) {
  const owner = captureWorkflowOwner();
  const scope = open && owner && owner.id === ownerId && sequence && revision
    ? [ownerId, owner.generation, portfolio, sequence, revision, finalId ?? "preview"].join(":") : null;
  const [report, setReport] = useState<{ scope: string; rows: typeof emptyRows } | null>(null);
  useEffect(() => {
    if (!scope || !owner) return;
    const controller = new AbortController();
    const off = onWorkflowOwnerInvalidated(() => controller.abort());
    const query = new URLSearchParams({ sequence: String(sequence), revision_id: String(revision) });
    if (finalId && finalId > 0) query.set("final_id", String(finalId));
    const request = workflowOwnedApi(apiService, owner).get<{ rows?: typeof emptyRows }>(
      `${URLs.runs.list()}/scorecards/${portfolio}/basket-chart-review?${query}`,
      { ...SCORECARD_READ_OPTIONS, signal: controller.signal },
    );
    request.then(
      data => { if (!controller.signal.aborted) setReport({ scope, rows: data.rows ?? emptyRows }); },
      () => { if (!controller.signal.aborted) setReport({ scope, rows: emptyRows }); },
    );
    return () => { off(); controller.abort(); };
  }, [scope, owner, portfolio, sequence, revision, finalId]);
  return {
    loading: Boolean(scope && report?.scope !== scope),
    rows: scope && report?.scope === scope ? report.rows : emptyRows,
  };
}
