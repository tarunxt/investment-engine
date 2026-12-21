// Controller only: starts owned local fixtures. Application workers preload
// guard.cjs; browser requests are restricted to owned HTTPS origins.
import fs from 'node:fs';import os from 'node:os';import path from 'node:path';import https from 'node:https';import assert from 'node:assert/strict';import {spawn,spawnSync}from'node:child_process';import {fileURLToPath}from'node:url';import {createRequire}from'node:module';import {randomUUID,createHash}from'node:crypto';
const here=path.dirname(fileURLToPath(import.meta.url)),repo=path.resolve(here,'../../..'),root=fs.mkdtempSync(path.join(os.tmpdir(),'session-http-ci-')),front=root+'/frontend';
const require=createRequire(repo+'/frontend/package.json'),{chromium}=require('playwright');
const {encode,decode}=await import(path.join(repo,'frontend/node_modules/next-auth/jwt.js'));
const secret='public-synthetic-session-browser-fixture-only',origins=['https://127.0.0.1:24382','https://127.0.0.1:24383'];
const receipt={cases:[],pids:[],blocked:[],fixtureRoot:root,source:spawnSync('git',['rev-parse','HEAD'],{cwd:repo,encoding:'utf8'}).stdout.trim()};
const hash=x=>createHash('sha256').update(x).digest('hex'),pause=ms=>new Promise(r=>setTimeout(r,ms));
function wire(origin,url,headers={}){return new Promise((resolve,reject)=>{const req=https.request(origin+url,{headers,rejectUnauthorized:false},r=>{r.resume();r.on('end',()=>resolve({status:r.statusCode,headers:r.headers}));});req.on('error',reject);req.end();});}
async function control(route,body){const r=await fetch('http://127.0.0.1:24381/__proof/control/'+route,body?{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)}:{});assert.equal(r.status,200);return r.json();}
const env={PATH:process.env.PATH,NODE_ENV:'production',NEXT_TELEMETRY_DISABLED:'1',NEXT_DIST_DIR:'.next-session-proof',AUTH_SECRET:secret,NEXTAUTH_SECRET:secret,AUTH_URL:origins[0],NEXTAUTH_URL:origins[0],BACKEND_API_URL:'http://127.0.0.1:24381',NEXT_PUBLIC_API_URL:'/backend-api',NEXT_PUBLIC_DISABLE_AUTH:'false'};
async function command(cmd,args,environment=env,cwd=repo){const log=fs.openSync(root+'/build.log','a');const c=spawn(cmd,args,{cwd,env:environment,stdio:['ignore',log,log]});const code=await new Promise((resolve,reject)=>{c.once('error',reject);c.once('exit',resolve);});assert.equal(code,0,`${cmd} failed; see ${root}/build.log`);}
fs.cpSync(repo+'/frontend',front,{recursive:true,filter:src=>!['node_modules','.git'].includes(path.basename(src))&&!path.basename(src).startsWith('.next')&&!path.basename(src).startsWith('.env')});
fs.symlinkSync(repo+'/frontend/node_modules',front+'/node_modules','dir');fs.mkdirSync(root+'/backend/app/domains/sports_rankings',{recursive:true});fs.copyFileSync(repo+'/backend/app/domains/sports_rankings/polymarket_codes.json',root+'/backend/app/domains/sports_rankings/polymarket_codes.json');
fs.mkdirSync(front+'/app/session-proof',{recursive:true});for(const name of ['page.tsx','Proof.tsx'])fs.copyFileSync(here+'/'+name+'.fixture',front+'/app/session-proof/'+name);
await command('openssl',['req','-x509','-newkey','rsa:2048','-nodes','-keyout',root+'/key.pem','-out',root+'/cert.pem','-days','1','-subj','/CN=127.0.0.1']);
await command(process.execPath,[repo+'/frontend/node_modules/next/dist/bin/next','build','--webpack'],{...env,SESSION_PROOF_BUILD:'1',NODE_OPTIONS:'--require '+here+'/guard.cjs'},front);
await command(process.execPath,[repo+'/deploy/no-docker/repair-next-runtime-artifacts.mjs',front,'.next-session-proof']);
let backend,browser,workers=[];
async function stopWorkers(){for(const c of workers)c.kill('SIGTERM');for(const c of workers)if(c.exitCode===null)await Promise.race([new Promise(r=>c.once('exit',r)),pause(2000)]);for(const c of workers)if(c.exitCode===null)c.kill('SIGKILL');workers=[];}
async function startWorkers(){await stopWorkers();for(let i=0;i<2;i++){const fd=fs.openSync(root+`/worker-${receipt.pids.length}.log`,'w');const c=spawn(process.execPath,[here+'/worker.mjs'],{cwd:front,env:{...env,AUTH_URL:origins[i],NEXTAUTH_URL:origins[i],SESSION_PROOF_FRONTEND:front,SESSION_PROOF_KEY:root+'/key.pem',SESSION_PROOF_CERT:root+'/cert.pem',PORT:String(24382+i)},stdio:['ignore',fd,fd]});workers.push(c);receipt.pids.push(c.pid);}
 for(const origin of origins){let ready=false;for(let n=0;n<100;n++){try{if((await wire(origin,'/api/auth/csrf')).status===200){ready=true;break;}}catch{}await pause(200);}assert.ok(ready,'actual Next readiness');}assert.notEqual(workers[0].pid,workers[1].pid);}
