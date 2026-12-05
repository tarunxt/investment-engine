import type { ReactNode } from "react";
import { formatCompactStageTime } from "@/lib/datetime";
import { formatDuration } from "./WorkflowStageTile";

export type TileMetric = [label: string, value: ReactNode];
export function TileMetrics({ rows }: { rows: TileMetric[] }) {
  return <dl className="mt-2 space-y-0.5 text-xs">{rows.map(([label, value]) =>
    <div key={label} className="flex justify-between gap-2">
      <dt>{label}</dt><dd className="min-w-0 break-words text-right tabular-nums">{value ?? "—"}</dd>
    </div>)}</dl>;
}

function elapsed(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return null;
  const whole = Math.floor(seconds);
  return [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
}

export function RuleTileMetrics({ kind, at, llms, stocks, parameters, quality, seconds, startedAt, finishedAt }: {
  kind: "screener" | "scorecard";
  at?: string | null;
  llms?: ReactNode;
  stocks?: number | null;
  parameters?: number | null;
  quality?: string | null;
  seconds?: number | null;
  startedAt?: string | null;
  finishedAt?: string | null;
}) {
  const score = kind === "scorecard";
  return <TileMetrics rows={[
    [score ? "Last Scoring" : "Last Scan", at ? formatCompactStageTime(at) : null],
    ["LLMs Used", llms],
    [score ? "Stocks Scored" : "Stocks recommended", stocks?.toLocaleString("en-IN")],
    score ? ["Score Quality", quality] : ["Input Parameters", parameters],
    ["Duration", elapsed(seconds) ?? (startedAt && finishedAt ? formatDuration(startedAt, finishedAt) : null)],
  ]}/>;
}
