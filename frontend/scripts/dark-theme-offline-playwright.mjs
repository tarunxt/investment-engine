/** Regression coverage for the compiled production theme. No broker, account, or order calls. */
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import path from "node:path";
import {chromium} from "playwright";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = name => readFile(path.join(root, name), "utf8");
const source = await read("app/globals.css");
const css = (await postcss([tailwind({base:root})]).process(source, {from:path.join(root,"app/globals.css")})).css;
const dashboard = await read("app/console/dashboard/DashboardPageClient.tsx");
const dashboardClass = dashboard.match(/className="(rounded-3xl border border-teal-100 bg-\[#f3f8f7\][^"]+)"/)?.[1];
const tabClass = dashboard.match(/className="(rounded-lg bg-\[#deebe8\][^"]+)"/)?.[1];
assert.ok(dashboardClass && tabClass, "Use actual dashboard class strings, not an approximation");
const modules = [
  ["app/console/dashboard/market-review/review.module.css", '<section class="review" id="review"><small id="review-meta">Market review</small><button id="review-control">Filter</button><article class="panel" id="review-card">Report</article><table><thead><tr><th id="review-header">Name</th></tr></thead><tbody><tr><td>One</td></tr><tr id="review-row"><td>Two</td></tr></tbody></table><div class="positive" id="positive">Positive</div><div class="negative" id="negative">Negative</div><div class="caution" id="caution">Stale</div><div class="neutral" id="neutral">Neutral</div></section>', ["review","review-meta","review-control","review-card","review-header","review-row","positive","negative","caution","neutral"]],
  ["app/console/dashboard/distributions/distribution.module.css", '<section class="panel" id="distribution"><div class="intro"><div><strong>Value</strong></div><article class="card" id="intro-card">Cash</article></div><button class="control" id="allocation-control" aria-pressed="true">Selected</button><button class="switch" id="allocation-switch">Switch</button><section class="history" id="allocation-history">History</section></section><aside class="drawer" id="allocation-drawer"><h2>Detail</h2><p id="drawer-note">Information</p></aside>', ["distribution","intro-card","allocation-control","allocation-switch","allocation-history","allocation-drawer","drawer-note"]],
  ["app/console/_components/broker/portfolio.module.css", '<section class="board" id="portfolio"><div class="tabs"><button id="portfolio-tab">Trades</button><button id="portfolio-active" data-state="active">Holdings</button></div><div class="hero"><article class="card" id="portfolio-card">Balance</article></div><p class="notice" id="portfolio-warning">Delayed</p><div class="riskTable"><a id="risk-link">Risk detail</a></div></section>', ["portfolio","portfolio-tab","portfolio-active","portfolio-card","portfolio-warning","risk-link"]],
];
const browser = await chromium.launch({
  headless:true, args:["--no-sandbox"],
  ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}),
});
const page = await browser.newPage();
const errors = [];
page.on("pageerror", error=>errors.push(error.message));
const requests = [];
await page.route("**/*", route=>{requests.push(route.request().url()); return route.abort();});
const fixture = (theme, content, extra="") => `<!doctype html><html class="${theme==="dark"?"dark":""}" style="color-scheme:${theme}"><head><meta name="viewport" content="width=device-width, initial-scale=1"><style>${css}\n${extra}</style></head><body>${content}</body></html>`;
const colors = id => page.locator("#"+id).evaluate(element=>{
  // Canvas normalizes modern OKLCH/color-mix values to sRGB. Composite ancestor
  // backgrounds including alpha to measure the actual text-background pairing.
  const ctx=document.createElement("canvas").getContext("2d",{willReadFrequently:true});
  function rgba(value){ctx.clearRect(0,0,1,1);ctx.fillStyle=value;ctx.fillRect(0,0,1,1);return [...ctx.getImageData(0,0,1,1).data];}
  function over(f,b){const a=f[3]/255, ab=b[3]/255, oa=a+ab*(1-a);return f.slice(0,3).map((v,i)=>(v*a+b[i]*ab*(1-a))/oa).concat(oa*255);}
  const stack=[];for(let e=element;e;e=e.parentElement)stack.push(rgba(getComputedStyle(e).backgroundColor));
  const bg=stack.reverse().reduce((a,b)=>over(b,a),[255,255,255,255]);
  const fg=over(rgba(getComputedStyle(element).color),bg);
  const y=rgb=>rgb.slice(0,3).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
  return {background:bg.map(Math.round),foreground:fg.map(Math.round),luminance:y(bg),contrast:(Math.max(y(bg),y(fg))+.05)/(Math.min(y(bg),y(fg))+.05)};
});
const min=(value, id)=>assert.ok(value.contrast>=4.5,`${id} contrast ${value.contrast.toFixed(2)}:1`);
let probes=0;
try{
  for(const width of [1440,390]) for(const theme of ["light","dark"]){
    await page.setViewportSize({width,height:900});
    await page.setContent(fixture(theme,`
      <main id="dashboard" class="${dashboardClass}">
        <h1>Dashboard</h1>
        <button id="tab" class="${tabClass}">Review</button>
        <button id="selected" data-active class="${tabClass}">Overview</button>
        <div class="bg-white text-slate-950 p-2" id="card">Card</div>
        <div class="bg-white/90 text-slate-600" id="popover">Popover</div>
        <div class="bg-fuchsia-100 text-fuchsia-900" id="accent">Strategy</div>
        <div class="bg-emerald-50/80 text-emerald-800" id="gain">Gain</div>
        <div class="bg-rose-100 text-rose-900" id="loss">Loss</div>
        <div class="bg-amber-200 text-amber-950" id="warning">Stale</div>
        <div class="bg-sky-50 text-sky-800" id="info">Data</div>
        <div class="bg-white dark:bg-slate-950 text-slate-950 dark:text-slate-200" id="explicit">Explicit dark style</div>
        <button class="bg-white hover:bg-slate-100 text-slate-950 focus-visible:ring-2 focus-visible:ring-blue-500" id="hover">Hover</button>
        <button class="bg-sky-300 text-slate-950 hover:bg-sky-200 disabled:bg-slate-200 disabled:text-slate-500" id="vivid">Action</button>
        <button class="bg-sky-300 text-slate-950 disabled:bg-slate-200 disabled:text-slate-500" id="disabled" disabled>Disabled</button>
        <input id="field" class="border border-slate-300 bg-white text-slate-950" value="Input" />
        <select id="select"><option>Market</option></select>
        <div class="basket-preview-scroll"><table><thead><tr><th id="sticky">Column</th></tr></thead><tbody>
          <tr class="even:bg-slate-50/60 dark:even:bg-muted/65"><td id="odd">Row 1</td></tr>
          <tr class="even:bg-slate-50/60 dark:even:bg-muted/65"><td id="even">Row 2</td></tr>
        </tbody></table></div>
        <div class="basket-review-panel" id="basket" role="dialog"><h2>Place Order Basket</h2><div class="bg-red-50 text-red-800" id="basket-empty">No eligible saved basket</div><button disabled>Place Order</button></div>
        <div class="basket-review-panel" id="us-basket" role="dialog">INDmoney basket</div>
        <div class="bg-[#f5f4fc] text-slate-950" id="threats">Threat analysis</div>
        <svg width="20" height="20"><path id="gridline" stroke="#e5e7eb" d="M0 0L20 20"/></svg>
      </main>`));
    const ids=["dashboard","tab","selected","card","popover","accent","gain","loss","warning","info","explicit","hover","vivid","field","select","sticky","odd","even","basket","basket-empty","us-basket","threats"];
    for(const id of ids){
      const c=await colors(id); min(c,`${theme} ${width} ${id}`);
      if(theme==="dark" && id!=="vivid") assert.ok(c.luminance<.18,`Light surface leaked: ${id}: ${JSON.stringify(c)}`);
      probes++;
    }
    assert.notDeepEqual((await colors("odd")).background,(await colors("even")).background,"Striping visible");
    assert.notDeepEqual((await colors("tab")).background,(await colors("selected")).background,"Selected tab distinct");
    const start=await colors("hover");
    await page.locator("#hover").hover();assert.notDeepEqual((await colors("hover")).background,start.background);
    await page.mouse.move(0,0);await page.locator("#hover").focus();
    assert.notEqual(await page.locator("#hover").evaluate(e=>getComputedStyle(e).boxShadow),"none");
    await page.locator("#vivid").hover();min(await colors("vivid"),theme+" vivid hover");
    assert.equal(await page.locator("#disabled").isDisabled(),true);
    if(theme==="light"){
      assert.deepEqual((await colors("basket")).background.slice(0,3),[255,255,255]);
      assert.deepEqual((await colors("dashboard")).background.slice(0,3),[243,248,247]);
    }else{
      assert.ok((await colors("explicit")).luminance<(await colors("card")).luminance,"Explicit dark variant must retain precedence");
      assert.notEqual(await page.locator("#gridline").evaluate(e=>getComputedStyle(e).stroke),"rgb(229, 231, 235)");
    }
    if(process.env.DARK_THEME_SCREENSHOT_DIR) await page.screenshot({path:path.join(process.env.DARK_THEME_SCREENSHOT_DIR,`theme-${theme}-${width}.png`),fullPage:true});
    for(const [file,markup,moduleIds] of modules){
      const moduleCss=(await read(file)).replaceAll(":global(.dark)",".dark");
      await page.setContent(fixture(theme,markup,moduleCss));
      for(const id of moduleIds){
        const c=await colors(id);min(c,`${theme} ${width} ${id}`);
        if(theme==="dark") assert.ok(c.luminance<.2,`Light module surface leaked: ${id}`);
        probes++;
      }
    }
  }
  // Sweep the compatibility inventory as well as the named component fixtures.
  // This protects infrequently opened legacy tables and dialogs from white
  // surfaces without needing a signed-in account or running trading workflows.
  const surfaces=[...new Set([...source.matchAll(/class~="(bg-(?:white|[a-z]+-(?:50|100|200|300))(?:\/\d+)?)"/g)].map(m=>m[1]))]
    .filter(token=>!["bg-amber-300","bg-yellow-300","bg-sky-300"].includes(token));
  await page.setContent(fixture("dark",surfaces.map((token,i)=>`<div id="surface-${i}" class="${token}">Surface</div>`).join("")));
  for(let i=0;i<surfaces.length;i++){
    const c=await colors("surface-"+i);
    assert.ok(c.luminance<.18,`Pale compatibility surface: ${surfaces[i]}`);
    min(c,surfaces[i]);probes++;
  }
  assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
  console.log(JSON.stringify({themes:2,viewports:2,contrastProbes:probes,externalRequests:requests.length,errors}));
}finally{await browser.close();}

await import("./theme-preference-recovery-offline.mjs");
