import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { createMemoryRouter, type RouteObject, RouterProvider } from 'react-router';
import { vi } from 'vitest';

import { createQueryClient } from '@/lib/queryClient';
import type { Session } from '@/lib/session';
import { routes as appRoutes } from '@/router';

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

/** Stub `fetch` with one handler per `METHOD /api/path`; anything else is a 404. */
export function mockApi(handlers: Record<string, Handler>) {
  const fn = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`;
    const handler = handlers[key];
    if (!handler) return Response.json({ error: { code: 'not_found' } }, { status: 404 });
    return handler(init);
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

export const unauthorized = () =>
  Response.json({ error: { code: 'unauthorized', request_id: 'r' } }, { status: 401 });

export const noContent = () => new Response(null, { status: 204 });

export function testSession(appEnv = 'production'): Session {
  return {
    user: {
      id: 'u1',
      email: 'anna.berg@example.com',
      display_name: 'Anna Berg',
      locale: 'sv',
    },
    app_env: appEnv,
  };
}

/** `window.matchMedia` that reports `matches` for every query (jsdom has none). */
export function mockMatchMedia(matches: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
}

/** The real routes in a memory router, starting at `path`, with a fresh query cache. */
export function renderApp(path: string, routes: RouteObject[] = appRoutes) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = createQueryClient();
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { router, client, container: result.container, unmount: result.unmount };
}
