import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, ApiError } from '@/lib/api';

function mockFetch(response: Response) {
  const fn = vi.fn().mockResolvedValue(response);
  vi.stubGlobal('fetch', fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('api', () => {
  it('sends JSON on the same origin and parses the response', async () => {
    const fetchMock = mockFetch(Response.json({ status: 'ok' }));

    const result = await api<{ status: string }>('/health', { method: 'POST', json: { a: 1 } });

    expect(result).toEqual({ status: 'ok' });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/health');
    expect(init.credentials).toBe('same-origin');
    expect(init.body).toBe('{"a":1}');
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
    expect(new Headers(init.headers).get('X-CRM-Request')).toBe('1');
  });

  it('throws ApiError with code and request id', async () => {
    mockFetch(
      Response.json({ error: { code: 'internal_error', request_id: 'req-1' } }, { status: 500 }),
    );

    const error = await api('/boom').catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 500, code: 'internal_error', requestId: 'req-1' });
  });

  it('falls back to a generic code when the body is not JSON', async () => {
    mockFetch(new Response('Bad gateway', { status: 502, headers: { 'X-Request-ID': 'req-2' } }));

    await expect(api('/boom')).rejects.toMatchObject({
      status: 502,
      code: 'http_error',
      requestId: 'req-2',
    });
  });
});
