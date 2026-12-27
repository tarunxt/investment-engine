import type { Impact } from "./ImpactBadge";

// Render-only projection, never a rewrite of a saved edition or its receipt.
type Row = { cells: string[]; impact?: Impact | null };
export type ImpactView = { value?: string | null; basis?: string; session?: boolean };
const interpreted = "Derived from the saved directional interpretation; not a new source check or price forecast";
const explicitRating = "Derived from the saved rating; not a price forecast";
const observedFlow = "Observed direction of available institutional net flows; not a price forecast";
const observedBreadth = "Observed market breadth; not a price forecast";
const known = (v: string | null | undefined): v is Impact => v === "Bullish" || v === "Bearish" || v === "Mixed" || v === "Neutral";
const signImpact = (n: number): Impact => n > 0 ? "Bullish" : n < 0 ? "Bearish" : "Neutral";

export function ratingImpact(v?: string | null): Impact | undefined {
  if (v === "Strong Positive" || v === "Positive" || v === "Bullish") return "Bullish";
  if (v === "Negative" || v === "Bearish") return "Bearish";
  if (v === "Cautious" || v === "Mixed") return "Mixed";
  if (v === "Neutral") return "Neutral";
  return undefined;
}

// Deliberately bounded: match only explicit causal statements in the archived
// interpretation field, not raw news, numerical values, severity or risks lists.
// Negated or uncertain question/monitoring clauses do not supply direction.
export function interpretationImpact(text?: string | null): Impact | undefined {
  if (!text) return undefined;
  const clauses = text.split(/(?<=[.!?;])\s+|\s+(?:but|while|whereas)\s+/i);
  let positive = false, negative = false, neutral = false;
  for (const raw of clauses) {
    const clause = raw.trim();
    if (/\b(?:no|not|without|never|cannot|could not|unavailable|unverified|unclear)\b/i.test(clause)) {
      if (/\b(?:no (?:earnings or price guidance|directional (?:implication|impact)|material (?:effect|impact))|does not (?:establish|provide) (?:a )?(?:price direction|price guidance))\b/i.test(clause)) neutral = true;
      continue;
    }
    if (/\b(?:watch whether|watch if|depends on|uncertain whether|whether|could go either way)\b/i.test(clause)) continue;
    if (/\b(?:adds? to (?:the |its )?order book|supports? (?:earnings|margins|demand|growth|valuations|liquidity|capital)|improves? (?:earnings|margins|profitability|liquidity|capital|cash flow)|strengthens? (?:capital|balance sheet|order book)|reduces? (?:funding|borrowing|input|operating) costs|eases? (?:funding|margin|cost) pressure|tailwind for|positive catalyst)\b/i.test(clause)) positive = true;
    if (/\b(?:pressures?|squeezes?|weighs? on|drags? on)\s+(?:the\s+)?(?:banks?|bank treasury|developer|fuel users?|corporate|earnings|profits?|margins?|demand|growth|valuations|liquidity|borrowers?|funding|cash flow|equities|importers?|consumers?)\b|\b(?:raises? (?:funding|borrowing|input|operating) costs|higher (?:funding|borrowing|input) costs|bid harder for marginal funding|headwind for|erodes? (?:earnings|margins|profitability|cash flow)|reduces? (?:earnings|margins|profitability|cash flow)|negative catalyst)\b/i.test(clause)) negative = true;
  }
  return positive && negative ? "Mixed" : positive ? "Bullish" : negative ? "Bearish" : neutral ? "Neutral" : undefined;
}
function signedFlow(text?: string): number | undefined {
  if (!text) return undefined;
  const s = text.replace(/[−–]/g, "-").replace(/,/g, "").trim();
  const m = s.match(/^([+-]\d+(?:\.\d+)?|0(?:\.0+)?)(?:\s|$)/);
  if (m) return Math.sign(Number(m[1]));
  if (/\bnet buying\b/i.test(s) && !/\bnet selling\b/i.test(s) && !/\b(?:no|not)\b/i.test(s)) return 1;
  if (/\bnet selling\b/i.test(s) && !/\bnet buying\b/i.test(s) && !/\b(?:no|not)\b/i.test(s)) return -1;
  return undefined;
}
export function flowImpact(cells: string[]): Impact | undefined {
  const signs = [signedFlow(cells[1]), signedFlow(cells[2])].filter((x): x is number => x !== undefined);
  if (!signs.length) return undefined;
  if (signs.includes(1) && signs.includes(-1)) return "Mixed";
  return signs.includes(1) ? "Bullish" : signs.includes(-1) ? "Bearish" : "Neutral";
}
export function breadthView(impact: Impact | null | undefined, advances: number | null, declines: number | null): ImpactView {
  if (impact != null) return {value:impact};
  return advances == null || declines == null ? {} : {value:signImpact(advances - declines),basis:observedBreadth};
}
export function textView(impact: Impact | null | undefined, text?: string | null): ImpactView {
  if (impact != null) return {value:impact};
  const value=interpretationImpact(text);
  return value ? {value,basis:interpreted} : {};
}
export function ratingView(impact: Impact | null | undefined, rating?: string): ImpactView {
  if (impact != null) return {value:impact};
  const value=ratingImpact(rating);
  return value ? {value,basis:explicitRating} : {};
}
export function rowView(name: string, row: Row): ImpactView {
  if (row.impact != null) return {value:row.impact};
  const c=row.cells;
  if (name === "indices") {
    const raw=(c[2]||"").replace("−","-").trim();
    return /^[+-]?\d+(\.\d+)?%$/.test(raw) ? {value:signImpact(Number(raw.slice(0,-1))),session:true} : {};
  }
  if (name === "flows") return {value:flowImpact(c),basis:observedFlow};
  if (name === "sectors" || name === "sector-details") return ratingView(undefined,c[1]);
  if (name === "stocks") { const rating=ratingView(undefined,c[3]); return rating.value ? rating : textView(undefined,c[2]); }
  if (name === "watchlist") { const rating=ratingView(undefined,c[2]); return rating.value ? rating : textView(undefined,c[1]); }
  if (name === "dashboard") { const rating=ratingView(undefined,c[1]); return rating.value ? rating : textView(undefined,c[2]); }
  if (name === "macro" || name === "global" || name === "derivatives") return textView(undefined,c[3]);
  if (name === "events") return textView(undefined,c[2]);
  // Levels, dates, potential risks, and raw numerical values have no automatic direction.
  return {};
}
export function sectionView(explicit: Impact | null | undefined, rows: ImpactView[]): ImpactView {
  if (explicit != null) return {value:explicit};
  const values=rows.map(r=>r.value).filter(known);
  if (!values.length) return {};
  const set=new Set(values);
  const basis="Summary of classifiable saved rows; unclassified rows remain unknown, not a weighted market forecast";
  if (set.has("Mixed") || (set.has("Bullish") && set.has("Bearish"))) return {value:"Mixed",basis};
  if (values.length !== rows.length) return {};
  return {value:set.has("Bullish") ? "Bullish" : set.has("Bearish") ? "Bearish" : "Neutral",basis};
}
export function observationView(r: {impact?: Impact | null; interpretation: string; fact: string}, section?: string): ImpactView {
  if (r.impact != null) return {value:r.impact};
  if (section === "indices") {
    const matches=[...r.fact.matchAll(/([+−-]\d+(?:\.\d+)?)%/g)].map(m=>Number(m[1].replace("−","-")));
    if (matches.length===1 && !/\b(?:forecast|expected|futures|premarket|year.to.date|weekly|monthly)\b/i.test(r.fact)) return {value:signImpact(matches[0]),session:true};
  }
  return textView(undefined,r.interpretation);
}
