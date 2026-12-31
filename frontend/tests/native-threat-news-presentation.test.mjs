import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
test('all shared recommendation states have explicit light and dark high contrast classes', () => {
  const shared = read('../components/shared/ThreatRecommendation.tsx');
  for (const [label, style] of [
    ['No Exit Signal','bg-green-100 text-green-950 dark:bg-green-900 dark:text-green-100'],
    ['Monitor','bg-red-100 text-red-950 dark:bg-rose-200 dark:text-red-950'],
    ['Urgent Exit Review','bg-red-800 text-white dark:bg-red-800 dark:text-white'],
    ['Unverified','bg-slate-200 text-slate-900 dark:bg-slate-700 dark:text-slate-100']
  ]) assert.ok(shared.includes('"'+label+'": "'+style+'"'));
  assert.match(shared, /\{state\}\{count/);
  assert.match(shared, /reduce\(\(total, state\)/);
});
test('Stage 3 and Exit Scans / Basket V1 and V2 consume shared presentation', () => {
  const stage = read('../components/shared/NativeThreatStage.tsx');
  const exit = read('../app/console/_components/broker/ExitScans.tsx');
  const basket = read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx');
  assert.match(stage, /<ThreatRecommendation value=\{row.recommendation\}/);
  assert.match(stage, /<ThreatRecommendationSummary receipt=\{receipt\} universe/);
  assert.match(exit, /<ThreatRecommendationSummary receipt=\{track.receipt\}/);
  const banner = exit.slice(exit.indexOf('export function ExitRiskBanner'), exit.indexOf('export function ExitRiskCell'));
  assert.match(banner, /periodicReceipts\(periodic\)/);
  assert.match(banner, /<ThreatRecommendationSummary receipt=\{publication\}/);
  assert.match(banner, /publication_matches_capture/);
  assert.match(exit, /<ThreatRecommendation value=\{row\?\.threat_assessment\?\.recommendation/);
  assert.match(stage, /row.assessment_type !== NEWS_ASSESSMENT && <ThreatCoverageChecklist/);
  assert.match(basket, /<ExitRiskCell /);
  assert.match(basket, /<ExitRiskBanner /);
});

test('blocked or empty basket retains independent risk exit receipt in both versions without changing admission', () => {
  const basket = read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx');
  const dialog = basket.slice(basket.indexOf('function ScopedZerodhaBasketPreviewDialog('));
  const start = dialog.indexOf('aria-label="Basket orders, scroll to inspect"');
  const end = dialog.indexOf('className="basket-v2-footer', start);
  assert.ok(start >= 0 && end > start);
  const content = dialog.slice(start, end);
  const partialStart = content.indexOf(')) : analysisOnly ? (');
  const regularStart = content.indexOf(') : orders.length || allocationUniverse.length', partialStart);
  assert.ok(partialStart >= 0 && regularStart > partialStart);
  const partial = content.slice(partialStart, regularStart);
  assert.match(partial, /<AnalysisOnlyBasketPreview /);
  assert.match(partial, /<ExitRiskBanner state=\{exitCoverage\} market=\{exitMarket\} \/>/);
  assert.match(content, /\) : orders\.length \|\| allocationUniverse\.length \|\| reviewRows\.length \|\| !error \|\| usBasket \? \(/);
  assert.match(content, /\) : \(\s*<>\s*<ExitRiskBanner state=\{exitCoverage\} market=\{exitMarket\} \/>\s*\{error \? \(/);
  assert.equal([...content.matchAll(/<ExitRiskBanner state=\{exitCoverage\} market=\{exitMarket\} \/>/g)].length, 3);
  assert.match(dialog.slice(end), /\{renderPlaceOrderButton\("ml-auto self-end justify-center"\)\}/);
});
