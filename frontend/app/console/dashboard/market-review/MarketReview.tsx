"use client";

import { useDashboardPreference } from "../preferences";
import { useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { PortfolioReview, USReview, type Portfolios, type USMarket } from "./CombinedReview";
import styles from "./review.module.css";
import { ImpactBadge, type Impact } from "./ImpactBadge";

type Row = { cells: string[]; sources: number[]; impact?: Impact | null };
type Source = { title: string; url: string; publisher: string; as_of: string };
type Edition = {
  version: 1;
  date: string;
  session: string;
  cutoff: string;
  bias: string;
  character: string;
  participation: string;
  fact: string;
  expectation: string;
  inference: string;
  headline_impacts?: Record<string, Impact>;
  section_impacts?: Record<string, Impact>;
  breadth: {
    impact?: Impact | null;
    scope: string;
    advances: number | null;
    declines: number | null;
    sources: number[];
  };
  sources: Source[];
  sections: Record<string, Row[]>;
};
type Detail = {
  edition: Edition;
  published_at: string;
  columns: Record<string, string[]>;
};
type Slot = "daily" | "early" | "morning" | "evening";
const slotNames = {daily:"Morning (legacy)", early:"Early", morning:"Morning", evening:"Evening"};
type Combined = {version: 2; date: string; cutoff: string; slot: Slot; portfolios: Portfolios; india: Edition; us: USMarket};
type Saved = Omit<Detail,"edition"> & {edition: Combined | Edition};
type Entry = { slot: Slot; date: string; bias: string; character: string };
const titles: Record<string, string> = {
  indices: "Previous session",
  flows: "Institutional flows",
  macro: "Macro & policy",
  global: "Global cues",
  events: "Event calendar",
  levels: "Index levels · inference",
  sectors: "Sector map",
  stocks: "Stock-specific catalysts",
  situations: "Special situations",
  derivatives: "Derivatives",
  risks: "Ranked risks",
  watchlist: "Watchlist",
  dashboard: "Final dashboard",
};
const dateFormat = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kolkata",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
const istToday = () => dateFormat.format(new Date());
function cutoffLabel(value: string) {
  const at = new Date(value);
  const options = {timeZone: "Asia/Kolkata"} as const;
  const weekday = at.toLocaleDateString("en-GB", {...options, weekday: "long"});
  const day = at.toLocaleDateString("en-GB", {...options, day: "numeric", month: "short"});
  const year = at.toLocaleDateString("en-GB", {...options, year: "numeric"});
  const time = at.toLocaleTimeString("en-US", {...options, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true});
  return `${weekday}, ${day}, ${year} | ${time}`;
}
const dayLabel = (value: string) =>
  new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    dateStyle: "medium",
  }).format(new Date(value + "T12:00:00+05:30"));
const tone = (value: string) =>
  /^(Strong Positive|Positive|Bullish)$/i.test(value)
    ? styles.positive
    : /^(Negative|Bearish)$/i.test(value)
      ? styles.negative
      : value === "Cautious"
        ? styles.caution
        : styles.neutral;
