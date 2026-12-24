import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

function loadModule(path, imports = {}, suffix = "") {
  const source = readFileSync(new URL(path, import.meta.url), "utf8") + suffix;
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  new Function("exports", "module", "require", output)(
    loaded.exports, loaded, (name) => imports[name] ?? {},
  );
  return loaded.exports;
}

function loadProxyBudgets() {
  return loadModule("../app/backend-api/[...path]/route.ts", {
    "@/lib/boundedApiTransport": { ApiOriginCircuitBreaker: class {} },
    "@/lib/apiErrors": loadModule("../lib/apiErrors.ts"),
  }, "\nexport { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs, getCapturedPortfolioAnalysisReadScope, getResearchHistoryReadScope, getEquityReadCircuitScope };\n");
}

test("historical strategy and anti-churning reads have distinct bounded circuits in each market", () => {
  const proxy = loadProxyBudgets();
  const scopes = new Set();
  for (const market of ["india", "indmoney_us"]) {
    for (const route of ["strategy-performance", "anti-churning/review"]) {
      const path = `runs/scorecards/${market}/${route}`;
      assert.equal(proxy.getProxyAttemptTimeoutMs("GET", path), 45_000);
      assert.equal(proxy.getProxyTotalTimeoutMs("GET", path), 50_000);
      assert.equal(proxy.getProxyTotalTimeoutMs("POST", path), 60_000);
      scopes.add(proxy.getEquityReadCircuitScope("GET", path));
    }
    const routine = `runs/scorecards/${market}/latest`;
    assert.equal(proxy.getProxyTotalTimeoutMs("GET", routine), 20_000);
    assert.ok(!scopes.has(proxy.getEquityReadCircuitScope("GET", routine)));
  }
  assert.equal(scopes.size, 4);
});

function loadApiService() {
  const providerUrls = (provider) => ({
    eventsLatest: () => `/backend-api/${provider}/events/latest`,
    eventsHistory: () => `/backend-api/${provider}/events/history`,
    eventJob: (id) => `/backend-api/${provider}/events/${id}`,
    threatsLatest: () => `/backend-api/${provider}/threats/latest`,
    threatsHistory: () => `/backend-api/${provider}/threats/history`,
    threatJob: (id) => `/backend-api/${provider}/threats/${id}`,
  });
  return loadModule("../services/api.ts", {
    "@/lib/urls": {
      URLs: {
        zerodha: { ...providerUrls("zerodha"), portfolio: () => "/backend-api/zerodha/portfolio", orders: () => "/backend-api/zerodha/orders" },
        indmoneyUs: { ...providerUrls("indmoney-us"), portfolioSnapshot: (id) => `/backend-api/indmoney-us/portfolio/${id}` },
        runs: {
          create: () => "/backend-api/runs",
          get: (id) => `/backend-api/runs/${id}`,
          autoRebalanceHistoryDetail: (market, sequence) => `/backend-api/runs/auto-rebalance-history/${market}/${sequence}`,
        },
        providers: { list: () => "/backend-api/providers" },
      },
    },
    "@/lib/apiReadCircuitBreaker": loadModule("../lib/apiReadCircuitBreaker.ts"),
    "@/lib/privateRequestDeduplicator": loadModule("../lib/privateRequestDeduplicator.ts"),
  }).apiService;
}

test("captured event and threat reads use coherent browser and proxy budgets", async () => {
  const api = loadApiService();
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs } = loadProxyBudgets();
  const calls = [];
  api.get = async (url, options) => { calls.push({ url, options }); return {}; };
  for (const provider of ["zerodha", "indmoneyUs"]) {
    for (const kind of ["Events", "Threats"]) {
      await api[`${provider}${kind}Latest`]();
      await api[`${provider}${kind}History`]({ limit: 50 });
      await api[`${provider}${kind === "Events" ? "Event" : "Threat"}Job`](42);
    }
  }
  assert.equal(calls.length, 12);
  for (const { url, options } of calls) {
    const path = url.replace("/backend-api/", "").split("?")[0];
    const attempt = getProxyAttemptTimeoutMs("GET", path);
    const total = getProxyTotalTimeoutMs("GET", path);
    assert.equal(options?.timeoutMs, 20_000, `${path} browser deadline`);
    assert.equal(attempt, 16_000, `${path} proxy attempt deadline`);
    assert.equal(total, 18_000, `${path} proxy total deadline`);
    assert.ok(attempt < total && total < options.timeoutMs);
    assert.equal(getProxyTotalTimeoutMs("HEAD", path), total);
  }
});

