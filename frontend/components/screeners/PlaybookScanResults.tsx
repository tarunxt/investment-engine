"use client";

import { useEffect, useState } from "react";
import { portfolioCsvApi, scanCsvPath, type CsvClient, type PortfolioCsvDataset, type PortfolioCsvUpload } from "./csvScreener";
import type { PlaybookScan } from "@/lib/screenerLibrary";
import { PortfolioCsvTable } from "./PortfolioCsvTable";

export function PlaybookScanResults({ client, scan, record }: { client: CsvClient; scan: PlaybookScan; record?: number }) {
  const [result, setResult] = useState<PortfolioCsvDataset | null>();
  const [issue, setIssue] = useState("");
  useEffect(() => {
    let active = true;
    const base = portfolioCsvApi("india");
    const id = record ? Promise.resolve(record)
      : client.get<PortfolioCsvUpload[]>(scanCsvPath(base, scan)).then(items => items[0]?.id);
    id.then(id => id ? client.get<PortfolioCsvDataset>(scanCsvPath(base + "/" + id, scan)) : null)
      .then(data => { if (active) setResult(data); })
      .catch(error => { if (active) setIssue(String(error)); });
    return () => { active = false; };
  }, [client, record, scan]);
  if (issue) return <p role="alert" className="text-sm text-rose-800">{issue}</p>;
  if (result === undefined) return <p role="status" className="text-sm">Loading Screener.in results…</p>;
  if (!result) return <p className="text-sm">No Screener.in capture has been published for this scan.</p>;
  return <PortfolioCsvTable data={result} market="india"/>;
}
