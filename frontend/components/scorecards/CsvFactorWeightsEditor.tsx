"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { portfolioCsvHref } from "@/components/screeners/csvScreener";
import { boardApi, csvScorecardId, playbookScorecardScans, type BoardMarket, type CsvFactorWeights } from "@/lib/scorecardBoard";
import { screenerHref } from "@/lib/screenerLibrary";
import type { apiService } from "@/services/api";

import { CsvFactorMethodPopup, csvCalculationTrigger } from "./CsvCalculationPopup";

const toStrings = (weights: Record<string, number>) =>
  Object.fromEntries(Object.entries(weights).map(([id, weight]) => [id, String(weight)]));

export function CsvFactorWeightsEditor({ client, market = "india", card = csvScorecardId, inputs }: {
  client: Pick<typeof apiService, "get" | "post">; market?: BoardMarket; card?: string; inputs?: string;
}) {
  const api = useMemo(() => boardApi(client, market), [client, market]);
  const [factor, showFactor] = useState<{id: string; label: string}>();
  const [settings, setSettings] = useState<CsvFactorWeights>();
  const [values, setValues] = useState<Record<string, string>>({});
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    void api.csvWeights(card).then(data => {
      if (!active) return;
      setSettings(data);
      setValues(toStrings(data.weights));
      setError("");
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [api, card, retry]);

  const points = Object.values(values).reduce((total, weight) => total + Math.round(Number(weight) * 100), 0);
  const valid = points === 10000 && settings?.factors.every(({id}) =>
    /^\d{1,3}(\.\d{1,2})?$/.test(values[id] ?? "") && Number(values[id]) <= 100);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings || !valid || busy) return;
    setBusy(true);
    setError("");
    setStatus("");
    try {
      const data = await api.saveCsvWeights(settings.version, Object.fromEntries(
        settings.factors.map(({id}) => [id, Number(values[id])]),
      ), card);
      setSettings(data);
      setValues(toStrings(data.weights));
      setStatus("Factor weights saved for the next scorecard run.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const scan = playbookScorecardScans[card];
  return <section className="space-y-3 rounded-xl border bg-white p-5">
    <h2 className="font-semibold">Inputs and factor weights</h2>
    <p className="text-sm text-slate-600">{inputs ?? "Uses the frozen Fresh Scan and the 33-input CSV for Stage 1 holdings."}</p>
    <Link className="text-sm font-medium text-indigo-700 underline" href={scan ? screenerHref("og", scan) : portfolioCsvHref(market === "india" ? "india" : "us")}>
      {scan ? "Open matching screener" : "View GPT inject Screener output 2"}
    </Link>
    {error && <p role="alert" className="text-sm text-red-700">{error}{" "}
      <button type="button" className="underline" disabled={busy} onClick={() => setRetry(current => current + 1)}>Reload</button>
    </p>}
    {!settings && !error && <p role="status" className="text-sm">Loading factor weights…</p>}
    {settings && <form className="space-y-3" onSubmit={save}>
      <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
        {settings.factors.map(({id, label}) => <div key={id} className="flex items-center justify-between gap-2 text-sm">
          <button type="button" aria-haspopup="dialog" className={csvCalculationTrigger + " text-left"}
            onClick={() => showFactor({id, label})}>{label}</button>
          <span className="inline-flex items-center gap-1">
            <input className="w-20 rounded-md border border-slate-300 px-2 py-1 text-right" aria-label={label + " weight (%)"}
              inputMode="decimal" disabled={busy} value={values[id] ?? ""}
              onChange={event => {
                setValues(current => ({...current, [id]: event.target.value}));
                setStatus("");
              }} /> %
          </span>
        </div>)}
      </div>
      <div className="flex flex-wrap items-center gap-3 border-t pt-3 text-sm">
        <strong>Total {(Number.isFinite(points) ? points / 100 : 0).toFixed(2)}%</strong>
        <button type="button" disabled={busy} className="rounded-md border px-3 py-1.5" onClick={() => {
          setValues(toStrings(settings.defaults));
          setStatus("");
        }}>Restore defaults</button>
        <button type="submit" disabled={!valid || busy}
          className="rounded-md bg-indigo-700 px-3 py-1.5 text-white disabled:opacity-50">Save factor weights</button>
      </div>
      {!valid && <p className="text-sm text-slate-600">Enter weights from 0 to 100, with up to two decimal places, totalling 100%.</p>}
      {status && <p role="status" className="text-sm text-emerald-800">{status}</p>}
    </form>}
    {factor && settings?.calculation?.factors[factor.id] && <CsvFactorMethodPopup label={factor.label}
      components={settings.calculation.factors[factor.id]} fields={settings.calculation.fields}
      currency={market === "india" ? "INR" : "USD"} onClose={() => showFactor(undefined)}/>}
  </section>;
}
