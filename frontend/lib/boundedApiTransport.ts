export type ApiCandidateStage = "primary" | "secondary" | "tertiary";

export type BoundedApiCandidate = {
  baseUrl: string;
  stage: ApiCandidateStage;
  transport: string;
  circuitScope?: string;
};

export type CircuitPhase = "closed" | "open" | "half-open";

type CircuitRecord = {
  phase: CircuitPhase;
  failures: number;
  openedAt: number | null;
  probeInFlight: boolean;
  cooldownMs: number;
};

export type CircuitLease = "normal" | "probe" | "skip";

function candidateOrigin(candidate: BoundedApiCandidate) {
  const origin = new URL(candidate.baseUrl).origin;
  return candidate.circuitScope ? `${origin}|${candidate.circuitScope}` : origin;
}

export class ApiOriginCircuitBreaker {
  private readonly records = new Map<string, CircuitRecord>();

  constructor(
    private readonly failureThreshold = 2,
    private readonly cooldownMs = 30_000,
    private readonly gatewayCooldownMs = cooldownMs,
  ) {}

  acquire(candidate: BoundedApiCandidate, now: number): CircuitLease {
    const origin = candidateOrigin(candidate);
    const record = this.records.get(origin);
    if (!record || record.phase === "closed") return "normal";

    if (record.phase === "half-open") {
      return record.probeInFlight ? "skip" : "probe";
    }

    if (
      record.openedAt !== null &&
      now - record.openedAt < record.cooldownMs
    ) {
      return "skip";
    }

    this.records.set(origin, {
      ...record,
      phase: "half-open",
      probeInFlight: true,
    });
    return "probe";
  }

  retryAfterMs(candidate: BoundedApiCandidate, now: number): number {
    const record = this.records.get(candidateOrigin(candidate));
    if (!record || record.phase === "closed") return 0;
    if (record.phase === "half-open") return 250;
    return Math.max(0, (record.openedAt ?? now) + record.cooldownMs - now);
  }

  recordSuccess(candidate: BoundedApiCandidate) {
    this.records.set(candidateOrigin(candidate), {
      phase: "closed",
      failures: 0,
      openedAt: null,
      probeInFlight: false,
      cooldownMs: this.cooldownMs,
    });
  }

  recordFailure(
    candidate: BoundedApiCandidate,
    lease: Exclude<CircuitLease, "skip">,
    now: number,
    fastGatewayFailure = false,
  ) {
    const origin = candidateOrigin(candidate);
    const current = this.records.get(origin);
    const failures =
      lease === "probe" ? this.failureThreshold : (current?.failures ?? 0) + 1;
    const failureCooldown = fastGatewayFailure
      ? Math.min(this.gatewayCooldownMs, this.cooldownMs)
      : this.cooldownMs;
    // Mixed failures retain the longer cooldown. Concurrent, already-issued
    // failures must not continually push an existing recovery time forward.
    const cooldownMs = lease === "probe" || !current?.failures
      ? failureCooldown : Math.max(failureCooldown, current.cooldownMs);
    if (failures >= this.failureThreshold) {
      const openedAt = current?.phase === "open" && lease === "normal" &&
        current.cooldownMs >= cooldownMs ? current.openedAt : now;
      this.records.set(origin, {
        phase: "open",
        failures,
        openedAt,
        probeInFlight: false,
        cooldownMs,
      });
      return;
    }
    this.records.set(origin, {
      phase: "closed",
      failures,
      openedAt: null,
      probeInFlight: false,
      cooldownMs,
    });
  }

  snapshot(candidate: BoundedApiCandidate): Readonly<CircuitRecord> {
    return (
      this.records.get(candidateOrigin(candidate)) ?? {
        phase: "closed",
        failures: 0,
        openedAt: null,
        probeInFlight: false,
        cooldownMs: this.cooldownMs,
      }
    );
  }
}

export class ApiTransportDeadlineError extends Error {
  constructor() {
    super("The logical API request deadline was exhausted.");
    this.name = "ApiTransportDeadlineError";
  }
}

