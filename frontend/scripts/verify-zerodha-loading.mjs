/** Offline rendering of the shared basket loader and production stylesheet; no APIs or orders. */
import assert from 'node:assert/strict';
import { readFile, mkdir } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { renderToStaticMarkup } from 'react-dom/server';
import React from 'react';
import postcss from 'postcss';
import tailwind from '@tailwindcss/postcss';
import { chromium } from 'playwright';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(import.meta.url);
const source = await readFile(path.join(root, 'components/ZerodhaBasketLoading.tsx'), 'utf8');
const workflow = await readFile(path.join(root, 'app/console/dashboard/_components/RebalanceWorkflowSections.tsx'), 'utf8');
// Both previews must render the shared component and the US label must be forwarded.
assert.match(workflow, /loading\s*\?\s*\(isZerodhaPreview\s*\?\s*<ZerodhaBasketLoading\s*\/>\s*:\s*\(\s*<ZerodhaBasketLoading label=\{loadingLabel\}\s*\/>/);
assert.match(workflow, /loadingLabel="Preparing IndMoney basket…"/);
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } }).outputText;
const exports = {};
new Function('require', 'exports', output)(require, exports);
const labels = { zerodha: 'Preparing Zerodha Basket', indmoney: 'Preparing IndMoney basket…' };
const css = await postcss([tailwind({ base: root })]).process(await readFile(path.join(root, 'app/globals.css'), 'utf8'), { from: path.join(root, 'app/globals.css') });

const server = createServer((req, res) => {
  const params = new URL(req.url, 'http://localhost').searchParams;
  const market = params.get('market') === 'indmoney' ? 'indmoney' : 'zerodha';
  const dark = params.get('theme') === 'dark';
  const title = market === 'indmoney' ? 'IndMoney US' : 'Zerodha India';
  const markup = renderToStaticMarkup(React.createElement(exports.ZerodhaBasketLoading, market === 'indmoney' ? { label: labels.indmoney } : {}));
  // Keep surrounding modal chrome representative; mount the actual loading body unchanged.
  const html = `<!doctype html><html class="font-sans${dark ? ' dark' : ''}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css.css}</style><body><main class="fixed inset-0 flex items-center justify-center bg-slate-950/50 p-4"><section class="w-full max-w-7xl rounded-3xl bg-white"><header class="border-b border-slate-200 p-5">${title} Place Order Basket</header><div class="overflow-auto p-5">${markup}</div><footer class="border-t border-slate-200 p-5"><button class="bg-blue-600 text-white" disabled>Review final order</button></footer></section></main></body></html>`;
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  res.end(html);
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));

let browser;
const directory = process.env.LOADING_SCREENSHOT_DIR || '/tmp/zerodha-loading-screenshots';
try {
  browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || '/usr/bin/chromium' });
  await mkdir(directory, { recursive: true });
  for (const market of Object.keys(labels)) {
    for (const theme of ['light', 'dark']) {
      for (const [width, height] of [[1440, 900], [390, 844], [320, 700]]) {
        for (const reducedMotion of ['no-preference', 'reduce']) {
          const page = await browser.newPage({ viewport: { width, height }, reducedMotion });
          try {
            await page.goto(`http://127.0.0.1:${server.address().port}/?market=${market}&theme=${theme}`);
            const status = page.getByRole('status');
            assert.equal(await status.innerText(), labels[market]);
            assert.equal(await status.getAttribute('aria-live'), 'polite');
            const metrics = await status.evaluate(el => {
              const group = el.firstElementChild, [rail, row] = group.children;
              const [spinner, text, dots] = row.children;
              const rect = node => { const r = node.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; };
              const style = getComputedStyle(spinner);
              const animations = spinner.getAnimations();
              let rotates = false;
              if (animations.length === 1) {
                const animation = animations[0];
                animation.pause();
                animation.currentTime = 0;
                const from = getComputedStyle(spinner).transform;
                animation.currentTime = 250;
                rotates = getComputedStyle(spinner).transform !== from;
              }
              return {
                rail: rect(rail), spinner: { x: rect(row).x, width: spinner.offsetWidth, height: spinner.offsetHeight }, text: rect(text), group: rect(group), status: rect(el),
                rem: parseFloat(getComputedStyle(document.documentElement).fontSize),
                dots: [...dots.children].map(d => ({ ...rect(d), opacity: getComputedStyle(d).opacity })),
                color: getComputedStyle(el).color, ring: style.borderTopColor, gap: style.borderRightColor,
                hidden: spinner.getAttribute('aria-hidden'), weight: getComputedStyle(text).fontWeight,
                size: getComputedStyle(text).fontSize, overflow: document.documentElement.scrollWidth > innerWidth,
                animations: el.getAnimations({ subtree: true }).length, rotates,
              };
            });
            assert.equal(metrics.weight, '400');
            assert.equal(metrics.rail.width, 3);
            assert.equal(metrics.rail.height, metrics.group.height);
            const scale = metrics.rem / 16;
            const closeTo = (actual, expected) => assert.ok(Math.abs(actual - expected) < 0.1, `${actual} != ${expected}`);
            closeTo(metrics.spinner.x - metrics.rail.x, 27.5 * scale);
            closeTo(metrics.text.x - metrics.spinner.x - metrics.spinner.width, 12 * scale);
            assert.equal(metrics.spinner.width, 24);
            assert.equal(metrics.spinner.height, 24);
            assert.equal(metrics.ring, metrics.color);
            assert.equal(metrics.gap, 'rgba(0, 0, 0, 0)');
            assert.equal(metrics.hidden, 'true');
            assert.deepEqual(metrics.dots.map(d => d.opacity), ['1', '0.55', '0.25']);
            closeTo(metrics.dots[0].width, 4 * scale);
            closeTo(metrics.dots[0].x - metrics.text.x, 0.5);
            closeTo(metrics.dots[1].x - metrics.dots[0].x, 11 * scale);
            assert.equal(metrics.overflow, false);
            assert.equal(metrics.animations, reducedMotion === 'reduce' ? 0 : 1);
            assert.equal(metrics.rotates, reducedMotion !== 'reduce');
            assert.ok(metrics.group.x >= 0 && metrics.group.x + metrics.group.width <= width);
            assert.ok(metrics.text.x + metrics.text.width <= metrics.group.x + metrics.group.width + 1);
            assert.ok(Math.abs(metrics.group.x + metrics.group.width / 2 - (metrics.status.x + metrics.status.width / 2)) < 1);
            if (width === 1440) {
              assert.equal(metrics.size, '29px');
              closeTo(metrics.dots[0].y - metrics.rail.y, 35 + 25 * scale);
            }
            if (reducedMotion === 'no-preference') {
              await page.screenshot({ path: path.join(directory, `${market}-${theme}-${width}.png`) });
            }
            console.log(JSON.stringify({ market, theme, width, reducedMotion, passed: true }));
          } finally {
            await page.close();
          }
        }
      }
    }
  }
} finally {
  await browser?.close();
  await new Promise(resolve => server.close(resolve));
}
