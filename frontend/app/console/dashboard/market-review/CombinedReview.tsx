"use client";

import styles from "./review.module.css";
import { ImpactBadge, type Impact } from "./ImpactBadge";
import { observationView, sectionView, textView } from "./legacyImpact";

type Observation = {
  subject: string;
  fact: string;
  interpretation: string;
  uncertainty: string;
  sources: string[];
  as_of: string;
  severity?: string;
  impact?: Impact | null;
  materiality?: "material" | "immaterial" | "unresolved" | null;
  materiality_reason?: string | null;
};
type Feed = { status: string; as_of: string | null; detail: string };
type Portfolio = {
  captured_at: string | null;
  freshness: string;
  holdings_count: number | null;
  listings: string[];
  checked: Record<string, string[]>;
  partial_checks?: Record<string, {sources: string[]; gap: string}>;
  coverage: string;
  coverage_note: string;
  notifications: Feed;
  threats: Feed;
  items: Observation[];
};
export type Portfolios = Record<"india" | "us", Portfolio>;
export type USMarket = {
  session: string;
  context: string;
  context_impact?: Impact | null;
  section_impacts?: Record<string, Impact>;
  sections: Record<string, Observation[]>;
  gaps: Record<string, string>;
};
const time = (at: string | null) =>
  at
    ? new Date(at).toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }) + " IST"
    : "Unavailable";
const severity = ["Urgent", "High", "Watch", "Information"];
const labels: Record<string, string> = {
  indices: "Indices",
  macro: "Macro & policy",
  global: "Global cues",
  sectors: "Sector developments",
  stocks: "Stock news",
  risks: "Risks",
  watchlist: "Watchlist",
};