function Sources({ ids }: { ids: number[] }) {
  return (
    <span className={styles.refs}>
      {ids.map((n) => (
        <a key={n} href={"#review-source-" + n} aria-label={"Source " + n}>
          {n}
        </a>
      ))}
    </span>
  );
}
function rowImpact(name: string, row: Row): string | null | undefined {
  if (row.impact) return row.impact;
  if (name === "sectors" || name === "sector-details") return row.cells[1];
  if (name === "stocks") return row.cells[3];
  if (name === "watchlist") return row.cells[2];
  if (name === "indices") {
    const raw = row.cells[2].replace("−", "-").trim();
    if (/^[+-]?\d+(\.\d+)?%$/.test(raw)) {
      const n = Number(raw.slice(0, -1));
      return n > 0 ? "Bullish" : n < 0 ? "Bearish" : "Neutral";
    }
  }
  return undefined;
}
function Table({
  name,
  rows,
  columns,
  impact,
}: {
  name: string;
  rows: Row[];
  columns: string[];
  impact?: Impact;
}) {
  return (
    <section className={styles.panel} id={"review-" + name}>
      {titles[name] && <h3>{titles[name]} <ImpactBadge value={impact} /></h3>}
      <div className={styles.scroll}>
        <table>
          <thead>
            <tr>
              {name === "risks" && <th>Rank</th>}
              {columns.map((h) => (
                <th key={h} scope="col">
                  {h}
                </th>
              ))}
              <th scope="col">Impact · inference</th>
              <th>Sources</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {name === "risks" && <td>{i + 1}</td>}
                {row.cells.map((v, j) =>
                  j === 0 ? (
                    <th scope="row" key={j}>
                      {v}
                    </th>
                  ) : (
                    <td key={j}>
                      {(name === "sectors" && j === 1) ||
                      (name === "stocks" && j === 3) ||
                      (name === "watchlist" && j === 2) ? (
                        <span className={tone(v)}>{v}</span>
                      ) : (
                        v
                      )}
                    </td>
                  ),
                )}
                <td><ImpactBadge value={rowImpact(name, row)} session={name === "indices" && !row.impact} /></td>
                <td>
                  <Sources ids={row.sources} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
function Charts({ e }: { e: Edition }) {
  const points = e.sections.indices.map((row) => {
    const raw = row.cells[2].replace("−", "-").replace(/%$/, "").trim();
    return { row, n: /^[+-]?\d+(\.\d+)?$/.test(raw) ? Number(raw) : null };
  });
  const max = Math.max(...points.map((p) => Math.abs(p.n ?? 0)), 0.01);
  const { advances, declines, scope, sources } = e.breadth;
  return (
    <div className={styles.pair}>
      <section className={styles.panel}>
        <h3>Index performance <ImpactBadge value={e.section_impacts?.indices} /></h3>
        <small>Daily return · {dayLabel(e.session)}</small>
        {points.map(({ row, n }) => (
          <div key={row.cells[0]} className={styles.move}>
            <b>{row.cells[0]}</b>
            <div className={styles.axis}>
              {n !== null && (
                <i
                  style={{
                    [n < 0 ? "right" : "left"]: "50%",
                    width: (Math.abs(n) / max) * 48 + "%",
                    background: n < 0 ? "#b75458" : "#218478",
                  }}
                />
              )}
            </div>
            <strong>{row.cells[2]} <ImpactBadge value={rowImpact("indices", row)} session={!row.impact} /></strong>
          </div>
        ))}
      </section>
      <section className={styles.panel}>
        <h3>Market participation <ImpactBadge value={e.breadth.impact} /></h3>
        <small>
          {scope} <Sources ids={sources} />
        </small>
        {advances !== null && declines !== null && advances + declines > 0 && (
          <div className={styles.breadth}>
            <i
              style={{ width: (advances / (advances + declines)) * 100 + "%" }}
            />
          </div>
        )}
        <p>
          <b>{advances?.toLocaleString("en-IN") ?? "Unavailable"}</b> advanced ·{" "}
          <b>{declines?.toLocaleString("en-IN") ?? "Unavailable"}</b> declined
        </p>
        <p><ImpactBadge value={e.headline_impacts?.participation} /> {e.participation}</p>
      </section>
    </div>
  );
}
function Report({ data }: { data: Detail }) {
  const [view, setView] = useDashboardPreference<string>(
      "reviewView",
      "Charts",
      ["Charts", "Tables", "Events"],
    ),
    [filter, setFilter] = useDashboardPreference<string>("sectorRating", "");
  const e = data.edition,
    levels = e.sections.dashboard;
  const keys =
    view === "Events"
      ? [
          "events",
          "global",
          "stocks",
          "situations",
          "risks",
          "watchlist",
          "derivatives",
          "levels",
          "indices",
          "flows",
          "macro",
          "sectors",
          "dashboard",
        ]
      : Object.keys(titles);
  return (
    <>
      <div className={styles.hero}>
        <div>
          <small>MARKET VIEW · INFERENCE</small>
          <h2>{e.bias} <ImpactBadge value={e.headline_impacts?.character ?? e.bias} /></h2>
          <p>{e.character}</p>
        </div>
        {["Nifty level", "Bank Nifty level", "Macro variable"].map((name) => (
          <div key={name}>
            <small>{name}</small>
            <strong>{levels.find((r) => r.cells[0] === name)?.cells[1]}</strong>
            <ImpactBadge value={levels.find((r) => r.cells[0] === name)?.impact} />
          </div>
        ))}
      </div>
      <div className={styles.controls} aria-label="Report layout">
        {["Charts", "Tables", "Events"].map((x) => (
          <button key={x} aria-pressed={view === x} onClick={() => setView(x)}>
            {x}
          </button>
        ))}
      </div>
      {view === "Charts" && <Charts e={e} />}
      {view === "Events" && (
        <section className={styles.panel}>
          <h3>Events that can change the view <ImpactBadge value={e.section_impacts?.events} /></h3>
          <ol className={styles.events}>
            {e.sections.events.map(({ cells, sources, impact }, i) => (
              <li key={i}>
                <small>
                  {cells[0]} · {cells[3]}
                </small>
                <strong>{cells[1]} <ImpactBadge value={impact} /></strong>
                <p>
                  {cells[2]} <Sources ids={sources} />
                </p>
              </li>
            ))}
          </ol>
        </section>
      )}
      <div className={styles.trio}>
        {[
          ["Fact", e.fact, e.headline_impacts?.fact],
          ["Market expectation", e.expectation, e.headline_impacts?.expectation],
          ["Inference", e.inference, e.headline_impacts?.inference],
        ].map(([k, v, impact]) => (
          <article key={k}>
            <small>{k}</small>
            <p><ImpactBadge value={impact} /> {v}</p>
          </article>
        ))}
      </div>
      <nav aria-label="Report sections" className={styles.nav}>
        {keys.map((k) => (
          <a key={k} href={"#review-" + k}>
            {titles[k]}
          </a>
        ))}
        <a href="#review-sources">Sources</a>
      </nav>
      {keys.map((k) =>
        k === "sectors" ? (
          <section className={styles.panel} key={k} id="review-sectors">
            <h3>Sector map <ImpactBadge value={e.section_impacts?.sectors} /></h3>
            <label>
              Rating{" "}
              <select
                value={filter}
                onChange={(ev) => setFilter(ev.target.value)}
              >
                {[
                  "",
                  "Strong Positive",
                  "Positive",
                  "Neutral",
                  "Cautious",
                  "Negative",
                ].map((s) => (
                  <option key={s} value={s}>
                    {s || "All sectors"}
                  </option>
                ))}
              </select>
            </label>
            {view === "Charts" ? (
              <div className={styles.grid}>
                {e.sections.sectors
                  .filter((r) => !filter || r.cells[1] === filter)
                  .map((r) => (
                    <details key={r.cells[0]}>
                      <summary>
                        <b>{r.cells[0]}</b>{" "}
                        <span className={tone(r.cells[1])}>{r.cells[1]}</span>{" "}<ImpactBadge value={rowImpact("sectors", r)} />
                      </summary>
                      <p>{r.cells[2]}</p>
                      <p>
                        <b>Risk</b> {r.cells[3]}
                      </p>
                      <p>
                        {r.cells[4]} <Sources ids={r.sources} />
                      </p>
                    </details>
                  ))}
              </div>
            ) : (
              <Table
                name="sector-details"
                rows={e.sections.sectors.filter(
                  (r) => !filter || r.cells[1] === filter,
                )}
                columns={data.columns.sectors}
              />
            )}
            {filter &&
              !e.sections.sectors.some((r) => r.cells[1] === filter) && (
                <p>No sectors carry this rating.</p>
              )}
          </section>
        ) : (
          <Table
            key={k}
            name={k}
            rows={e.sections[k]}
            columns={data.columns[k]}
            impact={e.section_impacts?.[k]}
          />
        ),
      )}
      <section id="review-sources" className={styles.panel}>
        <h3>Sources &amp; freshness</h3>
        <ol>
          {e.sources.map((s, i) => (
            <li key={i} id={"review-source-" + (i + 1)}>
              <a href={s.url} target="_blank" rel="noreferrer">
                {s.publisher} · {s.title}
              </a>{" "}
              <small>{s.as_of}</small>
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}
export default function MarketReview() {
  const [today, setToday] = useState(istToday),
    [chosen, setChosen] = useDashboardPreference<string>("edition", ""),
    [history, setHistory] = useDashboardPreference<boolean>(
      "reviewHistory",
      false,
    );
  const [query, setQuery] = useDashboardPreference<string>("archiveSearch", ""),
    [entries, setEntries] = useState<Entry[]>([]),
    [matches, setMatches] = useState<Entry[]>([]);
  const [slot, setSlot] = useState<Slot | "">("");
  const [detail, setDetail] = useState<Saved | null>(null),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true);
  const [searchError, setSearchError] = useState(false),
    [retry, setRetry] = useState(0);
  const day = chosen || today,
    base = URLs.dashboard.marketReviews();
  useEffect(() => {
    const read = () => {
      const date = new URLSearchParams(location.search).get("date") || "";
      const selected = new URLSearchParams(location.search).get("slot");
      setSlot(selected && Object.prototype.hasOwnProperty.call(slotNames, selected) ? selected as Slot : "");
      if (date || location.search.includes("tab=market-review"))
        setChosen(/^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "");
    };
    read();
    window.addEventListener("popstate", read);
    const timer = setInterval(() => {
      setToday(istToday());
      setRetry((n) => n + 1);
    }, 60000);
    return () => {
      clearInterval(timer);
      window.removeEventListener("popstate", read);
    };
  }, [setChosen]);
  useEffect(() => {
    let active = true;
    const read = async () => {
      if (!active) return;
      setLoading(true);
      setError("");
      const list = await apiService.get<Entry[]>(base + "/archive", { cache: "no-store" });
      if (!active) return;
      setEntries(list);
      const entry = list.find(r => r.date === day && (!slot || r.slot === slot));
      const saved = entry
        ? await apiService.get<Saved>(base + "/" + day + "?slot=" + entry.slot, { cache: "no-store" })
        : null;
      if (active) setDetail(saved);
    };
    Promise.resolve()
      .then(read)
      .catch(() => {
        if (active) setError("Couldn’t load the market review. Please retry.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [base, day, slot, retry]);
  useEffect(() => {
    let active = true;
    if (!query.trim()) return;
    const timer = setTimeout(() => {
      setSearchError(false);
      setMatches([]);
      apiService
        .get<Entry[]>(base + "/archive?q=" + encodeURIComponent(query.trim()), {
          cache: "no-store",
        })
        .then((list) => {
          if (active) setMatches(list);
        })
        .catch(() => {
          if (active) setSearchError(true);
        });
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [query, entries, base]);
  function choose(date: string, selected: Slot | "" = "") {
    setDetail(null);
    setSlot(selected);
    setChosen(date === today ? "" : date);
    setHistory(false);
    setError("");
    const url = new URL(location.href);
    url.searchParams.set("tab", "market-review");
    if (selected) url.searchParams.set("slot", selected);
    else url.searchParams.delete("slot");
    if (date === today) url.searchParams.delete("date");
    else url.searchParams.set("date", date);
    window.history.pushState(window.history.state, "", url);
  }
  const previous = entries.find((r) => r.date < day),
    next = entries.filter((r) => r.date > day).at(-1);
  return (
    <div className={styles.review}>
      <header>
        <h2>
          {history
            ? "Market review history"
            : day === today
              ? "Today’s Market Review"
              : "Archived market review"}
          {!history && detail?.edition.date === day && ` (${cutoffLabel(detail.edition.cutoff)})`}
        </h2>
        <div className={styles.controls}>
          <button onClick={() => choose(today)}>Today</button>
          <button
            disabled={!previous}
            onClick={() => previous && choose(previous.date)}
          >
            Previous
          </button>
          <button disabled={!next} onClick={() => next && choose(next.date)}>
            Next
          </button>
          <button aria-pressed={history} onClick={() => setHistory(!history)}>
            Report history
          </button>
          <label>Edition{" "}<select value={slot || entries.find(r => r.date === day)?.slot || ""} onChange={ev=>choose(day, ev.target.value as Slot)}>
            {!slot && !entries.some(r=>r.date === day) && <option value="">Select</option>}
            {(["morning","evening","daily","early"] as const).filter(s=>s==="morning" || s==="evening" || entries.some(r=>r.date===day && r.slot===s)).map(s=><option value={s} key={s}>{slotNames[s]}</option>)}
          </select></label>
          <label>
            Date{" "}
            <input
              type="date"
              value={day}
              max={today}
              onChange={(ev) => ev.target.value && choose(ev.target.value)}
            />
          </label>
        </div>
        <p className={styles.meta}>Impact is an event or market-direction inference, not a price prediction. <ImpactBadge value="Bullish"/> <ImpactBadge value="Bearish"/> <ImpactBadge value="Neutral"/> <ImpactBadge value="Mixed"/> <ImpactBadge value="Unclassified"/></p>
      </header>
      {error ? (
        <p role="alert">
          {error} <button onClick={() => setRetry((n) => n + 1)}>Retry</button>
        </p>
      ) : history ? (
        <section className={styles.panel}>
          <label>
            Search saved reports{" "}
            <input
              value={query}
              maxLength={100}
              placeholder="Date, stock or theme"
              onChange={(ev) => setQuery(ev.target.value)}
            />
          </label>
          {query.trim() && searchError ? (
            <p role="alert">
              Couldn’t search reports. Change the query to retry.
            </p>
          ) : (
            <ul>
              {(query.trim() ? matches : entries).map((r) => (
                <li key={r.date + r.slot}>
                  <button onClick={() => choose(r.date, r.slot)}>
                    {dayLabel(r.date)} · {slotNames[r.slot]}
                  </button>{" "}
                  <span className={tone(r.bias)}>{r.bias}</span> {r.character}
                </li>
              ))}
            </ul>
          )}
          {!loading && !(query.trim() ? matches : entries).length && !searchError && (
            <p>No matching editions.</p>
          )}
        </section>
      ) : detail?.edition.date === day ? (
        detail.edition.version === 2 ? <>
          <PortfolioReview portfolios={detail.edition.portfolios}/>
          <section className={styles.reviewSection}><h2>General Today’s Market Review</h2><h3>India</h3>
            <small>Latest completed cash session · {dayLabel(detail.edition.india.session)}</small>
            <Report data={{...detail, edition:detail.edition.india}}/>
            <USReview market={detail.edition.us}/>
          </section>
        </> : <Report key={day} data={{...detail, edition:detail.edition}} />
      ) : loading ? (
        <p role="status">Loading edition…</p>
      ) : (
        <section className={styles.panel}>
          <h3>
            {day === today
              ? "Awaiting today’s edition"
              : "No edition for this date"}
          </h3>
          <p>
            {day === today
              ? "The selected edition appears here after publication."
              : dayLabel(day)}
          </p>
          <button onClick={() => setHistory(true)}>
            View previous reports
          </button>
        </section>
      )}
    </div>
  );
}
