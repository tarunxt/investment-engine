// Isolated browser test of the real DashboardPageClient. No backend/provider access.
// Setup without changing project dependencies:
// npm install --prefix /tmp/credx-build --cache /tmp/credx-npm-cache esbuild@0.28.2
// DASHBOARD_ESBUILD_PATH=/tmp/credx-build/node_modules/esbuild node scripts/dashboard-freshness-playwright.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
const require = createRequire(import.meta.url);
const { build } = require(process.env.DASHBOARD_ESBUILD_PATH || "esbuild");
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.resolve(
  process.env.DASHBOARD_EVIDENCE_DIR || "/tmp/credx-dashboard-evidence",
);
await mkdir(out, { recursive: true });
const fixture = await readFile(
  path.join(root, "scripts/fixtures/dashboard-freshness.tsx.txt"),
  "utf8",
);
const mocks = {
  "@/hooks/useAuth": 'import {createContext} from "react"; export const AuthContext = createContext(undefined); export const useAuth = () => ({user:{id:9001, role:"admin"}})',
  "@/hooks/useRebalanceCostQuote": 'export const fetchReferenceQuote = async () => ({rate:82,date:"2026-01-01",source:"Test reference"})',
  "@/services/api": `export class APIError extends Error {
      constructor(status, message) { super(message); this.status = status; }
    }
    export const apiService = {
      get: url => window.readDashboard(url),
      post: (url, batch) => url.endsWith("/buy-history/read") ? window.readBuyHistory(url, batch)
        : url.endsWith("/backfill") ? window.requestBackfill(url, batch) : window.saveUsPriceBatch(url, batch),
      put: async (url, preference) => {
        window.savedPrefs[preference.field] = preference.value;
        return {saved:true};
      },
      zerodhaPortfolioOverview: () => window.readSource("zerodha"),
      zerodhaStatus: () => window.readKiteStatus(),
      zerodhaSyncPortfolio: async () => {
        if (!await window.queueKiteSync()) throw new APIError(401, "Kite session expired");
        return {queued:true};
      },
      zerodhaLoginUrl: async () => {
        window.kiteEvents.push("login URL");
        return {configured:true,login_url:"/kite-login"};
      },
      indmoneyUsPortfolioOverview: () => window.readSource("indmoney"),
      indmoneyUsSessionSuggestion: async () => ({market_session_date:"2026-12-01"}),
      getAutoRebalanceHistory: async () => ({items:[]}),
      indmoneyVerifiedListings: async () => ({listings:[],reason:null}),
      indmoneyUsPortfolioSnapshot: async () => (await window.readSource("indmoney-basket-snapshot")).latest,
    };`,
  "next/dynamic":
    'import React, {lazy,Suspense} from "react"; export default (load,options) => { const C=lazy(()=>load().then(component=>({default:component.default || component}))); return props=><Suspense fallback={options?.loading ? React.createElement(options.loading):null}><C {...props}/></Suspense> }',
  "next/link":
    'import React from "react"; export default ({children,prefetch,...props}) => <a {...props}>{children}</a>',
};
await build({
  stdin: {
    contents: fixture,
    resolveDir: path.join(root, "scripts/fixtures"),
    sourcefile: "fixture.tsx",
    loader: "tsx",
  },
  bundle: true,
  define: {
    "process.env.NEXT_PUBLIC_API_URL": "undefined",
    "process.env.NEXT_PUBLIC_DASHBOARD_DISTRIBUTIONS": "undefined",
    "process.env.NEXT_PUBLIC_DISABLE_AUTH": "undefined",
  },
  outfile: path.join(out, "fixture.js"),
  jsx: "automatic",
  plugins: [
    {
      name: "isolated-effects",
      setup(b) {
        b.onResolve({ filter: /.*/ }, (args) => {
          if (mocks[args.path]) return { path: args.path, namespace: "mock" };
          if (args.path.startsWith("@/"))
            return b.resolve(path.join(root, args.path.slice(2)), {
              resolveDir: root,
              kind: args.kind,
            });
        });
        b.onLoad({ filter: /.*/, namespace: "mock" }, (args) => ({
          contents: mocks[args.path],
          loader: "tsx",
          resolveDir: root,
        }));
      },
    },
  ],
});
const css = await postcss([tailwind({ base: root })]).process(
  await readFile(path.join(root, "app/globals.css"), "utf8"),
  { from: path.join(root, "app/globals.css") },
);
const marketModulesCss = await readFile(path.join(out, "fixture.css"), "utf8");
await writeFile(path.join(out, "fixture-modules.css"), marketModulesCss);
await writeFile(path.join(out, "fixture.css"), css.css);
const server = createServer(async (req, res) => {
  if (req.url === "/kite-login") {
    res.setHeader("Content-Type", "text/html");
    res.end(`<title>Kite sign-in fixture</title><button onclick='opener.kiteConnected = true; opener.postMessage({type:"zerodha_connected"}, location.origin)'>Complete Kite sign-in</button>`);
    return;
  }
  if (req.url === "/fixture.js" || req.url === "/fixture.css" || req.url === "/fixture-modules.css") {
    res.setHeader(
      "Content-Type",
      req.url.endsWith(".js") ? "text/javascript" : "text/css",
    );
    res.end(await readFile(path.join(out, req.url.slice(1))));
    return;
  }
  res.end(
    `<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/fixture.css">${req.url?.includes("state=market-review") ? '<link rel="stylesheet" href="/fixture-modules.css">' : ""}</head><body style="background:#f5f7fb;font-family:Arial,sans-serif"><main style="max-width:1280px;margin:auto;padding:28px" id="root"></main><script type="module" src="/fixture.js"></script></body></html>`,
  );
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || "/usr/bin/chromium",
  headless: true,
  args: ["--no-sandbox"],
  ignoreDefaultArgs: ["--disable-popup-blocking"],
});
const results = [];
const kiteSockets = new WeakMap();
async function newDashboardPage() {
  const page = await browser.newPage();
  await page.routeWebSocket(/\/ws\/zerodha\/portfolio\?/, socket => kiteSockets.set(page, socket));
  return page;
}

