"use client";

import { useEffect, useState, type ReactNode } from "react";
import { formatCompactStageTime } from "@/lib/datetime";
import { formatDuration, parseTimestampMs } from "./WorkflowStageTile";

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

export function RuleTileDuration({ seconds, startedAt, finishedAt, live = false }: {
  seconds?: number | null; startedAt?: string | null; finishedAt?: string | null; live?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live || !startedAt || finishedAt) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [live, startedAt, finishedAt]);
  const start = parseTimestampMs(startedAt);
  if (start && finishedAt) return elapsed(seconds) ?? formatDuration(startedAt, finishedAt) ?? "—";
  if (live) return !start ? "Awaiting start time" : formatDuration(startedAt, null, Math.max(now, start));
  return elapsed(seconds) ?? "—";
}

export function RuleTileMetrics({ kind, at, llms, stocks, stocksLabel, parameters, quality, seconds, startedAt, finishedAt, live }: {
  kind: "screener" | "scorecard";
  at?: string | null;
  llms?: ReactNode;
  stocks?: number | null;
  stocksLabel?: string;
  parameters?: number | null;
  quality?: string | null;
  seconds?: number | null;
  startedAt?: string | null;
  finishedAt?: string | null;
  live?: boolean;
}) {
  const score = kind === "scorecard";
  return <TileMetrics rows={[
    [score ? "Last Scoring" : "Last Scan", at ? formatCompactStageTime(at) : null],
    ["LLMs Used", llms],
    [stocksLabel ?? (score ? "Stocks Scored" : "Stocks recommended"), stocks?.toLocaleString("en-IN")],
    score ? ["Score Quality", quality] : ["Input Parameters", parameters],
    ["Duration", <RuleTileDuration key="duration" seconds={seconds} startedAt={startedAt} finishedAt={finishedAt} live={live}/>],
  ]}/>;
}
