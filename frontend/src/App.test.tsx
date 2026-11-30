import { screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockApi, renderApp, unauthorized } from '@/test/renderApp';

const SESSION = {
  user: { id: 'u1', email: 'anna@example.com', display_name: 'Anna Berg', locale: 'sv' },
  app_env: 'test',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('App', () => {
  it('shows the start page to a signed-in user', async () => {
    mockApi({ 'GET /api/auth/session': () => Response.json(SESSION) });

    renderApp('/');

    expect(await screen.findByRole('heading', { name: 'Älgamo CRM' })).toBeInTheDocument();
    expect(screen.getByText('Inloggad som Anna Berg')).toBeInTheDocument();
  });

  it('sends an anonymous user to /login with the page to return to', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
    });

    const { router } = renderApp('/companies?q=a');

    expect(
      await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(router.state.location.search).toBe('?return_to=%2Fcompanies%3Fq%3Da');
  });

  it('sends the user to /login when any request returns 401', async () => {
    let signedIn = true;
    mockApi({
      'GET /api/auth/session': () => (signedIn ? Response.json(SESSION) : unauthorized()),
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'GET /api/companies': unauthorized,
    });
    const { router, client } = renderApp('/companies');
    await screen.findByRole('heading', { name: 'Älgamo CRM' });

    signedIn = false;
    await client
      .fetchQuery({
        queryKey: ['companies'],
        queryFn: async () => {
          const { api } = await import('@/lib/api');
          return api('/companies');
        },
      })
      .catch(() => undefined);

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('?return_to=%2Fcompanies');
  });
});