try {
  for (const state of ["success", "loading", "empty", "cached", "mixed", "enabled", "reference", "malformed-basket"]) {
    const page = await newDashboardPage();
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto(`${origin}/?state=${state}`);
    const board = page.getByRole("main");
    await page.getByText("Broker balances and snapshot freshness",{exact:true}).click();
    const overview = page.getByRole("region", { name: "Broker balances and freshness" });
    await overview.waitFor();
    if (state === "loading") await overview.getByText("Loading saved balances…").first().waitFor();
    else if (state === "empty") await overview.getByText("No saved balances available").first().waitFor();
    else if (state === "cached") {
      await overview.getByText("Refresh failed · Last-known values shown").waitFor();
      assert.ok((await overview.innerText()).includes("₹1.28L"));
    } else {
      await overview.getByText("Saved snapshot available").first().waitFor();
      assert.ok((await overview.innerText()).includes("₹1.28L"));
      if (state === "mixed") {
        await overview.getByText("Components have different capture times.").waitFor();
        assert.ok((await overview.innerText()).includes("Cash · $0"));
      }
      const total = {enabled:"₹2.26L", success:"₹2.16L", mixed:"₹2.12L", reference:"₹2.14L", "malformed-basket":"₹2.16L"}[state];
      await board.getByText(total, {exact:true}).waitFor();
      if (state === "malformed-basket") {
        // Order-basket pricing is intentionally deferred until its section is near
        // the viewport. Exercise the real user scroll rather than waiting offscreen.
        await board.getByRole("heading", { name: "Latest action tags", exact: true }).scrollIntoViewIfNeeded();
        await board.getByText(/Saved order basket data is incomplete/).first().waitFor();
        assert.ok(await overview.isVisible());
      }
      if (state === "reference") await board.getByText("Estimated INR", {exact:true}).waitFor();
      if (state === "success") {
        const performance = board.getByRole("region", { name: "Portfolio market performance" });
        const moverCharts = {
          "India top gainers": ["NSE:IN0", "NSE:IN1", "NSE:IN2", "NSE:IN3", "NSE:IN4"],
          "India top losers": ["BSE:IN9", "NSE:IN8", "NSE:IN7", "NSE:IN6", "NSE:IN5"],
          "US top gainers": ["US0", "NASDAQ:US1", "NASDAQ:US2", "NASDAQ:US3", "NASDAQ:US4"],
          "US top losers": ["NYSE:US9", "NASDAQ:US8", "NASDAQ:US7", "NASDAQ:US6", "NASDAQ:US5"],
        };
        const chartUrl = symbol => `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(symbol)}`;
        for (const [title, symbols] of Object.entries(moverCharts)) {
          const table = performance.getByRole("table", { name: title, exact: true });
          const links = table.getByRole("link");
          await links.last().waitFor();
          assert.equal(await table.getByRole("row").count(), 6);
          assert.deepEqual(
            await links.evaluateAll(anchors => anchors.map(a => [a.href, a.target, a.rel])),
            symbols.map(symbol => [chartUrl(symbol), "_blank", "noopener noreferrer"]),
          );
        }
        await page.context().route("https://www.tradingview.com/chart/**", route => route.fulfill({
          contentType: "text/html",
          body: "<title>TradingView chart fixture</title>",
        }));
        const [chart] = await Promise.all([
          page.waitForEvent("popup"),
          performance.getByRole("link", { name: "American Company 0 US0" }).click(),
        ]);
        await chart.waitForURL(chartUrl("US0"));
        await chart.close();
        const indiaChart = performance.getByRole("group", { name: "India daily percentage change chart" });
        const usChart = performance.getByRole("group", { name: "US daily percentage change chart" });
        await indiaChart.getByText("₹58.10 (+1.36%)", { exact: true }).waitFor();
        await indiaChart.getByText("Nifty 50", { exact: true }).waitFor();
        await indiaChart.getByText("Sensex", { exact: true }).waitFor();
        await usChart.getByText("Nasdaq Composite", { exact: true }).waitFor();
        await usChart.getByText("-$42.34 (-0.97%)", { exact: true }).waitFor();
        const session = performance.getByLabel("India trading session");
        await session.selectOption("2026-11-30");
        await indiaChart.getByText("+1.72%", { exact: true }).waitFor();
        await session.selectOption("");
        const usSession = performance.getByLabel("US trading session");
        await usSession.selectOption("2026-11-30");
        await usChart.getByText("+0.68%", { exact: true }).waitFor();
        await usSession.selectOption("");
        const indiaHistory = performance.getByRole("region", { name: "India cumulative P&L" });
        const usHistory = performance.getByRole("region", { name: "US cumulative P&L" });
        const indiaRange = indiaHistory.getByLabel("India cumulative P&L range");
        const usRange = usHistory.getByLabel("US cumulative P&L range");
        assert.equal(await indiaRange.inputValue(), "3mo");
        assert.equal(await usRange.inputValue(), "3mo");
        await indiaHistory.getByRole("button", { name: "Remove Nifty 50 from India chart" }).waitFor();
        await usHistory.getByRole("button", { name: "Remove S&P 500 from US chart" }).waitFor();
        await usHistory.getByRole("button", { name: "Remove Dow Jones Industrial Average from US chart" }).waitFor();
        await indiaHistory.getByRole("radio", { name: "Portfolio Value" }).check();
        await indiaHistory.getByRole("img", { name: "India portfolio and rebased index value by trading day" }).waitFor();
        await indiaHistory.getByText(/Indexes rebased to/).waitFor();
        assert.equal(await usHistory.getByRole("radio", { name: "Cumulative returns (%)" }).isChecked(), true);
        await indiaHistory.getByRole("radio", { name: "Cumulative returns (%)" }).check();
        assert.equal(await performance.getByRole("link", {name: "See all India top gainers"}).getAttribute("href"), "/console/zerodha#portfolio-holdings");
        assert.equal(await performance.getByRole("link", {name: "See all US top losers"}).getAttribute("href"), "/console/indmoney-us#portfolio-holdings");
        await page.waitForFunction(() => window.backfillRequests?.some(r => r.url.includes("/us/backfill") && r.batch.automatic));
        assert.equal(await performance.getByRole("button", { name: "Backfill from saved trades" }).count(), 0);
        await usHistory.getByText("2 of 3 sessions · 1 estimated").waitFor();
        await indiaHistory.getByLabel("Add India index").selectOption("fmcg");
        await indiaHistory.getByRole("button", { name: "Remove Nifty FMCG from India chart" }).waitFor();
        await indiaHistory.getByRole("button", { name: "Remove Sensex from India chart" }).click();
        assert.equal(await indiaHistory.getByRole("button", { name: "Remove Sensex from India chart" }).count(), 0);
        await session.selectOption("7d");
        assert.equal(await indiaRange.inputValue(), "3mo");
        await performance.getByRole("region", { name: "India performance" }).getByText("₹92.00", {exact: true}).waitFor();
        await indiaRange.selectOption("30d");
        await indiaHistory.getByText("3 Nov 2026 – 2 Dec 2026", {exact: true}).waitFor();
        assert.equal(await session.inputValue(), "7d");
        await indiaRange.selectOption("2026-12-01");
        await indiaHistory.getByText("Portfolio +1.36%", {exact: true}).waitFor();
        await indiaHistory.getByText("Nifty FMCG -0.98%", {exact: true}).waitFor();
        assert.equal(await session.inputValue(), "7d");
        assert.equal(await usRange.inputValue(), "3mo");
        await usRange.selectOption("2026-11-30");
        await usHistory.getByText("S&P 500 +2.00%", {exact: true}).waitFor();
        assert.equal(await usSession.inputValue(), "");
        await usSession.selectOption("");
        await session.selectOption("");
        await page.setViewportSize({ width: 375, height: 812 });
        assert.ok(await performance.evaluate(region => region.scrollWidth <= region.clientWidth));
        await page.setViewportSize({ width: 1280, height: 800 });
        await page.getByRole("button",{name:"Hide investment numbers"}).click();
        await indiaChart.getByText("Hidden", { exact: true }).waitFor();
        assert.equal(await indiaHistory.getByText("+2.56%", {exact: true}).count(), 0);
        assert.equal(await performance.getByText("+7.35%", { exact: true }).count(), 0);
        assert.equal(await indiaChart.getByText("+0.71%", { exact: true }).count(), 1);
        assert.ok(!(await overview.innerText()).includes("1,28,000"));
        await page.getByRole("button",{name:"Show investment numbers"}).click();
        await page.evaluate(() => { window.fail = true; });
        await page.getByRole("button",{name:"Refresh Portfolios"}).click();
        await page.getByRole("status").filter({hasText:"Fixture source offline"}).waitFor();
        assert.ok((await overview.innerText()).includes("₹1.28L"));
      }
    }
    assert.deepEqual((await page.getByRole("tab").allTextContents()).map(value => value.trim()), ["Overview", "Today's Market Review", "Notifications 🔔"]);
    assert.equal(/Bullpen/.test(await overview.innerText()), state === "enabled");
    assert.equal((await page.evaluate(() => window.reads)).includes("bullpen"), state === "enabled");
    if(state==="success"){
      assert.equal(await page.getByLabel("Amount basis").inputValue(),"value");
      await page.getByRole("button",{name:"Exclude cash",exact:true}).click();
      await page.getByRole("button",{name:"Top 20 stocks",exact:true}).click();
      await page.getByRole("button",{name:"Tables",exact:true}).click();
      await page.getByRole("tab",{name:"Notifications 🔔",exact:true}).click();
      await page.getByText(/Persistent risk review ledger/).waitFor();
      await page.getByRole("heading",{name:"Zerodha India",exact:true}).waitFor();
      await page.getByRole("heading",{name:"INDmoney US",exact:true}).waitFor();
      await page.reload();
      await page.getByRole("tab",{name:"Notifications 🔔",selected:true}).waitFor();
      await page.getByText(/No unread count can be verified/).waitFor();
      await page.getByRole("tab",{name:"Today's Market Review"}).click();
      await page.reload();
      await page.getByRole("tab",{name:"Today's Market Review",selected:true}).waitFor();
      await page.getByRole("tab",{name:"Overview",exact:true}).click();
      await page.getByRole("button", { name: "Show portfolio distributions", exact: true }).press("Enter");
      await page.getByRole("button",{name:"Include cash",exact:true}).waitFor();
      assert.equal(await page.getByRole("button",{name:"Top 20 stocks"}).getAttribute("aria-pressed"),"true");
      assert.equal(await page.getByRole("button",{name:"Tables",exact:true}).getAttribute("aria-pressed"),"true");
    }
    assert.deepEqual(errors, []);
    results.push({state,passed:true});
    await page.close();
  }


  // Real market-review component, immutable combined and legacy fixture receipts.
  const reviewPage = await newDashboardPage();
  const reviewErrors = [];
  reviewPage.on("pageerror", e => reviewErrors.push(e.message));
  await reviewPage.goto(`${origin}/?state=market-review&tab=market-review`);
  await reviewPage.getByRole("tab",{name:"Today's Market Review",exact:true}).click();
  await reviewPage.getByRole("heading",{name:"My Portfolio Review",exact:true}).waitFor();
  const section = reviewPage.getByRole("heading",{name:"My Portfolio Review",exact:true}).locator("xpath=..");
  const bull = section.getByRole("rowheader",{name:/^NSE:A/}).locator("xpath=..").getByText("Bullish",{exact:true});
  const bear = section.getByRole("rowheader",{name:/^NASDAQ:A/}).locator("xpath=..").getByText("Bearish",{exact:true});
  await bull.waitFor(); await bear.waitFor();
  assert.notEqual(await bull.getAttribute("class"), await bear.getAttribute("class"));

  await reviewPage.getByRole("button",{name:"Charts",exact:true}).click();
  await reviewPage.locator("#review-sectors summary").filter({hasText:"Fixture negative sector"}).waitFor();
  // Real computed CSS in the legend, sector cards and stock catalyst (not merely class names).
  for (const [theme, width] of [["light",1280],["dark",1280],["light",390],["dark",390]]) {
    await reviewPage.setViewportSize({width,height:900});
    await reviewPage.evaluate(theme=>{
      document.documentElement.classList.toggle("dark",theme==="dark");
      document.documentElement.style.colorScheme=theme;
    },theme);
    const {palette,sectorTags,stockTags} = await reviewPage.evaluate(()=>{
      const canvas=document.createElement("canvas");canvas.width=canvas.height=1;
      const ctx=canvas.getContext("2d");
      function rgb(value){ctx.clearRect(0,0,1,1);ctx.fillStyle=value;ctx.fillRect(0,0,1,1);return [...ctx.getImageData(0,0,1,1).data];}
      const legend=[...document.querySelectorAll('[title="Editorial directional inference, not a trade instruction"]')].slice(0,5);
      const collect=elements=>Object.fromEntries([...elements].map(el=>{const c=getComputedStyle(el);return [el.textContent.trim(),{fg:rgb(c.color),bg:rgb(c.backgroundColor)}]}));
      return {palette:collect(legend),sectorTags:collect(document.querySelectorAll("#review-sectors summary span")),stockTags:[...document.querySelectorAll("#review-stocks tbody span")].filter(el=>el.textContent.trim()==="Mixed").map(el=>{const c=getComputedStyle(el);return {fg:rgb(c.color),bg:rgb(c.backgroundColor)};})};
    });
    const lum=rgb=>rgb.slice(0,3).map(v=>{const n=v/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4;}).reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);
    for(const label of ["Bullish","Bearish","Neutral","Mixed","Unclassified"]){
      assert.ok(palette[label],theme+" "+label+" rendered");
      assert.equal(palette[label].bg[3],255,theme+" "+label+" opaque badge");
      const f=lum(palette[label].fg),b=lum(palette[label].bg);
      assert.ok((Math.max(f,b)+.05)/(Math.min(f,b)+.05)>=4.5,theme+" "+label+" AA contrast");
    }
    const {Bullish, Bearish, Mixed, Neutral}=palette;
    assert.ok(Bullish.fg[1]>Bullish.fg[0] && Bullish.fg[1]>Bullish.fg[2],theme+" green bullish");
    assert.ok(Bearish.fg[0]>Bearish.fg[1] && Bearish.fg[0]>Bearish.fg[2],theme+" red bearish");
    assert.ok(Mixed.fg[0]>Mixed.fg[2] && Mixed.fg[1]>Mixed.fg[2],theme+" amber mixed");
    assert.notDeepEqual(Bullish.bg,Bearish.bg);
    assert.notDeepEqual(Mixed.bg,Neutral.bg);
    for(const [rating,signal] of [["Positive","Bullish"],["Negative","Bearish"],["Cautious","Mixed"],["Neutral","Neutral"]]){
      assert.deepEqual(sectorTags[rating],palette[signal],theme+" sector rating "+rating);
      assert.deepEqual(sectorTags[signal],palette[signal],theme+" sector signal "+signal);
    }
    assert.equal(stockTags.length,2,theme+" stock bias and impact tags");
    for(const tag of stockTags)assert.deepEqual(tag,palette.Mixed,theme+" amber stock bias and impact");
  }
  await reviewPage.setViewportSize({width:1280,height:900});
  await reviewPage.evaluate(()=>{document.documentElement.classList.remove("dark");document.documentElement.style.colorScheme="light";});

  assert.equal(await section.getByRole("rowheader",{name:/^NASDAQ:B/}).locator("xpath=..").getByText("Unclassified",{exact:true}).count(),1);
  await reviewPage.getByRole("rowheader",{name:"Explicit unknown",exact:true}).locator("xpath=..").getByText("Unclassified",{exact:true}).waitFor();
  assert.equal(await section.getByText("Fixture material-risk uncertainty",{exact:false}).count(),2);
  const routineSummaries = await section.getByText("Routine disclosures retained for audit (1)",{exact:true}).all();
  assert.equal(routineSummaries.length,2);
  assert.equal(await section.getByText("Fixture routine no-impact filing",{exact:true}).filter({visible:true}).count(),0);
  for(const summary of routineSummaries) await summary.click();
  assert.equal(await section.getByText("Fixture routine no-impact filing",{exact:true}).filter({visible:true}).count(),2);
  assert.equal(await section.locator('a[href="https://example.com/routine"]').filter({visible:true}).count(),2);
  for(const summary of routineSummaries) await summary.click();
  assert.equal(await section.getByText("Fixture routine no-impact filing",{exact:true}).filter({visible:true}).count(),0);
  assert.equal(await section.getByText(/1 fully checked \/ 4 holdings · 1 partially checked · 1 reconciled without recorded coverage checks · 1 unresolved identities/).count(),2);
  for(const summary of await section.getByText("Holdings and source coverage (4 holdings; 3 reconciled)",{exact:true}).all()) await summary.click();
  assert.equal(await section.getByText("Issuer IR unavailable",{exact:false}).count(),2);
  assert.equal(await section.getByText("Unassessed · no recorded research evidence",{exact:true}).count(),2);
  for(const summary of await section.getByText("Notifications and Threat Analysis",{exact:true}).all()) await summary.click();
  assert.equal(await section.getByText("Ledger read only",{exact:true}).count(),2);
  assert.equal(await section.getByText("Independent evidence incomplete",{exact:false}).count(),2);
  assert.ok((await section.getByRole("link",{name:"Source 1",exact:true}).first().getAttribute("href")).startsWith("https://example.com/"));
  const layout = reviewPage.getByRole("button",{name:"Charts",exact:true});
  await layout.click();
  assert.ok(await reviewPage.getByText("Bullish · session",{exact:true}).first().isVisible());
  assert.ok(await reviewPage.getByText("Bearish · session",{exact:true}).first().isVisible());
  assert.equal(await reviewPage.getByRole("row",{name:/US fixture stocks/}).getByText("Bearish",{exact:true}).count(),1);
  await reviewPage.getByRole("button",{name:"Tables",exact:true}).click();
  assert.ok(await reviewPage.locator("#review-macro").getByRole("columnheader",{name:"Impact · inference",exact:true}).isVisible());
  const sectorTable=reviewPage.locator("#review-sector-details");
  for(const [sector,rating,signal] of [["positive","Positive","Bullish"],["negative","Negative","Bearish"],["cautious","Cautious","Mixed"]]){
    const row=sectorTable.getByRole("rowheader",{name:"Fixture "+sector+" sector",exact:true}).locator("xpath=..");
    const ratingTag=row.getByText(rating,{exact:true}),signalTag=row.getByText(signal,{exact:true});
    await signalTag.waitFor();
    assert.equal(await ratingTag.getAttribute("class"),await signalTag.getAttribute("class"),"matching table sector badge for "+rating);
  }
  await reviewPage.getByRole("button",{name:"Events",exact:true}).click();
  assert.ok(await reviewPage.getByRole("heading",{name:/Events that can change the view/}).isVisible());
  await reviewPage.getByRole("button",{name:"Previous",exact:true}).click();
  await reviewPage.getByRole("heading",{name:/Archived market review/}).waitFor();
  await reviewPage.getByRole("button",{name:"Charts",exact:true}).click();
  await reviewPage.getByText("Bullish · session",{exact:true}).first().waitFor();
  assert.ok(await reviewPage.locator("#review-macro").getByText("Unclassified",{exact:true}).first().isVisible());
  const legacyRow = name=>reviewPage.getByRole("rowheader",{name,exact:true}).locator("xpath=..");
  for(const [name,tag] of [["Conflicting flows","Mixed"],["Available inflow","Bullish"],["Funding pressure","Bearish"],["Direct order benefit","Bullish"],["Negated effect","Unclassified"]]){
    await legacyRow(name).getByText(tag,{exact:true}).waitFor();
  }
  assert.ok(await reviewPage.getByRole("heading",{name:/Institutional flows Mixed/}).isVisible());

  assert.deepEqual(reviewErrors, []);
  results.push({state:"market-review-impact-and-coverage",passed:true});
  await reviewPage.close();

  const moversPage = await newDashboardPage();
  await moversPage.goto(`${origin}/?state=buy-history`);
  const moverTables = [
    ["India top gainers", "IN0", { symbol: "IN0", exchange: "NSE", isin: "INE002A01018", aliases: [] }, "₹100.00"],
    ["India top losers", "IN9", { symbol: "IN9", exchange: "BSE" }, null],
    ["US top gainers", "US0", { symbol: "US0", exchange: "NASDAQ" }, "$10.00"],
    ["US top losers", "US9", { symbol: "US9", exchange: "NYSE" }, "$20.00"],
  ];
  assert.deepEqual(await moversPage.evaluate(() => window.buyHistoryReads), []);
  for (const [table, symbol, listing, price] of moverTables) {
    const moverTable = moversPage.getByRole("table", { name: table, exact: true });
    const trigger = moverTable.getByRole("button", { name: `Buy history for ${symbol}`, exact: true });
    await trigger.waitFor();
    assert.equal(await moverTable.getByRole("button", { name: /^Buy history for / }).count(), 5);
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
    const panel = moversPage.getByRole("dialog", { name: `${symbol} buy history`, exact: true });
    if (symbol === "IN0") {
      await moversPage.evaluate(() => { window.failBuyHistoryOnce = true; });
      await trigger.press("Enter");
      await panel.getByRole("alert").getByText("Couldn’t load buy history.", { exact: false }).waitFor();
      await panel.getByRole("button", { name: "Retry", exact: true }).click();
    } else await trigger.click();
    assert.equal(await trigger.getAttribute("aria-expanded"), "true");
    if (price) {
      await panel.getByRole("cell", { name: price, exact: true }).last().waitFor();
      await panel.getByRole("cell", { name: "1 Dec 2026", exact: true }).waitFor();
      await panel.getByText("Tight Base", { exact: true }).waitFor();
      await panel.getByText("Run #32 · broker order", { exact: true }).waitFor();
      await panel.getByRole("cell", { name: "0.87654", exact: true }).waitFor();
      if (symbol === "US0") {
        await panel.getByRole("cell", { name: "0.75", exact: true }).waitFor();
        await panel.getByRole("cell", { name: "$10.50", exact: true }).waitFor();
      }
      if (symbol === "US9") assert.equal(await panel.getByText("20 Nov 2026", { exact: true }).count(), 0);
    } else await panel.getByRole("rowheader", { name: "Buy details unavailable", exact: true }).waitFor();
    const lastRead = await moversPage.evaluate(() => window.buyHistoryReads.at(-1));
    assert.deepEqual(lastRead.query.listings, [listing]);
    assert.equal(lastRead.url.includes(`/scorecards/${table.startsWith("India") ? "india" : "indmoney_us"}/`), true);
    assert.ok(Number.isFinite(Date.parse(lastRead.query.as_of)));
    if (symbol === "IN0") {
      await moversPage.keyboard.press("Escape");
      assert.equal(await trigger.evaluate(button => button === document.activeElement), true);
    } else await trigger.click();
    await panel.waitFor({ state: "hidden" });
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
  }
  await moversPage.setViewportSize({ width: 375, height: 812 });
  const mobileTrigger = moversPage.getByRole("button", { name: "Buy history for IN0", exact: true });
  await mobileTrigger.click();
  const mobilePopup = moversPage.getByRole("dialog", { name: "IN0 buy history" });
  const purchaseDetails = mobilePopup.getByRole("region", { name: "Purchase details" });
  await purchaseDetails.waitFor();
  assert.ok(await mobilePopup.evaluate(panel => {
    const { left, right } = panel.getBoundingClientRect();
    return left >= 0 && right <= window.innerWidth;
  }));
  assert.ok(await purchaseDetails.evaluate(table => table.scrollWidth > table.clientWidth));
  await mobilePopup.getByRole("button", { name: "Close buy history" }).click();
  await mobilePopup.waitFor({ state: "hidden" });
  await moversPage.getByRole("button", { name: "Hide investment numbers" }).click();
  const readsBeforeHidden = await moversPage.evaluate(() => window.buyHistoryReads.length);
  await mobileTrigger.click();
  await mobilePopup.getByText("Show investment numbers to view buy history.").waitFor();
  assert.equal(await mobilePopup.getByRole("table").count(), 0);
  assert.equal(await moversPage.evaluate(() => window.buyHistoryReads.length), readsBeforeHidden);
  results.push({ state: "portfolio-movers-buy-history", passed: true });
  await moversPage.close();

  const livePage = await newDashboardPage();
  const pageErrors = [];
  livePage.on("pageerror", error => pageErrors.push(error.message));
  await livePage.goto(`${origin}/?state=kite-live-snapshot`);
  const performance = livePage.getByRole("region", { name: "Portfolio market performance" });
  const indiaChart = performance.getByRole("group", { name: "India daily percentage change chart" });
  const indiaSession = performance.getByLabel("India trading session");
  const distributions = livePage.getByRole("region", { name: "Portfolio distributions" });
  const indiaGainers = performance.getByRole("table", { name: "India top gainers" });
  const usGainers = performance.getByRole("table", { name: "US top gainers" });
  const liveUsChart = performance.getByRole("group", { name: "US daily percentage change chart" });
  await indiaChart.getByText("₹58.10 (+1.36%)", { exact: true }).waitFor();
  assert.deepEqual(await livePage.evaluate(() => window.reads.filter(read => read.startsWith("distributions-"))), []);
  await livePage.getByRole("button", { name: "Show portfolio distributions", exact: true }).press("Enter");
  await distributions.getByText("₹0.02L holdings", { exact: false }).first().waitFor();
  // Settle the intentionally lazy basket read before measuring the effect of a
  // saved snapshot event. It is a separate API from the portfolio overview.
  await distributions.getByRole("heading", { name: "Latest action tags" }).scrollIntoViewIfNeeded();
  await livePage.waitForFunction(() => window.reads.includes("indmoney-basket-snapshot"));
  await livePage.getByText("Broker balances and snapshot freshness", { exact: true }).click();
  await livePage.getByText("₹2.16L", { exact: true }).waitFor();
  await livePage.waitForFunction(() => window.reads.filter(read => read === "portfolio-revisions").length >= 1);
  await indiaSession.selectOption("2026-11-30");
  const readUs = () => livePage.evaluate(() =>
    window.reads.filter(read => ["performance-us", "distributions-us", "indmoney", "indmoney-basket-snapshot"].includes(read)),
  );
  const initialUsReads = await readUs();
  const firstCapture = await livePage.evaluate(() => window.saveKiteSnapshot());
  const socket = kiteSockets.get(livePage);
  assert.ok(socket, "dashboard subscribed to saved Kite snapshots");
  socket.send(JSON.stringify({ type: "zerodha.portfolio_snapshot_saved", captured_at: firstCapture }));
  await indiaGainers.getByRole("link", { name: /^Kite capture 1/ }).waitFor({ timeout: 4000 });
  await livePage.getByText("₹2.36L", { exact: true }).waitFor();
  await distributions.getByText("₹1.02L holdings", { exact: false }).first().waitFor();
  assert.equal(await indiaSession.inputValue(), "2026-11-30");
  await indiaChart.getByText("+1.72%", { exact: true }).waitFor();
  await indiaSession.selectOption("");
  await indiaChart.getByText("₹158.10 (+2.36%)", { exact: true }).waitFor();
  assert.deepEqual(await readUs(), initialUsReads, "a Kite event only reloads India data");
  assert.equal((await livePage.evaluate(() => window.kiteEvents)).length, 0);
  results.push({ state: "kite-live-snapshot", passed: true });

  const beforeImport = await livePage.evaluate(() => ({
    projectionReads: window.projections.length,
    indiaReads: window.reads.filter(read => ["performance-india", "distributions-india", "zerodha"].includes(read)).length,
  }));
  const imported = await livePage.evaluate(() => window.saveIndmoneySnapshot(true));
  socket.send(JSON.stringify({ type: "indmoney.portfolio_snapshot_saved", snapshot_id: imported }));
  await usGainers.getByRole("link", { name: /^INDmoney import 2/ }).waitFor({ timeout: 4000 });
  await liveUsChart.getByText("-$32.34 (-0.97%)", { exact: true }).waitFor();
  await livePage.getByText("₹2.45L", { exact: true }).waitFor();
  await distributions.getByText("₹1.84L holdings", { exact: false }).first().waitFor();
  const afterImport = await livePage.evaluate(({projectionReads, indiaReads}) => ({
    projections: window.projections.slice(projectionReads),
    newIndiaReads: window.reads.filter(read => ["performance-india", "distributions-india", "zerodha"].includes(read)).length - indiaReads,
    brokerActions: window.kiteEvents,
  }), beforeImport);
  assert.deepEqual(afterImport.projections.map(read => read.view).sort(), ["distributions-us", "performance-us"]);
  assert.ok(afterImport.projections.every(read => read.savedOnly));
  assert.equal(afterImport.newIndiaReads, 0);
  assert.deepEqual(afterImport.brokerActions, []);
  results.push({ state: "indmoney-same-capture-auto-refresh", passed: true });

  const checksBeforeDisconnect = await livePage.evaluate(() => window.reads.filter(read => read === "portfolio-revisions").length);
  await socket.close({ code: 1000 });
  await livePage.waitForFunction(before => window.reads.filter(read => read === "portfolio-revisions").length > before, checksBeforeDisconnect);
  await livePage.evaluate(() => {
    window.failKitePerformanceOnce = true;
    window.saveKiteSnapshot();
    window.saveIndmoneySnapshot();
  });
  await usGainers.getByRole("link", { name: /^INDmoney import 3/ }).waitFor({ timeout: 20_000 });
  await indiaGainers.getByRole("link", { name: /^Kite capture 2/ }).waitFor({ timeout: 20_000 });
  await indiaChart.getByText("₹258.10 (+3.36%)", { exact: true }).waitFor();
  assert.deepEqual(pageErrors, []);
  results.push({ state: "both-portfolios-recover-after-disconnect", passed: true });
  await livePage.close();

  for (const state of ["kite-connected", "kite-expired", "kite-cancelled", "kite-blocked"]) {
    const page = await newDashboardPage();
    await page.goto(`${origin}/?state=${state}`);
    const refresh = page.getByRole("button", { name: "Refresh Portfolios", exact: true });
    const indmoney = page.getByRole("dialog", { name: "Sync INDmoney US Portfolio" });
    const events = ["open on click", "sync"];
    if (state === "kite-connected" || state === "kite-blocked") {
      await refresh.click();
    } else {
      const openLogin = async () => {
        const [popup] = await Promise.all([page.waitForEvent("popup"), refresh.click()]);
        await popup.waitForURL(`${origin}/kite-login`);
        events.push("login URL");
        assert.equal(await indmoney.count(), 0);
        assert.ok(await refresh.isDisabled());
        return popup;
      };
      let popup = await openLogin();
      if (state === "kite-cancelled") {
        await popup.close();
        await page.getByRole("status").filter({ hasText: "Kite sign-in window closed" }).waitFor();
        events.push("open on click", "sync");
        popup = await openLogin();
      }
      await popup.getByRole("button", { name: "Complete Kite sign-in" }).click();
      events.push("sync");
    }
    if (state === "kite-blocked") {
      await page.getByRole("status").filter({ hasText: "Allow pop-ups for Cred-X" }).waitFor();
      assert.ok(await refresh.isEnabled());
      assert.equal(await indmoney.count(), 0);
    } else {
      await indmoney.waitFor();
      assert.ok(await page.evaluate(() => window.kitePopups.length > 0 && window.kitePopups.every(popup => popup.closed)));
      if (state === "kite-connected") {
        await page.getByText("Kite capture 1").waitFor({ timeout: 4000 });
        await indmoney.getByText("No verified session:", { exact: false }).waitFor();
        await indmoney.getByRole("button", { name: "Confirm source shows 1 Dec 2026" }).click();
        assert.equal(await indmoney.getByText("No verified session:", { exact: false }).count(), 0);
        assert.equal(await indmoney.getByLabel("US trading session").inputValue(), "2026-12-01");
        const input = indmoney.getByRole("textbox", { name: "Paste INDmoney data" });
        await input.evaluate(el => {
          const clipboard = new DataTransfer();
          clipboard.setData("text/plain", "Current Holdings (1)\nFictional Co\nDEMO\n$10.00\n▲1.75%");
          clipboard.setData("text/html", '<table><tr><td><span>DEMO</span></td><td>$10.00<svg role="img" aria-label="Decreased"></svg>1.75%</td></tr></table>');
          el.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: clipboard }));
        });
        assert.match(await input.inputValue(), /Decreased ▲1.75%/);
      }
      await page.keyboard.press("Escape");
      await page.getByRole("status").filter({ hasText: "INDmoney import skipped. Dashboard reloaded" }).waitFor();
      assert.ok(await refresh.isEnabled());
    }
    assert.deepEqual(await page.evaluate(() => window.kiteEvents), events);
    results.push({state,passed:true});
    await page.close();
  }
  const latestSession = await newDashboardPage();
  await latestSession.goto(`${origin}/?state=awaiting-broker`);
  const usChart = latestSession.getByRole("region", { name: "US performance" });
  const usSession = usChart.getByLabel("US trading session");
  await usChart.getByText("Closing history for 2 Dec 2026.").waitFor();
  await usChart.getByText("-$7.00 (-0.35%)", {exact: true}).waitFor();
  assert.equal(await usSession.locator("option:checked").innerText(), "2 Dec 2026 · Auto");
  await usSession.selectOption("2026-12-01");
  await usChart.getByText("-$42.34 (-0.97%)", { exact: true }).waitFor();
  await latestSession.close();
  results.push({state:"awaiting-broker",passed:true});

  const estimatedPage = await newDashboardPage();
  await estimatedPage.goto(`${origin}/?state=us-price-estimate`);
  const usEstimated = estimatedPage.getByRole("region", {name: "US performance"});
  await usEstimated.getByText("US portfolio estimate", {exact: true}).waitFor();
  await usEstimated.getByText("$10.00 (+5.71%)", {exact: true}).waitFor();
  await usEstimated.getByText("Estimated holdings value $185.00").waitFor();
  await usEstimated.getByText(/INDmoney quantities from/).waitFor();
  await usEstimated.getByText(/Yahoo Finance prices as of/).waitFor();
  const usHistory = estimatedPage.getByRole("region", {name: "US cumulative P&L"});
  await usHistory.getByLabel("US cumulative P&L range").selectOption("2026-12-02");
  await usHistory.getByText("Intraday change from previous close", {exact: true}).waitFor();
  await usHistory.getByText("Portfolio +5.71% · estimated", {exact: true}).waitFor();
  await usHistory.getByText("Nasdaq Composite +0.67%", {exact: true}).waitFor();
  await estimatedPage.getByRole("button", {name: "Hide investment numbers"}).click();
  await usEstimated.getByText("Hidden", {exact: true}).waitFor();
  assert.equal(await usEstimated.getByText("$185.00", {exact: true}).count(), 0);
  await estimatedPage.getByRole("button", {name: "Show investment numbers"}).click();
  await usEstimated.getByLabel("US trading session").selectOption("2026-12-01");
  await usEstimated.getByText("-$42.34 (-0.97%)", {exact: true}).waitFor();
  assert.equal(await usEstimated.getByText(/Estimated holdings value/).count(), 0);
  await estimatedPage.close();
  results.push({state: "us-price-estimate", passed: true});

  const pastePage = await newDashboardPage();
  await pastePage.goto(`${origin}/?state=us-paste-prices`);
  const usPaste = pastePage.getByRole("region", {name: "US performance"});
  await usPaste.getByText(/Saved US prices cover 0 of 2 holdings/).waitFor();
  await usPaste.getByText("Paste existing US prices", {exact: true}).click();
  const prices = [
    {symbol: "ABC", last_price: 110, previous_close: 100, traded_at: "2026-12-02T15:45:00Z"},
    {symbol: "DEF", last_price: 80, previous_close: 100, traded_at: "2026-12-02T15:46:00Z"},
  ];
  await usPaste.getByRole("textbox", {name: "US quotes JSON"}).fill(JSON.stringify(prices));
  await usPaste.getByRole("button", {name: "Save US prices", exact: true}).click();
  await usPaste.getByText("Estimated holdings value $185.00").waitFor();
  await usPaste.getByText(/Imported public quotes as of/).waitFor();
  assert.deepEqual(await pastePage.evaluate(() => window.usPriceBatch), {snapshot_id: 71, prices});
  assert.equal(await pastePage.evaluate(() => window.projections.filter(row => row.view === "performance-us").at(-1).savedOnly), true);
  assert.deepEqual(await pastePage.evaluate(() => window.kiteEvents), []);
  await pastePage.close();
  results.push({state: "us-paste-prices", passed: true});

  const liveComparisonPage = await newDashboardPage();
  await liveComparisonPage.goto(`${origin}/?state=live-performance`);
  const liveIndia = liveComparisonPage.getByRole("region", {name: "India performance"});
  const liveUs = liveComparisonPage.getByRole("region", {name: "US performance"});
  await liveIndia.getByText("₹100.00 (+1.00%)", {exact: true}).waitFor();
  await liveUs.getByText("$10.00 (+1.00%)", {exact: true}).waitFor();
  await liveComparisonPage.evaluate(() => { window.liveTick = 1; });
  await liveIndia.getByText("25,402.00", {exact: true}).waitFor({timeout: 9000});
  await liveIndia.getByText("83,402.00", {exact: true}).waitFor();
  await liveIndia.getByText("₹101.00 (+1.10%)", {exact: true}).waitFor();
  await liveIndia.getByText("₹501.00 (+5.10%)", {exact: true}).waitFor();
  await liveUs.getByText("22,002.00", {exact: true}).waitFor();
  await liveUs.getByText("$11.00 (+1.10%)", {exact: true}).waitFor();
  await liveUs.getByText("$51.00 (+5.10%)", {exact: true}).waitFor();
  await liveIndia.getByLabel("India trading session").selectOption("2026-12-01");
  await liveIndia.getByText("₹58.10 (+1.36%)", {exact: true}).waitFor();
  assert.equal(await liveIndia.getByText("25,402.00").count(), 0);
  await liveComparisonPage.getByRole("button", {name: "Hide investment numbers"}).click();
  assert.equal(await liveUs.getByText("$51.00 (+5.10%)").count(), 0);
  await liveUs.getByText("22,002.00", {exact: true}).waitFor();
  await liveComparisonPage.close();
  results.push({state: "live-performance", passed: true});

  const savedQuantityPage = await newDashboardPage();
  await savedQuantityPage.goto(`${origin}/?state=saved-quantity-estimates`);
  const estimatedIndia = savedQuantityPage.getByRole("region", {name: "India performance"});
  const estimatedUs = savedQuantityPage.getByRole("region", {name: "US performance"});
  const indiaSeries = savedQuantityPage.getByRole("region", {name: "India cumulative P&L"});
  const usSeries = savedQuantityPage.getByRole("region", {name: "US cumulative P&L"});
  await estimatedIndia.getByText("India portfolio estimate (partial)", {exact: true}).waitFor();
  await estimatedIndia.getByText("₹10.00 (+10.00%)", {exact: true}).waitFor();
  await estimatedIndia.getByText("Daily estimate covers 1 of 2 holdings with both prices.").waitFor();
  await estimatedIndia.getByText("Estimated holdings value ₹220.00").waitFor();
  await indiaSeries.getByText("+2.47%", {exact: true}).waitFor();
  await indiaSeries.getByRole("radio", {name: "Portfolio Value"}).check();
  await indiaSeries.getByText("Portfolio ₹220.00 · estimated", {exact: true}).waitFor();
  await estimatedUs.getByText("$100.00 (+10.00%)", {exact: true}).waitFor();
  await usSeries.getByText("Portfolio +11.21% · estimated", {exact: true}).waitFor();
  await savedQuantityPage.evaluate(() => { window.liveTick = 1; });
  await estimatedIndia.getByText("₹20.00 (+10.00%)", {exact: true}).waitFor({timeout: 9000});
  await indiaSeries.getByRole("radio", {name: "Cumulative returns (%)"}).check();
  await indiaSeries.getByText("Portfolio +12.72% · estimated", {exact: true}).waitFor();
  await savedQuantityPage.getByRole("button", {name: "Hide investment numbers"}).click();
  assert.equal(await estimatedIndia.getByText("₹220.00", {exact: true}).count(), 0);
  assert.equal(await usSeries.getByText("Portfolio +11.21% · estimated", {exact: true}).count(), 0);
  await savedQuantityPage.close();
  results.push({state: "saved-quantity-estimates", passed: true});

  await writeFile(
    path.join(out, "results.json"),
    JSON.stringify(results, null, 2),
  );
  console.log(
    JSON.stringify({ passed: results.length, evidence: out, results }, null, 2),
  );
} finally {
  await browser.close();
  server.close();
}