test("current workflow detail, score verification and pinned US snapshots share coherent read budgets", async () => {
  const api = loadApiService();
  const proxy = loadProxyBudgets();
  const calls = [];
  api.get = async (url, options) => { calls.push({ url, options }); return { holdings: [] }; };
  await api.getAutoRebalanceHistoryDetail("india", 7);
  await api.getScoreVerification("indmoney_us", 8);
  await api.indmoneyUsPortfolioSnapshot(21);
  assert.equal(calls.length, 3);
  for (const { url, options } of calls) {
    const path = url.replace("/backend-api/", "");
    assert.equal(options.timeoutMs, 20_000);
    assert.equal(proxy.getProxyAttemptTimeoutMs("GET", path), 16_000);
    assert.equal(proxy.getProxyTotalTimeoutMs("GET", path), 18_000);
    assert.equal(proxy.getResearchHistoryReadScope("POST", path), undefined);
  }
});

test("Zerodha broker routes have their own bounded read and sync budgets", () => {
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs } = loadProxyBudgets();
  for (const [method, path] of [
    ["GET", "zerodha/status"], ["HEAD", "zerodha/status"],
    ["GET", "zerodha/login-url"], ["GET", "zerodha/portfolio"],
    ["GET", "zerodha/orders"],
    ["POST", "zerodha/callback"], ["POST", "zerodha/portfolio/sync"],
  ]) {
    assert.equal(getProxyAttemptTimeoutMs(method, path), 16_000, path);
    assert.equal(getProxyTotalTimeoutMs(method, path), 18_000, path);
  }
  assert.equal(getProxyAttemptTimeoutMs("GET", "zerodha/portfolio/quotes"), 20_000);
  assert.equal(getProxyTotalTimeoutMs("GET", "zerodha/portfolio/quotes"), 22_000);
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    assert.equal(getProxyAttemptTimeoutMs(method, "zerodha/orders"), 8_000);
    assert.equal(getProxyTotalTimeoutMs(method, "zerodha/orders"), 8_000);
  }
});

test("Zerodha quotes and order books have a browser deadline beyond the BFF deadline", async () => {
  const api = loadApiService();
  const calls = [];
  api.get = async (url, options) => { calls.push({ url, options }); return {}; };
  await api.zerodhaDisplayQuotes(["NSE:ABC"]);
  await api.zerodhaOrders();
  await api.zerodhaBasketReconciliation("cx000000000000000000");
  assert.deepEqual(calls.map(({ url }) => url), [
    "/backend-api/zerodha/portfolio/quotes?instruments=NSE%3AABC", "/backend-api/zerodha/orders",
    "/backend-api/zerodha/orders?basket_attempt=cx000000000000000000",
  ]);
  for (const [index, { options }] of calls.entries()) {
    assert.equal(options.timeoutMs, index === 0 ? 24_000 : 20_000);
    assert.equal(options.cache, "no-store");
  }
});

test("captured-read budgets do not expand unrelated reads or mutations", () => {
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs } = loadProxyBudgets();
  for (const path of [
    "zerodha/portfolio/2026-10-07", "jobs/42",
    "zerodha/events/run", "zerodha/events/42/extra", "other/events/latest",
    "indmoney-us/threats/not-an-id",
  ]) {
    assert.equal(getProxyAttemptTimeoutMs("GET", path), 1_200, path);
    assert.equal(getProxyTotalTimeoutMs("GET", path), 4_000, path);
  }
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    assert.equal(getProxyAttemptTimeoutMs(method, "zerodha/events/latest"), 8_000);
    assert.equal(getProxyTotalTimeoutMs(method, "indmoney-us/threats/history"), 8_000);
  }
});

test("captured reads use bounded circuit scopes separate from generic broker reads", () => {
  const { getCapturedPortfolioAnalysisReadScope } = loadProxyBudgets();
  const scopes = new Set();
  for (const provider of ["zerodha", "indmoney-us"]) {
    for (const kind of ["events", "threats"]) {
      for (const item of ["latest", "history", "1", "9999"]) {
        const path = `${provider}/${kind}/${item}`;
        const scope = getCapturedPortfolioAnalysisReadScope("GET", path);
        assert.equal(scope, `${provider}/${kind}`);
        assert.equal(getCapturedPortfolioAnalysisReadScope("HEAD", path), scope);
        assert.equal(getCapturedPortfolioAnalysisReadScope("POST", path), undefined);
        scopes.add(scope);
      }
    }
  }
  assert.equal(scopes.size, 4);
  assert.equal(getCapturedPortfolioAnalysisReadScope("GET", "zerodha/portfolio"), undefined);
});


