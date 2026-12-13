import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockApi, noContent, renderApp, signedInMember, unauthorized } from '@/test/renderApp';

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
    const fetchMock = signedInMember('test', {
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': () => {
        signedIn = true;
        return noContent();
      },
      'GET /api/auth/session': () => (signedIn ? Response.json(SESSION) : unauthorized()),
    });
    const { router } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'ett långt lösenord');

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/companies'));
    expect(await screen.findByRole('heading', { name: 'Företag' })).toBeInTheDocument();
    const loginCall = fetchMock.mock.calls.find(([url]) => url === '/api/auth/login');
    expect(JSON.parse(String(loginCall?.[1]?.body))).toEqual({
      email: 'anna@example.com',
      password: 'ett långt lösenord',
    });
  });

  it('ignores a return_to that leaves the site', async () => {
    signedInMember('test', {
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': noContent,
      'GET /api/auth/session': () => Response.json(SESSION),
    });
    const { router } = renderApp('/login?return_to=%2F%2Fevil.example');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'ett långt lösenord');

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/follow-ups'));
  });

  it('says how many minutes a locked account must wait', async () => {
    mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
      'POST /api/auth/login': () =>
        Response.json(
          { error: { code: 'login_locked', retry_after_minutes: 30 } },
          { status: 429 },
        ),
    });
    renderApp('/login');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    fillAndSubmit('anna@example.com', 'ett långt lösenord');

    expect(
      await screen.findByText(
        'För många misslyckade inloggningsförsök. Försök igen om 30 minuter.',
      ),
    ).toBeInTheDocument();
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
    const fetchMock = signedInMember('staging', {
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

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/follow-ups'));
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/test/login')).toBe(true);
  });

  it('offers Microsoft sign-in above the password form when configured', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: true }),
    });
    renderApp('/login?return_to=%2Fcompanies');

    const link = await screen.findByRole('link', { name: 'Logga in med Microsoft' });
    expect(link).toHaveAttribute('href', '/api/auth/microsoft/start?return_to=%2Fcompanies');
    expect(screen.getByText('eller')).toBeInTheDocument();
  });

  it('hides Microsoft sign-in when it is not configured', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: false }),
    });
    renderApp('/login');
    await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' });

    expect(screen.queryByRole('link', { name: 'Logga in med Microsoft' })).not.toBeInTheDocument();
  });

  it.each([
    [
      'no_account',
      'Du har inget konto i Älgamo CRM. Be en administratör i din organisation att bjuda in dig.',
    ],
    [
      'unverified_email',
      'Vi kunde inte bekräfta din e-postadress hos Microsoft. Kontakta en administratör.',
    ],
    ['state_invalid', 'Inloggningen med Microsoft misslyckades. Försök igen.'],
    ['<script>', 'Inloggningen med Microsoft misslyckades. Försök igen.'],
  ])('shows the message for a failed Microsoft sign-in (%s)', async (code, message) => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: true }),
    });
    renderApp(`/login?error=${encodeURIComponent(code)}`);

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('offers Google sign-in next to Microsoft when configured (#124)', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: true, google: true }),
    });
    renderApp('/login?return_to=%2Fcompanies');

    const link = await screen.findByRole('link', { name: 'Logga in med Google' });
    expect(link).toHaveAttribute('href', '/api/auth/google/start?return_to=%2Fcompanies');
    expect(screen.getByRole('link', { name: 'Logga in med Microsoft' })).toBeInTheDocument();
    expect(screen.getAllByText('eller')).toHaveLength(1);
  });

  it('offers Google sign-in alone when only Google is configured', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: false, google: true }),
    });
    renderApp('/login');

    expect(await screen.findByRole('link', { name: 'Logga in med Google' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Logga in med Microsoft' })).not.toBeInTheDocument();
    expect(screen.getByText('eller')).toBeInTheDocument();
  });

  it('hides Google sign-in when GOOGLE_CLIENT_ID is not set', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: true }),
    });
    renderApp('/login');
    await screen.findByRole('link', { name: 'Logga in med Microsoft' });

    expect(screen.queryByRole('link', { name: 'Logga in med Google' })).not.toBeInTheDocument();
  });

  it.each([
    ['no_invitation', 'Du har ingen inbjudan till Älgamo CRM'],
    [
      'google_unverified_email',
      'Vi kunde inte bekräfta din e-postadress hos Google. Kontakta en administratör.',
    ],
    [
      'google_unverified_domain',
      'Google kan inte intyga att adressen är din, eftersom den inte är en Gmail- eller Google Workspace-adress. Logga in med Microsoft eller med lösenord i stället.',
    ],
    ['google_state_invalid', 'Inloggningen med Google misslyckades. Försök igen.'],
    ['google_denied', 'Inloggningen med Google misslyckades. Försök igen.'],
  ])('shows the message for a failed Google sign-in (%s)', async (code, message) => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, google: true }),
    });
    renderApp(`/login?error=${encodeURIComponent(code)}`);

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('links IT admins to the consent instructions when consent is required', async () => {
    mockApi({
      'GET /api/auth/options': () =>
        Response.json({ app_env: 'production', test_login: false, microsoft: true }),
    });
    renderApp('/login?error=consent_required');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Din organisation kräver att en IT-administratör godkänner appen innan du kan logga in.',
    );
    expect(
      screen.getByRole('link', { name: 'Instruktioner för IT-administratören' }),
    ).toHaveAttribute('href', expect.stringContaining('docs/entra-admin-consent.md'));
  });
});
