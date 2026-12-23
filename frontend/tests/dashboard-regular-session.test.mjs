import assert from "node:assert/strict";
import test from "node:test";
import { extendPnlHistory, mergeLivePerformance } from "../app/console/dashboard/performance/model.ts";

for (const market of ["us", "india"]) {
  test(market + " verified close overrides later broker capture and stale benchmark", () => {
    const day = "2026-12-18", close = market === "us" ? day+"T21:00:00Z" : day+"T10:00:00Z";
    const captured = "2026-12-19T11:20:00Z", key = market === "us" ? "sp500" : "sensex";
    const symbol = market === "us" ? "TDY" : "PERSISTENT", pct = market === "us" ? 1.14 : 3.78;
    const old = { captured_at: captured, gainers: [], losers: [{ symbol, change_pct: -0.86 }], missing_changes: 0, partial_holdings: false };
    const corrected = { ...old, captured_at: close, losers: [], gainers: [{ symbol, change_pct: pct }] };
    const saved = { data: { market, movers: old, benchmark_status: "ready",
      sessions: [{ day, basis:"close", portfolio_pct: -0.86, portfolio_captured_at: captured, benchmarks: { [key]: 0.39 } }] }};
    const live = { day, market_open: false, regular_close: true, checked_at: captured, portfolio_status: "ready",
      indices: { [key]: { level: 100, change_pct: 1.46, as_of: close, source: "yahoo_finance" } },
      portfolio: { as_of: close, holdings_as_of: captured, sources: ["yahoo_finance"], day_pct: pct, day_pnl: 7.48, movers: corrected } };
    assert.equal(mergeLivePerformance(market, saved, { ...live, regular_close: false }), saved);
    const merged = mergeLivePerformance(market, saved, live).data;
    assert.deepEqual(merged.movers.gainers, corrected.gainers);
    assert.equal(merged.sessions[0].basis, "close");
    assert.equal(merged.sessions[0].portfolio_pct, pct);
    assert.equal(merged.sessions[0].benchmarks[key], 1.46);
  });
}

for (const market of ["us", "india"]) {
  test(market + " benchmark level renders even without holding quotes or previous close", () => {
    const day = "2026-12-22", stamp = day + "T15:00:00Z";
    const key = market === "us" ? "sp500" : "sensex";
    const live = { day, market_open: true, checked_at: stamp, portfolio: null,
      portfolio_status: "waiting", indices: { [key]: { level: 100, change_pct: null, as_of: stamp, source: "yahoo_finance" } } };
    const saved = { data: { market, movers: null, benchmark_status: "pending",
      sessions: [{ day, basis: "intraday", portfolio_pct: null, portfolio_captured_at: null, benchmarks: { [key]: 0.39 } }] }};
    const merged = mergeLivePerformance(market, saved, live).data.sessions[0];
    assert.equal(merged.live_indices[key].level, 100);
    assert.equal(merged.benchmarks[key], undefined);
    assert.equal(merged.portfolio_pct, null);
  });
}

for (const market of ["us", "india"]) {
  test(market + " benchmark recovery extends cumulative history independently of holdings", () => {
    const day = "2026-12-23", previous = "2026-12-22", key = market === "us" ? "sp500" : "sensex";
    const earlier = { day: previous, pnl: 5, cumulative: 5, source: "broker", return_pct: 2, cumulative_pct: 2, market_value: 105 };
    const history = { start: previous, end: previous, total: 5, total_return_pct: 2, broker_sessions: 1,
      estimated_sessions: 0, return_sessions: 1, days: [earlier], options: [],
      benchmarks: [{ key, status: "ready", points: { [previous]: 10 } }] };
    const session = { day, basis: "intraday", portfolio_pct: null, portfolio_captured_at: null, benchmarks: { [key]: 2 } };
    const extended = extendPnlHistory(history, session);
    assert.equal(extended.end, day);
    assert.ok(Math.abs(extended.benchmarks[0].points[day] - 12.2) < 1e-10);
    assert.equal(extended.days.at(-1).pnl, null);
    assert.equal(extended.return_sessions, 1);
    assert.equal(extended.total, 5);
    assert.equal(extendPnlHistory(extended, session), extended);
    assert.equal(extendPnlHistory({ ...history, benchmarks: [{ key, status: "unavailable", points: {} }] }, session).end, previous);
    // A history response already includes this day, but neither the index nor
    // holdings may have been available when it was captured.
    const alreadyDated = { ...history, end: day, days: [...history.days, {
      day, pnl: null, cumulative: null, source: null, return_pct: null, market_value: null,
    }] };
    assert.ok(Math.abs(extendPnlHistory(alreadyDated, session).benchmarks[0].points[day] - 12.2) < 1e-10);
    // A final verified historical index close must remain authoritative.
    const final = { ...alreadyDated, benchmarks: [{ key, status: "ready", points: { [previous]: 10, [day]: 11 } }] };
    assert.equal(extendPnlHistory(final, session), final);
  });
}