test("stored run details and provider estimates have coherent isolated read deadlines", async () => {
  const api = loadApiService();
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs, getResearchHistoryReadScope } = loadProxyBudgets();
  const calls = [];
  const controller = new AbortController();
  api.get = async (url, options) => { calls.push({ url, options }); return {}; };
  await api.getRun(12, { signal: controller.signal });
  await api.getProviders({ signal: controller.signal, prompt: "example" });
  for (const { url, options } of calls) {
    const path = url.replace("/backend-api/", "").split("?")[0];
    assert.equal(options.signal, controller.signal);
    assert.equal(options.timeoutMs, 20_000);
    assert.equal(getProxyAttemptTimeoutMs("GET", path), 16_000);
    assert.equal(getProxyTotalTimeoutMs("GET", path), 18_000);
    assert.equal(getProxyTotalTimeoutMs("HEAD", path), 18_000);
  }
  assert.equal(getResearchHistoryReadScope("GET", "runs/12"), "runs/detail");
  assert.equal(getResearchHistoryReadScope("GET", "runs/999999"), "runs/detail");
  assert.equal(getResearchHistoryReadScope("GET", "providers"), "providers");
  for (const path of ["runs/12/cancel", "providers/extra"]) {
    assert.equal(getResearchHistoryReadScope("GET", path), undefined);
    assert.equal(getProxyTotalTimeoutMs("GET", path), 4_000);
  }
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    for (const path of ["runs/12", "providers"]) {
      assert.equal(getResearchHistoryReadScope(method, path), undefined);
      assert.equal(getProxyTotalTimeoutMs(method, path), 8_000);
    }
  }
});

test('run history lists use an isolated bounded DB-read budget, not the generic four-second cutoff', () => {
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs, getResearchHistoryReadScope } = loadProxyBudgets();
  for (const path of ['runs', 'runs/auto-rebalance-history']) {
    for (const method of ['GET', 'HEAD']) {
      assert.equal(getProxyAttemptTimeoutMs(method, path), 16_000);
      assert.equal(getProxyTotalTimeoutMs(method, path), 18_000);
      assert.equal(getResearchHistoryReadScope(method, path), 'runs/history');
    }
    for (const method of ['POST', 'PATCH', 'DELETE']) {
      assert.equal(getProxyTotalTimeoutMs(method, path), 8_000);
      assert.equal(getResearchHistoryReadScope(method, path), undefined);
    }
  }
  assert.equal(getProxyTotalTimeoutMs('GET', 'jobs'), 4_000);
});

