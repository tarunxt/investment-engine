import {num, type State} from "./model";

export function ActionablesResult({state}: {state: State}) {
  const result = state.actionables;
  if (!result || result.status === "failed") return null;
  const report = state.original_results;
  const coverage = state.sync;
  const unknown = report?.unknown ?? coverage?.query_missing;
  const partialScreen = state.screen_status === "partial" || report?.complete === false || !!unknown ||
    (coverage && (coverage.covered < coverage.universe || (coverage.current_candles ?? 0) < (coverage.patterns ?? 0)));
  return <div className="mt-2 space-y-1 text-xs">
    <p>{result.status === "completed" ? "Completed" : "Partial"} · {num(result.evaluated)} evaluated · {num(result.sized)} sized</p>
    {partialScreen && <p className="text-amber-800">Screener coverage partial{unknown ? " · " + num(unknown) + " awaiting evidence" : ""}</p>}
  </div>;
}
