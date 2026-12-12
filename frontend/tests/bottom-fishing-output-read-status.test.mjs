import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import * as jsxRuntime from "react/jsx-runtime";
import ts from "typescript";

const componentFile = new URL("../components/scorecards/bottomFishing/OutputReadStatus.tsx", import.meta.url);
const {outputText} = ts.transpileModule(readFileSync(componentFile, "utf8"), {
  compilerOptions: {jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS},
});
const component = {};
new Function("exports", "require", outputText)(component, () => jsxRuntime);
const render = (error, hasOutput) => renderToStaticMarkup(createElement(component.OutputReadStatus, {error, hasOutput}));

test("rate-limited initial read announces temporary unavailability and automatic recovery", () => {
  const html = render("rate-limited", false);
  assert.match(html, /role="alert"/);
  assert.match(html, /Too many requests.*Output is temporarily unavailable.*retry automatically/);
  assert.doesNotMatch(html, /APIError|Loading saved output/);
});

test("failed refresh labels retained output and successful recovery clears the alert", () => {
  assert.match(render("unavailable", true), /could not be refreshed.*Showing the last loaded output/);
  assert.equal(render(null, true), "");
});

test("the saved-output loading message is gated on both reads being error-free", () => {
  const page = readFileSync(new URL("./StagePage.tsx", componentFile), "utf8");
  assert.match(page, /!issue\s*&&\s*!model\.readError\s*&&\s*<p role="status"[^>]*>Loading saved output/);
});
