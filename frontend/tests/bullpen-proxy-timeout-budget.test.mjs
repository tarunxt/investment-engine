import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

function read(relativePath) {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

test("Bullpen Auto-Live reads outlive the backend's bounded history deadline", () => {
  const proxySource = read("../app/backend-api/[...path]/route.ts");
  const backendSource = read(
    "../../backend/app/domains/polymarket_auto_live/router.py",
  );

  assert.match(backendSource, /DASHBOARD_SUMMARY_TIMEOUT_SECONDS = 12\.0/);
  assert.match(backendSource, /HISTORY_TIMEOUT_SECONDS = 12\.0/);
  assert.match(backendSource, /CONSOLE_RUN_DETAIL_TIMEOUT_SECONDS = 12\.0/);

  assert.match(
    proxySource,
    /BULLPEN_HISTORY_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 12_500/,
  );
  assert.match(
    proxySource,
    /BULLPEN_HISTORY_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000/,
  );
  assert.match(
    proxySource,
    /BULLPEN_DASHBOARD_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 12_500/,
  );
  assert.match(
    proxySource,
    /BULLPEN_DASHBOARD_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000/,
  );
  assert.match(proxySource, /path === "polymarket\/auto-live\/status"/);
  assert.match(proxySource, /path === "polymarket\/auto-live\/summary\/dashboard"/);
  assert.match(proxySource, /path === "polymarket\/state"/);
  assert.match(
    proxySource,
    /SPORTS_RANKINGS_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000/,
  );
  assert.match(proxySource, /isBullpenHistoryRead\(method, path\)/);
  assert.match(proxySource, /path\.startsWith\("polymarket\/auto-live\/"\)/);
  assert.match(
    proxySource,
    /getProxyAttemptTimeoutMs\(request\.method, path\)/,
  );
  assert.match(proxySource, /getProxyTotalTimeoutMs\(request\.method, path\)/);
  assert.match(proxySource, /X-Backend-Proxy-Budget-Ms/);
  assert.match(
    proxySource,
    /The backend did not respond in time \(\$\{formatTimeoutBudget\(eventTrendsTimeoutMs \?\? totalTimeoutMs\)\}\)\. Please retry\./,
  );
  assert.match(proxySource, /DEFAULT_EVENT_TRENDS_PROXY_TIMEOUT_MS = 30_000/);
  assert.match(proxySource, /MAX_EVENT_TRENDS_PROXY_TIMEOUT_MS = 120_000/);
  assert.match(proxySource, /proxy_timeout_seconds/);
});

test("ordinary API reads retain the strict fast-failure budget", () => {
  const proxySource = read("../app/backend-api/[...path]/route.ts");

  assert.match(proxySource, /DEFAULT_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 1_200/);
  assert.match(proxySource, /DEFAULT_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 4_000/);
});

test("Bullpen 008 summary reads have an explicit long-running budget", () => {
  const proxySource = read("../app/backend-api/[...path]/route.ts");
  const pageSource = read(
    "../app/console/bullpen008/_components/Bullpen008PageClient.tsx",
  );
  const historySource = read(
    "../app/console/bullpen008/_components/Bullpen008RunHistoryScreen.tsx",
  );

  assert.match(
    proxySource,
    /BULLPEN008_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 10_000/,
  );
  assert.match(
    proxySource,
    /BULLPEN008_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 12_000/,
  );
  assert.match(proxySource, /path\.startsWith\("polymarket\/bullpen008\/"\)/);
  assert.match(pageSource, /timeoutMs: 15_000/);
  assert.match(historySource, /timeoutMs: 15_000/);
});

test("read circuit failures cannot suppress idempotent mutations", () => {
  const proxySource = read("../app/backend-api/[...path]/route.ts");

  assert.match(
    proxySource,
    /const mutationOriginCircuit = new ApiOriginCircuitBreaker\(\s*Number\.MAX_SAFE_INTEGER,\s*0,\s*\)/,
  );
  assert.match(
    proxySource,
    /SAFE_FALLBACK_METHODS\.has\(request\.method\)\s*\? originCircuit\s*: mutationOriginCircuit/,
  );
});

test("the updated backend proxy route parses as TypeScript", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  const result = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
    fileName: "route.ts",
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
});

