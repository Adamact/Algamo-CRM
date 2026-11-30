import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { INVITE_TOKEN_KEY } from '@/api/join';
import { mockApi, renderApp, signedInMember, testSession, unauthorized } from '@/test/renderApp';

const TOKEN = 'inbjudnings-token';
const INFO = '/api/invitations/inbjudnings-token';

const INVITATION = {
  organization: { name: 'Exempel Förening', slug: 'exempel' },
  role: 'member',
  email: 'ny@example.com',
  require_email_match: true,
  microsoft: true,
};

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

beforeEach(() => {
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AcceptInvitationPage', () => {
  it('shows one message for every bad link', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      [`GET ${INFO}`]: () =>
        Response.json({ error: { code: 'invitation_invalid' } }, { status: 404 }),
    });

    renderApp(`/invite/${TOKEN}`);

    expect(
      await screen.findByText(
        'Inbjudan är ogiltig eller har gått ut. Be en administratör om en ny länk.',
      ),
    ).toBeInTheDocument();
  });

  it('offers Microsoft, sign-in and a new account when signed out', async () => {
    let signedIn = false;
    const fetchMock = signedInMember('production', {
      'GET /api/auth/session': () => (signedIn ? Response.json(testSession()) : unauthorized()),
      [`GET ${INFO}`]: () => Response.json(INVITATION),
      [`POST ${INFO}/register`]: () => {
        signedIn = true;
        return Response.json({ organization_slug: 'exempel' });
      },
    });
    const { router } = renderApp(`/invite/${TOKEN}`);

    expect(
      await screen.findByText('Du är inbjuden till Exempel Förening som Medlem.'),
    ).toBeInTheDocument();
    expect(window.sessionStorage.getItem(INVITE_TOKEN_KEY)).toBe(TOKEN);
    expect(screen.getByRole('link', { name: 'Gå med med Microsoft' })).toHaveAttribute(
      'href',
      `/api/invitations/${TOKEN}/microsoft`,
    );
    expect(screen.getByRole('link', { name: 'Logga in' })).toHaveAttribute(
      'href',
      `/login?return_to=${encodeURIComponent(`/invite/${TOKEN}`)}`,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Skapa konto' }));
    expect(screen.getByText('E-postadress: ny@example.com')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Åsa Öberg' } });
    fireEvent.change(screen.getByLabelText('Lösenord'), {
      target: { value: 'ett långt lösenord' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Skapa konto och gå med' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/follow-ups'));
    const call = fetchMock.mock.calls.find(([url]) => url === `${INFO}/register`);
    expect(bodyOf(call?.[1])).toEqual({
      display_name: 'Åsa Öberg',
      password: 'ett långt lösenord',
    });
  });

  it('joins with the signed-in account', async () => {
    signedInMember('production', {
      [`GET ${INFO}`]: () => Response.json(INVITATION),
      [`POST ${INFO}/accept`]: () =>
        Response.json({ organization_slug: 'exempel', already_member: false }),
    });
    const { router } = renderApp(`/invite/${TOKEN}`);

    fireEvent.click(
      await screen.findByRole('button', { name: 'Gå med i Exempel Förening som Medlem' }),
    );

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/follow-ups'));
  });

  it('explains an email mismatch and offers to switch account', async () => {
    signedInMember('production', {
      [`GET ${INFO}`]: () => Response.json(INVITATION),
      [`POST ${INFO}/accept`]: () =>
        Response.json({ error: { code: 'invitation_email_mismatch' } }, { status: 403 }),
    });
    renderApp(`/invite/${TOKEN}`);

    fireEvent.click(
      await screen.findByRole('button', { name: 'Gå med i Exempel Förening som Medlem' }),
    );

    expect(
      await screen.findByText(
        'Den här inbjudan gäller ny@example.com, men du är inloggad som anna.berg@example.com.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Logga ut och byt konto' })).toBeInTheDocument();
  });

  it('offers a password account when the Microsoft tenant needs admin consent', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      [`GET ${INFO}`]: () => Response.json(INVITATION),
    });

    renderApp(`/invite/${TOKEN}?error=admin_consent_required`);

    expect(
      await screen.findByText(/kräver att en IT-administratör godkänner Älgamo CRM/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Gå med med Microsoft' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Lösenord')).toBeInTheDocument();
  });

  it('returns from Microsoft to the invite page with the kept token', async () => {
    window.sessionStorage.setItem(INVITE_TOKEN_KEY, TOKEN);
    mockApi({
      'GET /api/auth/session': unauthorized,
      [`GET ${INFO}`]: () => Response.json(INVITATION),
    });

    const { router } = renderApp('/invite-return?error=invitation_email_mismatch');

    await waitFor(() => expect(router.state.location.pathname).toBe(`/invite/${TOKEN}`));
    expect(router.state.location.search).toBe('?error=invitation_email_mismatch');
    expect(
      await screen.findByText(/annan e-postadress än ditt Microsoft-konto/),
    ).toBeInTheDocument();
  });
});

describe('ResetPasswordPage', () => {
  const RESET = '/api/auth/password-reset/aterstall';

  it('sets a new password', async () => {
    const fetchMock = mockApi({ [`POST ${RESET}`]: () => new Response(null, { status: 204 }) });
    renderApp('/reset-password/aterstall');

    fireEvent.change(await screen.findByLabelText('Nytt lösenord'), {
      target: { value: 'ett helt nytt lösenord' },
    });
    fireEvent.change(screen.getByLabelText('Upprepa lösenordet'), {
      target: { value: 'ett annat lösenord' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara lösenord' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Lösenorden matchar inte.');

    fireEvent.change(screen.getByLabelText('Upprepa lösenordet'), {
      target: { value: 'ett helt nytt lösenord' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara lösenord' }));

    expect(
      await screen.findByText('Lösenordet är bytt. Logga in med det nya lösenordet.'),
    ).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([url]) => url === RESET);
    expect(bodyOf(call?.[1])).toEqual({ password: 'ett helt nytt lösenord' });
  });

  it('says when the link is invalid', async () => {
    mockApi({
      [`POST ${RESET}`]: () =>
        Response.json({ error: { code: 'reset_link_invalid' } }, { status: 404 }),
    });
    renderApp('/reset-password/aterstall');

    fireEvent.change(await screen.findByLabelText('Nytt lösenord'), {
      target: { value: 'ett helt nytt lösenord' },
    });
    fireEvent.change(screen.getByLabelText('Upprepa lösenordet'), {
      target: { value: 'ett helt nytt lösenord' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara lösenord' }));

    expect(await screen.findByText('Länken är ogiltig eller har gått ut.')).toBeInTheDocument();
  });

  it('tells signed-out users where reset links come from', async () => {
    mockApi({
      'GET /api/auth/options': () => Response.json({ app_env: 'production', test_login: false }),
    });
    renderApp('/login');

    expect(
      await screen.findByText(
        'Glömt lösenordet? Kontakta din administratör för en återställningslänk.',
      ),
    ).toBeInTheDocument();
  });
});
