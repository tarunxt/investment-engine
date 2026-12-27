/** Real theme provider, sidebar and Preferences, independent browser contexts, shared synthetic account fixture. */
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { createServer } from "node:http";
import { mkdtemp, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const require = createRequire(import.meta.url);
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const temp = await mkdtemp(path.join(tmpdir(), "theme-recovery-"));
let browser, server;
try {
  const themes = new Map([["same", "light"], ["other", "light"]]);
  const writes = [], generalWrites = [];
  await writeFile(path.join(temp, "api.ts"), `
    const query=new URLSearchParams(location.search);
    const account=query.get("account")||"same";
    const options=()=>({account,normal:query.has("normal"),legacy:query.has("legacy")});
    window.releaseReads=[];
    window.failedWrites=0;
    export const apiService={
      getProfile:async()=>{const response=await fetch("/fixture/profile?"+new URLSearchParams(options()));const captured=await response.json();if(query.has("delay"))return new Promise(resolve=>window.releaseReads.push(()=>resolve(captured)));return captured},
      updateThemePreference:async theme=>{if(query.has("fail")&&window.failedWrites++===0)throw Error("Fixture save failure");const response=await fetch("/fixture/theme?"+new URLSearchParams(options()),{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({theme_preference:theme})});if(!response.ok)throw Error("Theme unavailable");return response.json()},
      updateProfile:async payload=>{const response=await fetch("/fixture/profile?"+new URLSearchParams(options()),{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});if(!response.ok)throw Error("General profile write blocked")}
    };
  `);
  await writeFile(path.join(temp, "session.ts"), 'export const useSession=()=>({status:"authenticated",data:{user:{id:new URLSearchParams(location.search).get("account")||"same"}}});');
  await writeFile(path.join(temp, "entry.tsx"), `
    import React from "react";import {createRoot} from "react-dom/client";
    import {ThemeProvider} from "@/providers/ThemeProvider";
    import {SidebarThemeToggle} from "@/app/console/_components/SidebarThemeToggle";
    import Preferences from "@/app/console/profile/preferences/page";
    createRoot(document.getElementById("root")).render(<ThemeProvider><SidebarThemeToggle/>{location.pathname==="/preferences"?<Preferences/>:null}</ThemeProvider>);
  `);
  await writeFile(path.join(temp, "loader.cjs"), `const ts=require(${JSON.stringify(require.resolve("typescript"))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020},fileName:this.resourcePath}).outputText;};`);
  const w = require("next/dist/compiled/webpack/webpack");
  await new Promise((resolve,reject)=>w.webpack({
    mode:"development",devtool:false,entry:path.join(temp,"entry.tsx"),
    output:{path:temp,filename:"bundle.js"},
    resolve:{extensions:[".tsx",".ts",".js"],modules:[path.join(root,"node_modules")],alias:{"@/services/api":path.join(temp,"api.ts"),"next-auth/react":path.join(temp,"session.ts"),"@":root}},
    module:{rules:[{test:/\.tsx?$/,use:path.join(temp,"loader.cjs")}]},
    plugins:[new w.webpack.DefinePlugin({"process.env":JSON.stringify({NODE_ENV:"development"})})]
  },(error,stats)=>error?reject(error):stats.hasErrors()?reject(new Error(stats.toString({all:false,errors:true}))):resolve()));
  const bundle=await readFile(path.join(temp,"bundle.js"));
  server=createServer(async (req,res)=>{
    const url=new URL(req.url,"http://fixture");
    const account=url.searchParams.get("account")||"same";
    const writable=url.searchParams.get("normal")==="true";
    const legacy=url.searchParams.get("legacy")==="true";
    if(url.pathname.startsWith("/fixture/")){
      res.setHeader("Content-Type","application/json");
      res.setHeader("Cache-Control","no-store");
      if(req.method==="GET"&&url.pathname==="/fixture/profile"){
        return res.end(JSON.stringify({theme_preference:themes.get(account),theme_writable:!legacy,preferences_writable:writable,timezone:"UTC",notification_preferences:"all"}));
      }
      if(req.method==="PUT"){
        let body="";for await(const chunk of req)body+=chunk;
        const value=JSON.parse(body);
        if(url.pathname==="/fixture/theme"&&!legacy&&Object.keys(value).length===1&&["light","dark","system"].includes(value.theme_preference)){
          writes.push({account,...value});themes.set(account,value.theme_preference);return res.end(JSON.stringify(value));
        }
        if(url.pathname==="/fixture/profile"){generalWrites.push(value);if(writable)return res.end("{}");}
      }
      res.statusCode=503;return res.end("{}");
    }
    res.setHeader("Content-Type",req.url==="/bundle.js"?"text/javascript":"text/html");
    res.end(req.url==="/bundle.js"?bundle:'<!doctype html><div id="root"></div><script src="/bundle.js"></script>');
  });
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  const origin=`http://127.0.0.1:${server.address().port}`;
  browser=await chromium.launch({headless:true,args:["--no-sandbox"],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
  const external=[],errors=[];
  const newDevice=async(colorScheme="light")=>{
    const ctx=await browser.newContext({colorScheme,serviceWorkers:"block"});
    await ctx.route("**/*",route=>new URL(route.request().url()).origin===origin?route.continue():(external.push(route.request().url()),route.abort()));
    const page=await ctx.newPage();
    page.on("pageerror",e=>errors.push(e.message));
    return page;
  };
  const a=await newDevice(),b=await newDevice("dark"),c=await newDevice();
  const open=async(page,url)=>{await page.goto(origin+url);await page.getByRole("button",{name:"Dark",exact:true}).waitFor();};
  const ready=async page=>page.getByText("Updates the console theme immediately and saves it to your profile.",{exact:true}).waitFor();
  const active=async(page,theme)=>{
    await page.waitForFunction(value=>document.documentElement.classList.contains("dark")===(value==="dark"),theme);
    await page.getByRole("button",{name:theme==="dark"?"Dark":"Light",exact:true,pressed:true}).waitFor();
  };
  const select=async(page,theme)=>{
    await page.getByRole("button",{name:theme==="dark"?"Dark":"Light",exact:true}).click();
    await active(page,theme);
    await page.getByRole("button",{name:theme==="dark"?"Dark":"Light",exact:true}).waitFor();
    await page.waitForFunction(()=>[...document.querySelectorAll("button")].filter(b=>["Light","Dark"].includes(b.textContent.trim())).every(b=>!b.disabled));
  };
  // Separate contexts share the account fixture, not browser storage.
  await open(a,"/india");await ready(a);await active(a,"light");
  await open(b,"/us");await ready(b);await active(b,"light");
  await open(c,"/india?account=other");await ready(c);await active(c,"light");
  await select(a,"dark");assert.equal(themes.get("same"),"dark");
  assert.deepEqual(writes,[{account:"same",theme_preference:"dark"}]);
  assert.equal(await b.evaluate(()=>localStorage.getItem("investment-engine:theme-preference")),"light");
  // A returning second device pulls the account. Its old local value must not win.
  await b.evaluate(()=>window.dispatchEvent(new Event("focus")));await active(b,"dark");
  await b.reload();await ready(b);await active(b,"dark");
  await c.reload();await ready(c);await active(c,"light");
  assert.equal(themes.get("other"),"light");
  await open(a,"/preferences");await ready(a);await active(a,"dark");
  const theme=a.getByLabel("Theme",{exact:true});
  assert.equal(await theme.inputValue(),"dark");
  assert.equal(await a.getByLabel("Timezone",{exact:true}).isDisabled(),true);
  assert.equal(await a.getByLabel("Notifications",{exact:true}).isDisabled(),true);
  assert.equal(await a.getByRole("button",{name:"Update preferences"}).isDisabled(),true);
  await theme.selectOption("system");
  await a.waitForFunction(()=>!document.querySelector("#theme_preference").disabled);
  assert.equal(themes.get("same"),"system");
  await active(a,"light");
  await b.reload();await active(b,"dark"); // same system setting, independent OS chrome scheme
  assert.equal(await b.evaluate(()=>localStorage.getItem("investment-engine:theme-preference")),"system");
  await a.emulateMedia({colorScheme:"dark"});await active(a,"dark");
  await select(a,"light");assert.equal(themes.get("same"),"light");
  await b.reload();await ready(b);await active(b,"light");
  assert.deepEqual(generalWrites,[]);
  // General form remains useful and must not write a stale theme with other settings.
  await open(a,"/preferences?normal=1");await ready(a);
  await a.getByLabel("Timezone",{exact:true}).selectOption("Asia/Calcutta");
  await a.getByRole("button",{name:"Update preferences"}).click();
  await a.getByText("Preferences Updated",{exact:true}).waitFor();
  assert.deepEqual(generalWrites,[{timezone:"Asia/Calcutta",notification_preferences:"all"}]);
  // Failed account write is honest, leaves browser choice usable, retry uses only theme route.
  await open(a,"/india?fail=1");await ready(a);await select(a,"dark");
  await a.getByText(/Account sync failed/).waitFor();assert.equal(themes.get("same"),"light");
  await select(a,"dark");assert.equal(themes.get("same"),"dark");
  await b.reload();await ready(b);await active(b,"dark");
  // Mixed-version recovery remains local-only, even across reload; never use generic PUT.
  const legacy=await newDevice();await open(legacy,"/india?legacy=1");
  await legacy.getByText(/Account sync is not currently confirmed/).waitFor();await active(legacy,"dark");
  const count=writes.length;await select(legacy,"light");assert.equal(writes.length,count);
  await legacy.reload();await active(legacy,"light");
  // Slow GET started before the user selection must not overwrite newly acknowledged choice.
  const delayed=await newDevice();await open(delayed,"/us?delay=1");
  await delayed.waitForFunction(()=>window.releaseReads.length===1);
  await select(delayed,"light");assert.equal(themes.get("same"),"light");
  await delayed.evaluate(()=>window.releaseReads.forEach(release=>release()));
  await ready(delayed);await active(delayed,"light");
  await b.reload();await ready(b);await active(b,"light");
  assert.deepEqual(generalWrites,[{timezone:"Asia/Calcutta",notification_preferences:"all"}]);
  assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
  console.log("Theme account acceptance: independent browser contexts, India/US, strict dedicated writes, account isolation, recovery controls, system theme, reload/focus, failure/retry and stale read passed; zero external requests.");
}finally{await browser?.close();if(server)await new Promise(resolve=>server.close(resolve));await rm(temp,{recursive:true,force:true});}