test("database history routes use fixed circuit scopes distinct from wallet reads", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  assert.match(source, /path === "polymarket\/auto-live\/history"/);
  assert.match(source, /path === "polymarket\/auto-live\/history\/event-trends"/);
  assert.match(source, /circuitScope: readCircuitScope/);
});

test("Rebalance review and portfolio overview use separate bounded read circuits", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  const parsed = ts.createSourceFile("route.ts", source, ts.ScriptTarget.Latest, true);
  const fn = parsed.statements.find(node =>
    ts.isFunctionDeclaration(node) && node.name?.text === "getEquityReadCircuitScope");
  const archive = parsed.statements.find(node =>
    ts.isFunctionDeclaration(node) && node.name?.text === "isEquityArchiveReviewRead");
  assert.ok(fn);
  assert.ok(archive);
  const js = ts.transpileModule(archive.getText(parsed) + "\n" + fn.getText(parsed), {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const scope = new Function(`const SAFE_FALLBACK_METHODS = new Set(["GET", "HEAD"]); ${js}; return getEquityReadCircuitScope;`)();
  for (const market of ["india", "indmoney_us"]) {
    const base = `runs/scorecards/${market}`;
    assert.equal(scope("GET", base + "/attempts/123/rebalance-shadow"), "runs/scorecards/rebalance-review");
    assert.equal(scope("GET", base + "/attempts/678/rebalance-observation"), "runs/scorecards/rebalance-review");
    assert.equal(scope("POST", base + "/attempts/678/rebalance-observation"), undefined);
    assert.equal(scope("GET", base + "/workflows/456/technical-coverage"), "runs/scorecards/read");
  }
  assert.equal(scope("GET", "indmoney-us/portfolio"), "indmoney-us/portfolio-overview");
  assert.equal(scope("GET", "indmoney-us/portfolio/123"), undefined);
  assert.match(source, /\?\? getEquityReadCircuitScope\(request\.method, path\)\s*\?\? getCapturedPortfolioAnalysisReadScope/);
});

test("only scorecard evidence recovery receives the longer BFF and edge deadline", () => {
  const route = read("../app/backend-api/[...path]/route.ts");
  const parsed = ts.createSourceFile("route.ts", route, ts.ScriptTarget.Latest, true);
  const fn = parsed.statements.find(node =>
    ts.isFunctionDeclaration(node) && node.name?.text === "isScorecardEvidenceRecovery");
  assert.ok(fn);
  const js = ts.transpileModule(fn.getText(parsed), {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const isRecovery = new Function(`${js}; return isScorecardEvidenceRecovery;`)();
  for (const market of ["india", "indmoney_us"]) {
    const path = `runs/scorecards/${market}/attempts/52/recover`;
    assert.equal(isRecovery("POST", path), true);
    assert.equal(isRecovery("GET", path), false);
    assert.equal(isRecovery("POST", path.replace("recover", "rebalance-observation")), false);
  }
  assert.match(route, /REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS = 185_000/);
  for (const file of ["frontend-site.conf", "api-site.conf", "investor.conf"]) {
    const nginx = read("../../deploy/no-docker/nginx/" + file);
    assert.match(nginx, /attempts\/\[0-9\]\+\/recover\$ \{[^}]*proxy_read_timeout 195s;/);
  }
});

test("public health reads have isolated circuits for deployment probes", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  assert.match(
    source,
    /SAFE_FALLBACK_METHODS\.has\(request\.method\) && PUBLIC_BACKEND_PATHS\.has\(path\)/,
  );
  assert.match(source, /\? path\s*:\s*SAFE_FALLBACK_METHODS/);
});

test("clustering progress uses a bounded dedicated circuit across scan IDs", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  const parsed = ts.createSourceFile("route.ts", source, ts.ScriptTarget.Latest, true);
  const fn = parsed.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "isClusteringProgressRead");
  assert.ok(fn);
  const js = ts.transpileModule(fn.getText(parsed), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
  const classify = new Function(`const SAFE_FALLBACK_METHODS = new Set(["GET", "HEAD"]); ${js}; return isClusteringProgressRead;`)();
  assert.equal(classify("GET", "polymarket/auto-live/clustering/scan-a/progress"), true);
  assert.equal(classify("HEAD", "polymarket/auto-live/clustering/scan-b/progress"), true);
  assert.equal(classify("POST", "polymarket/auto-live/clustering/scan-a/progress"), false);
  assert.equal(classify("GET", "polymarket/auto-live/state"), false);
  assert.match(source, /isClusteringProgressRead\(request.method, path\)\s*\? "polymarket\/auto-live\/clustering\/progress"/);
});

test("only saved Pairwise validation reads get the longer proxy budget", () => {
  const source = read("../app/backend-api/[...path]/route.ts");
  const parsed = ts.createSourceFile("route.ts", source, ts.ScriptTarget.Latest, true);
  const names = ["isPairwiseValidationRead", "isScorecardEvidenceRecovery", "isEquityArchiveReviewRead", "indmoneyPricingTimeoutMs", "getProxyAttemptTimeoutMs", "getProxyTotalTimeoutMs"];
  const functions = names.map(name => {
    const declaration = parsed.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === name);
    assert.ok(declaration);
    return declaration.getText(parsed);
  }).join("\n");
  const proxyBudget = Number(source.match(/PAIRWISE_VALIDATION_PROXY_TIMEOUT_MS = ([0-9_]+)/)?.[1].replaceAll("_", ""));
  const recoveryBudget = Number(source.match(/REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS = ([0-9_]+)/)?.[1].replaceAll("_", ""));
  const listingBudget = Number(source.match(/INDMONEY_LISTINGS_PROXY_TIMEOUT_MS = ([0-9_]+)/)?.[1].replaceAll("_", ""));
  const quotesBudget = Number(source.match(/INDMONEY_QUOTES_PROXY_TIMEOUT_MS = ([0-9_]+)/)?.[1].replaceAll("_", ""));
  const js = ts.transpileModule(functions, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
  const bootstrapSource = read("../lib/apiErrors.ts");
  const bootstrapJs = ts.transpileModule(bootstrapSource, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const bootstrapExports = {};
  new Function("exports", bootstrapJs)(bootstrapExports);
  const budgets = new Function("dashboardBootstrapReadBudget", `const SAFE_FALLBACK_METHODS = new Set(["GET", "HEAD"]);
    const PAIRWISE_VALIDATION_PROXY_TIMEOUT_MS = ${proxyBudget};
    const EQUITY_ARCHIVE_REVIEW_ATTEMPT_TIMEOUT_MS = 45000;
    const EQUITY_ARCHIVE_REVIEW_TOTAL_TIMEOUT_MS = 50000;
    const REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS = ${recoveryBudget};
    const INDMONEY_LISTINGS_PROXY_TIMEOUT_MS = ${listingBudget};
    const INDMONEY_QUOTES_PROXY_TIMEOUT_MS = ${quotesBudget};
    ${js}; return [getProxyAttemptTimeoutMs, getProxyTotalTimeoutMs];`)(bootstrapExports.dashboardBootstrapReadBudget);

  const [attempt, total] = budgets;
  for (const [path, limit] of [["indmoney-us/prices/listings", 22_000], ["indmoney-us/prices/display", 37_000]]) {
    assert.equal(attempt("GET", path), limit);
    assert.equal(total("GET", path), limit + 2_000);
  }

  for (const budget of budgets) {
    for (const market of ["india", "indmoney_us"]) {
      for (const route of ["pairwise-rollout", "pairwise-ranking-validation"]) {
        const path = `runs/scorecards/${market}/${route}`;
        assert.equal(budget("GET", path), 45_000);
        assert.equal(budget("HEAD", path), 45_000);
        assert.equal(budget("POST", path), 60_000);
      }
      assert.equal(budget("GET", `runs/scorecards/${market}/pairwise-metrics`), 20_000);
      assert.equal(budget("GET", `runs/scorecards/${market}/pairwise-rollout/other`), 20_000);
      assert.equal(budget("POST", `runs/scorecards/${market}/attempts/23/recover`), 185_000);
    }
  }
  const api = read("../lib/independentScorecards.ts");
  const clientBudget = Number(api.match(/PAIRWISE_VALIDATION_READ_OPTIONS = \{ timeoutMs: ([0-9_]+)/)?.[1].replaceAll("_", ""));
  assert.ok(clientBudget > proxyBudget);
  assert.match(api, /pairwise-rollout",PAIRWISE_VALIDATION_READ_OPTIONS/);
  assert.match(api, /pairwise-ranking-validation",PAIRWISE_VALIDATION_READ_OPTIONS/);
});
