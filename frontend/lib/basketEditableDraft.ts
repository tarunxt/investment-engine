export type BasketDraftContext = {
  action: string | null; directionConflict?: boolean; originalAction?: string; suggestedUnits: number | null;
  sharesAlreadyAtTarget?: number; source?: string; asOf?: string;
};
export function draftDirection(action: string | null | undefined): 'BUY' | 'SELL' | null {
  if (['Sell All','Trim','Sell'].includes(action ?? '')) return 'SELL';
  if (['Buy New','Add More','Add more','Buy'].includes(action ?? '')) return 'BUY';
  return null;
}
/** Presentation only: known zero-quantity, non-trade rows are not invalid orders. */
export function nonTradePreviewStatus(group: string, units: number | null, action: string | null | undefined): string | null {
  return (group === 'Hold' || group === 'No Action') && units === 0 && !draftDirection(action)
    ? '0 shares to trade' : null;
}
export function suggestedDraftUnits(signed: number | null | undefined): number | null {
  return typeof signed === 'number' && Number.isFinite(signed) ? Math.abs(signed) : null;
}
export function stepDraftUnits(units: number | null, delta: number): number {
  const value = units ?? 0;
  return Math.max(0, Math.min(Number.MAX_SAFE_INTEGER, Number.isInteger(value) ? value + delta : delta > 0 ? Math.ceil(value) : Math.floor(value)));
}
export function editableDraftAmount(units: number | null, price: number | null) {
  return typeof units === 'number' && Number.isFinite(units) && units >= 0 && typeof price === 'number' && Number.isFinite(price) && price > 0 && Number.isFinite(units * price) ? units * price : null;
}
export function editableDraftIssues(input: { units: number | null; price: number | null; currentUnits: number | null; exchange: string; side?: string; orderKind?: string; wholeShareReview?: string; draftContext?: BasketDraftContext }, now = Date.now()): string[] {
  const issues: string[] = [], context = input.draftContext, direction = draftDirection(context?.action);
  if (!['NSE','BSE'].includes(input.exchange)) issues.push('Unsupported exact exchange.');
  if (input.side !== undefined && input.side !== direction) issues.push('Order side does not match Action New direction.');
  if (input.orderKind !== undefined && input.orderKind !== 'Market') issues.push('This draft must remain Market; no silent LIMIT fallback.');
  if (context?.directionConflict) issues.push("Whole-share sizing conflicts with the snapshot weight difference. Review holdings and prices.");
  if (!context || !direction) issues.push('Action New has no executable buy/sell direction.');
  if (input.units === null || !Number.isSafeInteger(input.units) || input.units <= 0) issues.push('Enter a positive whole-share quantity.');
  if (input.price === null || !Number.isFinite(input.price) || input.price <= 0 || !context?.source?.startsWith('Upstox ')) issues.push('Genuine Upstox LTP unavailable; no substitute price is used.');
  if (editableDraftAmount(input.units, input.price) === null && input.units !== null && input.price !== null) issues.push('Draft amount cannot be calculated as a finite Units × Upstox LTP value.');
  const asOf = Date.parse(context?.asOf ?? '');
  if (context?.source?.startsWith('Upstox ')) {
    if (!Number.isFinite(asOf)) issues.push('Upstox supplied no valid exchange trade time for this listing.');
    else if (asOf > now + 1000) issues.push('The exchange trade time is ahead of the device clock. Check the device time and refresh the quote.');
    else if (now - asOf > 120000) {
      const lastTrade = new Intl.DateTimeFormat('en-IN', {
        timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
      }).format(asOf);
      issues.push(`Last Upstox trade on ${input.exchange}: ${lastTrade} IST. Market orders require a trade within the past 2 minutes. Waiting for a newer exchange trade.`);
    }
  }
  if (direction === 'SELL') {
    if (input.currentUnits === null || !Number.isFinite(input.currentUnits)) issues.push('Verified exact-venue holding quantity is unavailable.');
    else if (input.units !== null && input.units > Math.floor(input.currentUnits)) issues.push('Sell quantity exceeds verified whole-share holdings.');
    if (context?.action === 'Trim' && input.currentUnits === 1 && input.units === 1 && input.wholeShareReview !== 'exit') issues.push('A one-share holding cannot be partially trimmed; explicit full-exit review is required.');
  }
  return issues;
}
