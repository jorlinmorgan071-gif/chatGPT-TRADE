/**
 * Thin fetch wrapper around the Moneypulator HTTP API.
 *
 * - Single base path (same origin; the dev server proxies /api and /health).
 * - Bearer credentials supplied per call, never baked into the module.
 * - Every failure is surfaced as an `ApiError` carrying the platform's
 *   single error envelope (code / message / details / trace_id) plus the
 *   HTTP status and `Retry-After` when the server sends one. Network-level
 *   failures surface as `ApiError` with code `network_error` — nothing is
 *   ever swallowed or silently retried.
 */

import type { ApiErrorBody } from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown> | null;
  readonly traceId: string | null;
  /** Seconds, present on 429 rate_limited when the server sends Retry-After. */
  readonly retryAfter: number | null;

  constructor(init: {
    status: number;
    code: string;
    message: string;
    details?: Record<string, unknown> | null;
    traceId?: string | null;
    retryAfter?: number | null;
  }) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? null;
    this.traceId = init.traceId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }

  /** True when the credential is missing, invalid, expired or revoked. */
  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /** Friendly, non-technical sentence for end users. */
  userMessage(): string {
    switch (this.code) {
      case "network_error":
        return "Cannot reach the Moneypulator server.";
      case "unauthenticated":
        return "Your session is no longer valid. Please sign in again.";
      case "forbidden":
        return "Your account does not have permission for this action.";
      case "not_found":
        return "This item does not exist or belongs to another user.";
      case "rate_limited":
        return this.retryAfter
          ? `Too many requests — wait ${this.retryAfter}s and try again.`
          : "Too many requests — please slow down.";
      case "validation_failed":
        return "Some values were invalid. Check the highlighted fields.";
      case "tool_unconfigured":
        return "This capability is not connected on the server yet.";
      case "no_agent_available":
        return "No agent is currently able to handle this request.";
      case "tool_execution_failed":
        return "The server failed while running this operation.";
      case "internal_error":
        return "Something went wrong on the server.";
      default:
        return this.message || "The request failed.";
    }
  }
}

export interface CallOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
}

export const API_BASE = "/api/v1";

interface TokenProvider {
  (): string | null;
}

let tokenProvider: TokenProvider = () => null;

/** Register where the active session token is read from (SessionContext). */
export function setTokenProvider(provider: TokenProvider): void {
  tokenProvider = provider;
}

/**
 * The current bearer token, for call sites that cannot go through apiFetch
 * but must still authenticate — e.g. the SSE stream, which fetch()es with a
 * ReadableStream (EventSource cannot set headers; tokens never go in URLs).
 */
export function getAuthToken(): string | null {
  return tokenProvider();
}

// --------------------------------------------------------------------------- //
// Concurrency policy (Mission 05): the blanket client-side FIFO from
// Mission 03 is GONE. Reads (GET) run fully concurrently. WRITES
// (POST/PATCH/DELETE, incl. multipart uploads) are serialized through a
// small queue, because THIS branch's platform checkpoint still commits
// request transactions at dependency teardown and two concurrent writes
// lock its SQLite database (reproduced again 2026-12-31 during Mission 05
// performance testing: concurrent market polling threw
// `sqlite3.OperationalError: database is locked`).
//
// Lin's branch fixes the server properly (commit 54941ce: explicit
// `committing` decorator + threadpool routes) — verified live: his
// tests/test_concurrency.py passes and a burst of 12 concurrent writes
// completes in 0.07 s. Once the lead architect integrates that fix, the
// write queue below can be deleted; until then it is the minimum
// accommodation that keeps this branch's own E2E green while reads stay
// parallel.
// --------------------------------------------------------------------------- //

let writeTail: Promise<unknown> = Promise.resolve();

/** Serialize a writing request (minimum accommodation, writes only). */
export function enqueueWrite<T>(operation: () => Promise<T>): Promise<T> {
  const result = writeTail.then(operation, operation);
  writeTail = result.then(
    () => undefined,
    () => undefined,
  );
  return result;
}

/**
 * Multipart upload through the same FIFO queue and error envelope as
 * apiFetch. The browser sets the multipart boundary Content-Type itself.
 */
export async function apiUpload<T>(
  path: string,
  form: FormData,
  signal?: AbortSignal,
): Promise<T> {
  return enqueueWrite(async () => {
    let response: Response;
    try {
      const headers: Record<string, string> = {};
      const token = tokenProvider();
      if (token) headers["Authorization"] = `Bearer ${token}`;
      response = await fetch(`${API_BASE}${path}`, {
        method: "POST",
        headers,
        body: form,
        signal,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") throw err;
      throw new ApiError({
        status: 0,
        code: "network_error",
        message: "Could not reach the server.",
      });
    }
    return parseResponse<T>(response);
  });
}

export async function apiFetch<T>(
  path: string,
  options: CallOptions = {},
): Promise<T> {
  const { method = "GET", body, signal } = options;
  const run = async () => {
    let response: Response;
    try {
      const headers: Record<string, string> = {};
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const token = tokenProvider();
      if (token) headers["Authorization"] = `Bearer ${token}`;
      response = await fetch(`${API_BASE}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") throw err;
      throw new ApiError({
        status: 0,
        code: "network_error",
        message: "Could not reach the server.",
      });
    }
    return parseResponse<T>(response);
  };
  // Reads are fully concurrent; writes serialize (see the policy note).
  return method === "GET" ? run() : enqueueWrite(run);
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      // fall through — handled below
    }
  }

  if (!response.ok) {
    const bodyError = (parsed as ApiErrorBody | null)?.error;
    const retryAfterHeader = response.headers.get("Retry-After");
    throw new ApiError({
      status: response.status,
      code: bodyError?.code ?? `http_${response.status}`,
      message: bodyError?.message ?? (response.statusText || "Request failed."),
      details: bodyError?.details ?? null,
      traceId: bodyError?.trace_id ?? null,
      retryAfter: retryAfterHeader ? Number(retryAfterHeader) : null,
    });
  }

  return parsed as T;
}

/** Health endpoints live outside the /api/v1 prefix. */
export async function healthFetch<T>(path: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Could not reach the server.",
    });
  }
  const text = await response.text();
  const parsed = text ? (JSON.parse(text) as unknown) : null;
  if (!response.ok) {
    const bodyError = (parsed as ApiErrorBody | null)?.error;
    throw new ApiError({
      status: response.status,
      code: bodyError?.code ?? `http_${response.status}`,
      message: bodyError?.message ?? "Health check failed.",
      details: bodyError?.details ?? null,
      traceId: bodyError?.trace_id ?? null,
    });
  }
  return parsed as T;
}
