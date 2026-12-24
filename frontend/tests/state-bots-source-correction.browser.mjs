import { createRequire } from 'node:module';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { createServer } from 'node:http';
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import postcss from 'postcss';
import tailwind from '@tailwindcss/postcss';
const require = createRequire(import.meta.url);
const { build } = require(process.env.STATE_BOTS_ESBUILD_PATH || 'esbuild');
const workspaceProfile = process.env.STATE_BOTS_WORKSPACE_PROFILE || 'bullpen007';
assert.ok(['bullpen007', 'bullpen-sports'].includes(workspaceProfile));
const out = resolve(process.env.STATE_BOTS_EVIDENCE_DIR || '../docs/evidence/state-bots-source-correction');
const workspaceQuery = `workspace=${workspaceProfile}`;
mkdirSync(out, { recursive: true });
const result = await build({ entryPoints: ['tests/fixtures/state-bots/correction.jsx'], bundle: true, write: false, define: {'process.env': '{}'}, jsx: 'automatic', tsconfig: 'tsconfig.json', plugins: [{ name: 'isolated-components', setup(b) {
  // Isolated evidence must not inherit account identifiers from product defaults.
  b.onLoad({ filter: /BullpenAiPageClient\.tsx$/ }, args => ({ contents: readFileSync(args.path, 'utf8')
    .replace(/const BULLPEN_ACCOUNT_USERNAME = [\s\S]*?;/, 'const BULLPEN_ACCOUNT_USERNAME = "synthetic-account";')
    .replace(/const BULLPEN_ACCOUNT_WALLET_FALLBACK =\s*[\s\S]*?;/, 'const BULLPEN_ACCOUNT_WALLET_FALLBACK = "synthetic-wallet";'), loader: 'tsx' }));
  b.onLoad({ filter: /TradingBotsOverviewPage\.tsx$/ }, args => ({ contents: readFileSync(args.path, 'utf8') + '\nexport { TradingBotCard };', loader: 'tsx' }));
  b.onLoad({ filter: /services\/api\.ts$/ }, () => ({ contents: `export const apiService = new Proxy({}, { get: (_, name) => (...args) => { (window.__fixtureApiCalls ??= []).push(String(name)); if (window.__fixtureName === "overview") return new Promise((resolve,reject) => window.__rejectReads.push(() => reject(new Error("Synthetic source unavailable")))); return Promise.reject(new Error("Synthetic source unavailable: " + String(name))); } }); export class APIError extends Error {} export class RequestTimeoutError extends Error {}`, loader: 'js' }));
  b.onLoad({ filter: /UniversalPolymarketScan\.tsx$/ }, () => ({ contents: 'export const UniversalPolymarketScan = () => null;', loader: 'js' }));
  b.onResolve({ filter: /^next\/navigation$/ }, () => ({ path: 'navigation', namespace: 'mock' }));
  b.onResolve({ filter: /^next\/dynamic$/ }, () => ({ path: 'dynamic', namespace: 'mock' }));
  b.onResolve({ filter: /hooks\/useAuth$/ }, () => ({ path: 'auth', namespace: 'mock' }));
  b.onLoad({ filter: /.*/, namespace: 'mock' }, args => ({ contents: args.path === 'auth' ? 'import {createContext} from "react"; export const AuthContext = createContext(undefined); export const useAuth = () => ({user: null, loading: true});' : args.path === 'navigation' ? 'export const useRouter = () => ({push() {}, replace() {}}); export const useSearchParams = () => new URLSearchParams();' : 'import React from "react"; export default function dynamic(loader) { const C = React.lazy(() => loader().then(defaultExport => ({default: defaultExport}))); return props => React.createElement(React.Suspense, {fallback: null}, React.createElement(C, props)); }' , loader: 'js', resolveDir: process.cwd() }));
  b.onResolve({ filter: /^next\/link$/ }, () => ({ path: 'link', namespace: 'fixture' }));
  b.onLoad({ filter: /.*/, namespace: 'fixture' }, () => ({ contents: 'import React from "react";export default function Link({children, ...props}) {return React.createElement("a", props, children)}', loader: 'js', resolveDir: process.cwd() }));
} }] });
const css = await postcss([tailwind()]).process(readFileSync('app/globals.css', 'utf8'), { from: resolve('app/globals.css') });
const server = createServer((req,res) => { res.setHeader('Content-Type', req.url === '/bundle.js' ? 'application/javascript' : 'text/html'); res.end(req.url === '/bundle.js' ? result.outputFiles[0].text : `<html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css.css}</style></head><body><div id="root"></div><script src="/bundle.js"></script></body></html>`); });
await new Promise(r => server.listen(0, '127.0.0.1', r));
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', headless: true, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1180, height: 757 }, deviceScaleFactor: 1 });
const errors = [], blocked = [];
page.on('pageerror', e => { errors.push(e.message); console.error(e.stack); });
await page.route('**/*', route => {
  const url = new URL(route.request().url());
  if (url.pathname.startsWith('/api/')) return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ positions: [], liveAvailable: false, error: 'Synthetic unavailable positions fixture' }) });
  return route.request().url().startsWith(`http://127.0.0.1:${server.address().port}/`) ? route.continue() : (blocked.push(route.request().url()), route.abort());
});