async function fixture({uid=42,expired=true,missing=false}={}){const record=await control('issue',{uid,expired});const context=await browser.newContext({ignoreHTTPSErrors:true});await context.route('**/*',r=>{const origin=new URL(r.request().url()).origin;if(!origins.includes(origin)){receipt.blocked.push(origin);return r.abort();}return r.continue();});const token={id:String(uid),sub:String(uid),email:record.user.email,name:record.user.username,username:record.user.username,role:'user',userData:record.user,sessionGeneration:randomUUID(),accessToken:missing?null:record.pair.access_token,refreshToken:record.pair.refresh_token,accessTokenExpiresAt:expired?0:Date.now()+900000,expiresIn:900};const name='__Secure-authjs.session-token',value=await encode({secret,salt:name,token,maxAge:1800});await context.addCookies([{name,value,url:origins[0],httpOnly:true,secure:true,sameSite:'Lax',expires:Date.now()/1000+1800}]);const pages=[];for(let i=0;i<2;i++){const p=await context.newPage();await p.goto(origins[i]+'/session-proof?lane='+['a','b'][i]);await p.waitForFunction(id=>document.querySelector('#identity')?.textContent===String(id),uid);pages.push(p);}const cookie=async()=>(await context.cookies()).find(c=>c.name===name);return {record,context,pages,token,cookie,original:value};}
async function read(p){await p.locator('#read').click();await p.waitForFunction(()=>!['idle','pending'].includes(document.querySelector('#state')?.textContent||'idle'));return Number(await p.locator('#state').textContent());}
async function counts(){const d=await control('state');return {...d,refreshes:d.events.filter(x=>x.path==='/auth/browser-refresh').length};}
async function run(name,fn){if(process.env.SESSION_PROOF_FILTER&&!new RegExp(process.env.SESSION_PROOF_FILTER).test(name))return;try{await startWorkers();await control('mode',{mode:'normal'});await fn();receipt.cases.push({name,result:'PASS'});}catch(e){receipt.cases.push({name,result:'FAIL',error:String(e.message).slice(0,1000)});}finally{for(const c of browser.contexts())await c.close();fs.writeFileSync(root+'/receipt.json',JSON.stringify(receipt,null,2));}}
try{
 const fd=fs.openSync(root+'/backend.log','w');backend=spawn(process.env.SESSION_PROOF_PYTHON||'python',[here+'/backend.py'],{cwd:root,env:{PATH:process.env.PATH},stdio:['ignore',fd,fd]});let ready=false;for(let n=0;n<100;n++){try{if((await fetch('http://127.0.0.1:24381/health')).ok){ready=true;break;}}catch{}if(backend.exitCode!==null)break;await pause(200);}assert.ok(ready,'isolated backend readiness; see '+root+'/backend.log');
 browser=await chromium.launch({executablePath:process.env.SESSION_PROOF_CHROMIUM||'/usr/bin/chromium',headless:true,args:['--no-sandbox','--disable-background-networking','--disable-component-update']});receipt.browser=await browser.version();
 await run('cookie flags and public session reads and updates preserve the trusted cookie',async()=>{const f=await fixture();assert.equal((await counts()).refreshes,0,'SSR must not refresh');const before=await f.cookie();assert.ok(before.httpOnly&&before.secure&&before.sameSite==='Lax');assert.equal(await read(f.pages[0]),200);const after=await f.cookie();assert.notEqual(hash(after.value),hash(before.value));const decoded=await decode({secret,salt:after.name,token:after.value});assert.equal(decoded.sessionGeneration,f.token.sessionGeneration);const session=await f.pages[0].evaluate(()=>fetch('/api/auth/session').then(r=>r.text()));assert.ok(!session.includes(decoded.refreshToken)&&!session.includes(decoded.accessToken));assert.equal((await f.cookie()).value,after.value);await f.pages[0].locator('#client-update').click();await pause(300);assert.equal((await f.cookie()).value,after.value);assert.equal(await read(f.pages[1]),200);assert.equal((await counts()).refreshes,1);});
 await run('missing access uses refresh exchange',async()=>{const f=await fixture({missing:true});assert.equal(await read(f.pages[0]),200);assert.equal((await counts()).refreshes,1);});
 await run('two-process concurrent refresh and late stale cookie', async () => {
  const f = await fixture();
  const wireStatuses = [];
  for (const page of f.pages) {
   page.on('response', response => {
    if (new URL(response.url()).pathname === '/backend-api/__proof/private') {
     wireStatuses.push(response.status());
    }
   });
  }
  await control('mode', {mode: 'concurrent'});
  const statuses = await Promise.all(f.pages.map(read));
  const c = await counts();
  receipt.concurrency = {statuses, wireStatuses: [...wireStatuses], refreshes: c.refreshes};
  assert.deepEqual([...wireStatuses].sort(), [200, 200]);
  assert.deepEqual(statuses, [200, 200]);
  assert.equal(c.refreshes, 2);
  assert.equal(c.families[f.record.sid].active, true);
  const prepared = await f.cookie();
  const delivered = await decode({secret,salt:prepared.name,token:prepared.value});
  const expiredAccess = await encode({secret,salt:prepared.name,token:{...delivered,accessToken:f.token.accessToken,accessTokenExpiresAt:0},maxAge:1800});
  await f.context.addCookies([{...prepared,value:expiredAccess}]);
  assert.equal(await read(f.pages[1]), 200);
  const latest = await f.cookie();
  const stale = await wire(origins[1], '/backend-api/__proof/private', {
   cookie: `${latest.name}=${f.original}`
  });
  assert.equal(stale.status, 409);
  assert.equal(stale.headers['set-cookie'], undefined);
  assert.equal(hash((await f.cookie()).value), hash(latest.value));
  assert.equal(await read(f.pages[1]), 200);
 });
 await run('lost refresh response and process restart recover the same browser session',async()=>{
  const f=await fixture(),before=await f.cookie();
  await control('mode',{mode:'lost_refresh'});
  assert.equal(await read(f.pages[0]),504);
  assert.equal((await f.cookie()).value,before.value);
  assert.equal((await counts()).refreshes,1);
  await startWorkers();
  await control('mode',{mode:'normal'});
  assert.equal(await read(f.pages[1]),200);
  const refreshed=await f.cookie();
  const decoded=await decode({secret,salt:refreshed.name,token:refreshed.value});
  assert.equal(decoded.sessionGeneration,f.token.sessionGeneration);
  assert.notEqual(decoded.refreshToken,f.token.refreshToken);
  assert.equal((await counts()).families[f.record.sid].active,true);
  assert.equal(await read(f.pages[0]),200);
 });
 await run('expired logout with reserved intent revokes only current family',async()=>{const f=await fixture(),other=await control('issue',{uid:42,expired:false});const claim=await fetch('http://127.0.0.1:24381/auth/refresh-intent',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({refresh_token:f.record.pair.refresh_token})});assert.equal(claim.status,200);await f.pages[0].evaluate(()=>{localStorage.setItem('investment-engine:dashboard-overview-cache:synthetic','private');localStorage.setItem('investment-engine:theme-preference','dark');});await f.pages[0].locator('#logout').click();await f.pages[0].waitForURL('**/login*');const c=await counts();assert.equal(c.families[f.record.sid].active,false);assert.equal(c.families[other.sid].active,true);assert.equal(c.refreshes,0);assert.equal((await f.context.cookies()).some(c=>c.name.startsWith('__Secure-authjs.session-token')),false);assert.equal(await f.pages[0].evaluate(()=>localStorage.getItem('investment-engine:dashboard-overview-cache:synthetic')),null);assert.equal(await f.pages[0].evaluate(()=>localStorage.getItem('investment-engine:theme-preference')),'dark');});
 await run('held SDK signout and generic 401 preserve finite retry and acknowledgement',async()=>{const f=await fixture({expired:false});let release;const held=new Promise(r=>{release=r;});await f.context.route('**/api/auth/signout',async r=>{if(r.request().method()==='POST')await held;await r.continue();});await f.pages[0].locator('#logout').click();await f.pages[0].waitForFunction(()=>document.querySelector('#identity')?.textContent==='anonymous');await f.pages[0].waitForFunction(()=>document.querySelector('#error')?.textContent?.includes('server confirmed revocation'),{},{timeout:12000});assert.equal(await read(f.pages[0]),401);assert.equal(new URL(f.pages[0].url()).pathname,'/session-proof');const n=(await counts()).events.filter(x=>x.path==='/auth/logout-refresh').length;assert.equal(n,1);release();await pause(300);await f.pages[0].locator('#logout').click();await f.pages[0].waitForURL('**/login*');assert.equal((await counts()).events.filter(x=>x.path==='/auth/logout-refresh').length,n);});
 for(const operation of ['change','reset'])await run('password '+operation+' revokes all devices and preserves another account',async()=>{const a=await fixture({expired:false}),b=await fixture({expired:false}),c=await fixture({uid:43,expired:false});const token=operation==='reset'?(await control('reset',{})).token:null;const status=await a.pages[0].evaluate(async({operation,token})=>{const r=await fetch('/backend-api/auth/'+(operation==='reset'?'reset-password':'password'),{method:operation==='reset'?'POST':'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({token,current_password:'SyntheticSession42!',new_password:'SyntheticChanged42!',confirm_password:'SyntheticChanged42!'})});return r.status;},{operation,token});assert.equal(status,200);const s=await counts();for(const f of[a,b]){assert.equal(s.families[f.record.sid].active,false);await f.pages[0].locator('#read').click();await f.pages[0].waitForURL('**/login*');assert.equal((await f.context.cookies()).some(x=>x.name.startsWith('__Secure-authjs.session-token')),false);}assert.equal(s.families[c.record.sid].active,true);assert.equal(await read(c.pages[0]),200);});
}finally{await stopWorkers();await browser?.close();backend?.kill('SIGTERM');fs.writeFileSync(root+'/receipt.json',JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify(receipt,null,2));}
if(!receipt.cases.length||receipt.cases.some(c=>c.result!=='PASS'))process.exitCode=1;
