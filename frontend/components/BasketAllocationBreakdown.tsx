import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink, tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import { strategySelectionReason } from "@/lib/basketStrategyAllocation";
import type { allocateIndiaEquities, DisplayParameters, workflowFinalMean } from "@/lib/basketDisplayCalculations";

const numeric = (value: number) => value.toLocaleString("en-IN", { maximumFractionDigits: 12 });
const percent = (weight: number) => numeric(100 * weight) + "%";

type Allocation = ReturnType<typeof allocateIndiaEquities>;
type Venue = Allocation["venues"] extends Map<string, infer T> ? T : never;
export function IndiaWeightCalculation({ allocation, venue, listing, members, parameters, assets }: {
  allocation: Allocation; venue: Venue; listing: string; members: { listing: string; mean: ReturnType<typeof workflowFinalMean> | undefined }[];
  parameters: DisplayParameters; assets: number | null;
}) {
  if (venue.issuerScore == null) return null;
  const rank = allocation.ranks.get(venue.issuer);
  const cutoff = allocation.cutoff;
  const selected = allocation.strategies
    ? allocation.strategies.selected.has(venue.issuer)
    : rank != null && rank <= parameters.maximumStocks;
  const investable = 1 - parameters.cash / 100;
  const raw = selected && allocation.denominator > 0 ? venue.issuerScore * investable / allocation.denominator : null;
  return <section aria-label="Target weight calculation">
    <h3>How <TradingViewSymbolLink symbol={listing} /> gets its target weight</h3>
    <p>Each exchange listing contributes one mean to the issuer score for this ISIN.</p>
    <SortableDataTable aria-label="Issuer score sources"><thead><tr><th>Listing</th><th>Saved workflow finals (/100)</th><th>Listing mean (/100)</th></tr></thead>
      <tbody>{members.map(({ listing, mean }) => <tr key={listing}>
        <td><TradingViewSymbolLink symbol={listing} /></td><td>{mean?.rows.map(row => <div key={row.sequence}>#{row.sequence} · {numeric(row.score)}</div>)}</td>
        <td>{mean?.score == null ? "Unavailable" : numeric(mean.score)}</td>
      </tr>)}</tbody>
    </SortableDataTable>
    <p>Issuer score ({venue.issuer}) = ({tradingViewText(members.map(m => m.listing + " " + (m.mean?.score == null ? "unavailable" : numeric(m.mean.score))).join(" + "))})
      {" ÷ "}{members.length} = <strong>{numeric(venue.issuerScore)} / 100</strong>.</p>
    <SortableDataTable><thead><tr><th>Positive-score ranking</th><th>Rank</th><th>Issuer score / 100</th></tr></thead><tbody>
      <tr><td>This issuer</td><td>{rank ? "#" + rank : "Unranked"}</td><td>{numeric(venue.issuerScore)}</td></tr>
      <tr><td>Last selected{cutoff && " · " + cutoff.key}</td><td>{cutoff ? "#" + allocation.ranks.get(cutoff.key) : "—"}</td><td>{cutoff?.score == null ? "—" : numeric(cutoff.score)}</td></tr>
    </tbody></SortableDataTable>
    <p>Up to {parameters.maximumStocks} issuers qualify. {allocation.ranks.size} have positive scores. Equal scores are ordered by ISIN.</p>
    {allocation.strategies && <>
      <p>Reserved slots are filled in score order by matching setup. Any unused slots are redistributed to the highest-scoring remaining eligible issuers, irrespective of screener. The last selected issuer by score is not a global rank cutoff.</p>
      <p><strong>{strategySelectionReason(allocation.strategies, venue.issuer)}</strong></p>
    </>}
    {raw == null ? <p>{allocation.strategies ? "No target allocation is calculated for an excluded issuer." : rank ? "Rank #" + rank + " falls outside the top " + parameters.maximumStocks + "." : "Only a positive issuer score qualifies."}
      {" "}Target weight = <strong>0%</strong>.</p> : <>
      <p>Investable portfolio = 100% − {numeric(parameters.cash)}% cash = {percent(investable)}.</p>
      <p>Proportional weight = {numeric(venue.issuerScore)} ÷ {numeric(allocation.denominator)} (sum of selected scores) × {percent(investable)} = {percent(raw)}.</p>
      <p>Issuer weight = min({percent(raw)}, {numeric(parameters.normalised)}% effective cap) = <strong>{percent(venue.issuerWeight)}</strong>.</p>
      {members.length > 1 && assets != null && venue.budgetPaise != null
        ? <p>After reserving existing holdings and routing any addition to one exchange, <TradingViewSymbolLink symbol={listing} /> receives ₹{numeric(venue.budgetPaise / 100)}.
          Listing weight = ₹{numeric(venue.budgetPaise / 100)} ÷ ₹{numeric(assets)} × 100 = <strong>{percent(venue.weight)}</strong>.</p>
        : <p>Listing target weight = <strong>{percent(venue.weight)}</strong>.</p>}
    </>}
  </section>;
}
