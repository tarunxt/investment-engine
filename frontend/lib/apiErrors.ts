export const SESSION_REFRESH_CONFLICT = "AUTH_SESSION_REFRESH_CONFLICT";

// Only bounded, read-only bootstrapping requests may wait through a brief
// deployment overlap. Scope each route independently of unrelated slow reads.
const DASHBOARD_BOOTSTRAP_READS = new Set([
  "/auth/me",
  "/auth/profile",
  "/auth/profile/sidebar-visibility",
  "/auth/profile/workflow-models",
  "/dashboard/preferences",
  "/dashboard/summary",
  "/dashboard/fx",
  "/zerodha/connection",
  "/indmoney-us/portfolio",
  "/swing-playbooks",
]);
// Risk coverage reads join immutable holdings and archive receipts; do not
// extend the budget of other endpoints or the shadow mutation here.
const EXIT_ARCHIVE_READS = new Set(["/portfolio-exit-scans/india", "/portfolio-exit-scans/us"]);
export function dashboardBootstrapReadBudget(method: string, url: string) {
  if (method !== "GET" && method !== "HEAD") return undefined;
  let path: string;
  try {
    path = new URL(url, "http://localhost").pathname.replace(/^\/backend-api(?=\/)/, "");
  } catch { return undefined; }
  if (EXIT_ARCHIVE_READS.has(path)) return { circuitScope: "exit-archive:" + path, attemptMs: 16_000, proxyMs: 18_000, browserMs: 20_000 };
  if (!DASHBOARD_BOOTSTRAP_READS.has(path)) return undefined;
  return { circuitScope: "dashboard-bootstrap:" + path, attemptMs: 7_000, proxyMs: 12_000, browserMs: 15_000 };
}


/** A correlation receipt for dashboard failures, without query parameters,
 * request bodies, credential-bearing URLs or upstream error details. */
export function apiFailureDiagnostic(method: string, url: string, status: number, headers: Headers, durationMs: number) {
  let resource = "other";
  try {
    const path = new URL(url, "http://localhost").pathname.replace(/^\/backend-api(?=\/)/, "");
    if (EXIT_ARCHIVE_READS.has(path) || (method === "POST" && /^\/portfolio-exit-scans\/(india|us)\/shadow$/.test(path))) {
      resource = path;
    } else if (dashboardBootstrapReadBudget(method, url) && (path.startsWith("/auth/") || path === "/swing-playbooks")) {
      resource = path;
    } else if (/^\/(runs|zerodha|indmoney-us|dashboard)(?:\/[a-zA-Z0-9_.-]+)*\/?$/.test(path) && path.length <= 160) {
      resource = path.replace(/\/[0-9]+(?=\/|$)/g, "/:id");
    }
  } catch { /* Route text is not required for correlation. */ }
  const id = headers.get("X-Correlation-ID");
  const budget = headers.get("X-Backend-Proxy-Budget-Ms");
  return JSON.stringify({event: "api_http_failure", method, resource, status,
    duration_ms: Math.round(durationMs),
    ...(id && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id) ? {correlation_id: id} : {}),
    ...(budget && /^\d{1,7}$/.test(budget) ? {proxy_budget_ms: Number(budget)} : {}),
  });
}

type ApiErrorLike = {
  details?: unknown;
  message?: string | null;
  status?: number | null;
};

type ApiErrorSummaryParts = {
  statusText: string | null;
  message: string;
  details: string | null;
};

function normalizeText(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.toLowerCase() === "undefined") return null;
  return trimmed;
}

function looksLikeHtmlDocument(value: string) {
  return /<!doctype\s+html|<html[\s>]|<head[\s>]|<body[\s>]/i.test(value);
}

function summarizeHtmlErrorPayload(value: string) {
  if (!looksLikeHtmlDocument(value)) return null;

  const titleMatch = value.match(/<title[^>]*>([^<]+)<\/title>/i);
  const headingMatch = value.match(/<h1[^>]*>([^<]+)<\/h1>/i);
  const summary = normalizeText(headingMatch?.[1] ?? titleMatch?.[1]);

  return summary || "Upstream service returned an HTML error page";
}

function appendUniqueDetail(
  parts: string[],
  seen: Set<string>,
  value: string | null | undefined,
) {
  const normalized = normalizeText(value);
  if (!normalized) return;

  const key = normalized.toLowerCase();
  if (seen.has(key)) return;

  seen.add(key);
  parts.push(normalized);
}