export class ApiTransportCircuitOpenError extends Error {
  constructor(public readonly retryAfterMs: number) {
    super("Backend recovery circuit is open; no transport attempt was made.");
    this.name = "ApiTransportCircuitOpenError";
  }
}

type Clock = {
  now: () => number;
  setTimeout: (callback: () => void, delayMs: number) => unknown;
  clearTimeout: (timer: unknown) => void;
};

const systemClock: Clock = {
  now: () => performance.now(),
  setTimeout: (callback, delayMs) => globalThis.setTimeout(callback, delayMs),
  clearTimeout: (timer) =>
    globalThis.clearTimeout(timer as ReturnType<typeof setTimeout>),
};

export type BufferedTransportResponse = {
  status: number;
  statusText: string;
  headers: Headers;
  body: ArrayBuffer | ReadableStream<Uint8Array> | null;
};

type ExecuteBoundedApiRequestOptions = {
  method: string;
  candidates: BoundedApiCandidate[];
  circuit: ApiOriginCircuitBreaker;
  fetchCandidate: (
    candidate: BoundedApiCandidate,
    signal: AbortSignal,
  ) => Promise<BufferedTransportResponse>;
  refreshAuthentication?: (signal: AbortSignal) => Promise<void>;
  shouldRefreshAuthentication?: (response: BufferedTransportResponse) => boolean;
  callerSignal?: AbortSignal;
  totalBudgetMs: number;
  primaryAttemptBudgetMs: number;
  circuitRecoveryWaitMs?: number;
  clock?: Clock;
};

function isRetryableStatus(status: number) {
  return status === 429 || status === 502 || status === 503 || status === 504;
}

function isRecoveryContainment(response: BufferedTransportResponse) {
  if (response.status !== 503 || !(response.body instanceof ArrayBuffer)) return false;
  try {
    return JSON.parse(new TextDecoder().decode(response.body)).code === "RECOVERY_CONTAINMENT";
  } catch {
    return false;
  }
}

function abortError() {
  return new DOMException("Request aborted", "AbortError");
}

async function withinBudget<T>({
  operation,
  callerSignal,
  budgetMs,
  clock,
}: {
  operation: (signal: AbortSignal) => Promise<T>;
  callerSignal?: AbortSignal;
  budgetMs: number;
  clock: Clock;
}) {
  if (callerSignal?.aborted) throw abortError();
  if (budgetMs <= 0) throw new ApiTransportDeadlineError();

  const controller = new AbortController();
  let timedOut = false;
  const abortForCaller = () => controller.abort();
  callerSignal?.addEventListener("abort", abortForCaller, { once: true });
  const timer = clock.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, budgetMs);

  try {
    return await operation(controller.signal);
  } catch (error) {
    if (callerSignal?.aborted) throw abortError();
    if (timedOut) throw new ApiTransportDeadlineError();
    throw error;
  } finally {
    clock.clearTimeout(timer);
    callerSignal?.removeEventListener("abort", abortForCaller);
  }
}

async function waitForCircuitProbe(delayMs: number, clock: Clock, callerSignal?: AbortSignal) {
  if (callerSignal?.aborted) throw abortError();
  await new Promise<void>((resolve, reject) => {
    const onAbort = () => {
      clock.clearTimeout(timer);
      callerSignal?.removeEventListener("abort", onAbort);
      reject(abortError());
    };
    const timer = clock.setTimeout(() => {
      callerSignal?.removeEventListener("abort", onAbort);
      resolve();
    }, delayMs);
    callerSignal?.addEventListener("abort", onAbort, { once: true });
  });
}

