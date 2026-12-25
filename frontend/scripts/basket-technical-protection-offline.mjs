import assert from "node:assert/strict";
import { createServer } from "node:http";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const frontend = fileURLToPath(new URL("../", import.meta.url));

export async function verifyTechnicalProtection(browser) {
  const temporary = await mkdtemp(path.join(frontend, ".basket-protection-offline-"));
  let server;
  try {
    await writeFile(path.join(temporary, "auth.ts"), `
      import { createContext } from "react";
      export const AuthContext = createContext({ user: { id: 71 } });
    `);
    await writeFile(path.join(temporary, "api.ts"), `
      import { addRecoveredProtectionFixture, technicalProtectionFixture } from "../tests/fixtures/technical-protection.mjs";
      export const market = new URL(location.href).searchParams.get("market") === "india" ? "india" : "us";
      export const fixture = technicalProtectionFixture(market);
      if (new URL(location.href).searchParams.has("recovered")) addRecoveredProtectionFixture(fixture);
      export const final = { id: fixture.pin.finalId, sequence: fixture.pin.sequence, revision_id: fixture.pin.revisionId,
        attempts: fixture.pin.attempts, policy: { weights: {}, factors: {}, aggregation: "scorecard-mean-v1" },
        rows: fixture.listings.map((row, index) => ({ ...row, name: "Fixture " + index, rank: index + 1,
          origin: "holding", units: 2, final: 80 - index, action: "Hold", status: "Complete", scores: {technical: 80},
          contributions: {technical: 80}, suggested_units: 0 })) };
      export const reads = [];
      export const exits = { capture_valid: true, market, rows: [{ ...fixture.listings[0],
        identity: fixture.listings[0].identity ?? fixture.listings[0].isin,
        technical_status: "Evidence Pending", active_level: 97.5, risk_exit_status: "Evidence Pending", filings: [] }] };
      export const apiService = {
        async get(url) {
          const name = url.split("?")[0].split("/").at(-1);
          if (url.includes("/attempts/")) { reads.push(Number(name)); return fixture.outputs[name]; }
          if (url.includes("/portfolio-exit-scans/")) return exits;
          if (name === "700") return fixture.detail;
          if (name === "revisions") return [{ id: 700, sequence: 42 }];
          if (name === "720" || name === "latest-final") return final;
          if (name === "saved-policy" || name === "tight-base-chart") return null;
          if (name === "board") return { version: 0, enabled: [] };
          throw Error("Unexpected fixture read " + url);
        },
        async getWorkflowModels() { return null; }, async getProviders() { return null; },
        async post() { throw Error("Unexpected fixture write"); }
      };
      export class APIError extends Error {}
      export class NetworkError extends Error {}
    `);
    await writeFile(path.join(temporary, "entry.tsx"), `
      import React, { useState } from "react";
      import { createRoot } from "react-dom/client";
      import { BasketColumnTable } from "@/components/BasketColumnPicker";
      import { basketV2CompactColumns } from "@/components/BasketV2Presentation";
      import { SortableDataTable } from "@/components/shared/SortableDataTable";
      import { technicalProtectionColumnIds, useTechnicalProtectionColumns } from "@/components/scorecards/TechnicalProtectionColumns";
      import { ScorecardReview } from "@/app/console/dashboard/_components/ScorecardReview";
      import { ExitRiskCell } from "@/app/console/_components/broker/ExitScans";
      import { setWorkflowOwner } from "@/lib/workflowOwnerLifetime";
      import { final, fixture, market, reads, exits } from "./api";
      setWorkflowOwner(71);
      window.protectionReads = reads;
      function Basket() {
        const [v2, setV2] = useState(false);
        const [selected, select] = useState(false);
        const exitState = { scope: "fixture", data: exits, error: false };
        const protection = useTechnicalProtectionColumns({ enabled: true, surface: "basket", market, pin: fixture.pin, exitState });
        return <><main inert={protection.popupOpen} data-view={v2 ? "v2" : "v1"}>
          <button onClick={() => setV2(previous => !previous)}>Switch basket version</button>
          <div className="scroll">
            <BasketColumnTable hidden={["Risk Exit Status", "Saved hidden column"]} onOpen={() => {}}
              attached={[{ before: "Units", labels: ["Risk Exit Status", ...protection.columns.map(column => column.id)], independent: true }]}
              presentationColumns={v2 ? [...basketV2CompactColumns, ...technicalProtectionColumnIds] : undefined}>
              <SortableDataTable aria-label="Order Basket" groupedSortColumns={technicalProtectionColumnIds}>
                <thead><tr><th>Selection</th><th>Stock</th><th>Risk Exit Status</th>{protection.headers}<th>Units</th><th>Amount</th><th>Saved hidden column</th></tr></thead>
                <tbody id={protection.bodyId}><React.Fragment key="fixture-group"><tr><td colSpan={20}>Fixture action group</td></tr>
                  {[...fixture.listings].reverse().map(row => <React.Fragment key={row.listing}><tr>
                  <td>{row.listing.endsWith(":COMPLETE") && <input type="checkbox" aria-label="Selected stock" checked={selected} onChange={event => select(event.target.checked)} />}</td>
                  <td>{row.listing}</td>
                  <td><ExitRiskCell state={exitState} market={market} listing={row.listing} identity={row.isin ?? row.identity} /></td>
                  {protection.tableCells(row)}<td>2</td><td>200</td><td>Retained</td>
                </tr></React.Fragment>)}</React.Fragment></tbody>
              </SortableDataTable>
            </BasketColumnTable>
          </div>
        </main>{protection.popup}</>;
      }
      const stage4 = new URL(location.href).searchParams.has("final");
      createRoot(document.getElementById("root")).render(stage4 ? <ScorecardReview stage="actionables"
        portfolio={market === "india" ? "zerodha" : "indmoneyUs"} workflowSequence={final.sequence} revisionId={final.revision_id}
        fallbackPolicy={final.policy} previousFormula={{}} onPolicy={() => {}} onRevision={() => {}} onClose={() => {}} /> : <Basket />);
    `);
    await build({
      entryPoints: [path.join(temporary, "entry.tsx")], outfile: path.join(temporary, "bundle.js"),
      bundle: true, platform: "browser", format: "iife", jsx: "automatic",
      alias: { "@/services/api": path.join(temporary, "api.ts"), "@/hooks/useAuth": path.join(temporary, "auth.ts") },
      loader: { ".module.css": "local-css", ".css": "empty" },
      define: { "process.env.NODE_ENV": '"production"', "process.env": '{"NODE_ENV":"production"}' },
    });
    const [bundle, css] = await Promise.all([readFile(path.join(temporary, "bundle.js")), readFile(path.join(temporary, "bundle.css"))]);
    const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
      <link rel="stylesheet" href="/bundle.css"><style>
      * { box-sizing: border-box } body { font: 14px sans-serif; margin: 0 } .scroll { overflow-x: auto }
      .max-h-\\[52vh\\] { max-height: 52vh; overflow: auto } .overflow-x-auto { overflow-x: auto }
      .min-w-\\[38rem\\] { min-width: 38rem } td, th { padding: 5px } [hidden] { display: none !important }
      dialog { width: min(96vw,1320px); max-width: 100%; max-height: 94vh; overflow: auto; }
      </style><div id="root"></div><script src="/bundle.js"></script>`;
    server = createServer((request, response) => {
      if (request.method !== "GET") { response.writeHead(405); return response.end(); }
      const pathname = new URL(request.url, "http://127.0.0.1").pathname;
      if (pathname === "/bundle.js") { response.setHeader("Content-Type", "text/javascript"); return response.end(bundle); }
      if (pathname === "/bundle.css") { response.setHeader("Content-Type", "text/css"); return response.end(css); }
      response.setHeader("Content-Type", "text/html");
      return response.end(html);
    });
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    const origin = `http://127.0.0.1:${server.address().port}`;
    const absolute = (row) => row.locator('button[aria-haspopup="dialog"]').allTextContents();
    for (const [market, venue, currency] of [["india", "NSE", "₹"], ["us", "NASDAQ", "$"]]) {
      const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, hasTouch: true });
      const errors = [], unexpected = [];
      page.on("pageerror", error => errors.push(error.message));
      await page.route("**/*", route => {
        const request = route.request();
        if (new URL(request.url()).origin === origin && request.method() === "GET") return route.continue();
        unexpected.push(request.method());
        return route.abort();
      });
      const group = page.getByRole("button", { name: "Technical Protection", exact: true });
      const table = page.getByRole("table", { name: "Order Basket", exact: true });
      const row = (base, name) => base.getByRole("row").filter({ hasText: venue + ":" + name });
      await page.goto(`${origin}/?market=${market}`);
      await group.waitFor({ timeout: 7000 }).catch(error => {
        throw new Error(`${market} basket fixture did not load. ${errors.join("\n")}`, { cause: error });
      });
      assert.equal(await group.getAttribute("aria-expanded"), "false");
      assert.deepEqual(await page.evaluate(() => window.protectionReads), []);
      await page.getByRole("checkbox", { name: "Selected stock" }).check();
      await group.press("Space");
      const support = table.getByRole("button", { name: "Avg. Support calculation for " + venue + ":COMPLETE" });
      await support.filter({ hasText: currency + "100.0025" }).waitFor({ timeout: 7000 });
      assert.deepEqual(await page.evaluate(() => window.protectionReads), [701, 702, 703, 704]);
      const expected = [
        [`${currency}100.0025`, `${currency}121.00`, `${currency}0.25`],
        [`${currency}110.0025`, `${currency}126.00`, `${currency}0.30`],
        ["Unavailable", "Unavailable", "Unavailable"],
      ];
      const names = ["COMPLETE", "PARTIAL", "EMPTY"];
      for (const [index, name] of names.entries()) assert.deepEqual(await absolute(row(table, name)), expected[index]);
      assert.match(await row(table, "PARTIAL").textContent(), /S 2\/4 · R 3\/4 · ATR 1\/4Partial/);
      assert.match(await row(table, "COMPLETE").textContent(), /Active level/);
      await table.getByRole("button", { name: "Avg. Support", exact: true }).click();
      assert.deepEqual(await table.locator("tbody tr").evaluateAll(rows => rows.slice(1).map(item => item.cells[1].textContent)),
        names.map(name => venue + ":" + name));
      await support.press("Enter");
      const popup = page.getByRole("dialog", { name: "Average Support", exact: true });
      await popup.getByRole("table", { name: "Scorecard protection evidence" }).waitFor();
      assert.match(await popup.textContent(), /Input revision #700.*Final #720/s);
      assert.match(await popup.textContent(), /÷ 4/);
      assert.ok((await popup.getByRole("link", { name: "Attempt #701" }).getAttribute("href")).includes("attempt=701"));
      await popup.getByRole("button", { name: "Calculation details", exact: true }).click();
      const details = page.getByRole("dialog", { name: "Behind the number" });
      await details.getByText(/Bar revision frozen-bars-0/).first().waitFor();
      await page.keyboard.press("Escape");
      await popup.waitFor();
      await page.keyboard.press("Escape");
      assert.equal(await support.evaluate(element => element === document.activeElement), true);
      await page.getByRole("button", { name: "Switch basket version" }).click();
      assert.equal(await page.locator("main").getAttribute("data-view"), "v2");
      assert.equal(await page.getByRole("checkbox", { name: "Selected stock" }).isChecked(), true);
      assert.equal(await table.getByRole("columnheader", { name: "Risk Exit Status" }).isVisible(), true);
      assert.equal(await table.getByRole("columnheader", { name: "Saved hidden column" }).count(), 0);
      for (const [index, name] of names.entries()) assert.deepEqual(await absolute(row(table, name)), expected[index]);
      await page.setViewportSize({ width: 320, height: 720 });
      await table.getByRole("button", { name: "Avg. ATR (14) calculation for " + venue + ":EMPTY" }).tap();
      const narrowPopup = page.getByRole("dialog", { name: "Average ATR (14)", exact: true });
      await narrowPopup.getByText("Unavailable · 0/4 valid contributors").first().waitFor();
      const bounds = await narrowPopup.boundingBox();
      assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 320);
      await narrowPopup.getByRole("button", { name: "Done", exact: true }).click();
      await page.reload();
      await support.filter({ hasText: currency + "100.0025" }).waitFor();
      assert.equal(await group.getAttribute("aria-expanded"), "true");
      await group.click();
      assert.equal(await support.count(), 0);
      await page.goto(`${origin}/?market=${market}&final=1`);
      await group.waitFor({ timeout: 7000 }).catch(async error => {
        throw new Error(`${market} final fixture did not load. ${errors.join("\n")} ${(await page.locator("body").innerText()).slice(0, 400)}`, { cause: error });
      });
      assert.equal(await group.getAttribute("aria-expanded"), "false");
      await group.tap();
      const finalTable = page.getByRole("table", { name: "Stage 4 Final Actionables" });
      const finalSupport = finalTable.getByRole("button", { name: "Avg. Support calculation for " + venue + ":COMPLETE" });
      await finalSupport.filter({ hasText: currency + "100.0025" }).waitFor();
      for (const [index, name] of names.entries()) assert.deepEqual(await absolute(row(finalTable, name)), expected[index]);
      await finalSupport.tap();
      assert.ok(await popup.isVisible());
      await page.keyboard.press("Escape");
      assert.equal(await page.locator("dialog[open]").count(), 1);
      assert.equal(await finalSupport.evaluate(element => element === document.activeElement), true);
      await page.goto(`${origin}/?market=${market}&recovered=1`);
      await group.tap();
      await row(table, "COMPLETE").getByText("Recovered shadow research", { exact: true }).waitFor();
      await support.tap();
      await popup.getByText(/Recovered chart research · Receipt #730/).waitFor();
      assert.match(await popup.textContent(), /Observed 2026-11-01T15:00:00Z/);
      await popup.getByRole("button", { name: "Done", exact: true }).click();
      assert.deepEqual(errors, []);
      assert.deepEqual(unexpected, []);
      await page.close();
    }
    console.log("Technical Protection: India and US Stage 4 and basket parity, sorting, evidence, focus, touch and preferences passed.");
  } finally {
    if (server) await new Promise(resolve => server.close(resolve));
    await rm(temporary, { recursive: true, force: true });
  }
}
