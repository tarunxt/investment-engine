import { formatRecommendedStockProgress, getStageTileError, type StageInfo, type StageTileRow } from "./WorkflowStageTile";

export function compactAiTileRows(rows: StageTileRow[], info: StageInfo, scorecard: boolean): StageTileRow[] {
  const visible = new Map(rows.map(row => [row.label, row]));
  const find = (label: string, alternatives: string[] = []) => {
    const row = [label, ...alternatives].map(key => visible.get(key)).find(Boolean);
    return row ? { ...row, label } : null;
  };
  const score = info.published?.technical_counts;
  const pair = info.published?.pair_counts;
  const threat = info.threatCounts;
  const saved = info.published?.counts;
  const coverage = score ? [score.complete + score.provisional, score.expected]
    : pair?.scored_stocks != null ? [pair.scored_stocks, pair.listings]
    : threat ? [threat.scored, threat.expected]
    : saved ? [saved.assessed, info.published?.expected] : null;
  const coverageValue = coverage && coverage[1] != null ? `${coverage[0]}/${coverage[1]} scored` : info.evidenceCoverage;
  const error = getStageTileError(info);
  return [
    find("Last Scan", ["Last evidence update", "Last update"]),
    find("LLMs Used", ["Model batches", "Model jobs"]),
    scorecard ? (coverageValue ? { label: "Score coverage", value: coverageValue } : find("Score coverage")) : null,
    find("Model coverage"),
    find("Stocks recommended") ?? (info.recommendedStocks != null ? { label: "Stocks recommended", value: formatRecommendedStockProgress(info) } : null),
    find("Duration"),
    find("Cost incurred"),
    find("Error") ?? (error.detail ? error : null),
  ].filter((row): row is StageTileRow => row !== null);
}
