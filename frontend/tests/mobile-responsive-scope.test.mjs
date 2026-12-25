import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import postcss from "postcss";

const phone = "(max-width:767px),(max-width:932px)and(max-height:500px)and(orientation:landscape)";
const normalize = query => query.replace(/\s/g, "");

test("shared phone override contains no desktop or unconditional CSS rules", async () => {
  const css = postcss.parse(await readFile(new URL("../app/mobile-console.css", import.meta.url), "utf8"));
  let count = 0;
  for (const node of css.nodes) {
    if (node.type === "comment") continue;
    assert.equal(node.type, "atrule", "all declarations must be inside a phone media query");
    assert.equal(node.name, "media");
    assert.equal(normalize(node.params), phone);
    count++;
  }
  assert.ok(count > 0);
  // No body overflow masking: local scroll regions keep full table access.
  assert.ok(!/\b(?:body|html)\s*\{[^}]*overflow(?:-x)?\s*:\s*(?:hidden|clip)/.test(css.toString()));
});

test("component phone overrides use the same breakpoint contract", async () => {
  for (const file of [
    "../app/console/dashboard/distributions/distribution.module.css",
    "../app/console/dashboard/market-review/review.module.css",
    "../app/console/_components/broker/portfolio.module.css",
    "../components/BasketMetricPopup.module.css",
  ]) {
    const css = postcss.parse(await readFile(new URL(file, import.meta.url), "utf8"));
    assert.ok(css.nodes.some(node => node.type === "atrule" && node.name === "media" && normalize(node.params) === phone), file);
  }
});
