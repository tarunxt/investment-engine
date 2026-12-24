import { NextRequest, NextResponse } from "next/server";
import { dashboardBootstrapReadBudget, SESSION_REFRESH_CONFLICT } from "@/lib/apiErrors";

import {
  ApiOriginCircuitBreaker,
  ApiTransportCircuitOpenError,
  ApiTransportDeadlineError,
  executeBoundedApiRequest,
  type BufferedTransportResponse,
} from "@/lib/boundedApiTransport";
import {
  createBackendSessionContext,
  rotateBackendTokens,
} from "@/app/api/bullpen-ai/_lib/serverBackendSession";
import { BackendRuntimeHttpError } from "@/app/api/bullpen-ai/_lib/backendBullpenRuntime";

const LOCAL_SERVER_API_BASE_URL = "http://127.0.0.1:8000";
const DOCKER_SERVER_API_BASE_URL = "http://backend:8000";
const LOCAL_HOSTNAMES = new Set(["localhost", "127.0.0.1", "0.0.0.0"]);
const PLACEHOLDER_HOST_SNIPPETS = ["yourdomain.com", "example.com"];
const FORWARDED_HEADER_BLOCKLIST = new Set([
  "accept-encoding",
  "content-length",
  "cookie",
  "host",
  "authorization",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-port",
  "x-forwarded-proto",
]);
const RESPONSE_HEADER_BLOCKLIST = new Set(["content-encoding", "content-length"]);
const ZERODHA_SESSION_EXPIRED = "ZERODHA_SESSION_EXPIRED";
// Account-scoped broker reads can wait on the database and the quote providers.
const ZERODHA_SYNC_PROXY_ATTEMPT_TIMEOUT_MS = 16_000;
const ZERODHA_SYNC_PROXY_TOTAL_TIMEOUT_MS = 18_000;
const ZERODHA_QUOTES_PROXY_ATTEMPT_TIMEOUT_MS = 20_000;
const ZERODHA_QUOTES_PROXY_TOTAL_TIMEOUT_MS = 22_000;
const INDMONEY_LISTINGS_PROXY_TIMEOUT_MS = 22_000;
const INDMONEY_QUOTES_PROXY_TIMEOUT_MS = 37_000;
const DEFAULT_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 1_200;
const DEFAULT_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 4_000;
// These reports replay saved comparisons and forward outcomes across a bounded history.
const PAIRWISE_VALIDATION_PROXY_TIMEOUT_MS = 45_000;
// Browser review requests already allow 60s. These two archive-backed reads
// need their own bounded deadline and circuit rather than the fast scorecard
// polling path; mutations retain their original budget and single transport.
const EQUITY_ARCHIVE_REVIEW_ATTEMPT_TIMEOUT_MS = 45_000;
const EQUITY_ARCHIVE_REVIEW_TOTAL_TIMEOUT_MS = 50_000;
// Captured portfolio reports can wait for a DB connection and parse stored
// model output. Keep these read-only routes inside the browser's 20s budget.
const CAPTURED_ANALYSIS_PROXY_ATTEMPT_TIMEOUT_MS = 16_000;
const CAPTURED_ANALYSIS_PROXY_TOTAL_TIMEOUT_MS = 18_000;
const DEFAULT_BULLPEN_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 4_200;
const DEFAULT_BULLPEN_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 4_750;
const MAX_BULLPEN_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 4_500;
const MAX_BULLPEN_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 4_900;
// History reads have a twelve-second backend deadline because the bounded
// twenty-scan projection can briefly wait behind a persistence transaction.
// Keep only these two BFF routes outside that deadline; fast dashboard polling
// retains its existing strict budget.
const BULLPEN_HISTORY_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 12_500;
const BULLPEN_HISTORY_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000;
const BULLPEN_DASHBOARD_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 12_500;
const BULLPEN_DASHBOARD_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000;
const DEFAULT_EVENT_TRENDS_PROXY_TIMEOUT_MS = 30_000;
const MIN_EVENT_TRENDS_PROXY_TIMEOUT_MS = 5_000;
const MAX_EVENT_TRENDS_PROXY_TIMEOUT_MS = 120_000;
const EVENT_TRENDS_PROXY_TRANSPORT_GRACE_MS = 2_000;
const BULLPEN_STAGE_ONE_EXCEL_TIMEOUT_MS = 600_000;
const BULLPEN008_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 10_000;
const BULLPEN008_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 12_000;
const SPORTS_EVENT_COMPARISONS_PROXY_TIMEOUT_MS = 18_000;
const SPORTS_RANKINGS_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS = 12_500;
const SPORTS_RANKINGS_BACKEND_PROXY_TOTAL_TIMEOUT_MS = 14_000;
const ZERODHA_PROTECTED_ORDER_TIMEOUT_MS = 180_000;
const REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS = 185_000;
const DEFAULT_BACKEND_PROXY_MUTATION_TIMEOUT_MS = 8_000;
const EVENT_TRENDS_SCAN_COUNT_MUTATION_TIMEOUT_MS = 20_000;
const SAFE_FALLBACK_METHODS = new Set(["GET", "HEAD"]);
const PUBLIC_BACKEND_PATHS = new Set([
  "auth/google/config",
  "auth/register",
  "auth/forgot-password",
  "auth/reset-password",
  "auth/verify-email",
  "health/live",
  "health/ready",
]);
// A fast connection refusal / gateway 502 during backend restart is unlike
// provider throttling or a true deadline. Probe the former sooner, keeping
// the normal long cooldown for all other failure classes.
const GATEWAY_RECOVERY_WAIT_MS = 2_000;
const originCircuit = new ApiOriginCircuitBreaker(2, 30_000, GATEWAY_RECOVERY_WAIT_MS);
// Read fallbacks share a circuit so a dead primary does not consume every
// dashboard poll budget. Mutations are single-target and carry server-side
// idempotency keys; they must still reach that target when a prior read opened
// its circuit. A practically non-opening circuit retains the transport's
// accounting contract without suppressing an explicitly requested mutation.
const mutationOriginCircuit = new ApiOriginCircuitBreaker(
  Number.MAX_SAFE_INTEGER,
  0,
);

