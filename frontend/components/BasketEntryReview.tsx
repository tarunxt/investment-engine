"use client";

import { formatBasketDisplayCurrency } from "@/lib/basketDisplayCalculations";
import { basketEntryQuoteExpires, OG_BASKET_ENTRY_POLICY, type BasketEntryReview } from "@/lib/ogBasketEntry";

const levelNames = {
  "prior-high": "Prior high",
  "support": "Support",
  "entry-cap": "Entry cap",
  "estimate": "Quote estimate",
};

const dateTime = (value: string | number | undefined, currency: "INR" | "USD") => {
  const date = value !== undefined ? new Date(value) : null;
  if (!date || !Number.isFinite(date.getTime())) return "Unavailable";
  return new Intl.DateTimeFormat(currency === "INR" ? "en-IN" : "en-US", {
    timeZone: currency === "INR" ? "Asia/Kolkata" : "America/New_York",
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short",
  }).format(date);
};

export function BasketEntrySummary({ review, currency }: { review: BasketEntryReview; currency: "INR" | "USD" }) {
  const tone = review.status === "deferred" ? "text-amber-900"
    : review.status === "market-now" || review.status === "limit-now" ? "text-emerald-800" : "text-slate-700";
  const evidence = review.evidence;
  const historicalLevel = review.status === "unverified" && evidence?.decision_at && evidence.prior_high != null
    && evidence.listing === review.venue && (!evidence.research_listing || evidence.research_listing === review.venue)
    ? evidence.prior_high : null;
  return <>
    <div data-entry-status={review.status} className={`whitespace-nowrap text-xs font-bold ${tone}`}>{review.label}</div>
    {review.level != null && review.levelKind ? <small className="block text-slate-700">
      {formatBasketDisplayCurrency(review.level, currency)} · {levelNames[review.levelKind]}
    </small> : historicalLevel !== null ? <small className="block text-slate-600">
      Saved prior high {formatBasketDisplayCurrency(historicalLevel, currency)}
    </small> : null}
  </>;
}

export function BasketEntryDetails({ review, currency }: { review: BasketEntryReview; currency: "INR" | "USD" }) {
  const evidence = review.evidence;
  const { quote, venue } = review;
  const exactVenue = evidence?.listing === venue && (!evidence.research_listing || evidence.research_listing === venue);
  const exitStatus = exactVenue ? evidence.exit_status ?? "Unverified" : "Unverified";
  const mode = review.draftMode === "market" ? "Market draft" : review.draftMode === "limit" ? "Limit draft" : "Manual review";
  return <div className="max-w-4xl text-sm text-slate-800">
    <p className="mb-1 font-bold">{venue} · {review.status === "exit" ? "Exit review" : "Entry details"}</p>
    <p>{review.status === "exit" && <strong>{exitStatus} · </strong>}{review.reason}</p>
    <dl className="mt-3 grid gap-x-8 gap-y-2 sm:grid-cols-2">
      {review.status === "exit" && exactVenue && evidence.exit_level != null && <div>
        <dt className="font-semibold">Chart review level</dt><dd>{formatBasketDisplayCurrency(evidence.exit_level, currency)}</dd>
      </div>}
      {review.status !== "exit" && review.maxPrice != null && <div>
        <dt className="font-semibold">Advisory maximum entry price</dt><dd>{formatBasketDisplayCurrency(review.maxPrice, currency)}</dd>
      </div>}
      <div><dt className="font-semibold">Draft mode</dt><dd>{mode}</dd></div>
      <div><dt className="font-semibold">Reference quote</dt><dd>{quote
        ? <>{formatBasketDisplayCurrency(quote.price, currency)} from {quote.source} · {dateTime(quote.asOf, currency)}</>
        : "Unavailable for this venue"}</dd></div>
      <div><dt className="font-semibold">Chart source and cutoff</dt><dd>{evidence?.source ?? "Unavailable"} · {dateTime(evidence?.decision_at, currency)}</dd></div>
      {evidence?.known_at && <div><dt className="font-semibold">Evidence known at</dt><dd>{dateTime(evidence.known_at, currency)}</dd></div>}
      <div><dt className="font-semibold">Research venue</dt><dd>{evidence?.research_listing ?? evidence?.listing ?? "Unavailable"}</dd></div>
      {review.status !== "exit" && <div><dt className="font-semibold">Opening range</dt><dd>Unavailable from saved daily bars</dd></div>}
      {quote && Number.isFinite(basketEntryQuoteExpires(quote)) && <div>
        <dt className="font-semibold">Quote expires</dt><dd>{dateTime(basketEntryQuoteExpires(quote), currency)}</dd>
      </div>}
    </dl>
    <p className="mt-3 text-xs text-slate-600">Chart calculation · {OG_BASKET_ENTRY_POLICY} · Checked {dateTime(review.checkedAt, currency)} · Advisory only</p>
  </div>;
}
