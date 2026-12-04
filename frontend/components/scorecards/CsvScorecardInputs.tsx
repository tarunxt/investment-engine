"use client";

import { useState } from "react";
import { FrozenPortfolioCsv } from "@/components/screeners/PortfolioCsvTable";
import { formatApiTimestamp } from "@/lib/datetime";
import type { SourceDetail } from "@/lib/independentScorecards";

export function CsvScorecardInputs({ manifest, market }: { manifest: SourceDetail["manifest"]; market: "india" | "us" }) {
  const [listing, setListing] = useState("");
  const stocks = manifest.stocks.filter(stock => stock.csv_inputs && Object.keys(stock.csv_inputs).length > 0);
  const selected = stocks.find(stock => stock.listing === listing) ?? stocks[0];
  return <>
    {Object.entries(manifest.screener_runs ?? {}).map(([reference, { csv }]) => csv?.portfolio_upload_id &&
      <FrozenPortfolioCsv key={reference} source={csv} market={market} />)}
    {selected && <details className="rounded-lg border border-slate-200 bg-slate-50 p-3">
      <summary className="cursor-pointer text-sm font-medium">Imported CSV parameters · {stocks.length} listings</summary>
      <label className="my-3 block text-sm">Listing
        <select className="ml-2 rounded border border-slate-300 bg-white p-1" value={selected.listing} onChange={event => setListing(event.target.value)}>
          {stocks.map(stock => <option key={stock.listing} value={stock.listing}>{stock.listing}</option>)}
        </select>
      </label>
      {Object.entries(selected.csv_inputs ?? {}).map(([reference, row]) => {
        const run = manifest.screener_runs?.[reference]?.csv;
        if (!run) return null;
        return <section key={reference} className="space-y-2 text-sm">
          <h3 className="break-all font-medium">{run.filename}</h3>
          <p className="text-slate-600">{run.source} · Row {row.line} · Uploaded {formatApiTimestamp(run.uploaded_at)}</p>
          <p className="text-slate-600">{row.as_of ? `Data from ${formatApiTimestamp(row.as_of)}` : "Data timestamp unspecified"}
            {row.reported_listing && row.reported_listing !== selected.listing && ` · Reported listing ${row.reported_listing}`}</p>
          <div className="max-h-64 overflow-auto rounded-md border bg-white">
            <table className="w-full text-left">
              <thead className="sticky top-0 bg-slate-100"><tr>{["Parameter", "Value", "Unit", "Origin"].map(header => <th key={header} scope="col" className="px-2 py-1">{header}</th>)}</tr></thead>
              <tbody>{run.columns.map((column, index) => <tr key={index} className="border-t">
                <th scope="row" className="break-words px-2 py-1 font-medium">{column.name}</th>
                <td className="break-words px-2 py-1">{row.values[index] ?? "—"}</td>
                <td className="px-2 py-1">{row.units[index] ?? "—"}</td>
                <td className="px-2 py-1">{row.values[index] == null ? "Missing" : "Imported"}</td>
              </tr>)}</tbody>
            </table>
          </div>
        </section>;
      })}
    </details>}
  </>;
}
