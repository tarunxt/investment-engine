import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import { NextRequest, NextResponse } from "next/server.js";

function read(relativePath) {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

function transpileTypeScript(relativePath, moduleKind = ts.ModuleKind.ESNext) {
  const source = read(relativePath);
  const result = ts.transpileModule(source, {
    compilerOptions: {
      module: moduleKind,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
    fileName: relativePath,
    reportDiagnostics: true,
  });
  const errors = (result.diagnostics ?? []).filter(
    (diagnostic) => diagnostic.category === ts.DiagnosticCategory.Error,
  );
  assert.deepEqual(
    errors.map((diagnostic) =>
      ts.flattenDiagnosticMessageText(diagnostic.messageText, "\n"),
    ),
    [],
  );
  return result.outputText;
}

function loadUrlsModule() {
  const output = transpileTypeScript("../lib/urls.ts", ts.ModuleKind.CommonJS);
  const loaded = { exports: {} };
  const evaluate = new Function(
    "exports",
    "module",
    "require",
    "process",
    output,
  );
  evaluate(
    loaded.exports,
    loaded,
    (specifier) => {
      if (specifier === "@/services/session") {
        return { sessionStorage: { getUserData: () => null } };
      }
      throw new Error(`Unexpected runtime import: ${specifier}`);
    },
    {
      env: {
        NODE_ENV: "production",
        NEXT_PUBLIC_API_URL: "https://api.cred-x.in",
      },
    },
  );
  return loaded.exports;
}

// Exercise the real BFF handler, bounded transport and NextResponse, with
// synthetic upstream responses only. The actual response constructor rejects
// even a zero-length ArrayBuffer for statuses that must have no body.
function loadBackendProxy(upstreamResponse) {
  const transport = { exports: {} };
  new Function("exports", "module", transpileTypeScript("../lib/boundedApiTransport.ts", ts.ModuleKind.CommonJS))(transport.exports, transport);
  const loaded = { exports: {} };
  const calls = [];
  const imports = {
    "next/server": { NextRequest, NextResponse },
    "@/lib/apiErrors": { SESSION_REFRESH_CONFLICT: "SESSION_REFRESH_CONFLICT" },
    "@/lib/boundedApiTransport": transport.exports,
    "@/app/api/bullpen-ai/_lib/serverBackendSession": {
      createBackendSessionContext: async () => ({ accessToken: "synthetic" }),
      rotateBackendTokens: async () => { throw new Error("Unexpected refresh"); },
    },
    "@/app/api/bullpen-ai/_lib/backendBullpenRuntime": { BackendRuntimeHttpError: class extends Error {} },
  };
  new Function("exports", "module", "require", "fetch", "process", transpileTypeScript("../app/backend-api/[...path]/route.ts", ts.ModuleKind.CommonJS))(
    loaded.exports, loaded, (name) => {
      assert.ok(imports[name], `Unexpected import: ${name}`);
      return imports[name];
    }, async (url, options) => {
      calls.push({ url, options });
      return upstreamResponse();
    }, { env: { BACKEND_API_URL: "http://backend.invalid" } },
  );
  return { handlers: loaded.exports, calls };
}

for (const market of ["india", "indmoney_us"]) {
  test(`workflow observation acknowledgement survives the BFF for ${market}`, async () => {
    const { handlers, calls } = loadBackendProxy(() => new Response(null, { status: 204, headers: { "cache-control": "private, no-store" } }));
    const path = ["runs", "auto-rebalance-history", market, "42", "events"];
    const result = await handlers.POST(new NextRequest(`https://credx.invalid/backend-api/${path.join("/")}`, {
      method: "POST", body: JSON.stringify({ type: "basket" }), headers: { "x-correlation-id": "receipt-test", "content-type": "application/json" },
    }), { params: Promise.resolve({ path }) });
    assert.equal(result.status, 204);
    assert.equal(result.body, null);
    assert.equal(result.headers.get("x-correlation-id"), "receipt-test");
    assert.equal(result.headers.get("cache-control"), "private, no-store");
    assert.equal(calls.length, 1);
    assert.equal(calls[0].options.method, "POST");
  });
}

for (const [method, status, body] of [["GET", 304, null], ["POST", 205, null], ["HEAD", 200, null], ["GET", 200, '{"ok":true}'], ["POST", 422, '{"detail":"invalid"}'], ["POST", 503, '{"code":"RECOVERY_CONTAINMENT"}']]) {
  test(`BFF preserves ${method} ${status} status and response body contract`, async () => {
    const { handlers, calls } = loadBackendProxy(() => new Response(body, { status }));
    const path = ["runs", "synthetic"];
    const result = await handlers[method](new NextRequest(`https://credx.invalid/backend-api/${path.join("/")}`, { method }), { params: Promise.resolve({ path }) });
    assert.equal(result.status, status);
    if (body === null) assert.equal(result.body, null);
    else assert.equal(await result.text(), body);
    assert.equal(calls.length, 1);
  });
}

function loadObservationClient(upstreamResponse) {
  const proxy = loadBackendProxy(upstreamResponse);
  const warnings = [];
  const logs = { ...console, warn: (...args) => warnings.push(args), error: () => {} };
  function loadModule(path, imports = {}, fetchImpl = () => { throw new Error("No network"); }) {
    const loaded = { exports: {} };
    new Function("exports", "module", "require", "fetch", "process", "console", transpileTypeScript(path, ts.ModuleKind.CommonJS))(
      loaded.exports, loaded, (name) => imports[name] ?? {}, fetchImpl, { env: { NODE_ENV: "test" } }, logs,
    );
    return loaded.exports;
  }
  const urls = { runs: { autoRebalanceHistoryDetail: (market, sequence) => `/backend-api/runs/auto-rebalance-history/${market}/${sequence}` } };
  const api = loadModule("../services/api.ts", {
    "@/lib/urls": { URLs: urls, BROWSER_API_PROXY_BASE: "/backend-api" },
    "@/lib/apiErrors": loadModule("../lib/apiErrors.ts"),
    "@/lib/apiReadCircuitBreaker": loadModule("../lib/apiReadCircuitBreaker.ts"),
    "@/lib/privateRequestDeduplicator": loadModule("../lib/privateRequestDeduplicator.ts"),
  }, async (url, options) => proxy.handlers[options.method](new NextRequest(`https://credx.invalid${url}`, options), { params: Promise.resolve({ path: url.replace("/backend-api/", "").split("/") }) }));
  let posted;
  const observer = loadModule("../lib/rebalanceWorkflowEvents.ts", {
    "@/services/api": { apiService: { post: (...args) => (posted = api.apiService.post(...args)) } },
    "@/lib/urls": { URLs: urls },
    "@/lib/workflowOwnerLifetime": { isCurrentWorkflowOwner: (owner) => owner === "current" },
  });
  return { ...api, warnings, calls: proxy.calls, observe(market, owner = "current") { observer.recordWorkflowObservation(owner, market, 42, { kind: "basket", stage: "basket", status: "ready", listings: 35 }); return posted; } };
}

for (const market of ["india", "indmoney_us"]) {
  test(`browser observation confirms actual no-content acknowledgement in ${market}`, async () => {
    const fixture = loadObservationClient(() => new Response(null, { status: 204 }));
    assert.equal(await fixture.observe(market), undefined);
    assert.equal(fixture.calls.length, 1);
    assert.deepEqual(fixture.warnings, []);
  });
}

test("observation continues to warn on failed, malformed, or unexpected acknowledgements without replay", async () => {
  for (const [status, body] of [[422, '{"detail":"invalid"}'], [503, '{"code":"RECOVERY_CONTAINMENT"}'], [200, '{"ok":true}'], [200, 'not JSON']]) {
    const fixture = loadObservationClient(() => new Response(body, { status }));
    await assert.rejects(fixture.observe("india"));
    assert.equal(fixture.calls.length, 1);
    assert.equal(fixture.warnings.length, 1);
    assert.match(fixture.warnings[0][0], /Workflow observation was not confirmed/);
  }
});

test("ordinary JSON callers still reject unexpected bodyless responses; obsolete owners do not post", async () => {
  const fixture = loadObservationClient(() => new Response(null, { status: 204 }));
  assert.equal(fixture.observe("india", "stale"), undefined);
  assert.equal(fixture.calls.length, 0);
  await assert.rejects(fixture.apiService.post("/backend-api/runs/synthetic", {}), fixture.InvalidAPIResponseError);
  assert.equal(fixture.calls.length, 1);
});

test("authenticated browser API reads stay on the same-origin BFF", () => {
  const originalWindow = globalThis.window;
  globalThis.window = {
    location: {
      hostname: "cred-x.in",
      origin: "https://cred-x.in",
      protocol: "https:",
    },
  };

  try {
    const { URLs, resolveApiReadTransportCandidates } = loadUrlsModule();
    const runUrl = `${URLs.runs.list()}?page=1&limit=100`;
    const candidates = resolveApiReadTransportCandidates(runUrl);
    assert.deepEqual(candidates, [
      {
        url: "/backend-api/runs?page=1&limit=100",
        stage: "primary",
        transport: "same-origin-proxy",
      },
    ]);
  } finally {
    globalThis.window = originalWindow;
  }
});

test("same-origin backend health checks remain public", () => {
  const source = read("../app/backend-api/[...path]/route.ts");

  assert.match(source, /const PUBLIC_BACKEND_PATHS = new Set\(\[/);
  assert.match(source, /"health\/live"/);
  assert.match(source, /"health\/ready"/);
  assert.match(source, /PUBLIC_BACKEND_PATHS\.has\(path\)/);
});

test("dashboard threat latest reads skip historical augmentation unless explicitly requested", () => {
  const routerSources = [
    read("../../backend/app/domains/zerodha/threats_router.py"),
    read("../../backend/app/domains/indmoney_us/threats_router.py"),
  ];

  for (const source of routerSources) {
    assert.match(
      source,
      /include_history: bool = Query\(\s*default=False,/,
    );
    assert.match(source, /include_history=include_history/);
    assert.match(
      source,
      /if include_history:\s*parsed = await _augment_report_with_urgent_history/,
    );
  }
});
test("large full-run list requests are capped while summary lists remain unaffected", () => {
  const source = read("../../backend/app/domains/runs/repository.py");

  assert.match(source, /MAX_FULL_RUN_LIST_LIMIT = 20/);
  assert.match(
    source,
    /if not summary and query\.limit > MAX_FULL_RUN_LIST_LIMIT/,
  );
  assert.match(
    source,
    /PagedQuery\(\s*page=query\.page,\s*limit=MAX_FULL_RUN_LIST_LIMIT,/,
  );
  assert.match(source, /offset\(effective_query\.offset\)/);
  assert.match(source, /limit\(effective_query\.limit\)/);
});

test("the production frontend exposes an immutable build fingerprint", () => {
  const source = read("../app/api/runtime-fingerprint/route.ts");
  const deployWorkflow = read("../../.github/workflows/deploy.yml");
  const stampScript = read("../../scripts/stamp-frontend-build.mjs");

  assert.match(source, /GENERATED_BUILD_SHA/);
  assert.match(source, /GENERATED_BUILD_TIMESTAMP/);
  assert.match(source, /@\/lib\/generatedBuildInfo/);
  assert.match(source, /Cache-Control/);
  assert.match(source, /no-store/);
  assert.match(deployWorkflow, /scripts\/stamp-frontend-build\.mjs/);
  assert.match(stampScript, /Generated by the production deployment workflow\./);
  assert.match(stampScript, /\.join\("\\n"\)/);
  assert.doesNotMatch(stampScript, /\.join\("\\\\n"\)/);
});

test("Auto-Live start ambiguity uses two read-only reconciliations and never repeats the POST", () => {
  const source = read("../services/api.ts");
  const method = source.match(
    /runBullpenAutoLiveOnce\([\s\S]*?\n  startBullpenAutoLive\(\)/,
  )?.[0];

  assert.ok(method);
  assert.equal(
    method.match(/this\.post<BullpenAutoLiveRun>/g)?.length,
    1,
  );
  assert.match(method, /client_run_id: clientRunId/);
  assert.match(method, /this\.getBullpenAutoLiveRun\(clientRunId/);
  assert.match(method, /this\.getBullpenAutoLiveRuns\(/);
  assert.match(method, /isBullpenAutoLiveRunResponse/);
  assert.match(method, /logBullpenRunStartFallback/);
  assert.match(source, /bullpen_auto_live_run_start_fallback_triggered/);
  assert.doesNotMatch(method, /while\s*\(/);
});

test("dashboard retains timestamped balances and deduplicates portfolio reads", () => {
  const dashboardSource = read(
    "../app/console/dashboard/DashboardPageClient.tsx",
  );
  const actionablesSource = read(
    "../app/console/_components/FinalActionablesConsole.tsx",
  );

  assert.match(dashboardSource, /mergeBalances/);
  assert.match(dashboardSource, /inFlight.current.has\(source\)/);
  assert.match(actionablesSource, /DASHBOARD_FINAL_ACTIONABLES_CACHE_MAX_AGE_MS/);
  assert.match(actionablesSource, /final_actionables_fallback_triggered/);
  assert.match(actionablesSource, /final_actionables_refresh_deduplicated/);
});

test("changed fallback TypeScript modules parse", () => {
  for (const relativePath of [
    "../lib/urls.ts",
    "../services/api.ts",
    "../app/backend-api/[...path]/route.ts",
    "../app/api/runtime-fingerprint/route.ts",
    "../lib/generatedBuildInfo.ts",
    "../app/console/bullpen-ai/_components/bullpenAutoRunStatus.ts",
    "../app/console/dashboard/DashboardPageClient.tsx",
    "../app/console/_components/FinalActionablesConsole.tsx",
  ]) {
    transpileTypeScript(relativePath);
  }
});
