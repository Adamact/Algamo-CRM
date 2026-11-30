import { screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/lib/api';
import { mockApi, renderApp, testSession, unauthorized } from '@/test/renderApp';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('App routes', () => {
  it('starts on the follow-up page', async () => {
    mockApi({ 'GET /api/auth/session': () => Response.json(testSession()) });

    const { router } = renderApp('/');

    expect(await screen.findByRole('heading', { name: 'Uppföljning' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/follow-ups');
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
      'GET /api/auth/session': () => (signedIn ? Response.json(testSession()) : unauthorized()),
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'GET /api/companies': unauthorized,
    });
    const { router, client } = renderApp('/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    signedIn = false;
    await client
      .fetchQuery({ queryKey: ['companies'], queryFn: () => api('/companies') })
      .catch(() => undefined);

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('?return_to=%2Fcompanies');
  });
});
