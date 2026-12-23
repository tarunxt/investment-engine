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
function loadBackendProxy(upstreamResponse, rotateBackendTokens = async () => { throw new Error("Unexpected refresh"); }) {
  const transport = { exports: {} };
  new Function("exports", "module", transpileTypeScript("../lib/boundedApiTransport.ts", ts.ModuleKind.CommonJS))(transport.exports, transport);
  const loaded = { exports: {} };
  const calls = [];
  const apiErrors = { exports: {} };
  new Function("exports", "module", transpileTypeScript("../lib/apiErrors.ts", ts.ModuleKind.CommonJS))(apiErrors.exports, apiErrors);
  const imports = {
    "next/server": { NextRequest, NextResponse },
    "@/lib/apiErrors": apiErrors.exports,
    "@/lib/boundedApiTransport": transport.exports,
    "@/app/api/bullpen-ai/_lib/serverBackendSession": {
      createBackendSessionContext: async () => ({ accessToken: "synthetic" }),
      rotateBackendTokens,
    },
    "@/app/api/bullpen-ai/_lib/backendBullpenRuntime": { BackendRuntimeHttpError: class extends Error {} },
  };
  new Function("exports", "module", "require", "fetch", "process", transpileTypeScript("../app/backend-api/[...path]/route.ts", ts.ModuleKind.CommonJS))(
    loaded.exports, loaded, (name) => {
      assert.ok(imports[name], `Unexpected import: ${name}`);
      return imports[name];
    }, async (url, options) => {
      calls.push({ url, options });
      return upstreamResponse(url, options);
    }, { env: { BACKEND_API_URL: "http://backend.invalid" } },
  );
  return { handlers: loaded.exports, calls };
}

test("Kite session expiry reaches the dashboard without renewing the Cred-X session", async () => {
  const { handlers, calls } = loadBackendProxy(() => Response.json(
    { detail: "Zerodha session expired. Please login again." },
    { status: 401, headers: { "X-CredX-Error": "ZERODHA_SESSION_EXPIRED" } },
  ));
  const path = ["zerodha", "portfolio", "sync"];
  const request = new NextRequest("https://credx.invalid/backend-api/zerodha/portfolio/sync", { method: "POST" });
  const result = await handlers.POST(request, { params: Promise.resolve({ path }) });

  assert.equal(result.status, 401);
  assert.equal(result.headers.get("X-CredX-Error"), "ZERODHA_SESSION_EXPIRED");
  assert.equal((await result.json()).detail, "Zerodha session expired. Please login again.");
  assert.equal(calls.length, 1);
});

test("Kite sync still renews an expired Cred-X session before returning the broker's 401", async () => {
  let renewals = 0;
  const { handlers, calls } = loadBackendProxy((_url, { headers }) => {
    if (headers.get("Authorization") !== "Bearer renewed") {
      return Response.json({ detail: "Not authenticated" }, { status: 401 });
    }
    return Response.json(
      { detail: "Zerodha session expired. Please login again." },
      { status: 401, headers: { "X-CredX-Error": "ZERODHA_SESSION_EXPIRED" } },
    );
  }, async (session) => {
    session.accessToken = "renewed";
    renewals += 1;
  });
  const path = ["zerodha", "portfolio", "sync"];
  const request = new NextRequest("https://credx.invalid/backend-api/zerodha/portfolio/sync", { method: "POST" });
  const result = await handlers.POST(request, { params: Promise.resolve({ path }) });

  assert.equal(result.status, 401);
  assert.equal(result.headers.get("X-CredX-Error"), "ZERODHA_SESSION_EXPIRED");
  assert.equal(renewals, 1);
  assert.equal(calls.length, 2);
});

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
  }, async (url, options) => {
    const target = new URL(`https://credx.invalid${url}`);
    return proxy.handlers[options.method](new NextRequest(target, options), { params: Promise.resolve({ path: target.pathname.replace("/backend-api/", "").split("/") }) });
  });
  let posted;
  const observer = loadModule("../lib/rebalanceWorkflowEvents.ts", {
    "@/services/api": { ...api, apiService: { post: (...args) => (posted = api.apiService.post(...args)) } },
    "@/lib/urls": { URLs: urls },
    "@/lib/workflowOwnerLifetime": { isCurrentWorkflowOwner: (owner) => owner === "current" },
  });
  return { ...api, warnings, calls: proxy.calls, observe(market, owner = "current") { observer.recordWorkflowObservation(owner, market, 42, { kind: "basket", stage: "basket", status: "ready", listings: 35 }); return posted; } };
}

