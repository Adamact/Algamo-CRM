/** Error thrown for any non-2xx API response. The API returns codes, not Swedish sentences. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, requestId: string | null) {
    super(`API error ${status}: ${code}`);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

interface ErrorBody {
  error?: { code?: unknown; request_id?: unknown };
}

type JsonBody = Record<string, unknown> | unknown[];

export interface ApiRequestOptions extends Omit<RequestInit, 'body'> {
  json?: JsonBody;
}

/** Fetch `/api${path}` as JSON on the same origin. */
export async function api<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const { json, headers, ...init } = options;
  const requestHeaders = new Headers(headers);
  requestHeaders.set('Accept', 'application/json');
  if (json !== undefined) {
    requestHeaders.set('Content-Type', 'application/json');
  }

  const response = await fetch(`/api${path}`, {
    ...init,
    credentials: 'same-origin',
    headers: requestHeaders,
    body: json === undefined ? undefined : JSON.stringify(json),
  });

  if (!response.ok) {
    let code = 'http_error';
    let requestId = response.headers.get('X-Request-ID');
    try {
      const body = (await response.json()) as ErrorBody;
      if (typeof body.error?.code === 'string') code = body.error.code;
      if (typeof body.error?.request_id === 'string') requestId = body.error.request_id;
    } catch {
      // Body was not JSON; keep the defaults.
    }
    throw new ApiError(response.status, code, requestId);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
