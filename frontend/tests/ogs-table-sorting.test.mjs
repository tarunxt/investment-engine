import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import test from "node:test";
import { build } from "esbuild";
import { chromium } from "playwright";

test("Pairwise output sorts full-precision scores, status and counts and keeps missing scores last", async () => {
  const frontend = new URL("../", import.meta.url).pathname;
  const bundle = await build({absWorkingDir: frontend, bundle: true, write: false, jsx: "automatic", stdin: {
    loader: "tsx", resolveDir: frontend, contents: `
      import {createRoot} from "react-dom/client";
      import {PairwiseStockScores} from "./app/console/dashboard/_components/PairwiseStockScores";
      const rows = [["ONE",75,"Complete",6],["TWO",100,"Complete",8],["THREE",12.5,"Partial",1],["FOUR",null,"Pending",0]]
        .map(([listing,score,coverage,wins])=>({listing:"NSE:"+listing,score,coverage,wins,valid:wins,expected:8}));
      createRoot(document.querySelector("main")).render(<PairwiseStockScores result={{rows}}/>);`
  }});
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH ||
    (existsSync("/usr/bin/chromium") ? "/usr/bin/chromium" : undefined), args: ["--no-sandbox"]});
  try {
    const page = await browser.newPage();
    await page.setContent("<main></main>");
    await page.addScriptTag({content: bundle.outputFiles[0].text});
    const score = page.getByRole("button",{name:"Pairwise score /100"});
    const values = () => page.locator("tbody tr td:nth-child(2)").allTextContents();
    await score.click();
    assert.deepEqual(await values(), ["12.5", "75", "100", "—"]);
    await score.click();
    assert.deepEqual(await values(), ["100", "75", "12.5", "—"]);
    await score.click();
    assert.deepEqual(await values(), ["75", "100", "12.5", "—"]);
    for (const name of ["Status","Wins","Ties","Losses","Judged","Assigned"]) {
      await page.getByRole("button",{name, exact:true}).click();
      assert.equal(await page.locator("th").filter({has:page.getByRole("button",{name,exact:true})}).getAttribute("aria-sort"),"ascending");
    }
  } finally { await browser.close(); }
});
