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
  assert.match(exit, /<ThreatRecommendationSummary receipt=\{receipt\}/);
  assert.match(exit, /<ThreatRecommendation value=\{row\?\.threat_assessment\?\.recommendation/);
  assert.match(stage, /row.assessment_type !== NEWS_ASSESSMENT && <ThreatCoverageChecklist/);
  assert.match(basket, /<ExitRiskCell /);
  assert.match(basket, /<ExitRiskBanner /);
});
