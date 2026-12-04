"use client";

import { useEffect, useState, type ReactNode } from "react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import { Button } from "@/components/ui/button";
import { formatApiTimestamp } from "@/lib/datetime";
import type { CsvCalculation, CalculationRule, CalculationField } from "@/lib/csvScorecardCalculation";
import { scorecardApi } from "@/lib/independentScorecards";
import type { BoardMarket } from "@/lib/scorecardBoard";
import type { apiService } from "@/services/api";

const en = new Intl.NumberFormat("en-IN", { maximumSignificantDigits: 14 });
const number = (value: number) => en.format(value);

function format(value: number, unit: string, currency: string) {
  if (unit === "percent" || unit === "%") return number(value * 100) + "%";
  if (unit === "currency" || unit === "price" || unit === "amount") return (currency === "USD" ? "$" : "₹") + number(value);
  if (unit === "ratio") return number(value) + "×";
  if (unit === "shares") return number(value) + " shares";
  return number(value);
}

export const csvCalculationTrigger = "rounded-sm text-indigo-800 underline decoration-indigo-300 underline-offset-2 hover:decoration-current focus-visible:outline-2 focus-visible:outline-indigo-600";

function Popup({ title, eyebrow, footerNote, onClose, children }: {
  title: string; eyebrow: string; footerNote?: string; onClose: () => void; children: ReactNode;
}) {
  return <CredxPopup wide title={title} eyebrow={eyebrow} footerNote={footerNote ?? "CSV Scorecard"} onClose={onClose}
    footer={<Button type="button" size="sm" onClick={onClose}>Done</Button>}>
    <div className="space-y-4 text-sm text-slate-800">{children}</div>
  </CredxPopup>;
}

function Rule({ part, currency }: { part: CalculationRule; currency: string }) {
  return <>
    <p className="font-medium">{part.expression}</p>
    {part.bounds && <p className="text-slate-700">
      0 points at {format(part.bounds[0], part.unit, currency)} · 100 points at {format(part.bounds[1], part.unit, currency)}
    </p>}
    {part.rule && <p className="text-slate-700">{part.rule}</p>}
  </>;
}

export function CsvFactorMethodPopup({ label, components, fields, currency, onClose }: {
  label: string; components: CalculationRule[]; fields: Record<string, CalculationField>;
  currency: string; onClose: () => void;
}) {
  return <Popup title="Calculation of the factor score" eyebrow={label} onClose={onClose}>
    <p>Linear scales award points between the two endpoints and cap the score at 0 and 100. Missing or undefined inputs generally give 50 points.</p>
    {components.map(part => <section key={part.label} className="space-y-1 rounded-lg border border-slate-200 p-3">
      <h3 className="font-semibold">{part.label} · {number(part.share * 100)}% of factor</h3>
      <p className="text-xs text-slate-600">CSV inputs · {part.keys.map(key => fields[key]?.label ?? key).join(", ")}</p>
      <Rule part={part} currency={currency}/>
    </section>)}
  </Popup>;
}

export type CsvCalculationSelection = { listing: string; column: string; factor?: string };

export function CsvSavedCalculationPopup({ selection, attempt, market, client, onClose }: {
  selection: CsvCalculationSelection; attempt: number; market: BoardMarket; client: typeof apiService; onClose: () => void;
}) {
  const [calculation, setCalculation] = useState<CsvCalculation>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    scorecardApi(client, market).csvCalculation(attempt, selection.listing, selection.factor, controller.signal)
      .then(data => { if (!controller.signal.aborted) setCalculation(data); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason)); });
    return () => controller.abort();
  }, [attempt, client, market, retry, selection.factor, selection.listing]);

  const factor = selection.factor ? calculation?.factors[0] : undefined;
  return <Popup title={selection.factor ? "Calculation of the factor score" : "Calculation of the CSV score"}
    eyebrow={selection.listing + " · " + selection.column} footerNote={"Saved attempt #" + attempt} onClose={onClose}>
    {error ? <p role="alert">{error}{" "}<button type="button" className={csvCalculationTrigger} onClick={() => {
      setError("");
      setRetry(value => value + 1);
    }}>Retry</button></p> : !calculation ? <p role="status">Loading saved calculation…</p> : <>
      <div>
        <p className="text-slate-600">{calculation.company} · {calculation.input_source}
          {calculation.data_as_of && " · " + formatApiTimestamp(calculation.data_as_of)}</p>
        <p className="text-2xl font-semibold">{(factor?.score ?? calculation.score).toFixed(2)} / 100</p>
      </div>
      {factor ? <>
        {factor.components?.map(part => <section key={part.label} className="space-y-2 rounded-lg border border-slate-200 p-3">
          <h3 className="font-semibold">{part.label} · {number(part.share * 100)}% of factor</h3>
          <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {part.keys.map(key => {
              const input = calculation.inputs[key];
              return <div key={key} className="flex justify-between gap-2">
                <dt>{input.label.replace(/\s*\((?:Rs\. Cr\.|USD Million)\)$/, "")}</dt>
                <dd>{input.value === null ? "Missing" : format(input.value, input.unit, calculation.currency)}</dd>
              </div>;
            })}
          </dl>
          <Rule part={part} currency={calculation.currency}/>
          {part.value !== null && <p>Calculated input · {format(part.value, part.unit, calculation.currency)}</p>}
          {part.value !== null && part.bounds && <p className="text-slate-700">
            100 × clamp(({format(part.value, part.unit, calculation.currency)} − {format(part.bounds[0], part.unit, calculation.currency)})
            ÷ ({format(part.bounds[1], part.unit, calculation.currency)} − {format(part.bounds[0], part.unit, calculation.currency)}), 0, 1) = {number(part.score)}
          </p>}
          {part.decision && <p>{part.decision}</p>}
          <p className="font-medium">{number(part.score)} × {number(part.share * 100)}% = {number(part.score * part.share)} points</p>
        </section>)}
        <p>The component points add to {number(factor.score)}. At its saved {number(factor.weight)}% weight this factor contributes {number(factor.contribution)} points to the CSV score.</p>
      </> : <>
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead><tr>{["Factor", "Score /100", "Saved weight", "Points contributed"].map(label =>
              <th key={label} scope="col" className="px-2 py-2">{label}</th>)}</tr></thead>
            <tbody>{calculation.factors.map(row => <tr key={row.id} className="border-t">
              <th scope="row" className="px-2 py-1.5 font-medium">{row.label}</th>
              <td className="px-2 py-1.5 tabular-nums">{number(row.score)}</td>
              <td className="px-2 py-1.5 tabular-nums">{number(row.weight)}%</td>
              <td className="px-2 py-1.5 tabular-nums">{number(row.contribution)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="font-medium">Total {number(calculation.unrounded_score)} → {calculation.score.toFixed(2)} / 100</p>
        <p>The scorecard sums the unrounded contributions, then rounds the total to two decimals.</p>
      </>}
    </>}
  </Popup>;
}
