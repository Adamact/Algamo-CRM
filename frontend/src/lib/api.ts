/** Error thrown for any non-2xx API response. The API returns codes, not Swedish sentences. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  /** Extra fields next to the code, e.g. `organization_name` for `membership_deactivated`. */
  readonly details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    requestId: string | null,
    details: Record<string, unknown> = {},
  ) {
    super(`API error ${status}: ${code}`);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

interface ErrorBody {
  error?: { code?: unknown; request_id?: unknown; [key: string]: unknown };
}

type JsonBody = Record<string, unknown> | unknown[];

export interface ApiRequestOptions extends Omit<RequestInit, 'body'> {
  json?: JsonBody;
  /** A raw body (a file upload, #122); set its Content-Type in `headers`. */
  body?: Blob;
}

type RateLimitListener = (retryAfterSeconds: number | null) => void;
const rateLimitListeners = new Set<RateLimitListener>();

/**
 * Called on every 429 `rate_limited` answer (#109); the ToastProvider shows "För många
 * förfrågningar. Försök igen om en stund." Returns the unsubscribe function.
 */
export function onRateLimited(listener: RateLimitListener): () => void {
  rateLimitListeners.add(listener);
  return () => {
    rateLimitListeners.delete(listener);
  };
}

/** Fetch `/api${path}` as JSON on the same origin. */
export async function api<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const { json, body, headers, ...init } = options;
  const requestHeaders = new Headers(headers);
  requestHeaders.set('Accept', 'application/json');
  // CSRF (#103): the API refuses unsafe requests without it; another site cannot send it
  // without a CORS preflight, which the API never allows.
  requestHeaders.set('X-CRM-Request', '1');
  if (json !== undefined) {
    requestHeaders.set('Content-Type', 'application/json');
  }

  const response = await fetch(`/api${path}`, {
    ...init,
    credentials: 'same-origin',
    headers: requestHeaders,
    body: json === undefined ? body : JSON.stringify(json),
  });

  if (!response.ok) {
    let code = 'http_error';
    let requestId = response.headers.get('X-Request-ID');
    let details: Record<string, unknown> = {};
    try {
      const body = (await response.json()) as ErrorBody;
      if (body.error && typeof body.error === 'object') {
        const { code: bodyCode, request_id: bodyRequestId, ...rest } = body.error;
        if (typeof bodyCode === 'string') code = bodyCode;
        if (typeof bodyRequestId === 'string') requestId = bodyRequestId;
        details = rest;
      }
    } catch {
      // Body was not JSON; keep the defaults.
    }
    if (response.status === 429 && code === 'rate_limited') {
      const retryAfter = Number(response.headers.get('Retry-After'));
      for (const listener of rateLimitListeners) {
        listener(Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null);
      }
    }
    throw new ApiError(response.status, code, requestId, details);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
