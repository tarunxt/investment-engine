"use client";

import styles from "./review.module.css";

type Observation = {
  subject: string;
  fact: string;
  interpretation: string;
  uncertainty: string;
  sources: string[];
  as_of: string;
  severity?: string;
};
type Feed = { status: string; as_of: string | null; detail: string };
type Portfolio = {
  captured_at: string | null;
  freshness: string;
  holdings_count: number | null;
  listings: string[];
  checked: Record<string, string[]>;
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

function EvidenceTable({ rows }: { rows: Observation[] }) {
  return (
    <div className={styles.scroll}>
      <table>
        <thead>
          <tr>
            {[
              "Subject",
              "Verified fact",
              "Why it matters",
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
              <td>{r.interpretation}</td>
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
        const items = [...p.items].sort(
          (a, b) =>
            severity.indexOf(a.severity!) - severity.indexOf(b.severity!) ||
            Date.parse(b.as_of) - Date.parse(a.as_of),
        );
        return (
          <article className={styles.panel} key={m}>
            <h3>{m === "india" ? "Zerodha India" : "INDmoney US"}</h3>
            <p>
              <b>{p.coverage}</b> · {Object.keys(p.checked).length} checked /{" "}
              {p.holdings_count ?? "unknown"} holdings · {p.freshness} snapshot
              · {time(p.captured_at)}
            </p>
            <p>{p.coverage_note}</p>
            {items.length ? (
              <EvidenceTable rows={items} />
            ) : (
              <p>
                {p.coverage === "verified"
                  ? "No material updates across verified holdings."
                  : "Material updates could not be ruled out."}
              </p>
            )}
            <details>
              <summary>
                Holdings and source coverage ({p.listings.length})
              </summary>
              <ul>
                {p.listings.map((l) => (
                  <li key={l}>
                    {l} ·{" "}
                    {p.checked[l]?.length
                      ? p.checked[l].map((url, i) => (
                          <a
                            key={i}
                            href={url}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Source {i + 1}{" "}
                          </a>
                        ))
                      : "Unassessed"}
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
                    <b>{String(label)}</b> · {feed.status} · {time(feed.as_of)}
                    <br />
                    {feed.detail}
                  </p>
                );
              })}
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
      <p>{market.context}</p>
      {Object.entries(labels).map(([key, label]) => (
        <section className={styles.panel} key={key}>
          <h3>{label}</h3>
          {market.sections[key].length ? (
            <EvidenceTable rows={market.sections[key]} />
          ) : (
            <p>{market.gaps[key]}</p>
          )}
        </section>
      ))}
    </section>
  );
}
