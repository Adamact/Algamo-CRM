import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockApi, noContent, renderApp, unauthorized } from '@/test/renderApp';

const SESSION = {
  user: { id: 'u1', email: 'anna@example.com', display_name: 'Anna Berg', locale: 'sv' },
  app_env: 'test',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function fillAndSubmit(email: string, password: string) {
  fireEvent.change(screen.getByLabelText('E-postadress'), { target: { value: email } });
  fireEvent.change(screen.getByLabelText('Lösenord'), { target: { value: password } });
  fireEvent.click(screen.getByRole('button', { name: 'Logga in' }));
}

describe('LoginPage', () => {
  it('shows the Swedish login form without test login by default', async () => {
    mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'production', test_login: false }),
    });

    renderApp('/login');

    expect(
      await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('E-postadress')).toHaveAttribute('autocomplete', 'username');
    expect(screen.getByLabelText('Lösenord')).toHaveAttribute('type', 'password');
    expect(screen.getByRole('button', { name: 'Logga in' })).toBeDisabled();
    expect(screen.queryByText('Testinloggning – endast testmiljö')).not.toBeInTheDocument();
  });

  it('signs in and returns to the page the user came from', async () => {
    let signedIn = false;
    const fetchMock = mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': () => {
        signedIn = true;
        return noContent();
      },
      'GET /api/auth/session': () => (signedIn ? Response.json(SESSION) : unauthorized()),
    });
    const { router } = renderApp('/companies');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'ett långt lösenord');

    await waitFor(() => expect(router.state.location.pathname).toBe('/companies'));
    expect(await screen.findByText('Inloggad som Anna Berg')).toBeInTheDocument();
    const loginCall = fetchMock.mock.calls.find(([url]) => url === '/api/auth/login');
    expect(JSON.parse(String(loginCall?.[1]?.body))).toEqual({
      email: 'anna@example.com',
      password: 'ett långt lösenord',
    });
  });

  it('ignores a return_to that leaves the site', async () => {
    mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': noContent,
      'GET /api/auth/session': () => Response.json(SESSION),
    });
    const { router } = renderApp('/login?return_to=%2F%2Fevil.example');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'ett långt lösenord');

    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
  });

  it.each([
    [401, 'invalid_credentials', 'Fel e-postadress eller lösenord.'],
    [429, 'rate_limited', 'För många inloggningsförsök. Försök igen om en stund.'],
  ])('shows the catalog message for %i %s', async (status, code, message) => {
    mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': () => Response.json({ error: { code } }, { status }),
    });
    renderApp('/login');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'fel lösenord här');

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('offers test login when the server enables it', async () => {
    let signedIn = false;
    const fetchMock = mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'staging', test_login: true }),
      'POST /api/test/login': () => {
        signedIn = true;
        return noContent();
      },
      'GET /api/auth/session': () => (signedIn ? Response.json(SESSION) : unauthorized()),
    });
    const { router } = renderApp('/login');

    expect(await screen.findByText('Testinloggning – endast testmiljö')).toBeInTheDocument();
    const testEmail = screen.getAllByLabelText('E-postadress')[1]!;
    fireEvent.change(testEmail, { target: { value: 'anna@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Logga in som testanvändare' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/test/login')).toBe(true);
  });
});
