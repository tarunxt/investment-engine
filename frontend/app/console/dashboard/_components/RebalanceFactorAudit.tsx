import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { formatApiTimestamp } from "@/lib/datetime";
import type { RebalanceRuleProjection } from "@/lib/independentScorecards";

export const rebalanceFactorLabels: Record<string, string> = {
  cruxx: "Core thesis", "technical-short": "Short-term technicals", "technical-medium": "Medium-term technicals",
  "technical-long": "Long-term technicals", "fundamentals-short": "Short-term fundamentals",
  "fundamentals-medium-long": "Medium/long-term fundamentals", action: "Consensus action",
};

export function RebalanceFactorAudit({ row, savedWeights }: {
  row: RebalanceRuleProjection & { score: number | null };
  savedWeights?: Record<string, number>;
}) {
  const terms = row.signed_terms ?? {};
  const weights = Object.entries(row.rubric_weights ?? savedWeights ?? {});
  const total = row.expected_weight ?? weights.reduce((sum, [, weight]) => sum + weight, 0);
  const available = row.available_weight ?? 0;
  const divisor = row.rubric_version ? total : available;
  const weighted = weights.reduce((sum, [factor, weight]) => sum + (terms[factor] ?? 0) * weight, 0);
  return <>
    {row.rubric_version && <p className="text-sm text-slate-600">{row.rubric_version} · The score starts at 50. Missing factors carry neutral weight.</p>}
    <SortableDataTable className="my-3 w-full text-left text-sm">
      <thead><tr><th>Factor</th><th>Signed score</th><th>Weight</th><th>Effective weight %</th><th>Contribution</th>{row.factor_sources && <th>Evidence</th>}</tr></thead>
      <tbody>{weights.map(([factor, weight]) => {
        const source = row.factor_sources?.[factor];
        const term = terms[factor];
        return <tr key={factor}><td>{rebalanceFactorLabels[factor] ?? factor}</td><td>{term ?? "Unavailable"}</td><td>{weight}</td>
          <td>{term == null || !divisor ? "—" : (100 * weight / divisor).toFixed(1)}</td>
          <td>{term == null ? "Excluded" : Number((term * weight).toFixed(3))}</td>
          {row.factor_sources && <td className="p-2">
            {source?.method && <span className="block font-medium">{source.method.replace(/[_-]+/g, " ")}</span>}
            {source?.why && <span className="block">{source.why}</span>}
            {source?.url && /^https?:\/\//i.test(source.url) && <a href={source.url} target="_blank" rel="noreferrer" className="underline">Source{source.ref ? " " + source.ref : ""}</a>}
            {source?.as_of && <small className="block text-slate-600">{formatApiTimestamp(source.as_of)}</small>}
            {!source && (row.rubric_gaps?.[factor] ?? "Unavailable")}
          </td>}
        </tr>;
      })}</tbody>
    </SortableDataTable>
    <p>Supported weight {available}/{total} ({(total ? 100 * available / total : 0).toFixed(1)}%)</p>
    <p>{available && divisor && row.score != null ? `Score = ((${Number(weighted.toFixed(3))} ÷ ${divisor}) + 3) × 100 ÷ 6 = ${row.score.toFixed(2)}` : "No supported score."}</p>
  </>;
}