function EvidenceTable({ rows, section }: { rows: Observation[]; section?: string }) {
  return (
    <div className={styles.scroll}>
      <table>
        <thead>
          <tr>
            {[
              "Subject",
              "Verified fact",
              "Why it matters",
              "Impact · inference",
              "Uncertainty",
              "Observed at",
              "Evidence",
            ].map((h) => (
              <th scope="col" key={h}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <th scope="row">
                {r.subject}
                {r.severity && (
                  <small className={styles.severity}>{r.severity}</small>
                )}
              </th>
              <td>{r.fact}</td>
              <td>{r.interpretation}{r.materiality && r.materiality_reason && <p><b>{r.materiality === "unresolved" ? "Materiality unresolved" : r.materiality === "immaterial" ? "Routine / immaterial" : "Materiality"}</b> · {r.materiality_reason}</p>}</td>
              <td><ImpactBadge {...observationView(r,section)} /></td>
              <td>{r.uncertainty}</td>
              <td>{time(r.as_of)}</td>
              <td>
                {r.sources.map((url, n) => (
                  <a key={n} href={url} target="_blank" rel="noreferrer">
                    {new URL(url).hostname}{" "}
                  </a>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PortfolioReview({ portfolios }: { portfolios: Portfolios }) {
  return (
    <section className={styles.reviewSection}>
      <h2>My Portfolio Review</h2>
      {(["india", "us"] as const).map((m) => {
        const p = portfolios[m];
        const partial = p.partial_checks ?? {};
        const checked = Object.keys(p.checked).length;
        const partialCount = Object.keys(partial).length;
        const unresolved = p.holdings_count === null ? null : Math.max(0, p.holdings_count - p.listings.length);
        const items = [...p.items].sort(
          (a, b) =>
            severity.indexOf(a.severity!) - severity.indexOf(b.severity!) ||
            Date.parse(b.as_of) - Date.parse(a.as_of),
        );
        // Hide only an explicitly assessed routine item; unknown and high/urgent
        // evidence stays visible. Do not infer materiality from direction or filing type.
        const routine = (r: Observation) => r.materiality === "immaterial" && Boolean(r.materiality_reason?.trim()) &&
          (r.severity === "Information" || r.severity === "Watch");
        const routineItems = items.filter(routine);
        const materialItems = items.filter(r => !routine(r));
        return (
          <article className={styles.panel} key={m}>
            <h3>{m === "india" ? "Zerodha India" : "INDmoney US"}</h3>
            <p>
              <b>{p.coverage}</b> · {checked} fully checked / {p.holdings_count ?? "unknown"} holdings · {partialCount} partially checked · {Math.max(0, p.listings.length - checked - partialCount)} reconciled without recorded coverage checks · {unresolved ?? "unknown"} unresolved identities · {p.freshness} snapshot
              · {time(p.captured_at)}
            </p>
            <p>{p.coverage_note}</p>
            {materialItems.length ? (
              <EvidenceTable rows={materialItems} />
            ) : (
              <p>
                {p.coverage === "verified"
                  ? "No material updates across verified holdings."
                  : "No qualifying material item in the recorded observations; material updates could not be ruled out."}
              </p>
            )}
            {routineItems.length > 0 && <details>
              <summary>Routine disclosures retained for audit ({routineItems.length})</summary>
              <p>Explicitly assessed as having no significant market, technical or fundamental implication. Original observations and source links retained; excluded from the main news table.</p>
              <EvidenceTable rows={routineItems} />
            </details>}
            <details>
              <summary>
                Holdings and source coverage ({p.holdings_count ?? "unknown"} holdings; {p.listings.length} reconciled)
              </summary>
              {unresolved !== null && unresolved > 0 && <p><b className={styles.caution}>{unresolved} unresolved holding{unresolved === 1 ? "" : "s"}</b> · Exact listing identity unavailable; excluded from issuer research, not marked quiet.</p>}
              <ul>
                {p.listings.map((l) => (
                  <li key={l}>
                    {l} ·{" "}
                    {p.checked[l]?.length || partial[l]?.sources.length
                      ? <><span className={p.checked[l]?.length ? styles.positive : styles.caution}>{p.checked[l]?.length ? "Fully checked" : "Partial"}</span>{" "}{(p.checked[l] ?? partial[l].sources).map((url, i) => (
                          <a
                            key={i}
                            href={url}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Source {i + 1}{" "}
                          </a>
                        ))}{partial[l] && <span> · {partial[l].gap}</span>}</>
                      : p.items.some(item => item.subject === l)
                        ? <span className={styles.caution}>Cited observation only · full source coverage unassessed</span>
                        : <span className={styles.neutral}>Unassessed · no recorded research evidence</span>}
                  </li>
                ))}
              </ul>
            </details>
            <details>
              <summary>Notifications and Threat Analysis</summary>
              {[
                ["Notifications", p.notifications],
                ["Threat Analysis", p.threats],
              ].map(([label, value]) => {
                const feed = value as Feed;
                return (
                  <p key={String(label)}>
                    <b>{String(label)}</b> · <span className={String(label) === "Notifications" ? styles.neutral : feed.status === "completed" ? styles.positive : styles.caution}>{String(label) === "Notifications" && feed.status === "checked" ? "Ledger read only" : feed.status}</span> · {time(feed.as_of)}
                    <br />
                    {feed.detail}
                  </p>
                );
              })}
              <p><a href={`/console/${m === "india" ? "zerodha" : "indmoney-us"}#exit-scans`}>Open current Exit Scans and historical evidence</a></p>
            </details>
          </article>
        );
      })}
    </section>
  );
}
export function USReview({ market }: { market: USMarket }) {
  return (
    <section className={styles.reviewSection}>
      <h3>United States</h3>
      <p>Latest completed cash session · {market.session}</p>
      <p><ImpactBadge {...textView(market.context_impact,market.context)} /> {market.context}</p>
      {Object.entries(labels).map(([key, label]) => (
        <section className={styles.panel} key={key}>
          <h3>{label} <ImpactBadge {...sectionView(market.section_impacts?.[key],market.sections[key].map(r=>observationView(r,key)))} /></h3>
          {market.sections[key].length ? (
            <EvidenceTable rows={market.sections[key]} section={key} />
          ) : (
            <p>{market.gaps[key]}</p>
          )}
        </section>
      ))}
    </section>
  );
}
