"use client";
import { AuthContext } from "@/hooks/useAuth";
import { DashboardPreferences, useDashboardPreference } from "../../dashboard/preferences";
import {
  useEffect,
  useContext,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ist } from "../../dashboard/distributions/model";
import { formatSession } from "../../dashboard/performance/model";
import { balanceTotal } from "../../dashboard/_components/dashboardBalances";
import { BrokerDistributions } from "./BrokerDistributions";
import { CaptureHistory } from "./CaptureHistory";
import { Holdings } from "./Holdings";
import { RiskMonitor } from "./RiskMonitor";
import { money, percentage, type Portfolio } from "./portfolio";
import s from "./portfolio.module.css";

const labels = {
  overview: "Overview",
  distributions: "Distributions",
  holdings: "Holdings",
  sources: "Sources and freshness",
};
type Tab = keyof typeof labels;
function readTab(): Tab {
  const raw = window.location.hash.replace("#portfolio-", "");
  return Object.prototype.hasOwnProperty.call(labels, raw)
    ? (raw as Tab)
    : "overview";
}
function subscribeHash(notify: () => void) {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
}
function SnapshotAge({ at }: { at: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(id);
  }, []);
  const minutes = Math.floor((now - Date.parse(at)) / 60000);
  return Number.isFinite(minutes) && minutes >= 0 ? (
    <span>
      {Math.floor(minutes / 60)}h {minutes % 60}m old
    </span>
  ) : null;
}
function Reconciliation({
  p,
  compact = false,
}: {
  p: Portfolio;
  compact?: boolean;
}) {
  return (
    <table>
      <thead>
        <tr>
          <th>Metric</th>
          {!compact && (
            <>
              <th>Snapshot</th>
              <th>Parsed</th>
            </>
          )}
          <th>Delta</th>
        </tr>
      </thead>
      <tbody>
        {p.reconciliation?.map((r) => {
          const format = (v: number | null) =>
            r.label === "Holdings Count"
              ? String(v ?? "—")
              : money(p.market, v);
          return (
            <tr key={r.label}>
              <td>{r.label}</td>
              {!compact && (
                <>
                  <td>{format(r.summary_value)}</td>
                  <td>{format(r.parsed_value)}</td>
                </>
              )}
              <td>{format(r.delta)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
function Movers({ p, open }: { p: Portfolio; open: (symbol: string) => void }) {
  const india = p.market === "india";
  const [basis, setBasis] = useState("amount");
  const rows = p.rows
    .map((r) => ({ r, n: india ? r.day : basis === "percent" ? r.pct : r.pnl }))
    .filter((x) => x.n != null && Number.isFinite(x.n))
    .sort((a, b) => b.n! - a.n!);
  const nonzero = rows.filter((x) => x.n !== 0),
    scale = Math.max(0, ...nonzero.map((x) => Math.abs(x.n!)));
  return (
    <section className={s.card}>
      <div className={s.tools}>
        <h3>{india ? "Day change by holding" : "Unrealised P&L by holding"}</h3>
        {!india && (
          <select
            aria-label="Movers basis"
            value={basis}
            onChange={(e) => setBasis(e.target.value)}
          >
            <option value="amount">USD</option>
            <option value="percent">P&L %</option>
          </select>
        )}
      </div>
      <div className={s.movers}>
        {nonzero.map(({ r, n }, i) => (
          <button key={r.symbol + i} onClick={() => open(r.symbol)}>
            <span>{r.symbol}</span>
            <i aria-hidden="true">
              <b
                style={{
                  left: n! > 0 ? "50%" : 50 - (50 * Math.abs(n!)) / scale + "%",
                  width: (50 * Math.abs(n!)) / scale + "%",
                  background: n! > 0 ? "#429384" : "#bc7773",
                }}
              />
            </i>
            <strong>
              {n! > 0 ? "+" : ""}
              {basis === "percent" && !india
                ? percentage(n)
                : money(p.market, n)}
            </strong>
          </button>
        ))}
      </div>
      <small>
        {rows.length - nonzero.length} flat · {p.rows.length - rows.length}{" "}
        unavailable
      </small>
    </section>
  );
}

function PortfolioView({
  p,
  select,
  selecting,
  actions,
  sourceDetails,
  error,
}: {
  p: Portfolio;
  select: (key: string) => void;
  selecting: boolean;
  actions?: ReactNode;
  sourceDetails?: ReactNode;
  error?: string | null;
}) {
  const tab = useSyncExternalStore(
    subscribeHash,
    readTab,
    () => "overview" as Tab,
  );
  const [visible, setVisible] = useDashboardPreference<boolean>("numbers", true),
    [query, setQuery] = useState("");
  function navigate(next: Tab) {
    const hash =
      next === "overview" ? "#broker-portfolio" : "#portfolio-" + next;
    if (window.location.hash !== hash) window.location.assign(hash);
  }
  function open(symbol: string) {
    setQuery(symbol);
    navigate("holdings");
  }
  const india = p.market === "india",
    cashName = india ? "Available margin" : "Wallet",
    portfolioName = india ? "Equity holdings" : "Holdings";
  const total = balanceTotal(p.balance),
    val = p.balance.portfolio?.value,
    cash = p.balance.cash?.value;
  const share =
    total != null && total > 0 && val != null ? (100 * val) / total : null;
  const ranked = p.rows
    .filter((r) => r.value != null)
    .toSorted((a, b) => b.value! - a.value!);
  const choices = p.history.toSorted(
    (a, b) => Date.parse(b.at) - Date.parse(a.at),
  );
  return (
    <div className={s.board} data-market={p.market}>
      <div className={s.tools}>
        <div>
          <p>
            Saved snapshot · {ist(p.at)} · <SnapshotAge at={p.at} />
          </p>
          {p.marketSessionDate && (
            <p>Trading session <time dateTime={p.marketSessionDate}>{formatSession(p.marketSessionDate)}</time></p>
          )}
        </div>
        <div className={s.actions}>
          {actions}
          <button aria-pressed={!visible} onClick={() => setVisible(!visible)}>
            {visible ? "Hide values" : "Show values"}
          </button>
        </div>
      </div>
      <Tabs className="flex-col min-w-0" value={tab} onValueChange={(v) => navigate(v as Tab)}>
        <TabsList className={s.tabs} aria-label="Broker portfolio sections">
          {(Object.entries(labels) as [Tab, string][]).map(([k, l]) => (
            <TabsTrigger key={k} value={k}>
              {l}
            </TabsTrigger>
          ))}
        </TabsList>
        <div className={s.tools}>
          <label>
            Saved capture{" "}
            <select
              aria-label="Saved capture"
              value={p.key}
              disabled={selecting}
              onChange={(e) => select(e.target.value)}
            >
              {!choices.some((h) => h.key === p.key) && (
                <option value={p.key}>{ist(p.at)}</option>
              )}
              {choices.map((h) => (
                <option key={h.key} value={h.key}>
                  {ist(h.at)}
                  {!india ? " · #" + h.key : ""}
                </option>
              ))}
            </select>
          </label>
          {selecting && <span role="status">Loading selected capture…</span>}
        </div>
        {error && <p role="alert">{error}</p>}
        {!visible ? (
          <div className={s.card} role="status">
            Portfolio values hidden. Select Show values to inspect this capture.
          </div>
        ) : (
          <>
            <TabsContent value="overview" className={s.stack}>
              <div className={s.hero}>
                <div>
                  <h2>
                    {portfolioName} + {cashName.toLowerCase()}
                  </h2>
                  <strong>{money(p.market, total)}</strong>
                  <p>
                    {india
                      ? "Equity holdings include shares awaiting settlement (T1)"
                      : "Saved US portfolio · USD"}
                  </p>
                </div>
                <div className={s.composition}>
                  {share != null &&
                    cash != null &&
                    cash >= 0 &&
                    val != null &&
                    val >= 0 && (
                      <div
                        aria-hidden="true"
                        className={s.ring}
                        style={{
                          background:
                            "conic-gradient(var(--broker-accent) 0 " +
                            share +
                            "%, #d0ae5b " +
                            share +
                            "% 100%)",
                        }}
                      />
                    )}
                  <table>
                    <tbody>
                      {[
                        [portfolioName, val, p.balance.portfolio?.at],
                        [cashName, cash, p.balance.cash?.at],
                      ].map(([label, v, at]) => (
                        <tr key={label}>
                          <td>
                            {label}
                            {at && at !== p.at ? (
                              <small>{ist(String(at))}</small>
                            ) : null}
                          </td>
                          <td>
                            {money(p.market, typeof v === "number" ? v : null)}
                          </td>
                          <td>
                            {total != null && total > 0 && typeof v === "number"
                              ? percentage((v * 100) / total)
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              {total == null && (
                <p role="status">
                  A saved holdings value and cash balance are required for the
                  combined total.
                </p>
              )}
              <div className={s.metrics}>
                {p.metrics.map((m) => (
                  <div key={m.label} className={s.card}>
                    <small>{m.label}</small>
                    <b>
                      {typeof m.value === "string"
                        ? m.value
                        : money(p.market, m.value)}
                    </b>
                    {m.hint && <small>{m.hint}</small>}
                  </div>
                ))}
              </div>
              <div className={s.grid}>
                <CaptureHistory p={p} select={select} />
                <section className={s.card}>
                  <h3>
                    {india ? "Largest holdings" : "Reconciliation"}
                  </h3>
                  {india ? (
                    <table>
                      <tbody>
                        {ranked.slice(0, 5).map((r) => (
                          <tr key={r.exchange + r.symbol}>
                            <td>
                              <button onClick={() => open(r.symbol)}>
                                {r.symbol}
                              </button>
                            </td>
                            <td>{money(p.market, r.value)}</td>
                            <td>{percentage(r.weight)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <Reconciliation p={p} compact />
                  )}
                  <button
                    onClick={() => {
                      setQuery("");
                      navigate(india ? "holdings" : "sources");
                    }}
                  >
                    {india ? "View all holdings" : "Review source differences"}{" "}
                    ›
                  </button>
                </section>
              </div>
              {!!p.warnings.length && (
                <button
                  className={s.notice}
                  onClick={() => navigate("sources")}
                >
                  Review source · {p.warnings[0]}
                </button>
              )}
              <Movers p={p} open={open} />
            </TabsContent>
            <TabsContent value="distributions">
              <BrokerDistributions
                key={p.market + p.key + p.at}
                p={p}
                openRow={open}
              />
            </TabsContent>
            <TabsContent value="holdings" className={s.stack}>
              <RiskMonitor key={`${p.market}-${p.key}-${p.at}`} market={p.market} captureKey={p.key} capturedAt={p.at} latest={p.latest} />
              <Holdings p={p} query={query} onQuery={setQuery} />
            </TabsContent>
            <TabsContent value="sources" className={s.stack}>
              <section className={s.card}>
                <h2>Sources and freshness</h2>
                <p>
                  {p.source} · Captured {ist(p.at)} · <SnapshotAge at={p.at} />
                </p>
                <p>
                  {portfolioName} captured {ist(p.balance.portfolio?.at)} ·{" "}
                  {cashName} captured {ist(p.balance.cash?.at)}
                </p>
                {p.warnings.map((v, i) => (
                  <p className={s.notice} key={i}>
                    {v}
                  </p>
                ))}
                {p.reconciliation && (
                  <>
                    <h3>Reconciliation</h3>
                    <p>
                      Delta is the saved source amount less the sum of parsed
                      holdings.
                    </p>
                    <Reconciliation p={p} />
                  </>
                )}
              </section>
              {sourceDetails}
            </TabsContent>
          </>
        )}
      </Tabs>
    </div>
  );
}

export function BrokerPortfolio(props: React.ComponentProps<typeof PortfolioView>) {
  const owner = useContext(AuthContext)?.user?.id;
  const view = <PortfolioView {...props} />;
  return owner == null ? view : <DashboardPreferences key={owner} owner={owner}>{view}</DashboardPreferences>;
}
