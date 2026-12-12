"use client";

import { useEffect, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { money, type Portfolio } from "./portfolio";
import s from "./portfolio.module.css";

type Source = {
  listing: string;
  status: string;
  reason: string;
  source_url: string | null;
  received_at: string | null;
};

type Exposure = Source & {
  published_at: string;
  earliest_execution_at: string | null;
  quote_at: string | null;
  gap_percent: number | null;
  spread: number | null;
};

type HeldRisk = Source & {
  as_of: string | null;
  support: number | null;
  volume_ratio: number | null;
};

type RiskWindow<T> = {
  cutoff: string;
  session_date: string;
  coverage: { checked: number; holdings: number };
  rows: T[];
};

type BrokerRisk = {
  overnight_enabled: boolean;
  held_enabled: boolean;
  overnight: RiskWindow<Exposure> | null;
  held: RiskWindow<HeldRisk> | null;
};

function dateLabel(value: string | null, market: Portfolio["market"]) {
  const parsed = value ? new Date(value) : null;
  if (!parsed || !Number.isFinite(parsed.valueOf())) return "Unavailable";
  return new Intl.DateTimeFormat("en-IN", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    timeZone: market === "india" ? "Asia/Kolkata" : "America/New_York",
    timeZoneName: "short",
  }).format(parsed);
}

function RiskSource({ url }: { url: string | null }) {
  return url?.startsWith("https://") ? (
    <a href={url} target="_blank" rel="noreferrer">Source ↗</a>
  ) : null;
}

function RiskCoverage({ value, market }: { value: RiskWindow<unknown>; market: Portfolio["market"] }) {
  return (
    <p>
      Decision cutoff {dateLabel(value.cutoff, market)} · Coverage {value.coverage.checked}/{value.coverage.holdings} holdings
    </p>
  );
}

export function RiskMonitor({ market, captureKey, capturedAt, latest }: {
  market: Portfolio["market"];
  captureKey: string;
  capturedAt: string;
  latest: boolean;
}) {
  const [state, setState] = useState<{ result: BrokerRisk | null; error: boolean } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let next: ReturnType<typeof setTimeout> | undefined;
    async function refresh() {
      try {
        const result = await apiService.get<BrokerRisk>(URLs.dashboard.portfolioRisk(market, captureKey, capturedAt),
          { signal: controller.signal });
        if (!controller.signal.aborted) setState({ result, error: false });
      } catch {
        if (!controller.signal.aborted) setState((previous) => ({ result: previous?.result ?? null, error: true }));
      } finally {
        if (latest && !controller.signal.aborted) next = setTimeout(refresh, 60_000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(next);
    };
  }, [market, captureKey, capturedAt, latest]);

  const overnightEnabled = state?.result?.overnight_enabled !== false;
  const heldEnabled = state?.result?.held_enabled !== false;
  if (!overnightEnabled && !heldEnabled) return null;
  const overnight = state?.result?.overnight;
  const held = state?.result?.held;
  const heldAlerts = held?.rows.filter((row) => row.status !== "No alert");
  return (
    <section className={`${s.card} ${s.riskMonitor}`} aria-label="Risk Monitor">
      <div className={s.tools}>
        <h3>Risk Monitor</h3>
        <small>Holdings capture {dateLabel(capturedAt, market)}</small>
      </div>
      {!state && <p role="status">Loading saved risk checks…</p>}
      {state?.error && <p role="status">The saved risk checks could not be refreshed.</p>}
      <Tabs key={String(overnightEnabled)} defaultValue={overnightEnabled ? "overnight" : "held"} className="flex-col min-w-0">
        <TabsList className={s.tabs} aria-label="Portfolio risk checks">
          {overnightEnabled && <TabsTrigger value="overnight">Overnight exposure</TabsTrigger>}
          {heldEnabled && <TabsTrigger value="held">Held-position risk</TabsTrigger>}
        </TabsList>
        <TabsContent value="overnight">
          {overnight ? (
            <div className={s.stack}>
              <RiskCoverage value={overnight} market={market} />
              {overnight.rows.length ? (
                <div className={s.riskTable}>
                  <table>
                    <thead><tr><th>Holding</th><th>Alert</th><th>Evidence</th><th>Earliest session</th></tr></thead>
                    <tbody>
                      {overnight.rows.map((row) => (
                        <tr key={`${row.listing}-${row.source_url}`}>
                          <td>{row.listing}</td>
                          <td>{row.status}</td>
                          <td>
                            {row.reason}
                            <small>Published {dateLabel(row.published_at, market)} · Received {dateLabel(row.received_at, market)}</small>
                            <RiskSource url={row.source_url} />
                          </td>
                          <td>{dateLabel(row.earliest_execution_at, market)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <p role="status">{overnight.coverage.checked
                ? "No qualifying events in the verified sources for this cutoff."
                : "Verified overnight event coverage is unavailable for this cutoff."}</p>}
              <details>
                <summary>Source coverage</summary>
                <p>Issuer releases use verified {market === "india" ? "exchange notices" : "SEC filings"}.</p>
                <ul>
                  <li>Scheduled earnings calendar · Feed unavailable</li>
                  <li>Index event calendar · Feed unavailable</li>
                  <li>Sector shocks · Verified exposure feed unavailable</li>
                  <li>Pre-open price gap and spread · Unavailable</li>
                </ul>
              </details>
            </div>
          ) : state && <p role="status">A saved pre-open check is unavailable for this holdings capture.</p>}
        </TabsContent>
        <TabsContent value="held">
          {held ? (
            <div className={s.stack}>
              <RiskCoverage value={held} market={market} />
              {heldAlerts?.length ? (
                <div className={s.riskTable}>
                  <table>
                    <thead><tr><th>Holding</th><th>Alert</th><th>Reason</th><th>Support</th></tr></thead>
                    <tbody>
                      {heldAlerts.map((row) => (
                        <tr key={row.listing}>
                          <td>{row.listing}</td>
                          <td>{row.status}</td>
                          <td>
                            {row.reason}
                            {row.volume_ratio != null && <small>{row.volume_ratio.toFixed(2)}× prior average volume</small>}
                            {row.as_of && <small>Completed session {dateLabel(row.as_of, market)}</small>}
                            <RiskSource url={row.source_url} />
                          </td>
                          <td>{money(market, row.support)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <p role="status">{held.coverage.checked
                ? "No qualifying support warning in the verified history."
                : "Comparable completed price history is unavailable."}</p>}
            </div>
          ) : state && <p role="status">A saved downside check is unavailable for this holdings capture.</p>}
        </TabsContent>
      </Tabs>
    </section>
  );
}
