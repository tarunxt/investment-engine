import { BASKET_QUOTE_MAX_AGE_MS, validDisplayPrice } from "./basketDisplayCalculations.ts";

export const OG_BASKET_ENTRY_POLICY = "og-basket-entry-v1";

type SetupFit = {
  status: string;
  setup: string;
  reasons: string[];
  metrics: Record<string, number | string | boolean | null>;
};
export type BasketChartEvidence = {
  listing: string;
  research_listing?: string;
  decision_at?: string;
  known_at?: string;
  session?: string;
  source?: string;
  close?: number | null;
  prior_high?: number | null;
  prior_low?: number | null;
  atr14?: number | null;
  rsi14?: number | null;
  sma20?: number | null;
  prior_sma20?: number | null;
  sma50?: number | null;
  relative_volume?: number | null;
  breakout_confirmed?: boolean;
  exit_status?: "Chart exit supported" | "Confirm downside" | "Allocation-led" | "Review breakout" | "Unverified";
  exit_level?: number | null;
  exit_reason?: string;
  setup_fits?: Record<string, SetupFit>;
  reason?: string;
};
export type BasketEntryQuote = {
  price: number;
  asOf: string;
  source: string;
  eligible: boolean;
  /** Some feeds supply a more conservative local expiration than quote time + max age. */
  expiresAt?: number;
};
type EntryStatus = "no-action" | "exit" | "unverified" | "deferred" | "market-now" | "limit-now";
type EntryLevel = "prior-high" | "support" | "entry-cap" | "estimate";
export type BasketEntryReview = {
  status: EntryStatus;
  label: string;
  reason: string;
  reasonCode: string;
  level?: number;
  levelKind?: EntryLevel;
  maxPrice?: number;
  evidence?: BasketChartEvidence;
  quote?: BasketEntryQuote;
  checkedAt: number;
  venue: string;
  draftMode?: "market" | "limit" | "manual";
};
export type BasketEntryInput = {
  side: "BUY" | "SELL" | null;
  venue: string;
  evidence?: BasketChartEvidence;
  quote?: BasketEntryQuote;
  marketOpen: boolean;
  checking: boolean;
  selectedSetup?: "trend-pullback" | "tight-base" | "base-reclaim";
  draftMode?: BasketEntryReview["draftMode"];
  draftLimit?: number | null;
  now: number;
};

export function basketEntryQuoteExpires(quote: BasketEntryQuote) {
  return Math.min(Date.parse(quote.asOf) + BASKET_QUOTE_MAX_AGE_MS, quote.expiresAt ?? Infinity);
}

/**
 * Entry and exit notes are advisory. The current quote is an estimate and
 * neither the reference level nor the price cap modifies a broker draft.
 */
