"use client";
import { useState } from "react";
import { ist } from "../../dashboard/distributions/model";
import { money, type Portfolio } from "./portfolio";
import s from "./portfolio.module.css";

const dayMs = 86400000;
const istDay = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kolkata",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
export function CaptureHistory({
  p,
  select,
}: {
  p: Portfolio;
  select: (key: string) => void;
}) {
  const [range, setRange] = useState("30");
  const dated = p.history
    .filter((h) => Number.isFinite(Date.parse(h.at)))
    .toSorted(
      (a, b) =>
        Date.parse(a.at) - Date.parse(b.at) || Number(a.key) - Number(b.key),
    );
  const days = new Map<number, (typeof dated)[number]>();
  for (const row of dated)
    days.set(
      Date.parse(istDay.format(new Date(row.at)) + "T00:00:00Z") / dayMs,
      row,
    );
  const end = Math.max(...days.keys()),
    start =
      range === "all" ? Math.min(...days.keys()) : end - Number(range) + 1;
  const points = [...days].filter(
    ([day, h]) => day >= start && h.value != null && Number.isFinite(h.value),
  );
  const values = points.map(([, h]) => h.value!);
  const min = Math.min(...values),
    max = Math.max(...values);
  const lo = min === max ? min - Math.max(1, Math.abs(min) * 0.01) : min,
    hi = min === max ? max + Math.max(1, Math.abs(max) * 0.01) : max;
  const x = (day: number) =>
    end === start ? 310 : 83 + ((day - start) * 510) / (end - start);
  const y = (v: number) => 145 - (110 * (v - lo)) / (hi - lo);
  const dateLabel = (day: number) =>
    new Date(day * dayMs).toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    });
  return (
    <section className={s.card}>
      <div className={s.tools}>
        <h3>Holdings value history</h3>
        <select
          aria-label="History range"
          value={range}
          onChange={(e) => setRange(e.target.value)}
        >
          <option value="30">30 days</option>
          <option value="90">90 days</option>
          <option value="all">All captures</option>
        </select>
      </div>
      {points.length ? (
        <svg
          className={s.chart}
          viewBox="0 0 610 182"
          aria-label="Saved holdings value by capture date"
        >
          {[lo, (lo + hi) / 2, hi].map((v, i) => (
            <g key={i}>
              <line
                x1="83"
                x2="593"
                y1={y(v)}
                y2={y(v)}
                stroke="currentColor"
                opacity=".15"
              />
              <text x="78" y={y(v) + 4} textAnchor="end">
                {money(p.market, v)}
              </text>
            </g>
          ))}
          {points.map(([day, h], i) => {
            const previous = points[i - 1];
            return (
              <g key={h.key}>
                {previous && previous[0] === day - 1 && (
                  <line
                    x1={x(previous[0])}
                    y1={y(previous[1].value!)}
                    x2={x(day)}
                    y2={y(h.value!)}
                    stroke="var(--broker-accent)"
                    strokeWidth="2"
                  />
                )}
                <circle
                  role="button"
                  tabIndex={0}
                  aria-label={ist(h.at) + " · " + money(p.market, h.value)}
                  cx={x(day)}
                  cy={y(h.value!)}
                  r={p.key === h.key ? 5.2 : 3.8}
                  fill="var(--broker-accent)"
                  onClick={() => select(h.key)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      select(h.key);
                    }
                  }}
                >
                  <title>
                    {ist(h.at)} · {money(p.market, h.value)}
                  </title>
                </circle>
              </g>
            );
          })}
          <text x="83" y="170">
            {dateLabel(start)}
          </text>
          <text x="593" y="170" textAnchor="end">
            {dateLabel(end)}
          </text>
        </svg>
      ) : (
        <p>No dated holdings values in this range.</p>
      )}
      <details>
        <summary>View capture values</summary>
        <table>
          <thead>
            <tr>
              <th>Capture time</th>
              <th>Holdings value</th>
            </tr>
          </thead>
          <tbody>
            {dated
              .filter(
                (h) =>
                  Date.parse(istDay.format(new Date(h.at)) + "T00:00:00Z") /
                    dayMs >=
                  start,
              )
              .reverse()
              .map((h) => (
                <tr key={h.key}>
                  <td>
                    <button onClick={() => select(h.key)}>{ist(h.at)}</button>
                  </td>
                  <td>{money(p.market, h.value)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}