async function clearSavedFixtures() {
  await page.evaluate(async () => {
    localStorage.clear();
    await Promise.all(['investment-engine-bullpen-ai', 'investment-engine-bullpen-ai:bullpen-sports'].map(name => new Promise(resolve => {
      const request = indexedDB.deleteDatabase(name);
      request.onsuccess = request.onerror = request.onblocked = resolve;
    })));
  });
}
const evidence = [];
try {
  await page.goto(`http://127.0.0.1:${server.address().port}/?fixture=overview#overview`);
  await page.waitForFunction(() => window.__rejectReads?.length === 3);
  await page.getByRole('button', {name: 'Details', exact: true}).first().click();
  assert.match(await page.locator('body').innerText(), /Loading latest trading bot status in the background/);
  await page.evaluate(() => window.__rejectReads.forEach(reject => reject()));
  await page.getByText('Current trading bot status is unavailable. No current source snapshot was returned.', {exact: true}).first().waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(), /Loading latest trading bot status in the background/);
  await page.screenshot({path: `${out}/overview-failed-after-loading.png`, fullPage: true});
  evidence.push({fixture: 'failed-after-loading', text: await page.locator('body').innerText(), calls: await page.evaluate(() => window.__fixtureApiCalls ?? [])});
  for (const fixture of ['failed', 'zero', 'cached']) {
    await clearSavedFixtures();
    await page.goto(`http://127.0.0.1:${server.address().port}/?fixture=${fixture}&${workspaceQuery}#${fixture}`);
    await page.getByText('Total Events Scanned:', {exact: false}).last().waitFor();
    if (fixture === 'failed') await page.getByText('Event results unknown.', {exact: false}).waitFor();
    else await page.getByText('Saved snapshot ·', {exact: false}).last().waitFor();
    const text = await page.locator('body').innerText();
    assert.match(text, /synthetic-account/);
    assert.match(text, /synthetic-wallet/);
    assert.doesNotMatch(text, /0x[a-fA-F0-9]{40}/);
    assert.doesNotMatch(text, /No auto scan results yet|Run Scans and Invest Now above|No auto-run result yet|Not run yet|Not started/);
    if (workspaceProfile === 'bullpen-sports') {
      assert.match(text, /Sports Breakup/);
      if (fixture === 'failed') assert.match(text, /Not evaluated — no completed filter snapshot is available/);
    }
    if (fixture === 'failed') {
      await page.getByRole('button', {name:'Open events that passed filters · count unknown', exact:true}).click();
      const stageOnePopup = page.getByRole('dialog', {name:'Stage 1 output', exact:true});
      await stageOnePopup.waitFor();
      assert.match(await stageOnePopup.innerText(), /Fresh Bullpen Opportunities \(Unknown\)/);
      assert.doesNotMatch(await stageOnePopup.innerText(), /No (?:claimable|active|new event)|\(0\)/);
      await page.screenshot({path:`${out}/stage1-parent-and-popup.png`,fullPage:false});
      await page.setViewportSize({width:390,height:844});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const closeBounds = await stageOnePopup.getByRole('button',{name:'Close Stage 1 output',exact:true}).boundingBox();
      assert.ok(closeBounds.x >= 0 && closeBounds.x + closeBounds.width <= 390);
      await page.screenshot({path:`${out}/stage1-narrow-popup.png`,fullPage:false});
      await page.setViewportSize({width:1180,height:757});
      await page.keyboard.press('Escape');
      await stageOnePopup.waitFor({state:'hidden'});
      assert.equal(await page.getByRole('button', {name:'Open events that passed filters · count unknown',exact:true}).evaluate(el => el === document.activeElement), true);
      const names = await page.locator('button[aria-label]').evaluateAll(buttons => buttons.map(button => button.getAttribute('aria-label')));
      assert.ok(names.some(name => name === 'Open events that passed filters · count unknown'));
      const downloads = names.filter(name => name.startsWith('Download Excel'));
      assert.ok(downloads.length > 0);
      assert.ok(downloads.every(name => /count unknown/.test(name)));
      assert.match(text, /Total Events Scanned: —/);
      assert.match(text, /Events that passed Filters: —/);
      assert.match(text, /Run history unknown/);
      await page.getByRole('button', {name: 'Open LLM completion diagnostics, including selected targets, failures, and captured errors', exact: true}).click();
      await page.getByRole('dialog', {name: 'Stage 2 LLM diagnostics'}).waitFor();
      const diagnostics = await page.getByRole('dialog').innerText();
      assert.match(diagnostics, /completion, runtime and position counts are unknown/);
      assert.doesNotMatch(diagnostics, /0 unique rows|0\/0|Not started|0 completed|Active Positions: 0/);
      await page.screenshot({path: `${out}/failed-diagnostics.png`, fullPage: false});
      assert.equal(await page.getByRole('button', {name:'Close LLM run details'}).evaluate(el => el === document.activeElement), true);
      await page.keyboard.press('Tab');
      assert.equal(await page.getByRole('button', {name:'Close LLM run details'}).evaluate(el => el === document.activeElement), true);
      await page.keyboard.press('Shift+Tab');
      assert.equal(await page.getByRole('button', {name:'Close LLM run details'}).evaluate(el => el === document.activeElement), true);
      await page.keyboard.press('Escape');
      await page.getByRole('dialog').waitFor({state: 'hidden'});
      assert.match(await page.evaluate(() => document.activeElement.getAttribute('aria-label') || ''), /Open LLM completion diagnostics/);
      const formulaOpener = page.getByRole('button', {name:'Show trade amount formula',exact:true});
      await formulaOpener.press('Enter');
      const formula = page.getByRole('dialog', {name:'Trade amount formula',exact:true});
      await formula.waitFor();
      assert.equal(await formula.evaluate(el => el.contains(document.activeElement)), true);
      for (const key of ['Shift+Tab', 'Tab']) {
        await page.keyboard.press(key);
        assert.equal(await formula.evaluate(el => el.contains(document.activeElement)), true);
      }
      await page.keyboard.press('Escape');
      await formula.waitFor({state:'hidden'});
      assert.equal(await formulaOpener.evaluate(el => el === document.activeElement), true);
    } else {
      assert.match(text, fixture === 'zero' ? /Total Events Scanned: 0/ : /Total Events Scanned: 12/);
      assert.match(text, /Events that passed Filters: 0/);
      assert.match(text, /Saved snapshot/);
    }
    await page.screenshot({path: `${out}/bullpen-${fixture}.png`, fullPage: true});
    evidence.push({fixture, text, calls: await page.evaluate(() => window.__fixtureApiCalls ?? [])});
  }
  await clearSavedFixtures();
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(`http://127.0.0.1:${server.address().port}/?fixture=failed&${workspaceQuery}#failed`);
  await page.getByText('Event results unknown.', {exact: false}).waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({path: `${out}/bullpen-failed-narrow.png`, fullPage: true});
  evidence.push({fixture:'failed-narrow', text: await page.locator('body').innerText(), calls: await page.evaluate(() => window.__fixtureApiCalls ?? [])});
  await page.getByRole('button', {name:'Open LLM completion diagnostics, including selected targets, failures, and captured errors', exact: true}).click();
  await page.getByRole('dialog', {name:'Stage 2 LLM diagnostics'}).waitFor();
  await page.screenshot({path: `${out}/failed-diagnostics-narrow.png`, fullPage:false});
  await page.keyboard.press('Escape');
  await page.setViewportSize({width:1180, height:757});
  await page.goto(`http://127.0.0.1:${server.address().port}/?fixture=saved-diagnostics#saved-diagnostics`);
  await page.getByText('LLM ran on 0 unique rows', {exact: true}).waitFor();
  const savedDiagnostics = await page.getByTestId('stage-two-llm-run-dialog').innerText();
  assert.match(savedDiagnostics, /synthetic-saved-run/);
  assert.doesNotMatch(savedDiagnostics, /Stage 2 evidence unknown/);
  await page.screenshot({path: `${out}/cached-zero-diagnostics.png`, fullPage: false});
  evidence.push({fixture: 'cached-zero-diagnostics', text: savedDiagnostics});
  for (const name of ['loading', 'failed', 'partial', 'missing', 'zero', 'populated', 'cached']) {
    for (const mode of ['fresh-opportunities', 'active-positions', 'all-scanned']) {
      await page.goto(`http://127.0.0.1:${server.address().port}/?${workspaceQuery}&mode=${mode}#stage1-${name}`);
      const opener = page.getByRole('button', {name:'Open Stage 1 fixture',exact:true});
      await opener.click();
      const popup = page.getByRole('dialog');
      const text = await popup.innerText();
      const unknown = ['loading','failed','partial','missing'].includes(name);
      if (unknown) {
        assert.match(text, /[Uu]nknown/);
        assert.doesNotMatch(text, /\(0\)|No (?:claimable|active|new event)|0 events were scanned|0 events passed/);
      } else {
        assert.match(text, name === 'zero' ? /\(0\)/ : mode === 'all-scanned' ? /\(12\)/ : mode === 'active-positions' ? /\(1\)/ : /\(2\)/);
        assert.match(text, /Saved Stage 1 evidence.*2026-11-01T00:00:00Z/);
      }
      if (['populated','cached','partial'].includes(name) && mode !== 'active-positions') assert.match(text, /Synthetic retained opportunity/);
      await page.keyboard.press('Shift+Tab');
      assert.equal(await popup.evaluate(el => el.contains(document.activeElement)), true);
      await page.keyboard.press('Tab');
      assert.equal(await popup.evaluate(el => el.contains(document.activeElement)), true);
      await page.keyboard.press('Escape');
      await popup.waitFor({state:'hidden'});
      assert.equal(await opener.evaluate(el => el === document.activeElement), true);
      evidence.push({fixture:`stage1-${name}-${mode}`,text});
    }
  }
  for (const width of [1180, 390]) {
    await page.setViewportSize({width,height:844});
  await page.goto(`http://127.0.0.1:${server.address().port}/?${workspaceQuery}&mode=all-scanned#stage1-populated`);
  await page.getByRole('button', {name:'Open Stage 1 fixture',exact:true}).click();
  await page.getByRole('button', {name:'Analyse Filtered Events',exact:true}).click();
  const filterOpener = page.getByRole('button', {name:'Show 1 events caught by Synthetic fixture reason',exact:true});
  await filterOpener.click();
  const childClose = page.getByRole('button', {name:'Close filtered event list',exact:true});
  await childClose.waitFor();
  const child = page.getByRole('dialog', {name:'Stage 1 filter detail',exact:true});
  assert.equal(await childClose.evaluate(el => el === document.activeElement), true);
  const childLink = child.getByRole('link', {name:'Synthetic retained opportunity',exact:true});
  await page.keyboard.press('Shift+Tab');
  assert.equal(await childLink.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Tab');
  assert.equal(await childClose.evaluate(el => el === document.activeElement), true);
  for (const column of ['#', 'Event', 'Yes odds', 'No odds', 'Close time']) {
    await page.keyboard.press('Tab');
    const sortButton = child.getByRole('button', {name:column,exact:true});
    assert.equal(await sortButton.evaluate(el => el === document.activeElement), true);
  }
  await page.keyboard.press('Tab');
  assert.equal(await childLink.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Tab');
  assert.equal(await childClose.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Escape');
  assert.equal(await page.getByRole('dialog', {name:'All scanned events',exact:true}).isVisible(), true, 'Escape must preserve parent dialog');
  await child.waitFor({state:'hidden'});
  assert.equal(await filterOpener.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Enter');
  await child.waitFor();
  await childClose.click();
  await child.waitFor({state:'hidden'});
  assert.equal(await filterOpener.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Escape');
  await page.getByRole('dialog', {name:'All scanned events',exact:true}).waitFor({state:'hidden'});
  assert.equal(await page.getByRole('button', {name:'Open Stage 1 fixture',exact:true}).evaluate(el => el === document.activeElement), true);
  }
  await page.goto(`http://127.0.0.1:${server.address().port}/?${workspaceQuery}#filter-settings`);
  const settingsOpener = page.getByRole('button', {name:'Open scan filters',exact:true});
  await settingsOpener.press('Enter');
  const settingsDialog = page.getByRole('dialog', {name:'Scan Filters',exact:true});
  await settingsDialog.waitFor();
  assert.equal(await settingsDialog.evaluate(el => el.contains(document.activeElement)), true);
  for (const key of ['Shift+Tab', 'Tab']) {
    await page.keyboard.press(key);
    assert.equal(await settingsDialog.evaluate(el => el.contains(document.activeElement)), true);
  }
  const weatherOpener = settingsDialog.getByRole('button', {name:'View Exclude weather filter details',exact:true});
  await weatherOpener.press('Enter');
  const weatherDialog = page.getByRole('dialog', {name:'How the weather filter excludes markets',exact:true});
  await weatherDialog.waitFor();
  assert.equal(await weatherDialog.evaluate(el => el.contains(document.activeElement)), true);
  assert.equal(await settingsDialog.getAttribute('aria-modal'), 'false');
  for (const key of ['Shift+Tab', 'Tab']) {
    await page.keyboard.press(key);
    assert.equal(await weatherDialog.evaluate(el => el.contains(document.activeElement)), true);
  }
  await page.keyboard.press('Escape');
  await weatherDialog.waitFor({state:'hidden'});
  assert.equal(await settingsDialog.getAttribute('aria-modal'), 'true');
  assert.equal(await weatherOpener.evaluate(el => el === document.activeElement), true);
  await page.keyboard.press('Escape');
  await settingsDialog.waitFor({state:'hidden'});
  assert.equal(await settingsOpener.evaluate(el => el === document.activeElement), true);
  evidence.push({fixture:'scan-filters-keyboard', calls:await page.evaluate(() => window.__fixtureApiCalls ?? [])});
  const calls = evidence.flatMap(item => item.calls ?? []);
  assert.ok(calls.length > 3, 'full fixtures must exercise the synthetic passive read failures');
  assert.ok(calls.every(name => name.startsWith('get') || name === 'polymarketState'), JSON.stringify(calls));
  assert.deepEqual(errors, []);
  assert.deepEqual(blocked, []);
  writeFileSync(`${out}/result.json`, JSON.stringify({timestamp: new Date().toISOString(), workspaceProfile, viewport:'1180x757 at 100%', narrow:'390x844', calls, errors, blocked, evidence}, null, 2));
  console.log(`PASS: ${workspaceProfile}; actual overview failed-after-loading; full workspace failed, verified zero, cached; unknown control names; 21 Stage 1 state/mode fixtures; nested filter topmost keyboard at 1180/390px; diagnostics, trade amount and scan filters keyboard; no operational calls`);
} finally { await browser.close(); server.close(); }
