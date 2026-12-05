// Same-origin API client. The session lives in an HttpOnly cookie; mutating requests carry the CSRF token.

export const API = "/api/publishing/v1";

export class ApiError extends Error {
  status: number;
  code: string;
  fieldErrors: Record<string, string>;
  requestId?: string;
  constructor(status: number, code: string, message: string, fieldErrors: Record<string, string> = {}, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
    this.requestId = requestId;
  }
}

let csrfToken: string | null = null;
export function setCsrf(token: string | null) {
  csrfToken = token;
}

async function ensureCsrf(): Promise<string> {
  if (csrfToken) return csrfToken;
  const r = await fetch(`${API}/auth/csrf`, { credentials: "same-origin", cache: "no-store" });
  const body = await r.json().catch(() => ({}));
  csrfToken = body.csrf_token || "";
  return csrfToken || "";
}

type Options = { method?: string; body?: unknown; headers?: Record<string, string>; signal?: AbortSignal };

export async function api<T = unknown>(path: string, opts: Options = {}, retried = false): Promise<T> {
  const method = (opts.method || "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json", ...(opts.headers || {}) };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && method !== "HEAD") headers["X-CSRF-Token"] = await ensureCsrf();
  let r: Response;
  try {
    r = await fetch(`${API}${path}`, {
      method,
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
      cache: "no-store",
      signal: opts.signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "network", "Can't reach the Publishing Studio API. Check that the backend is running.");
  }
  if (r.status === 204) return undefined as T;
  const text = await r.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!r.ok) {
    const e = (data || {}) as { code?: string; message?: string; field_errors?: Record<string, string>; request_id?: string };
    if (r.status === 403 && e.code === "csrf_failed" && !retried) {
      csrfToken = null;
      return api<T>(path, opts, true);
    }
    const fallback = r.status >= 500 ? "Something went wrong on the server. Try again." : `Request failed (${r.status}).`;
    throw new ApiError(r.status, e.code || `http_${r.status}`, e.message || fallback, e.field_errors || {}, e.request_id);
  }
  return data as T;
}

export function errorText(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Something went wrong.";
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}