export function getBasketEntryReview(input: BasketEntryInput): BasketEntryReview {
  const { side, venue, evidence, quote, marketOpen, checking, draftMode, now } = input;
  const base = { checkedAt: now, venue, quote, draftMode, evidence };
  const verifiedVenue = evidence?.listing === venue && (!evidence.research_listing || evidence.research_listing === venue);
  if (side === null) return { ...base, status: "no-action", label: "No entry", reasonCode: "no-buy", reason: "This row has no proposed buy or exit." };
  if (side === "SELL") return {
    ...base, status: "exit", label: "Existing holding", reasonCode: "existing-holding",
    reason: verifiedVenue
      ? evidence.exit_reason || "An independent chart exit conclusion is unavailable."
      : evidence ? "The recorded chart uses a different venue for this order." : "No chart exit assessment was recorded for this listing.",
  };
  const unverified = (reasonCode: string, reason: string, label = "Entry unverified"): BasketEntryReview =>
    ({ ...base, status: "unverified", label, reasonCode, reason });
  const deferred = (reasonCode: string, label: string, reason: string, level: number, levelKind: EntryLevel, maxPrice?: number): BasketEntryReview =>
    ({ ...base, status: "deferred", reasonCode, label, reason, level, levelKind, maxPrice });

  if (checking) return unverified("checking", "Checking the existing chart and quote sources.", "Checking entry…");
  if (!evidence?.decision_at || !evidence.known_at || !evidence.source) {
    return unverified("chart-unavailable", evidence?.reason || "A completed chart for this workflow revision is unavailable.");
  }
  if (!verifiedVenue) return unverified("different-venue", "Chart evidence and the execution venue differ.");
  const high = validDisplayPrice(evidence.prior_high);
  const low = validDisplayPrice(evidence.prior_low);
  const atr = validDisplayPrice(evidence.atr14);
  const close = validDisplayPrice(evidence.close);
  const average20 = validDisplayPrice(evidence.sma20);
  const rsi = evidence.rsi14;
  const decision = Date.parse(evidence.decision_at);
  const known = Date.parse(evidence.known_at);
  if (!high || !low || high <= low || !atr || !close || !average20 || typeof rsi !== "number" ||
    !Number.isFinite(rsi) || rsi < 0 || rsi > 100 || !Number.isFinite(decision) || !Number.isFinite(known) ||
    decision > known || known > now || now - decision > 7 * 86_400_000) {
    return unverified("incomplete-chart", "The pinned chart is incomplete, out of date, or newer than this check.");
  }
  if (!marketOpen) return unverified("market-closed", "The regular market is closed. Recheck entry when current quotes are available.");
  const quoteAt = Date.parse(quote?.asOf ?? "");
  if (!quote?.eligible || !validDisplayPrice(quote.price) || !quote.source || !Number.isFinite(quoteAt) ||
    quoteAt < decision || quoteAt > now || now >= basketEntryQuoteExpires(quote)) {
    return unverified("quote-unverified", "A current quote for the exact order venue is required.");
  }
  const price = quote.price;
  const breakout = evidence.breakout_confirmed === true && close > high && price >= high;
  const support = breakout ? high : low;
  const ceiling = breakout ? high + 0.5 * atr : high;
  const riskRewardCap = (ceiling + 1.25 * support) / 2.25;
  const cap = Math.floor(Math.min(ceiling, breakout ? ceiling : riskRewardCap) * 100) / 100;

  if (price <= low) {
    return deferred("support-lost", "Wait for retest · Limit", "Wait for the price to reclaim the prior range floor and hold it.", low, "support");
  }
  if (rsi >= 70 || price >= average20 + 2 * atr) {
    return deferred("extended", "Wait for pullback · Limit", "RSI or ATR extension calls for a pullback before reviewing entry.",
      breakout ? high : Math.max(low, average20), "support", cap);
  }
  if (!breakout && price >= high) {
    return deferred("breakout-unconfirmed", "Wait for breakout · Limit", "Require a completed breakout with volume confirmation or two confirmed closes.", high, "prior-high");
  }
  if (!breakout && price >= low + .85 * (high - low)) {
    return deferred("near-resistance", "Wait for breakout · Limit", "The quote is in the upper 15% of the prior range.", high, "prior-high");
  }
  if (price > cap) {
    return deferred("price-above-cap", breakout ? "Wait for retest · Limit" : "Price above entry cap", breakout
      ? "The confirmed breakout is above the entry band. Wait for a retest near its level."
      : "The quote exceeds the cap implied by the minimum 1.25:1 room to resistance versus downside to support.", breakout ? high : cap,
      breakout ? "prior-high" : "entry-cap", cap);
  }

  const priorAverage20 = validDisplayPrice(evidence.prior_sma20);
  const average50 = validDisplayPrice(evidence.sma50);
  const setupFit = input.selectedSetup ? evidence.setup_fits?.[input.selectedSetup] : undefined;
  if ((input.selectedSetup === "tight-base" || input.selectedSetup === "base-reclaim") &&
    (!setupFit || setupFit.status === "Unverified")) {
    return unverified("setup-fit-unverified", "The selected setup has no verified chart fit.");
  }
  if (setupFit?.status === "Does not fit" || setupFit?.status === "Rebound only" || setupFit?.status === "Reclaim in progress") {
    const pivot = setupFit.metrics.cross_level;
    return deferred("setup-awaiting-confirmation", "Wait for retest · Limit", "Review after the selected setup passes its chart-fit check.",
      typeof pivot === "number" && pivot > 0 ? pivot : support, "support", cap);
  }
  if (setupFit?.status === "Partial") {
    return deferred("partial-setup-fit", "Review size · Limit", "The selected setup has mixed confirmation. Review the position before using the entry band.", cap, "entry-cap", cap);
  }
  if (input.selectedSetup === "trend-pullback" && !breakout &&
    (!priorAverage20 || average20 <= priorAverage20 || !average50 || price < average50 || Math.abs(price - average20) > atr)) {
    return deferred("pullback-unconfirmed", "Wait for pullback · Limit", "Look for a controlled pullback near a rising 20-day average while price holds the 50-day average.", average20, "support", cap);
  }

  const plannedLimit = draftMode === "limit" ? validDisplayPrice(input.draftLimit) : null;
  if (plannedLimit !== null && plannedLimit > cap) {
    return deferred("draft-above-cap", "Price above entry cap", "The proposed limit exceeds the entry cap.", cap, "entry-cap", cap);
  }
  if (plannedLimit !== null || breakout || price >= cap - 0.25 * atr) {
    return { ...base, status: "limit-now", label: "Limit now · Advisory", reasonCode: "within-limit-band",
      reason: "The quote is within the chart entry band. Use the maximum price only as an advisory limit for manual review.",
      level: plannedLimit ?? cap, levelKind: "entry-cap", maxPrice: cap };
  }
  return { ...base, status: "market-now", label: "Market now · Advisory", reasonCode: "within-entry-band",
    reason: "The current quote is within the chart entry band. The displayed market price is an estimate.",
    level: price, levelKind: "estimate", maxPrice: cap };
}
