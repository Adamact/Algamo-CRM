import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { vi } from 'vitest';

import { routes } from '@/App';
import { createQueryClient } from '@/lib/queryClient';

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

/** The real routes in a memory router, starting at `path`, with a fresh query cache. */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = createQueryClient();
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { router, client };
}
