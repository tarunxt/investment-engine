#!/usr/bin/env node
// Real shared navigation, landing tabs, strategy menu, and four route
// entrypoints. Saved data panels are inert fixtures; no backend/provider I/O.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { chromium } from 'playwright';
import postcss from 'postcss';
import tailwind from '@tailwindcss/postcss';

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const output = process.env.BROKER_NAV_EVIDENCE_DIR || '/tmp/credx-broker-nav-evidence';
const mocks = {
  '@/hooks/useAuth': 'import {createContext} from "react"; export const AuthContext=createContext({user:{id:42}});',
  '@/components/scorecards/swingPlaybooks/SwingPlaybooksBoard': 'export const SwingPlaybooksBoard=()=>null;',
  '@/components/scorecards/BottomFishingBoard': 'export const BottomFishingBoard=()=>null;',
  '@/components/scorecards/bottomFishing/UsBottomFishingStrategy': 'export const UsBottomFishingBoard=()=>null;',
  '@/components/PortfolioTradeReconciliation': 'export const PortfolioTradeReconciliation=()=>null;',
  '@/components/scorecards/ScorecardPresentation': 'export const scorecardTab=()=>"";',
  '@/components/PortfolioTradeLedger': 'export const PortfolioTradeLedger=({market})=><h1>Saved {market} trade ledger</h1>;',
  '@/components/scorecards/StrategyPerformance': 'export const StrategyPerformance=({market})=><h1>Saved {market} analytics</h1>;',
  './WorkflowSurfaceSlots': 'export const PortfolioWorkflowSlot=({market})=><section id={market==="zerodha"?"india-workflow":"us-workflow"}><h1>Saved rebalance</h1></section>;',
  './GptScreenerOutput': 'export const GptScreenerOutput=()=><h1>Saved GPT output</h1>;',
  './GptCsvScreenerOutput': 'export const GptCsvScreenerOutput=()=><h1>Saved CSV output</h1>;',
  './broker/ExitScans': 'export const ExitScans=()=><section id="exit-scans"><h1>Saved exit scans</h1></section>;',
  './ZerodhaStrategyTemplate': 'export const PortfolioStrategyTemplate=()=>null;',
  './zerodhaStrategyPreferences': `export const zerodhaStrategies=[{id:"ogs",label:"OG Strategy"}];
    export const indmoneyStrategies=zerodhaStrategies;
    export const newStrategyName="New Strategy";
    const forbidden=()=>{throw Error("Unexpected fixture settings change")};
    export const usePortfolioStrategyPreferences=()=>({hidden:[],templates:[],saving:false,refresh:()=>{},setVisible:forbidden,addTemplate:forbidden,select:forbidden});`,
  'next/dynamic': 'import {lazy,Suspense} from "react"; export default load=>{const Lazy=lazy(()=>load().then(component=>({default:component})));return props=><Suspense fallback={null}><Lazy {...props}/></Suspense>};',
};
const bundle = await build({absWorkingDir:frontend, stdin:{contents:`
  import {createRoot} from 'react-dom/client';
  import {BrokerPortfolioTabs} from '@/app/console/_components/BrokerPortfolioTabs';
  import IndiaTrades from '@/app/console/zerodha/trades/page';
  import IndiaAnalytics from '@/app/console/zerodha/strategy-analytics/page';
  import UsTrades from '@/app/console/indmoney-us/trades/page';
  import UsAnalytics from '@/app/console/indmoney-us/strategy-analytics/page';
  const us=location.pathname.startsWith('/console/indmoney-us');
  const market=us?'indmoneyUs':'zerodha';
  const child=location.pathname.endsWith('/trades')?(us?<UsTrades/>:<IndiaTrades/>):location.pathname.endsWith('/strategy-analytics')?(us?<UsAnalytics/>:<IndiaAnalytics/>):null;
  createRoot(document.getElementById('shell')).render(child||<BrokerPortfolioTabs market={market} strategySync={{latest:null,running:false,error:null,action:{label:'Fixture only'}}}><h1>Saved portfolio</h1></BrokerPortfolioTabs>);
`,resolveDir:frontend,loader:'tsx'},jsx:'automatic',bundle:true,write:false,define:{'process.env.NODE_ENV':'"production"'},plugins:[{
  name:'inert-saved-panels',setup(b){
    b.onResolve({filter:/.*/},args=>args.path in mocks?{path:args.path,namespace:'fixture'}:undefined);
    b.onLoad({filter:/.*/,namespace:'fixture'},args=>({contents:mocks[args.path],loader:'tsx',resolveDir:frontend}));
  }
}]});
const css=(await postcss([tailwind({base:frontend})]).process(await readFile(path.join(frontend,'app/globals.css'),'utf8'),{from:path.join(frontend,'app/globals.css')})).css;
const server=createServer((req,res)=>{
  if(req.method!=='GET'){res.writeHead(405).end();return;}
  if(req.url==='/bundle.js'){res.setHeader('Content-Type','text/javascript');res.end(bundle.outputFiles[0].contents);return;}
  res.setHeader('Content-Type','text/html');
  // Simulate wider platform font metrics at the smallest supported viewport.
  const widerFont=new URL(req.url,'http://fixture.invalid').searchParams.has('wide-font')
    ? 'nav[aria-label$=" views"] > div:first-child > a { letter-spacing: .7px; }' : '';
  res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <style>${css}
${widerFont}</style><script>document.documentElement.classList.toggle('dark',sessionStorage.fixtureTheme==='dark');window.fetch=()=>{throw Error('Unexpected fixture API')};</script>
    <div class="min-h-screen bg-background text-foreground" style="--console-sidebar-width:22rem">
    <aside class="fixed inset-y-0 left-0 hidden w-[var(--console-sidebar-width)] lg:block" aria-label="Fixture sidebar">Sidebar</aside>
    <div class="lg:pl-[var(--console-sidebar-width)]"><main id="shell" data-console-shell="authenticated" class="px-4 py-6 sm:px-6 lg:py-6"></main></div></div><script src="/bundle.js"></script>`);
});
let browser;
const results=[], external=[], errors=[], writes=[];
try{
  await mkdir(output,{recursive:true});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin='http://127.0.0.1:'+server.address().port;
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,headless:true,args:['--no-sandbox']});
  const page=await browser.newPage();
  await page.route('**/*',r=>{
    const req=r.request();
    if(req.method()!=='GET'){writes.push(req.method());return r.abort();}
    if(new URL(req.url()).origin!==origin){external.push(req.url());return r.abort();}
    return r.continue();
  });
  page.on('pageerror',e=>errors.push(e.message));
  for(const width of [320,390,1440]) for(const theme of ['light','dark']){
    await page.setViewportSize({width,height:844});
    await page.goto(origin+'/console/zerodha#broker-portfolio');
    await page.evaluate(theme=>sessionStorage.fixtureTheme=theme,theme);
    for(const [market,base,broker,workflow] of [
      ['india','/console/zerodha','Zerodha','#india-workflow'],
      ['us','/console/indmoney-us','IndMoney','#us-workflow']]){
      const dest=[workflow,'#broker-portfolio','/trades','/strategy-analytics','#exit-scans','#gpt-screener-output'];
      const labels=['Rebalance',`My ${broker} Portfolio`,'Executed trades','Strategy Analytics','Exit Scans','Others'];
      const panels=['Saved rebalance','Saved portfolio',`Saved ${market} trade ledger`,`Saved ${market==='india'?'india':'indmoney_us'} analytics`,'Saved exit scans','Saved GPT output'];
      const absolute=i=>base+dest[i];
      const nav=page.getByRole('navigation',{name:broker+' views',exact:true});
      const link=i=>nav.getByRole('link',{name:labels[i],exact:true});
      const check=async (i,kind)=>{
        await nav.waitFor();
        await page.getByRole('heading',{name:panels[i],exact:true}).waitFor();
        assert.equal(await page.locator('nav[aria-label$=" views"]').count(),1);
        assert.deepEqual(await nav.getByRole('link').allTextContents(),labels);
        await link(i).and(nav.locator('[aria-current="page"]')).waitFor();
        assert.equal(await nav.locator('[aria-current="page"]').count(),1);
        assert.match(await link(i).getAttribute('class'),/border-emerald-600/);
        for(let j=0;j<6;j++){
          const href=(j===2||j===3||i===2||i===3)?absolute(j):dest[j];
          assert.equal(await link(j).getAttribute('href'),href);
          if(i!==j){assert.match(await link(j).getAttribute('class'),/border-transparent/);}
        }
        assert.equal(await nav.getByRole('button',{name:'Strategies',exact:true}).count(),i===0?1:0);
        assert.equal(await nav.getByRole('button',{name:'Add strategy',exact:true}).count(),i===0?1:0);
        console.log('Check', market,width,theme,i,kind,await nav.evaluate(n=>{const r=n.firstElementChild,a=r.querySelector('[aria-current=page]');return [r.clientWidth,r.scrollWidth,r.scrollLeft,a.getBoundingClientRect().width,r.getBoundingClientRect().left,a.getBoundingClientRect().left]}));
        await page.waitForFunction(()=>{const r=document.querySelector('nav[aria-label$=" views"] > div'),a=r.querySelector('[aria-current="page"]');const x=r.getBoundingClientRect(),y=a.getBoundingClientRect();return y.left>=x.left-1 && y.right<=x.right+1;},{},{timeout:5000});
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
        assert.equal(await page.getByRole('heading',{name:panels[i],exact:true}).evaluate(el=>el.getBoundingClientRect().top>=document.querySelector('nav[aria-label$=" views"]').getBoundingClientRect().bottom-1),true);
        for(let j=0;j<6;j++){await link(j).focus();assert.equal(await link(j).evaluate(a=>a===document.activeElement),true);}
        results.push({market,width,theme,tab:labels[i],kind});
      };
      // Start at the user's exact entry point. Each destination is reached by
      // actual native link navigation, including both standalone pages.
      await page.goto(origin+absolute(0));
      await check(0,'entry');
      if(width===320){
        await page.goto(origin+base+'?wide-font=1'+workflow);
        await check(0,'wider platform font metrics');
        await page.goto(origin+absolute(0));
        await check(0,'standard font restored');
      }
      for(const i of [2,3,4,5,1,0]){
        await link(i).click();await page.waitForURL(origin+absolute(i));await check(i,'click');
      }
      // Direct visits/reloads include query and existing deep links unchanged.
      for(let i=0;i<6;i++){
        const url=origin+base+(i===2||i===3?dest[i]+'?fixture=retained': '?fixture=retained'+dest[i]);
        await page.goto(url);await check(i,'direct');
        await page.reload();await page.waitForURL(url);await check(i,'reload');
        if(i===2||i===3) await page.screenshot({path:path.join(output,`${market}-${width}-${theme}-${i}.png`)});
      }
      await page.goto(origin+absolute(0));await link(2).click();await page.waitForURL(origin+absolute(2));
      await link(3).click();await page.waitForURL(origin+absolute(3));
      await page.goBack();await page.waitForURL(origin+absolute(2));await check(2,'back');
      await page.goBack();await page.waitForURL(origin+absolute(0));await check(0,'back');
      await page.goForward();await page.waitForURL(origin+absolute(2));await check(2,'forward');
      await page.goForward();await page.waitForURL(origin+absolute(3));await check(3,'forward');
      await link(0).focus();await page.keyboard.press('Enter');await page.waitForURL(origin+absolute(0));await check(0,'keyboard');
      await page.goto(origin+base+'?fixture=retained#gpt-screener-output-2');
      await page.getByRole('heading',{name:'Saved CSV output'}).waitFor();
      assert.equal(await link(5).getAttribute('aria-current'),'page');
      await link(1).click();await page.waitForURL(origin+base+'?fixture=retained#broker-portfolio');await check(1,'legacy CSV fragment');
      for(const fragment of [market==='india'?'#og-screeners':'#us-screeners','#strategy-template-offline']){
        await page.goto(origin+base+fragment);await check(0,'legacy rebalance fragment');
      }
    }
  }
  assert.deepEqual(external,[]);assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
  await writeFile(path.join(output,'results.json'),JSON.stringify({passed:true,cases:results.length,results,external,writes,errors},null,2));
  console.log(`PASS: ${results.length} market/viewport/theme/navigation checks; zero external requests, writes or page errors`);
}finally{
  await browser?.close();await new Promise(resolve=>server.close(resolve));
}