function receiptFor(url, options, overrides = {}) {
  const target = new URL(url);
  assert.equal(target.searchParams.get("receipt"), "true");
  const body = JSON.parse(typeof options.body === "string" ? options.body : new TextDecoder().decode(options.body));
  const [, , , portfolio, sequence] = target.pathname.split("/");
  return Response.json({ saved: true, observation_id: body.observation_id, portfolio, sequence: Number(sequence), ...overrides });
}

for (const market of ["india", "indmoney_us"]) {
  test(`browser observation validates its exact saved receipt in ${market}`, async () => {
    const fixture = loadObservationClient(receiptFor);
    const receipt = await fixture.observe(market);
    assert.equal(receipt.saved, true);
    assert.equal(receipt.portfolio, market);
    assert.equal(receipt.sequence, 42);
    assert.match(receipt.observation_id, /^[a-f0-9-]{36}$/);
    assert.equal(fixture.calls.length, 1);
    assert.deepEqual(fixture.warnings, []);
  });
}

test("observation warns with bounded failure categories on failed or invalid receipts without replay", async () => {
  const scenarios = [
    [() => new Response('{"detail":"invalid"}', { status: 422 }), "http_422"],
    [() => new Response('{"code":"RECOVERY_CONTAINMENT"}', { status: 503 }), "http_503"],
    [() => new Response('{"ok":true}', { status: 200 }), "invalid_receipt"],
    [() => new Response('not JSON', { status: 200 }), "invalid_receipt"],
    [() => new Response(null, { status: 204 }), "invalid_receipt"],
    [(url, options) => receiptFor(url, options, { observation_id: "other" }), "invalid_receipt"],
    [(url, options) => receiptFor(url, options, { portfolio: "indmoney_us" }), "invalid_receipt"],
    [(url, options) => receiptFor(url, options, { sequence: 43 }), "invalid_receipt"],
    [(url, options) => receiptFor(url, options, { saved: false }), "invalid_receipt"],
  ];
  for (const [respond, reason] of scenarios) {
    const fixture = loadObservationClient(respond);
    await assert.rejects(fixture.observe("india"));
    assert.equal(fixture.calls.length, 1);
    assert.deepEqual(fixture.warnings, [["Workflow observation was not confirmed", "india", 42, "basket", reason]]);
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

test("open read circuits return a retryable recovery response rather than a false 504 or replayed mutation", async () => {
  const { handlers, calls } = loadBackendProxy(() => new Response('{"message":"overloaded"}', { status: 503 }));
  const path = ["runs", "synthetic"];
  const request = (method) => new NextRequest(`https://credx.invalid/backend-api/${path.join("/")}`, { method });
  const options = { params: Promise.resolve({ path }) };
  for (let attempt = 0; attempt < 2; attempt++) {
    const result = await handlers.GET(request("GET"), options);
    assert.equal(result.status, 503);
    assert.equal((await result.json()).message, "overloaded");
  }
  const previous = calls.length;
  const result = await handlers.GET(request("GET"), options);
  assert.equal(result.status, 503);
  assert.equal((await result.json()).code, "BACKEND_RECONNECTING");
  assert.equal(result.headers.get("x-credx-error"), "BACKEND_RECONNECTING");
  assert.ok(Number(result.headers.get("retry-after")) > 1);
  assert.equal(calls.length, previous);
  const mutation = await handlers.POST(request("POST"), options);
  assert.equal(mutation.status, 503);
  assert.equal(calls.length, previous + 1);
});