export async function executeBoundedApiRequest({
  method,
  candidates,
  circuit,
  fetchCandidate,
  refreshAuthentication,
  shouldRefreshAuthentication,
  callerSignal,
  totalBudgetMs,
  primaryAttemptBudgetMs,
  circuitRecoveryWaitMs = 0,
  clock = systemClock,
}: ExecuteBoundedApiRequestOptions) {
  const startedAt = clock.now();
  const canFallback = method === "GET" || method === "HEAD";
  const eligibleCandidates = canFallback ? candidates : candidates.slice(0, 1);
  let lastError: unknown = null;
  let lastRetryableResponse: BufferedTransportResponse | null = null;

  if (eligibleCandidates.length === 0) throw new Error("No eligible API transport");

  for (let pass = 0; ; pass += 1) {
    if (callerSignal?.aborted) throw abortError();
    let skipped = 0;
    for (const candidate of eligibleCandidates) {
      const lease = circuit.acquire(candidate, clock.now());
      if (lease === "skip") {
        skipped += 1;
        continue;
      }

      let authenticationRefreshed = false;
      while (true) {
        const remainingMs = totalBudgetMs - (clock.now() - startedAt);
        if (remainingMs <= 0) {
          if (lease === "probe") circuit.recordFailure(candidate, lease, clock.now());
          throw new ApiTransportDeadlineError();
        }
        const attemptBudgetMs =
          candidate.stage === "primary" && eligibleCandidates.length > 1
            ? Math.min(primaryAttemptBudgetMs, remainingMs)
            : remainingMs;

        const attemptStartedAt = clock.now();
        let response: BufferedTransportResponse;
        try {
          response = await withinBudget({
            operation: (signal) => fetchCandidate(candidate, signal),
            callerSignal,
            budgetMs: attemptBudgetMs,
            clock,
          });
        } catch (error) {
          if (
            callerSignal?.aborted ||
            (error instanceof Error && error.name === "AbortError")
          ) {
            // An interrupted recovery probe must leave the origin eligible for a later probe.
            if (lease === "probe") circuit.recordFailure(candidate, lease, clock.now());
            throw error;
          }
          circuit.recordFailure(candidate, lease, clock.now(),
            canFallback && error instanceof TypeError && clock.now() - attemptStartedAt < 1_000);
          lastError = error;
          break;
        }

        // Refresh application authentication once on the same candidate and
        // within the original deadline when the endpoint can use a renewed session.
        if (
          response.status === 401 &&
          refreshAuthentication &&
          shouldRefreshAuthentication?.(response) !== false &&
          !authenticationRefreshed
        ) {
          authenticationRefreshed = true;
          const remainingAfter401 = totalBudgetMs - (clock.now() - startedAt);
          try {
            await withinBudget({
              operation: refreshAuthentication,
              callerSignal,
              budgetMs: remainingAfter401,
              clock,
            });
          } catch (error) {
            if (lease === "probe") {
              circuit.recordFailure(candidate, lease, clock.now());
            }
            throw error;
          }
          continue;
        }

        // Application policy is authoritative; another origin cannot bypass it.
        if (!isRetryableStatus(response.status) || isRecoveryContainment(response)) {
          circuit.recordSuccess(candidate);
          return { candidate, response };
        }

        circuit.recordFailure(candidate, lease, clock.now(),
          canFallback && response.status === 502 && clock.now() - attemptStartedAt < 1_000);
        lastRetryableResponse = response;
        break;
      }
    }

    if (lastRetryableResponse) {
      return { candidate: null, response: lastRetryableResponse };
    }
    if (lastError) throw lastError;
    if (skipped !== eligibleCandidates.length) throw new Error("API transport did not return a result");

    // Every candidate was skipped, not timed out. Safe reads may wait once for
    // a short half-open recovery opportunity, never extend their original
    // deadline or replay a mutation.
    const now = clock.now();
    const remaining = totalBudgetMs - (now - startedAt);
    if (remaining <= 0) throw new ApiTransportDeadlineError();
    const retryAfterMs = Math.max(25, Math.min(...eligibleCandidates.map(
      (candidate) => circuit.retryAfterMs(candidate, now),
    )));
    if (canFallback && pass === 0 && retryAfterMs <= circuitRecoveryWaitMs &&
        retryAfterMs + 250 < remaining) {
      await waitForCircuitProbe(retryAfterMs, clock, callerSignal);
      continue;
    }
    throw new ApiTransportCircuitOpenError(retryAfterMs);
  }
}
