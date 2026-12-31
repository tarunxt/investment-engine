import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { existsSync } from 'node:fs';
import { chromium } from 'playwright';
import { build } from 'esbuild';
import test from 'node:test';

// Mount the real playbook/CSV tiles with read-only, deterministic workflow receipts.
// No broker, market-data, API, or LLM requests are made by this fixture.
test('rule based screener status and elapsed time stay aligned for India and US', async () => {
  const frontend = new URL('../', import.meta.url).pathname;
  const start = '2026-12-22T16:26:00Z';
  const finish = '2026-12-22T16:29:00Z';
  const bundle = await build({ stdin: { resolveDir: frontend, loader: 'tsx', contents: `
    import { createRoot } from 'react-dom/client';
    import { useState } from 'react';
    import { PlaybookScanTile } from '@/components/screeners/PlaybookScanTile';
    import { PlaybookScanResults } from '@/components/screeners/PlaybookScanResults';
    import { UsRuleScanStage } from '@/components/screeners/UsRuleScanStage';
    import { CsvScreenerTile } from '@/components/screeners/CsvScreenerTile';
    import { TileRunSelection } from '@/components/shared/TileRunSelection';
    const start = ${JSON.stringify(start)}, finish = ${JSON.stringify(finish)};
    const market = new URLSearchParams(location.search).get('market') || 'us';
    const client = { get: async () => ({version:1, market:{timezone:'UTC'}}), post: async () => { throw Error('Writes forbidden'); } };
    const savedEvidenceClient = {
      get(path, options) {
        const timeout = options?.timeoutMs ?? 5000;
        return new Promise((resolve, reject) => setTimeout(() => {
          if (timeout < 6000) { reject(Error('Saved evidence timed out')); return; }
          if (path.endsWith('/capture/trend-pullback?record=42')) {
            resolve({id:42,failure:true,error:'Directory source timed out'}); return;
          }
          if (path.endsWith('/gpt-output-2/42?scan=trend-pullback&chart_revision=51')) {
            resolve({capture:{query:'Archived India source conditions'},columns:[],rows:[]}); return;
          }
          reject(Error('Unexpected saved evidence route'));
        }, Math.min(timeout, 6000)));
      },
      post: client.post,
    };
    const modes = ['queued','running','retry','missing-start','invalid-start','fresh-wait','fresh-captured','fresh-charts','completed','failed'];
    function Fixture(){
      const [mode,setMode]=useState(new URLSearchParams(location.search).get('mode') || 'running');
      if (mode === 'saved-evidence') return market === 'us'
        ? <UsRuleScanStage client={savedEvidenceClient} scan="trend-pullback" record={42} view="output" assignment={null}/>
        : <PlaybookScanResults client={savedEvidenceClient} scan="trend-pullback" record={42} chartRevision={51} showResults={false}/>;
      const retry=mode==='retry', fresh=mode.startsWith('fresh-'), terminal=['completed','failed'].includes(mode);
      const state=terminal?mode:retry||mode==='queued'||fresh?'queued':'running';
      const workflow={id:42,status:state,error:null,count:terminal?25:0,parameters:33,
        started_at:mode==='missing-start'?undefined:mode==='invalid-start'?'invalid':start,
        finished_at:terminal?finish:undefined,
        ...(terminal?{selection:{target:25,minimum_target:10,strict_matches:7,relaxed_matches:18,shortfall:0,
          minimum_shortfall:0,relaxed_query:null,watchlist_count:3,watchlist:['TEST:WATCH']}}:{}),
        ...(retry?{price_recovery:{pending:31,resolved:453,universe:484,next_retry_at:'2026-12-22T16:30:00Z'}}:{}),
        ...(fresh?{waiting_for_fresh_scan:true,captures_total:1,captures_received:mode==='fresh-wait'?0:1,
          capture_received_at:mode==='fresh-wait'?undefined:'2026-12-22T16:27:00Z',checking_setup_charts:mode==='fresh-charts'}:{})};
      const info={state}; const remove={disabled:true};
      return <TileRunSelection.Provider value={null}><label>Fixture <select aria-label="Fixture" value={mode} onChange={e=>setMode(e.target.value)}>{modes.map(x=><option key={x}>{x}</option>)}</select></label>
        {['trend-pullback','tight-base','base-reclaim'].map(scan=><PlaybookScanTile key={scan} scan={scan} market={market} client={client} workflow={workflow} info={info} remove={remove}/>)}
        <CsvScreenerTile scope={{market,strategy:'og'}} client={client} workflow={workflow} info={info} remove={remove}/>
      </TileRunSelection.Provider>;
    }
    createRoot(document.querySelector('main')).render(<Fixture/>);
  ` }, jsx: 'automatic', bundle: true, write: false, define: { 'process.env': '{}' }, plugins: [{
    name: 'no-service-writes', setup(b) {
      const mocks = {
        'next/link': 'export default function Link({prefetch,onNavigate,...props}){return <a {...props}/>;}',
        'next/navigation': 'export const useRouter=()=>({push:path=>location.assign(path)});',
        '@/services/api': 'export const apiService={get:async()=>{throw Error("Unexpected API read")}};',
      };
      b.onResolve({ filter: /^(next\/|@\/services\/api$)/ }, args => args.path in mocks ? { path: args.path, namespace: 'fixture' } : undefined);
      b.onLoad({ filter: /.*/, namespace: 'fixture' }, args => ({ loader: 'tsx', resolveDir: frontend, contents: mocks[args.path] }));
    },
  }] });
  const server = createServer((req, res) => {
    if (req.url === '/bundle.js') { res.setHeader('content-type','application/javascript'); res.end(bundle.outputFiles[0].contents); }
    else res.end('<!doctype html><main></main><script src="/bundle.js"></script>');
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  let browser;
  try {
    browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || process.env.CHROMIUM_PATH ||
      (existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined), args: ['--no-sandbox'] });
    const origin = 'http://127.0.0.1:'+server.address().port;
    for (const market of ['us','india']) {
      const page = await browser.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.clock.install({ time: new Date('2026-12-22T16:27:59Z') });
      await page.clock.pauseAt(new Date('2026-12-22T16:28:00Z'));
      await page.route('**/*', route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
      const tiles = page.getByRole('article');
      const duration = tile => tile.locator('dt').filter({hasText:/^Duration$/}).locator('..').locator('dd');
      const read = async () => Promise.all((await tiles.all()).map(tile=>duration(tile).innerText()));
      const verify = async expected => {
        assert.equal(await tiles.count(),4);
        for (const tile of await tiles.all()) await duration(tile).filter({hasText: new RegExp('^'+expected+'$')}).waitFor({timeout:5000});
        assert.deepEqual(await read(),Array(4).fill(expected));
      };
      const choose = async mode => { await page.getByLabel('Fixture').selectOption(mode); await page.locator('main').getByText('Duration',{exact:true}).first().waitFor(); };
      await page.goto(origin+'/?market='+market);
      try { await tiles.first().waitFor({timeout:5000}); }
      catch (error) { throw new Error(`Fixture did not mount (${market}): ${errors.join('; ') || await page.locator('body').innerText()}`,{cause:error}); }
      await verify('00:02:00');
      await page.clock.runFor(1000);
      await verify('00:02:01');
      await choose('retry');
      if (market === 'us') await page.getByText('453/484 listings resolved on last attempt').first().waitFor();
      for (const tile of await tiles.all()) await tile.getByText('(Running)',{exact:true}).waitFor();
      await page.clock.runFor(1000);
      await verify('00:02:02');
      await page.goto(origin+'/?market='+market+'&mode=retry');
      await tiles.first().waitFor();
      await verify('00:02:02');
      await page.clock.runFor(1000);
      await verify('00:02:03');
      for (const mode of ['fresh-wait','fresh-captured','fresh-charts']) {
        await choose(mode); await page.clock.runFor(1000);
        await verify('00:02:0'+(4+['fresh-wait','fresh-captured','fresh-charts'].indexOf(mode)));
      }
      await choose('completed'); await verify('00:03:00');
      assert.equal(await page.getByText('7 strict · 18 relaxed',{exact:true}).count(),3);
      assert.equal(await page.getByText('Minimum 10 met · preferred 25',{exact:true}).count(),3);
      assert.equal(await page.getByText('3 review-only chart matches (not merged)',{exact:true}).count(),3);
      await page.clock.runFor(1000); await verify('00:03:00');
      await choose('failed'); await verify('00:03:00');
      await choose('queued'); await verify('—');
      await choose('missing-start'); await verify('Awaiting start time');
      await choose('invalid-start'); await verify('Awaiting start time');
      await page.goto(origin+'/?mode=saved-evidence&market='+market);
      await page.getByText(market === 'us' ? 'Loading screener results…' : 'Loading Screener.in results…').waitFor();
      await page.clock.runFor(6200);
      await page.getByText(market === 'us' ? /Capture #42 failed · Directory source timed out/ : 'Archived India source conditions').waitFor();
      assert.equal(await page.getByText('Saved evidence timed out').count(),0);
      assert.deepEqual(errors,[]);
      await page.close();
    }
  } finally { await browser?.close(); await new Promise(resolve=>server.close(resolve)); }
});
