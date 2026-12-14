import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import {
  createMemoryRouter,
  type InitialEntry,
  type RouteObject,
  RouterProvider,
} from 'react-router';
import { vi } from 'vitest';

import { createQueryClient } from '@/lib/queryClient';
import type { Session } from '@/lib/session';
import { routes as appRoutes } from '@/router';

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

/**
 * Stub `fetch` with one handler per `METHOD /api/path`; anything else is a 404. A request
 * with a query string falls back to a handler for its bare path (e.g. the record table's
 * searches and sorts).
 */
export function mockApi(handlers: Record<string, Handler>) {
  const fn = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`;
    const handler = handlers[key] ?? handlers[key.split('?')[0] ?? key];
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
      locale: null,
    },
    app_env: appEnv,
  };
}

/**
 * `GET /api/auth/session` for a member who chose English (#134): pass it as the handler to
 * render the app in English. Restore Swedish in `afterEach` (`i18n.changeLanguage('sv')`).
 */
export const englishSession = () => {
  const session = testSession();
  return Response.json({ ...session, user: { ...session.user, locale: 'en' } });
};

export const TEST_ORG = {
  organization: {
    id: 'o1',
    name: 'Exempel Förening',
    slug: 'exempel',
    kind: 'association',
    locale: 'sv',
    time_zone: 'Europe/Stockholm',
    currency: 'SEK',
    accent_color: 'slate',
  },
  membership: { role: 'admin', title: null },
  permissions: [
    'api_keys.manage',
    'audit.read',
    'gdpr.erase',
    'handover.any',
    'handover.own',
    'import',
    'members.invite',
    'members.manage',
    'members.read',
    'org.settings.update',
    'records.delete',
    'records.export',
    'export',
    'records.read',
    'records.restore_any',
    'records.restore_own',
    'records.write',
    'trash.read_all',
    'trash.read_own',
  ],
};

/** A signed-in member of TEST_ORG (`/o/exempel/...`), plus any extra handlers. */
export function signedInMember(
  appEnv = 'production',
  extra: Record<string, Handler> = {},
): ReturnType<typeof mockApi> {
  return mockApi({
    'GET /api/auth/session': () => Response.json(testSession(appEnv)),
    'GET /api/auth/options': () => Response.json({ app_env: appEnv, test_login: false }),
    'GET /api/o/exempel/context': () => Response.json(TEST_ORG),
    'GET /api/me/organizations': () =>
      Response.json({
        organizations: [
          { id: 'o1', name: 'Exempel Förening', slug: 'exempel', role: 'admin', status: 'active' },
        ],
        last_active_organization_id: 'o1',
      }),
    // The sidebar's bell and badges (#96): nothing unread unless a test says so.
    'GET /api/o/exempel/notifications/summary': () =>
      Response.json({ unread: 0, badges: { follow_ups: 0, tasks: 0 } }),
    ...extra,
  });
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

/**
 * The real routes in a memory router, starting at `path` (a location with `state` too),
 * with a fresh query cache.
 */
export function renderApp(path: InitialEntry, routes: RouteObject[] = appRoutes) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = createQueryClient();
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { router, client, container: result.container, unmount: result.unmount };
}
