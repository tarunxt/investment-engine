export const protectionFixtureCards = ["csv-scorecard", "trend-pullback-scorecard", "tight-base-scorecard", "base-reclaim-scorecard"];
export const protectionCutoff = "2026-10-28T14:00:00Z";

export function technicalProtectionFixture(market) {
  const india = market === "india";
  const venue = india ? "NSE" : "NASDAQ";
  const otherVenue = india ? "BSE" : "NYSE";
  const currency = india ? "INR" : "USD";
  const listings = ["COMPLETE", "PARTIAL", "EMPTY"].map((symbol, index) => ({
    listing: venue + ":" + symbol,
    ...(india ? { isin: "IN000000000" + (index + 1) } : { identity: 'us:["test-' + index + '","XNAS","common"]' }),
  }));
  const pin = {
    sequence: 42, revisionId: 700, finalId: 720,
    attempts: Object.fromEntries(protectionFixtureCards.map((card, index) => [card, 701 + index])),
  };
  const policy = "protective-setup-shadow-v1";
  const detail = {
    id: pin.revisionId, manifest: { market, sequence: pin.sequence, as_of: protectionCutoff },
    finals: [{ id: pin.finalId }],
    attempts: Object.entries(pin.attempts).map(([card, id]) => ({ card, id })),
  };
  const outputs = Object.fromEntries(protectionFixtureCards.map((card, index) => {
    const rows = listings.map(({ listing, identity, isin }, row) => ({
      policy, card, listing, identity: identity ?? isin, market, currency, review_only: true,
      status: "Shadow support", applicability: "Applicable", reason: "Verified synthetic setup.",
      support: [100.00236, 100.00246, 100.00256, 100.00266][index] + 10 * row,
      support_date: "2026-10-2" + (index + 1), resistance: [112, 115, 121, 136][index] + 10 * row,
      atr14: "0." + (index + 1) + "000000000000000000000000001",
      decision_at: "2026-10-27T20:00:00Z", received_at: "2026-10-27T22:00:00Z",
      source_url: "https://example.invalid/chart", input_cutoff: protectionCutoff,
      basis: india ? "venue-raw" : "provider-split-adjusted", bar_revision: "frozen-bars-" + row,
      timeframe: "completed daily", bar_count: 60, atr_method: "Wilder ATR14, at least 60 contiguous bars",
      confidence: "Verified inputs; policy uncalibrated", confirmation: "Research only",
      structural_status: "Completed close above support", invalidation: "Structural support breaks",
    }));
    if (index === 1) rows[1].support_date = null;
    if (index < 2) rows[1].atr_method = "Unverified method";
    // This receipt retains chart ATR and resistance even though its setup is inapplicable.
    if (index === 3) Object.assign(rows[1], { status: "N/A", applicability: "Not applicable", reason: "No confirmed setup." });
    if (index === 0) rows[2].listing = otherVenue + ":EMPTY";
    if (index === 1) rows[2].input_cutoff = "2026-10-27T14:00:00Z";
    if (index === 2) rows[2].identity = india ? "IN0000000099" : 'us:["test-2","XNAS","preferred"]';
    if (index === 3) Object.assign(rows[2], { status: "Unverified", reason: "60 verified adjusted completed sessions required" });
    return [701 + index, { id: 701 + index, card, revision_id: pin.revisionId, as_of: protectionCutoff,
      status: "completed", technical_protection: { policy, review_only: true, rows } }];
  }));
  return { pin, detail, outputs, listings, market, currency };
}

export function addRecoveredProtectionFixture(fixture) {
  const observed = "2026-11-01T15:00:00Z";
  for (const output of Object.values(fixture.outputs)) {
    output.protective_history_research = {
      receipt_id: 730, policy: "protective-history-recovery-v1", review_only: true,
      input_revision: output.revision_id, input_cutoff: output.as_of, observed_at: observed,
      rows: output.technical_protection.rows.map(row => ({ ...row,
        received_at: "2026-11-01T14:00:00Z", observation_cutoff: observed,
      })),
    };
    delete output.technical_protection;
  }
  return observed;
}
