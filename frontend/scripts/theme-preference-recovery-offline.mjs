/** Real theme provider, sidebar and preferences form with isolated profile fixture. */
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
  await writeFile(path.join(temp, "api.ts"), `
    const query=new URLSearchParams(location.search);
    const writable=query.get("writable")==="true";
    const profile=()=>({theme_preference:sessionStorage.getItem("fixture-server-theme")||"light",preferences_writable:writable,timezone:"UTC",notification_preferences:"all"});
    window.writes=[];
    window.releaseReads=[];
    export const apiService={
      getProfile:()=>{const captured=profile();return query.has("delay")?new Promise(resolve=>window.releaseReads.push(()=>resolve(captured))):Promise.resolve(captured)},
      updateProfile:async payload=>{window.writes.push(payload);if(!writable)throw Error("Read-only recovery");sessionStorage.setItem("fixture-server-theme",payload.theme_preference);return profile()}
    };
  `);
  await writeFile(path.join(temp, "session.ts"), 'export const useSession=()=>({status:"authenticated"});');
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
  server=createServer((req,res)=>{
    res.setHeader("Content-Type",req.url==="/bundle.js"?"text/javascript":"text/html");
    res.end(req.url==="/bundle.js"?bundle:'<!doctype html><div id="root"></div><script src="/bundle.js"></script>');
  });
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  const origin=`http://127.0.0.1:${server.address().port}`;
  browser=await chromium.launch({headless:true,args:["--no-sandbox"],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
  const ctx=await browser.newContext({colorScheme:"light",serviceWorkers:"block"});
  const external=[],errors=[];
  await ctx.route("**/*",route=>new URL(route.request().url()).origin===origin?route.continue():(external.push(route.request().url()),route.abort()));
  const page=await ctx.newPage();
  page.on("pageerror",e=>errors.push(e.message));
  const active=async theme=>{
    await page.waitForFunction(value=>document.documentElement.classList.contains("dark")===(value==="dark"),theme);
    await page.getByRole("button",{name:theme==="dark"?"Dark":"Light",exact:true}).waitFor();
    await page.getByRole("button",{name:theme==="dark"?"Dark":"Light",exact:true,pressed:true}).waitFor();
  };
  const open=async url=>{await page.goto(origin+url);await page.getByRole("button",{name:"Dark",exact:true}).waitFor();};
  const count=()=>page.evaluate(()=>window.writes.length);
  const readOnly=()=>page.getByText("Theme saved on this browser. Account syncing is unavailable in read-only recovery mode.",{exact:true}).waitFor();

  // No local preference: initial profile theme is still respected.
  await open("/");await readOnly();await active("light");
  await page.getByRole("button",{name:"Dark",exact:true}).click();await active("dark");assert.equal(await count(),0);
  // Actual reload and different route: local theme wins; no profile mutation.
  await page.reload();await readOnly();await active("dark");assert.equal(await count(),0);
  await open("/preferences");await readOnly();await active("dark");
  const theme=page.getByLabel("Theme",{exact:true});
  assert.equal(await theme.inputValue(),"dark");
  assert.equal(await page.getByLabel("Timezone",{exact:true}).isDisabled(),true);
  assert.equal(await page.getByLabel("Notifications",{exact:true}).isDisabled(),true);
  assert.equal(await page.getByRole("button",{name:"Update preferences"}).isDisabled(),true);
  await theme.selectOption("system");await active("light");assert.equal(await count(),0);
  await page.emulateMedia({colorScheme:"dark"});
  await active("dark");
  await page.reload();await readOnly();await active("dark");assert.equal(await theme.inputValue(),"system");
  await page.getByRole("button",{name:"Light",exact:true}).click();await active("light");
  assert.equal(await theme.inputValue(),"light");assert.equal(await count(),0);
  // When account writes are available, the saved profile once again wins.
  await page.getByRole("button",{name:"Dark",exact:true}).click();await active("dark");
  await open("/?writable=true");await page.getByText("Updates the console theme immediately and saves it to your profile.",{exact:true}).waitFor();await active("light");
  await page.getByRole("button",{name:"Dark",exact:true}).click();await active("dark");
  await page.waitForFunction(()=>window.writes.length===1);
  await page.reload();await active("dark");assert.equal(await count(),0);
  // Delayed response contains the old theme, while the user makes a new choice.
  await open("/?writable=true&delay");await page.waitForFunction(()=>window.releaseReads.length===1);
  await page.getByRole("button",{name:"Light",exact:true}).click();await active("light");
  await page.waitForFunction(()=>window.writes.length===1);
  await page.evaluate(()=>window.releaseReads.forEach(release=>release()));
  await page.getByText("Updates the console theme immediately and saves it to your profile.",{exact:true}).waitFor();await active("light");
  assert.equal(await page.evaluate(()=>localStorage.getItem("investment-engine:theme-preference")),"light");
  assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
  console.log("Theme recovery: actual provider, sidebar, read-only preferences, reload, route change, system theme, account sync and delayed read passed.");
}finally{await browser?.close();if(server)await new Promise(resolve=>server.close(resolve));await rm(temp,{recursive:true,force:true});}
