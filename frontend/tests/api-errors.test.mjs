import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

async function loadApiErrorsModule() {
  const source = readFileSync(
    new URL("../lib/apiErrors.ts", import.meta.url),
    "utf8",
  );
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2020,
    },
    fileName: "apiErrors.ts",
  });

  return import(
    `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
  );
}

test("dashboard HTTP failure diagnostics preserve status, budget and correlation without URL queries", async () => {
  const { apiFailureDiagnostic } = await loadApiErrorsModule();
  const headers = new Headers({"X-Correlation-ID": "4f1f107e-96af-4220-b867-fbc498151812", "X-Backend-Proxy-Budget-Ms": "4000"});
  const diagnostic = JSON.parse(apiFailureDiagnostic("GET", "/backend-api/runs/scorecards/india/attempts/42?secret=private", 504, headers, 4001.3));
  assert.deepEqual(diagnostic, {event:"api_http_failure",method:"GET",resource:"/runs/scorecards/india/attempts/:id",status:504,duration_ms:4001,correlation_id:"4f1f107e-96af-4220-b867-fbc498151812",proxy_budget_ms:4000});
  const blocked = apiFailureDiagnostic("POST", "/backend-api/auth/reset-password/private-token", 500, new Headers({"X-Correlation-ID":"private-token"}), 100);
  assert.equal(JSON.parse(blocked).resource, "other");
  assert.doesNotMatch(blocked, /private-token/);
});

test("deriveApiErrorMessage handles nested and string payloads", async () => {
  const {
    deriveApiErrorMessage,
    formatApiErrorSummary,
    splitApiErrorSummary,
    stringifyErrorDetail,
  } = await loadApiErrorsModule();

  assert.equal(
    deriveApiErrorMessage({ detail: { error: "Bullpen claim rejected" } }),
    "Bullpen claim rejected",
  );
  assert.equal(
    deriveApiErrorMessage("Bullpen claim rejected"),
    "Bullpen claim rejected",
  );
  assert.equal(
    deriveApiErrorMessage(undefined, "Fallback message"),
    "Fallback message",
  );
  assert.equal(
    stringifyErrorDetail([
      { detail: "first" },
      { message: "second" },
    ]),
    "first; second",
  );
  assert.equal(
    formatApiErrorSummary({
      status: 400,
      message: "API request failed",
      details: { detail: "RuntimeError: Bullpen claim rejected" },
    }),
    "HTTP 400: API request failed. Details: RuntimeError: Bullpen claim rejected",
  );
  assert.deepEqual(
    splitApiErrorSummary({
      status: 500,
      message: "An unexpected error occurred",
      details: {
        error: "INTERNAL_SERVER_ERROR",
        message: "An unexpected error occurred",
      },
    }),
    {
      statusText: "HTTP 500",
      message: "An unexpected error occurred",
      details: "Code: INTERNAL_SERVER_ERROR",
    },
  );
  assert.equal(
    formatApiErrorSummary({
      status: 503,
      message: "The run audit database is unavailable or its schema migration is incomplete.",
      details: {
        detail: {
          error: "RUN_AUDIT_DATABASE_UNAVAILABLE",
          message: "The run audit database is unavailable or its schema migration is incomplete.",
          run_id: "run-123",
          required_migration: "u7v8w9x0y1z2_add_bullpen_run_audit_tables",
        },
      },
    }),
    "HTTP 503: The run audit database is unavailable or its schema migration is incomplete. Details: Code: RUN_AUDIT_DATABASE_UNAVAILABLE • Required migration: u7v8w9x0y1z2_add_bullpen_run_audit_tables • Run ID: run-123",
  );
});


test("missing error details never render a literal null or undefined", async () => {
  const { formatUnknownError } = await loadApiErrorsModule();
  for (const value of [null, undefined]) {
    assert.match(formatUnknownError(value), /without returning error details/);
    assert.doesNotMatch(formatUnknownError(value), /null|undefined/);
  }
});

test("dashboard bootstrap read budgets are restricted, aligned and independently scoped", async () => {
  const { dashboardBootstrapReadBudget, apiFailureDiagnostic } = await loadApiErrorsModule();
  const routes = ["/auth/me", "/auth/profile", "/auth/profile/sidebar-visibility", "/auth/profile/workflow-models", "/dashboard/preferences", "/dashboard/summary", "/dashboard/fx", "/zerodha/connection", "/indmoney-us/portfolio", "/swing-playbooks"];
  const scopes = new Set();
  for (const route of routes) {
    const get = dashboardBootstrapReadBudget("GET", "/backend-api" + route + "?ignored=1");
    assert.deepEqual(get, dashboardBootstrapReadBudget("HEAD", route));
    assert.ok(get.attemptMs < get.proxyMs && get.proxyMs < get.browserMs);
    assert.equal(get.proxyMs, 12_000);
    scopes.add(get.circuitScope);
    assert.equal(dashboardBootstrapReadBudget("POST", route), undefined);
  }
  assert.equal(scopes.size, routes.length);
  for (const path of ["/zerodha/orders", "/zerodha/portfolio/quotes", "/auth/reset-password/private-token", "/indmoney-us/portfolio/123", "/swing-playbooks/runs", "/runs/scorecards/india/attempts/1"]) {
    assert.equal(dashboardBootstrapReadBudget("GET", path), undefined);
  }
  assert.equal(JSON.parse(apiFailureDiagnostic("GET", "/backend-api/auth/profile?secret=private", 504, new Headers(), 4000)).resource, "/auth/profile");
  assert.equal(JSON.parse(apiFailureDiagnostic("GET", "/backend-api/auth/profile/workflow-models?secret=x", 504, new Headers(), 4000)).resource, "/auth/profile/workflow-models");
  assert.equal(JSON.parse(apiFailureDiagnostic("POST", "/backend-api/auth/profile", 500, new Headers(), 100)).resource, "other");
  assert.equal(JSON.parse(apiFailureDiagnostic("GET", "/backend-api/swing-playbooks?private=1", 504, new Headers(), 5000)).resource, "/swing-playbooks");
  const routeSource = readFileSync(new URL("../app/backend-api/[...path]/route.ts", import.meta.url), "utf8");
  const clientSource = readFileSync(new URL("../services/api.ts", import.meta.url), "utf8");
  assert.match(routeSource, /dashboardBootstrapReadBudget\(method, `\/\$\{path\}`\)/);
  assert.match(routeSource, /return bootstrap\.attemptMs/);
  assert.match(routeSource, /return bootstrap\.proxyMs/);
  assert.match(routeSource, /dashboardBootstrapReadBudget\(request\.method, `\/\$\{path\}`\)\?\.circuitScope/);
  assert.match(clientSource, /options\.timeoutMs \?\? bootstrap\?\.browserMs \?\? DEFAULT_API_READ_TOTAL_TIMEOUT_MS/);
  assert.match(clientSource, /primaryAttemptBudgetMs: bootstrap\?\.attemptMs \?\? DEFAULT_API_READ_PRIMARY_ATTEMPT_TIMEOUT_MS/);
});



test("exit coverage diagnostics identify only exact known market routes", async () => {
  const { apiFailureDiagnostic } = await loadApiErrorsModule();
  for (const market of ["india","us"]) {
    assert.equal(JSON.parse(apiFailureDiagnostic("GET", "/backend-api/portfolio-exit-scans/"+market+"?secret=private",504,new Headers(),4001)).resource,"/portfolio-exit-scans/"+market);
    assert.equal(JSON.parse(apiFailureDiagnostic("POST", "/backend-api/portfolio-exit-scans/"+market+"/shadow",503,new Headers(),100)).resource,"/portfolio-exit-scans/"+market+"/shadow");
  }
  assert.equal(JSON.parse(apiFailureDiagnostic("GET", "/backend-api/portfolio-exit-scans/private-token",503,new Headers(),100)).resource,"other");
});