test('workflow score history reads have isolated budgets and a slow chart can load or retry', async () => {
  const { executeBoundedApiRequest, ApiOriginCircuitBreaker, ApiTransportDeadlineError } = loadModule('../lib/boundedApiTransport.ts');
  const budgets = loadProxyBudgets();
  const api = loadApiService();
  const controller = new AbortController();
  const listing = { symbol: 'HAL', exchange: 'BSE', as_of: '2026-12-09T15:11:09Z' };
  const reads = [
    { endpoint: 'score-history', scope: 'basket-score-history', method: 'getBasketScoreHistory',
      query: { market: 'india', symbols: ['HAL'], days: 5, basis: 'workflow_final' } },
    { endpoint: 'workflow-score-chart', scope: 'workflow-score-chart', method: 'getWorkflowScoreChart',
      query: { ...listing, period: '3m', peers: 'NSE:HAL' } },
    { endpoint: 'older-workflow-scores', scope: 'older-workflow-scores', method: 'getOlderWorkflowScores',
      query: { ...listing, before: '2026-12-04T15:11:09Z' } },
  ];
  for (const { endpoint, scope, method, query } of reads) {
    const path = `runs/final-actionables/${endpoint}`;
    for (const verb of ['GET', 'HEAD']) {
      assert.equal(budgets.getProxyAttemptTimeoutMs(verb, path), 16_000);
      assert.equal(budgets.getProxyTotalTimeoutMs(verb, path), 18_000);
      assert.equal(budgets.getResearchHistoryReadScope(verb, path), `runs/${scope}`);
    }
    assert.equal(budgets.getResearchHistoryReadScope('POST', path), undefined);
    assert.equal(budgets.getProxyTotalTimeoutMs('GET', `${path}/other`), 4_000);
    api.get = async (url, options) => {
      const request = new URL(url, 'http://history.test');
      assert.equal(request.pathname, `/backend-api/${path}`);
      for (const [key, value] of Object.entries(query)) assert.equal(request.searchParams.get(key), String(value));
      assert.equal(options.timeoutMs, 20_000);
      assert.equal(options.signal, controller.signal);
    };
    await api[method](query, controller.signal);
  }

  const path = 'runs/final-actionables/workflow-score-chart';
  let now = 0; let id = 0; const timers = new Map();
  const clock = { now: () => now, setTimeout: (callback, delay) => { timers.set(++id, { callback, due: now + delay }); return id; }, clearTimeout: key => timers.delete(key) };
  const advance = async ms => { now += ms; for (const [key, value] of [...timers]) if (value.due <= now) { timers.delete(key); value.callback(); } for (let i = 0; i < 10; i++) await Promise.resolve(); };
  const response = { status: 200, headers: new Headers(), body: new TextEncoder().encode('{"items":[]}').buffer };
  const base = { method: 'GET', candidates: [{ baseUrl: 'http://history.test', stage: 'primary', circuitScope: budgets.getResearchHistoryReadScope('GET', path) }],
    circuit: new ApiOriginCircuitBreaker(2, 1000), clock,
    totalBudgetMs: budgets.getProxyTotalTimeoutMs('GET', path), primaryAttemptBudgetMs: budgets.getProxyAttemptTimeoutMs('GET', path) };
  const slow = executeBoundedApiRequest({ ...base, fetchCandidate: () => new Promise(resolve => clock.setTimeout(() => resolve(response), 5000)) });
  await advance(5000); assert.equal((await slow).response.status, 200);
  const stalled = executeBoundedApiRequest({ ...base, fetchCandidate: (_, signal) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))) });
  const rejected = assert.rejects(stalled, ApiTransportDeadlineError);
  await advance(18000); await rejected;
  const retry = await executeBoundedApiRequest({ ...base, fetchCandidate: async () => response });
  assert.equal(retry.response.status, 200);
});

test("observed dashboard bootstrap routes have isolated longer read deadlines but unchanged mutation deadlines", () => {
  const { getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs } = loadProxyBudgets();
  for (const path of ["zerodha/connection", "indmoney-us/portfolio", "dashboard/preferences", "auth/profile", "swing-playbooks"]) {
    assert.equal(getProxyAttemptTimeoutMs("GET", path), 7_000);
    assert.equal(getProxyTotalTimeoutMs("GET", path), 12_000);
    assert.equal(getProxyTotalTimeoutMs("POST", path), 8_000);
  }
});


test("exit coverage and archive-only shadow use exact coherent deadlines, not global timeout increases", () => {
  const proxy = loadProxyBudgets();
  const { dashboardBootstrapReadBudget } = loadModule("../lib/apiErrors.ts");
  const scopes = new Set();
  for (const market of ["india", "us"]) {
    const route = "portfolio-exit-scans/" + market;
    for (const method of ["GET", "HEAD"]) {
      const budget = dashboardBootstrapReadBudget(method, "/backend-api/" + route);
      assert.equal(budget.attemptMs, 16_000);
      assert.equal(budget.proxyMs, 18_000);
      assert.equal(budget.browserMs, 20_000);
      assert.equal(proxy.getProxyAttemptTimeoutMs(method, route), budget.attemptMs);
      assert.equal(proxy.getProxyTotalTimeoutMs(method, route), budget.proxyMs);
      scopes.add(budget.circuitScope);
    }
    assert.equal(proxy.getProxyAttemptTimeoutMs("POST", route + "/shadow"), 16_000);
    assert.equal(proxy.getProxyTotalTimeoutMs("POST", route + "/shadow"), 18_000);
    assert.equal(proxy.getProxyTotalTimeoutMs("POST", route), 8_000);
    assert.equal(proxy.getProxyTotalTimeoutMs("GET", route + "/shadow"), 4_000);
    assert.equal(proxy.getProxyTotalTimeoutMs("POST", route + "/shadow/extra"), 8_000);
    assert.equal(dashboardBootstrapReadBudget("POST", "/" + route), undefined);
  }
  assert.equal(scopes.size, 2);
  assert.equal(proxy.getProxyTotalTimeoutMs("GET", "portfolio-exit-scans/other"), 4_000);
  assert.equal(proxy.getProxyTotalTimeoutMs("POST", "portfolio-exit-scans/other/shadow"), 8_000);
});