type BackendApiCandidate = {
  baseUrl: string;
  stage: "primary" | "secondary" | "tertiary";
  transport:
    | "configured-server-api"
    | "host-loopback"
    | "docker-service"
    | "public-api";
};

type RouteContext = {
  params: Promise<{ path?: string[] }>;
};

function trimTrailingSlash(url: string) {
  return url.replace(/\/+$/, "");
}

function parseConfiguredUrl(url: string | undefined | null) {
  if (!url) {
    return null;
  }

  try {
    return new URL(url);
  } catch {
    return null;
  }
}

function isPlaceholderHostname(hostname: string) {
  return PLACEHOLDER_HOST_SNIPPETS.some((snippet) => hostname.includes(snippet));
}

function resolveFirstConfiguredBackendApiBaseUrl() {
  return [process.env.BACKEND_API_URL, process.env.API_URL]
    .map(parseConfiguredUrl)
    .filter((parsed): parsed is URL => Boolean(parsed))
    .filter((parsed) => !isPlaceholderHostname(parsed.hostname))
    .map((parsed) => trimTrailingSlash(parsed.toString()))[0] ?? null;
}

function resolvePublicBackendApiBaseUrl(request: NextRequest) {
  const configured = parseConfiguredUrl(process.env.NEXT_PUBLIC_API_URL);
  if (configured && !isPlaceholderHostname(configured.hostname)) {
    return trimTrailingSlash(configured.toString());
  }

  const host = request.nextUrl.hostname;
  if (LOCAL_HOSTNAMES.has(host)) {
    return null;
  }

  const rootHostname = host.replace(/^www\./, "");
  return `${request.nextUrl.protocol}//api.${rootHostname}`;
}

function resolveBackendApiCandidates(request: NextRequest): BackendApiCandidate[] {
  const configuredServerUrl = resolveFirstConfiguredBackendApiBaseUrl();
  const primary: BackendApiCandidate = configuredServerUrl
    ? {
        baseUrl: configuredServerUrl,
        stage: "primary",
        transport: "configured-server-api",
      }
    : {
        baseUrl: LOCAL_SERVER_API_BASE_URL,
        stage: "primary",
        transport: "host-loopback",
      };
  const secondary: BackendApiCandidate = configuredServerUrl
    ? {
        baseUrl: LOCAL_SERVER_API_BASE_URL,
        stage: "secondary",
        transport: "host-loopback",
      }
    : {
        baseUrl: DOCKER_SERVER_API_BASE_URL,
        stage: "secondary",
        transport: "docker-service",
      };
  const publicUrl = resolvePublicBackendApiBaseUrl(request);
  const candidates = [
    primary,
    secondary,
    ...(publicUrl
      ? [
          {
            baseUrl: publicUrl,
            stage: "tertiary" as const,
            transport: "public-api" as const,
          },
        ]
      : []),
  ];
  const seen = new Set<string>();
  return candidates.filter((candidate) => {
    if (seen.has(candidate.baseUrl)) return false;
    seen.add(candidate.baseUrl);
    return true;
  });
}

