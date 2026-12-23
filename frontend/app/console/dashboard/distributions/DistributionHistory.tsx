import { useDashboardPreference } from "../preferences";
import {
  ist,
  known,
  marketNames,
  money,
  percent,
  type Basis,
  type Market,
  type Snapshot,
} from "./model";
import s from "./distribution.module.css";

export function DistributionHistory({
  data,
  basis,
  cash,
  visible,
}: {
  data: Partial<Record<Market, Snapshot>>;
  basis: Basis;
  cash: boolean;
  visible: boolean;
}) {
  const [expanded, setExpanded] = useDashboardPreference<boolean>(
    "allocationHistory",
    false,
  );
  const days = !expanded ? [] : [
    ...new Set(
      Object.values(data).flatMap((d) => (d.history ?? []).map((p) => p.day)),
    ),
  ]
    .sort()
    .slice(-30);
  const values = days.map((day) => {
    let total = 0,
      india = 0,
      ok = true;
    const gaps: string[] = [];
    const times: string[] = [];
    for (const market of ["india", "us"] as const) {
      const snapshot = data[market];
      const label = marketNames[market];
      const row = snapshot?.history?.find((h) => h.day <= day);
      const rate = market === "us" ? snapshot?.fx_history?.[day] : 1;
      if (!row) gaps.push(`${label} saved holdings missing`);
      else {
        if (!known(row[basis])) gaps.push(`${label} ${basis === "cost" ? "invested cost" : "market value"} missing`);
        if (cash && !known(row.cash)) gaps.push(`${label} saved cash missing`);
      }
      if (!known(rate) || rate <= 0) gaps.push("Verified USD/INR rate missing for this date");
      if (!row || !known(row[basis]) || (cash && !known(row.cash)) || !known(rate) || rate <= 0) {
        ok = false;
        continue;
      }
      const value = (row[basis]! + (cash ? row.cash! : 0)) * rate;
      total += value;
      if (market === "india") india = value;
      times.push(
        market.toUpperCase() +
          " " +
          ist(row.at) +
          (row.day !== day ? " (carried forward)" : ""),
      );
    }
    return {
      day,
      total,
      india,
      ok: ok && total > 0,
      details: times.join(" · "),
      gaps: gaps.length ? gaps.join(" · ") : "Non-positive combined value",
    };
  });
  return (
    <details
      className={s.history}
      open={expanded}
      onToggle={(e) => setExpanded(e.currentTarget.open)}
    >
      <summary>Allocation history · up to 30 snapshot dates</summary>
      {expanded && (
        <>
          <p>
            Historical broker balances use the saved FX rate for each date, or a verified observation dated that day. Gaps identify missing inputs.
          </p>
          {values.map((row) => (
            <div className={s.historyRow} key={row.day}>
              <time>{row.day}</time>
              {row.ok ? (
                <>
                  <div
                    className={s.bar}
                    tabIndex={0}
                    aria-label={row.details}
                    title={row.details}
                  >
                    <span
                      style={{
                        width: (100 * row.india) / row.total + "%",
                        background: "#409b96",
                      }}
                    />
                    <span style={{ flex: 1, background: "#9c8bd3" }} />
                  </div>
                  <span>
                    India {percent(row.india, row.total)} · US{" "}
                    {percent(row.total - row.india, row.total)} ·{" "}
                    {money(row.total, visible)}
                  </span>
                  <small>{row.details}</small>
                </>
              ) : (
                <small>Unavailable · {row.gaps}</small>
              )}
            </div>
          ))}
          {!values.length && <p>{Object.values(data).some(d => d.history_state === "pending" || d.details_state === "pending")
            ? "Loading saved allocation history…"
            : Object.values(data).some(d => d.history_state === "unavailable")
              ? "Saved allocation history temporarily unavailable."
              : "No dated broker history available."}</p>}
        </>
      )}
    </details>
  );
}