function collectApiErrorDetails(
  detail: unknown,
  baseMessage: string,
): string | null {
  const parts: string[] = [];
  const seen = new Set<string>();
  appendUniqueDetail(parts, seen, baseMessage);

  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const record = detail as Record<string, unknown>;
    const nestedDetail =
      record.detail && typeof record.detail === "object" && !Array.isArray(record.detail)
        ? (record.detail as Record<string, unknown>)
        : null;
    const errorCode = normalizeText(stringifyErrorDetail(record.error));
    const nestedErrorCode = normalizeText(stringifyErrorDetail(nestedDetail?.error));
    if (errorCode || nestedErrorCode) {
      appendUniqueDetail(parts, seen, `Code: ${errorCode || nestedErrorCode}`);
    }

    appendUniqueDetail(parts, seen, stringifyErrorDetail(record.detail));
    appendUniqueDetail(parts, seen, stringifyErrorDetail(record.reason));
    appendUniqueDetail(parts, seen, stringifyErrorDetail(record.title));
    appendUniqueDetail(parts, seen, stringifyErrorDetail(record.details));
    appendUniqueDetail(
      parts,
      seen,
      nestedDetail?.required_migration
        ? `Required migration: ${String(nestedDetail.required_migration)}`
        : null,
    );
    appendUniqueDetail(
      parts,
      seen,
      nestedDetail?.run_id ? `Run ID: ${String(nestedDetail.run_id)}` : null,
    );
  }

  appendUniqueDetail(parts, seen, stringifyErrorDetail(detail));

  return parts.length > 1 ? parts.slice(1).join(" • ") : null;
}

export function stringifyErrorDetail(detail: unknown): string | null {
  if (detail == null) return null;
  if (typeof detail === "string") {
    const trimmed = detail.trim();
    const htmlSummary = summarizeHtmlErrorPayload(trimmed);
    if (htmlSummary) return htmlSummary;
    return trimmed ? trimmed : null;
  }
  if (typeof detail === "number" || typeof detail === "boolean") {
    return String(detail);
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => stringifyErrorDetail(item))
      .filter((item): item is string => Boolean(item));
    return parts.length > 0 ? parts.join("; ") : null;
  }
  if (typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    const preferred =
      stringifyErrorDetail(record.detail) ||
      stringifyErrorDetail(record.message) ||
      stringifyErrorDetail(record.error) ||
      stringifyErrorDetail(record.reason) ||
      stringifyErrorDetail(record.title);
    if (preferred) return preferred;

    const entries = Object.entries(record)
      .map(([key, value]) => {
        const valueText = stringifyErrorDetail(value);
        return valueText ? `${key}: ${valueText}` : null;
      })
      .filter((entry): entry is string => Boolean(entry));
    return entries.length > 0 ? entries.join("; ") : null;
  }
  return String(detail);
}

export function deriveApiErrorMessage(
  detail: unknown,
  fallback = "API request failed",
) {
  const message = stringifyErrorDetail(detail);
  if (!message) return fallback;
  if (message.toLowerCase() === "undefined") return fallback;
  return message;
}

export function splitApiErrorSummary(
  error: ApiErrorLike,
): ApiErrorSummaryParts {
  const message =
    deriveApiErrorMessage(error.message, "API request failed") ||
    "API request failed";
  const statusText =
    typeof error.status === "number" ? `HTTP ${error.status}` : null;

  return {
    statusText,
    message,
    details: collectApiErrorDetails(error.details, message),
  };
}

export function formatApiErrorSummary(error: ApiErrorLike) {
  const { statusText, message, details } = splitApiErrorSummary(error);
  const prefix = statusText ?? "API error";
  const detailSeparator = /[.!?]$/.test(message) ? " Details: " : ". Details: ";
  return details
    ? `${prefix}: ${message}${detailSeparator}${details}`
    : `${prefix}: ${message}`;
}

export function formatUnknownError(error: unknown) {
  if (error == null) return "The request failed without returning error details. Please retry.";
  if (error instanceof Error) {
    const message = error.message?.trim() || "Unexpected error";
    return `${error.name}: ${message}`;
  }
  if (typeof error === "string" && error.trim()) return error.trim();
  return `Unexpected error: ${String(error)}`;
}