function buildForwardHeaders(
  request: NextRequest,
  correlationId: string,
  accessToken: string | null,
) {
  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (!FORWARDED_HEADER_BLOCKLIST.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });
  if (!headers.has("x-correlation-id")) {
    headers.set("X-Correlation-ID", correlationId);
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }
  return headers;
}

function buildResponseHeaders(response: Response) {
  const headers = new Headers();
  response.headers.forEach((value, key) => {
    if (!RESPONSE_HEADER_BLOCKLIST.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });
  return headers;
}

function buildTargetUrl(baseUrl: string, path: string, request: NextRequest) {
  const targetUrl = new URL(`${baseUrl}/${path}`);
  targetUrl.search = request.nextUrl.search;
  return targetUrl;
}

function readBoundedTimeout(
  rawValue: string | undefined,
  fallbackMs: number,
  maximumMs: number,
) {
  const configured = Number.parseInt(rawValue || "", 10);
  if (!Number.isFinite(configured)) {
    return fallbackMs;
  }
  return Math.min(Math.max(configured, 1_000), maximumMs);
}

function formatTimeoutBudget(timeoutMs: number) {
  const seconds = timeoutMs / 1_000;
  const value = Number.isInteger(seconds)
    ? String(seconds)
    : String(Number(seconds.toFixed(3)));
  return `${value} ${seconds === 1 ? "second" : "seconds"}`;
}

function isBullpenAutoLiveRead(method: string, path: string) {
  return (
    SAFE_FALLBACK_METHODS.has(method) &&
    (path === "polymarket/auto-live" ||
      path.startsWith("polymarket/auto-live/"))
  );
}

function getCapturedPortfolioAnalysisReadScope(method: string, path: string) {
  if (!SAFE_FALLBACK_METHODS.has(method)) return undefined;
  const match = /^(zerodha|indmoney-us)\/(events|threats)\/(?:latest|history|[0-9]+)$/.exec(path);
  // Four fixed scopes isolate DB-only reads from wallet/broker failures;
  // never key circuit state by a user or captured job ID.
  return match ? `${match[1]}/${match[2]}` : undefined;
}

function getResearchHistoryReadScope(method: string, path: string) {
  if (!SAFE_FALLBACK_METHODS.has(method)) return undefined;
  // Full stored run details and model cost estimates read historical model
  // output. Keep their deadline and circuit separate from wallet/broker reads.
  if (path === "runs" || path === "runs/auto-rebalance-history") return "runs/history";
  if (path === "runs/final-actionables/score-history") return "runs/basket-score-history";
  if (path === "runs/final-actionables/workflow-score-chart") return "runs/workflow-score-chart";
  if (path === "runs/final-actionables/older-workflow-scores") return "runs/older-workflow-scores";
  if (/^runs\/auto-rebalance-history\/(india|indmoney_us)\/[0-9]+(?:\/score-verification)?$/.test(path)) return "runs/workflow-detail";
  if (/^indmoney-us\/portfolio\/[0-9]+$/.test(path)) return "indmoney-us/portfolio-snapshot";
  if (/^runs\/[0-9]+$/.test(path)) return "runs/detail";
  if (path === "providers") return "providers";
  return undefined;
}

function getEquityReadCircuitScope(method: string, path: string) {
  if (!SAFE_FALLBACK_METHODS.has(method)) return undefined;
  if (isEquityArchiveReviewRead(method, path)) return path;
  if (/^runs\/scorecards\/(india|indmoney_us)\/attempts\/[0-9]+\/rebalance-(shadow|observation)$/.test(path)) return "runs/scorecards/rebalance-review";
  if (/^runs\/scorecards\/(india|indmoney_us)\//.test(path)) return "runs/scorecards/read";
  if (path === "indmoney-us/portfolio") return "indmoney-us/portfolio-overview";
  return undefined;
}

function isBullpen008Read(method: string, path: string) {
  return (
    SAFE_FALLBACK_METHODS.has(method) &&
    (path === "polymarket/bullpen008" ||
      path.startsWith("polymarket/bullpen008/"))
  );
}

function isBullpenHistoryRead(method: string, path: string) {
  return (
    SAFE_FALLBACK_METHODS.has(method) &&
    (path === "polymarket/auto-live/history" ||
      path === "polymarket/auto-live/history/event-trends")
  );
}

function isBullpenEventTrendsRead(method: string, path: string) {
  return (
    SAFE_FALLBACK_METHODS.has(method) &&
    path === "polymarket/auto-live/history/event-trends"
  );
}

function isBullpenDashboardRead(method: string, path: string) {
  return (
    SAFE_FALLBACK_METHODS.has(method) &&
    (path === "polymarket/auto-live/status" ||
      path === "polymarket/auto-live/summary/dashboard" ||
      path === "polymarket/state")
  );
}

function getEventTrendsProxyTimeoutMs(request: NextRequest, path: string) {
  if (!isBullpenEventTrendsRead(request.method, path)) return null;
  const requestedSeconds = Number.parseInt(
    request.nextUrl.searchParams.get("proxy_timeout_seconds") || "",
    10,
  );
  if (!Number.isFinite(requestedSeconds)) {
    return DEFAULT_EVENT_TRENDS_PROXY_TIMEOUT_MS;
  }
  return Math.min(
    MAX_EVENT_TRENDS_PROXY_TIMEOUT_MS,
    Math.max(MIN_EVENT_TRENDS_PROXY_TIMEOUT_MS, requestedSeconds * 1_000),
  );
}

function isClusteringProgressRead(method: string, path: string) {
  return SAFE_FALLBACK_METHODS.has(method) &&
    /^polymarket\/auto-live\/clustering\/[^/]+\/progress$/.test(path);
}

function isBullpenStageOneExcelDownload(method: string, path: string) {
  return (
    method === "GET" &&
    /^polymarket\/auto-live\/runs\/[^/]+\/stage-one\.xlsx$/.test(path)
  );
}

function isSportsEventComparisonsRead(method: string, path: string) {
  return method === "POST" && path === "api/sports-rankings/event-comparisons";
}

function isZerodhaSyncRequest(method: string, path: string) {
  return (
    (SAFE_FALLBACK_METHODS.has(method) &&
      ["zerodha/status", "zerodha/login-url", "zerodha/portfolio", "zerodha/portfolio/quotes", "zerodha/orders"].includes(path)) ||
    (method === "POST" &&
      ["zerodha/callback", "zerodha/portfolio/sync"].includes(path))
  );
}

function isScorecardEvidenceRecovery(method: string, path: string) {
  return method === "POST" && /^runs\/scorecards\/(india|indmoney_us)\/attempts\/[0-9]+\/recover$/.test(path);
}

function isPairwiseValidationRead(method: string, path: string) {
  return SAFE_FALLBACK_METHODS.has(method) &&
    /^runs\/scorecards\/(india|indmoney_us)\/pairwise-(rollout|ranking-validation)$/.test(path);
}

function isEquityArchiveReviewRead(method: string, path: string) {
  return SAFE_FALLBACK_METHODS.has(method) &&
    /^runs\/scorecards\/(india|indmoney_us)\/(strategy-performance|anti-churning\/review)$/.test(path);
}

function indmoneyPricingTimeoutMs(method: string, path: string) {
  if (!SAFE_FALLBACK_METHODS.has(method)) return undefined;
  if (path === "indmoney-us/prices/listings") return INDMONEY_LISTINGS_PROXY_TIMEOUT_MS;
  if (path === "indmoney-us/prices/display") return INDMONEY_QUOTES_PROXY_TIMEOUT_MS;
}

function getProxyAttemptTimeoutMs(method: string, path: string) {
  if (method === "POST" && /^portfolio-exit-scans\/(india|us)\/shadow$/.test(path)) return 16_000;
  const bootstrap = dashboardBootstrapReadBudget(method, `/${path}`);
  if (bootstrap) return bootstrap.attemptMs;
  const pricingTimeout = indmoneyPricingTimeoutMs(method, path);
  if (pricingTimeout !== undefined) return pricingTimeout;
  if (isScorecardEvidenceRecovery(method, path)) return REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS;
  if (isPairwiseValidationRead(method, path)) return PAIRWISE_VALIDATION_PROXY_TIMEOUT_MS;
  if (isEquityArchiveReviewRead(method, path)) return EQUITY_ARCHIVE_REVIEW_ATTEMPT_TIMEOUT_MS;
  if (/^runs\/scorecards\/(india|indmoney_us)\//.test(path)) return method === "POST" ? 60_000 : 20_000;
  if (method === "POST" && ["zerodha/orders/place-protected-market", "zerodha/orders/place-protected-market-sequenced"].includes(path)) return ZERODHA_PROTECTED_ORDER_TIMEOUT_MS;
  if (SAFE_FALLBACK_METHODS.has(method) && path === "zerodha/portfolio/quotes") return ZERODHA_QUOTES_PROXY_ATTEMPT_TIMEOUT_MS;
  if (isZerodhaSyncRequest(method, path)) return ZERODHA_SYNC_PROXY_ATTEMPT_TIMEOUT_MS;
  if (getCapturedPortfolioAnalysisReadScope(method, path) || getResearchHistoryReadScope(method, path)) {
    return CAPTURED_ANALYSIS_PROXY_ATTEMPT_TIMEOUT_MS;
  }
  if (isSportsEventComparisonsRead(method, path)) return SPORTS_EVENT_COMPARISONS_PROXY_TIMEOUT_MS;
  if (SAFE_FALLBACK_METHODS.has(method) && (path === "api/sports-rankings" || path.startsWith("api/sports-rankings/"))) return SPORTS_RANKINGS_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS;
  if (/^polymarket\/auto-live\/runs\/[^/]+\/stage-one-export$/.test(path)) return 30_000;
  if (isBullpenStageOneExcelDownload(method, path)) {
    return BULLPEN_STAGE_ONE_EXCEL_TIMEOUT_MS;
  }
  if (
    method === "PUT" &&
    path === "polymarket/auto-live/history/event-trends/scan-count"
  ) {
    return EVENT_TRENDS_SCAN_COUNT_MUTATION_TIMEOUT_MS;
  }
  if (!SAFE_FALLBACK_METHODS.has(method)) {
    return readBoundedTimeout(
      process.env.BACKEND_PROXY_TIMEOUT_MS,
      DEFAULT_BACKEND_PROXY_MUTATION_TIMEOUT_MS,
      30_000,
    );
  }


  if (isBullpenHistoryRead(method, path)) {
    return BULLPEN_HISTORY_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS;
  }

  if (isBullpenDashboardRead(method, path)) {
    return BULLPEN_DASHBOARD_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS;
  }

  if (isBullpenAutoLiveRead(method, path)) {
    return readBoundedTimeout(
      process.env.BULLPEN_BACKEND_PROXY_TIMEOUT_MS,
      DEFAULT_BULLPEN_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS,
      MAX_BULLPEN_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS,
    );
  }

  if (isBullpen008Read(method, path)) {
    return BULLPEN008_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS;
  }

  return readBoundedTimeout(
    process.env.BACKEND_PROXY_TIMEOUT_MS,
    DEFAULT_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS,
    DEFAULT_BACKEND_PROXY_ATTEMPT_TIMEOUT_MS,
  );
}

function getProxyTotalTimeoutMs(method: string, path: string) {
  if (method === "POST" && /^portfolio-exit-scans\/(india|us)\/shadow$/.test(path)) return 18_000;
  const bootstrap = dashboardBootstrapReadBudget(method, `/${path}`);
  if (bootstrap) return bootstrap.proxyMs;
  const pricingTimeout = indmoneyPricingTimeoutMs(method, path);
  if (pricingTimeout !== undefined) return pricingTimeout + 2_000;
  if (isScorecardEvidenceRecovery(method, path)) return REBALANCE_EVIDENCE_RECOVERY_TIMEOUT_MS;
  if (isPairwiseValidationRead(method, path)) return PAIRWISE_VALIDATION_PROXY_TIMEOUT_MS;
  if (isEquityArchiveReviewRead(method, path)) return EQUITY_ARCHIVE_REVIEW_TOTAL_TIMEOUT_MS;
  if (/^runs\/scorecards\/(india|indmoney_us)\//.test(path)) return method === "POST" ? 60_000 : 20_000;
  if (method === "POST" && ["zerodha/orders/place-protected-market", "zerodha/orders/place-protected-market-sequenced"].includes(path)) return ZERODHA_PROTECTED_ORDER_TIMEOUT_MS;
  if (SAFE_FALLBACK_METHODS.has(method) && path === "zerodha/portfolio/quotes") return ZERODHA_QUOTES_PROXY_TOTAL_TIMEOUT_MS;
  if (isZerodhaSyncRequest(method, path)) return ZERODHA_SYNC_PROXY_TOTAL_TIMEOUT_MS;
  if (getCapturedPortfolioAnalysisReadScope(method, path) || getResearchHistoryReadScope(method, path)) {
    return CAPTURED_ANALYSIS_PROXY_TOTAL_TIMEOUT_MS;
  }
  if (isSportsEventComparisonsRead(method, path)) return SPORTS_EVENT_COMPARISONS_PROXY_TIMEOUT_MS;
  if (SAFE_FALLBACK_METHODS.has(method) && (path === "api/sports-rankings" || path.startsWith("api/sports-rankings/"))) return SPORTS_RANKINGS_BACKEND_PROXY_TOTAL_TIMEOUT_MS;
  if (/^polymarket\/auto-live\/runs\/[^/]+\/stage-one-export$/.test(path)) return 30_000;
  if (isBullpenStageOneExcelDownload(method, path)) {
    return BULLPEN_STAGE_ONE_EXCEL_TIMEOUT_MS;
  }
  if (!SAFE_FALLBACK_METHODS.has(method)) {
    return getProxyAttemptTimeoutMs(method, path);
  }

  if (isBullpenHistoryRead(method, path)) {
    return BULLPEN_HISTORY_BACKEND_PROXY_TOTAL_TIMEOUT_MS;
  }

  if (isBullpenDashboardRead(method, path)) {
    return BULLPEN_DASHBOARD_BACKEND_PROXY_TOTAL_TIMEOUT_MS;
  }

  if (isBullpenAutoLiveRead(method, path)) {
    return readBoundedTimeout(
      process.env.BULLPEN_BACKEND_PROXY_TOTAL_TIMEOUT_MS,
      DEFAULT_BULLPEN_BACKEND_PROXY_TOTAL_TIMEOUT_MS,
      MAX_BULLPEN_BACKEND_PROXY_TOTAL_TIMEOUT_MS,
    );
  }

  if (isBullpen008Read(method, path)) {
    return BULLPEN008_BACKEND_PROXY_TOTAL_TIMEOUT_MS;
  }

  // Keep the same-origin BFF attempt chain inside one bounded deadline.
  return readBoundedTimeout(
    process.env.BACKEND_PROXY_TOTAL_TIMEOUT_MS,
    DEFAULT_BACKEND_PROXY_TOTAL_TIMEOUT_MS,
    DEFAULT_BACKEND_PROXY_TOTAL_TIMEOUT_MS,
  );
}

function createProxyCorrelationId(request: NextRequest) {
  return request.headers.get("x-correlation-id") || crypto.randomUUID();
}

function logProxyFailure(input: {
  request: NextRequest;
  correlationId: string;
  outcome: string;
  durationMs: number;
  status?: number;
  errorType?: string;
}) {
  // This runs on the Next server only. Do not include upstream URLs, error
  // messages, credentials, or response bodies in browser-visible payloads.
  console.warn(
    JSON.stringify({
      event: "backend_api_proxy_failure",
      method: input.request.method,
      path: input.request.nextUrl.pathname,
      correlation_id: input.correlationId,
      outcome: input.outcome,
      duration_ms: Math.round(input.durationMs),
      ...(input.status === undefined ? {} : { status: input.status }),
      ...(input.errorType ? { error_type: input.errorType } : {}),
    }),
  );
}

async function bufferBackendResponse(
  response: Response,
  method: string,
): Promise<BufferedTransportResponse> {
  // Browser-facing API calls are JSON payloads. Buffering makes the BFF
  // deadline cover body delivery too (not merely response headers), which
  // prevents a stalled upstream stream from leaving client state unresolved.
  // A Fetch response with no body (including 204/205/304) must remain null.
  // Turning it into even an empty ArrayBuffer makes NextResponse throw and
  // incorrectly reports a successful upstream mutation as an HTTP 502.
  const body = method === "HEAD" || response.body === null ? null : await response.arrayBuffer();
  return {
    body,
    status: response.status,
    statusText: response.statusText,
    headers: buildResponseHeaders(response),
  };
}

async function proxyBackendRequest(request: NextRequest, context: RouteContext) {
  const params = await context.params;
  const path = (params.path ?? []).map(encodeURIComponent).join("/");
  const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer();
  const startedAt = performance.now();
  const correlationId = createProxyCorrelationId(request);
  let outcome = "unreachable";
  let responseStatus: number | undefined;
  // Slow wallet/CLI reads must not open the circuit for healthy database-only
  // history reads on the same backend origin. Use fixed scopes so this
  // registry remains bounded; never key circuit state by user or run ID.
  const readCircuitScope =
    SAFE_FALLBACK_METHODS.has(request.method) && PUBLIC_BACKEND_PATHS.has(path)
      ? path
      : SAFE_FALLBACK_METHODS.has(request.method) && (path === "api/sports-rankings" || path.startsWith("api/sports-rankings/"))
      ? "api/sports-rankings"
      : isClusteringProgressRead(request.method, path)
      ? "polymarket/auto-live/clustering/progress"
      : SAFE_FALLBACK_METHODS.has(request.method) &&
    (path === "polymarket/auto-live/history" ||
      path === "polymarket/auto-live/history/event-trends")
      ? path
      : SAFE_FALLBACK_METHODS.has(request.method) && isZerodhaSyncRequest(request.method, path)
      ? "zerodha/sync"
      : dashboardBootstrapReadBudget(request.method, `/${path}`)?.circuitScope
        ?? getEquityReadCircuitScope(request.method, path)
        ?? getCapturedPortfolioAnalysisReadScope(request.method, path)
        ?? getResearchHistoryReadScope(request.method, path);
  const resolvedCandidates = resolveBackendApiCandidates(request).map(
    (candidate) => ({ ...candidate, circuitScope: readCircuitScope }),
  );
  const isPublicRequest = PUBLIC_BACKEND_PATHS.has(path);
  const backendSession = isPublicRequest
    ? null
    : await createBackendSessionContext(request);
  if (
    !isPublicRequest &&
    process.env.NEXT_PUBLIC_DISABLE_AUTH !== "true" &&
    !backendSession?.accessToken &&
    !backendSession?.refreshToken
  ) {
    return NextResponse.json(
      { message: "Not authenticated" },
      {
        status: 401,
        headers: { "X-Correlation-ID": correlationId },
      },
    );
  }

  // Logout needs revocation only, even when access is expired or refresh has
  // already been reserved. Never rotate simply to authenticate this action.
  const revokeWithRefresh = request.method === "POST" && path === "auth/logout" &&
    Boolean(backendSession?.refreshToken);
  const upstreamPath = revokeWithRefresh ? "auth/logout-refresh" : path;
  const upstreamBody = revokeWithRefresh
    ? JSON.stringify({ refresh_token: backendSession!.refreshToken })
    : body;

  const eventTrendsTimeoutMs = getEventTrendsProxyTimeoutMs(request, path);
  const totalTimeoutMs =
    eventTrendsTimeoutMs === null
      ? getProxyTotalTimeoutMs(request.method, path)
      : eventTrendsTimeoutMs + EVENT_TRENDS_PROXY_TRANSPORT_GRACE_MS;
  const primaryAttemptTimeoutMs = eventTrendsTimeoutMs
    ? eventTrendsTimeoutMs + 1_000
    : getProxyAttemptTimeoutMs(request.method, path);

  try {
    const result = await executeBoundedApiRequest({
      method: request.method,
      candidates: resolvedCandidates,
      circuit: SAFE_FALLBACK_METHODS.has(request.method)
        ? originCircuit
        : mutationOriginCircuit,
      callerSignal: request.signal,
      totalBudgetMs: totalTimeoutMs,
      primaryAttemptBudgetMs: primaryAttemptTimeoutMs,
      circuitRecoveryWaitMs: SAFE_FALLBACK_METHODS.has(request.method) ? GATEWAY_RECOVERY_WAIT_MS : 0,
      refreshAuthentication: backendSession && !revokeWithRefresh
        ? (signal) => rotateBackendTokens(backendSession, signal)
        : undefined,
      shouldRefreshAuthentication: ({ headers }) =>
        !(request.method === "POST" && path === "zerodha/portfolio/sync" &&
          headers.get("X-CredX-Error") === ZERODHA_SESSION_EXPIRED),
      fetchCandidate: async (candidate, signal) => {
        const targetUrl = buildTargetUrl(candidate.baseUrl, upstreamPath, request);
        const headers = buildForwardHeaders(request, correlationId,
          revokeWithRefresh ? null : backendSession?.accessToken ?? null);
        if (revokeWithRefresh) headers.set("Content-Type", "application/json");
        const response = await fetch(targetUrl, {
          method: request.method,
          headers,
          body: upstreamBody,
          cache: "no-store",
          signal,
        });
        if (isBullpenStageOneExcelDownload(request.method, path) && response.ok) {
          return {
            body: response.body,
            status: response.status,
            statusText: response.statusText,
            headers: buildResponseHeaders(response),
          };
        }
        return bufferBackendResponse(
          response,
          request.method,
        );
      },
    });
    responseStatus = result.response.status;
    // A delivered upstream 5xx is a failed request, not a successful health
    // observation. Preserve the exact status and correlation in server logs.
    outcome = responseStatus >= 500 ? "upstream_http_error" : "success";
    const responseHeaders = result.response.headers;
    responseHeaders.set("X-Correlation-ID", correlationId);
    if (result.candidate) {
      responseHeaders.set("X-API-Transport", result.candidate.transport);
    }
    return new NextResponse(result.response.body, {
      status: result.response.status,
      statusText: result.response.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    if (error instanceof ApiTransportDeadlineError) {
      outcome = "timeout";
      responseStatus = 504;
      return NextResponse.json(
        {
          message: `The backend did not respond in time (${formatTimeoutBudget(eventTrendsTimeoutMs ?? totalTimeoutMs)}). Please retry.`,
        },
        {
          status: 504,
          headers: {
            "Retry-After": "1",
            "X-Correlation-ID": correlationId,
            "X-Backend-Proxy-Budget-Ms": String(totalTimeoutMs),
          },
        },
      );
    }

    if (error instanceof BackendRuntimeHttpError && error.status === 409) {
      outcome = "refresh_coordination_required";
      return NextResponse.json(
        { code: SESSION_REFRESH_CONFLICT, message: "Cred-X is restoring your session. Retry this page. If it still cannot load, sign in again." },
        { status: 409, headers: { "X-Correlation-ID": correlationId, "X-CredX-Error": SESSION_REFRESH_CONFLICT } },
      );
    }
    if (error instanceof BackendRuntimeHttpError && error.status === 401) {
      outcome = "authentication_failed";
      return NextResponse.json(
        { message: "Your session has expired. Please sign in again." },
        {
          status: 401,
          headers: { "X-Correlation-ID": correlationId },
        },
      );
    }

    if (error instanceof ApiTransportCircuitOpenError) {
      outcome = "circuit_open";
      responseStatus = 503;
      return NextResponse.json(
        { code: "BACKEND_RECONNECTING", message: "Backend temporarily unavailable. Retry after the recovery interval." },
        {
          status: 503,
          headers: {
            "Retry-After": String(Math.max(1, Math.ceil(error.retryAfterMs / 1_000))),
            "X-Correlation-ID": correlationId,
            "X-CredX-Error": "BACKEND_RECONNECTING",
          },
        },
      );
    }

    outcome = "unreachable";
    responseStatus = 502;
    return NextResponse.json(
      {
        message: "Unable to reach the backend API right now.",
      },
      {
        status: 502,
        headers: { "X-Correlation-ID": correlationId },
      },
    );
  } finally {
    if (outcome !== "success") {
      logProxyFailure({
        request,
        correlationId,
        outcome,
        durationMs: performance.now() - startedAt,
        status: responseStatus,
      });
    }
  }
}

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function HEAD(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function POST(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function PUT(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function PATCH(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function DELETE(request: NextRequest, context: RouteContext) {
  return proxyBackendRequest(request, context);
}
