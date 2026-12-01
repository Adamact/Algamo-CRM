import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { itMailto, itMessage } from '@/features/mail/adminConsent';
import { mockApi, renderApp, signedInMember, unauthorized } from '@/test/renderApp';

const DOMAIN = 'student.universitet.example';
const URL =
  'https://login.microsoftonline.com/student.universitet.example/v2.0/adminconsent?client_id=x&state=y';
const SCOPES = ['openid', 'email', 'offline_access', 'User.Read', 'Mail.ReadWrite', 'profile'];
const LINK = { url: URL, domain: DOMAIN, scopes: SCOPES, privacy_policy_url: null };
const PUBLIC = 'POST /api/public/mail/admin-consent-link';
const OVERVIEW = 'GET /api/o/exempel/mail/admin-consent';
const ACCOUNT = 'GET /api/o/exempel/mail/account';

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function overview(extra: Record<string, unknown> = {}) {
  return {
    configured: true,
    reason: null,
    tenant_known: false,
    scopes: SCOPES,
    privacy_policy_url: null,
    consents: [],
    banner: false,
    ...extra,
  };
}

const notConnected = () =>
  Response.json({ state: 'not_connected', linked_here: false, needs_reauth: false, account: null });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the message for IT', () => {
  it('is in Swedish and English, lists the exact permissions and says mail is never sent', () => {
    const text = itMessage(LINK);

    expect(text).toContain('Älgamo Software AB (algamo.se)');
    expect(text).toContain('openid, email, offline_access, User.Read, Mail.ReadWrite, profile');
    expect(text).toContain('Appen ber aldrig om behörighet att skicka e-post');
    expect(text).toContain('The app never requests permission to send email');
    expect(text).toContain('Tjänsten driftas inom EU');
    expect(text).toContain('hosted in the EU');
    expect(text.split(URL)).toHaveLength(3); // the link once per language
    expect(text.match(new RegExp(DOMAIN.replaceAll('.', '\\.'), 'g'))).toHaveLength(4);
    expect(text).not.toContain('{{');
    expect(text).not.toMatch(/Integritetspolicy|Privacy policy/);
  });

  it('adds the privacy notice when one is configured', () => {
    const text = itMessage({ ...LINK, privacy_policy_url: 'https://policy.example/integritet' });

    expect(text).toContain('Integritetspolicy: https://policy.example/integritet');
    expect(text).toContain('Privacy policy: https://policy.example/integritet');
  });

  it('offers mailto only when the whole text fits', () => {
    // The bilingual text is longer than a mailto URL allows.
    expect(itMailto(LINK)).toBeNull();
  });
});

describe('PublicAdminConsentPage', () => {
  it('works signed out and gives the link and the message to copy', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const fetch = mockApi({
      'GET /api/auth/session': unauthorized,
      [PUBLIC]: () => Response.json(LINK),
    });
    renderApp('/admin-consent');

    expect(
      await screen.findByRole('heading', { name: 'Be IT godkänna Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Appen ber aldrig om behörighet att skicka e-post.'),
    ).toBeInTheDocument();
    const create = screen.getByRole('button', { name: 'Skapa länk till IT' });
    expect(create).toBeDisabled();
    fireEvent.change(
      screen.getByLabelText('Organisationens domän (t.ex. student.universitet.se)'),
      { target: { value: ` ${DOMAIN} ` } },
    );
    fireEvent.click(create);

    expect(await screen.findByDisplayValue(URL)).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url]) => url === '/api/public/mail/admin-consent-link');
    expect(bodyOf(call?.[1])).toEqual({ domain: DOMAIN });

    fireEvent.click(screen.getByRole('button', { name: 'Kopiera länk till IT-administratören' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(URL));
    fireEvent.click(screen.getByRole('button', { name: 'Kopiera meddelande till IT' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(itMessage(LINK)));
    expect(await screen.findByText('Kopierat')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Öppna i e-post' })).not.toBeInTheDocument();
  });

  it('explains a refused domain in Swedish', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      [PUBLIC]: () => Response.json({ error: { code: 'personal_account' } }, { status: 422 }),
    });
    renderApp('/admin-consent');

    fireEvent.change(
      await screen.findByLabelText('Organisationens domän (t.ex. student.universitet.se)'),
      { target: { value: 'outlook.com' } },
    );
    fireEvent.click(screen.getByRole('button', { name: 'Skapa länk till IT' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Personliga Microsoft-konton (t.ex. outlook.com och hotmail.com) behöver inget godkännande av IT. Anslut Outlook direkt.',
    );
  });

  it.each([
    ['?status=granted&domain=kar.example', 'Tack! Älgamo CRM är nu godkänt för kar.example.'],
    ['?status=granted', 'Tack! Älgamo CRM är nu godkänt för din organisation.'],
    ['?status=denied', 'Godkännandet avbröts och inget har ändrats.'],
    ['?status=invalid', 'Länken är ogiltig eller har gått ut. Be om en ny länk.'],
    ['', 'Länken är ogiltig eller har gått ut. Be om en ny länk.'],
  ])('tells the administrator the outcome (%s)', async (query, text) => {
    mockApi({ 'GET /api/auth/session': unauthorized });
    renderApp(`/admin-consent/result${query}`);

    expect(await screen.findByText(text, { exact: false })).toBeInTheDocument();
  });
});

describe('AdminConsentPage', () => {
  it('explains the reason from Microsoft and records the request', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: notConnected,
      [OVERVIEW]: () => Response.json(overview()),
      'POST /api/o/exempel/mail/admin-consent/link': () => Response.json(LINK),
    });
    renderApp('/o/exempel/settings/email/admin-consent?reason=request_sent');

    expect(
      await screen.findByRole('heading', {
        name: 'Din organisation kräver godkännande av en IT-administratör',
      }),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(
        'En begäran har skickats till din IT-avdelning. Du får besked från Microsoft när den är godkänd.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/Läsa e-post till och från organisationens kontakter/)).toBeVisible();
    expect(
      screen.getByText('Appen ber aldrig om behörighet att skicka e-post.'),
    ).toBeInTheDocument();
    // The member's own address suggests the domain.
    expect(
      screen.getByLabelText('Organisationens domän (t.ex. student.universitet.se)'),
    ).toHaveValue('example.com');
    fireEvent.click(screen.getByRole('button', { name: 'Skapa länk till IT' }));

    expect(await screen.findByDisplayValue(URL)).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url]) => url === '/api/o/exempel/mail/admin-consent/link');
    expect(bodyOf(call?.[1])).toEqual({ domain: 'example.com' });
  });

  it('needs no domain when the tenant is known and lists the requests', async () => {
    signedInMember('production', {
      [ACCOUNT]: notConnected,
      [OVERVIEW]: () =>
        Response.json(
          overview({
            reason: 'not_assigned',
            tenant_known: true,
            consents: [
              {
                id: 'c1',
                tenant_domain: DOMAIN,
                tenant_known: true,
                status: 'requested',
                granted_at: null,
              },
            ],
          }),
        ),
    });
    renderApp('/o/exempel/settings/email/admin-consent');

    expect(
      await screen.findByText('IT behöver även tilldela appen till dig och dina kollegor.'),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText('Organisationens domän (t.ex. student.universitet.se)'),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Skapa länk till IT' })).toBeEnabled();
    expect(screen.getByText(DOMAIN)).toBeInTheDocument();
    expect(screen.getByText('Väntar på IT')).toBeInTheDocument();
  });
});

describe('AdminConsentBanner', () => {
  it('announces the approval to the affected member on every page', async () => {
    signedInMember('production', {
      [ACCOUNT]: notConnected,
      [OVERVIEW]: () => Response.json(overview({ banner: true })),
    });
    renderApp('/o/exempel/trash');

    expect(
      await screen.findByText('IT har godkänt Älgamo CRM – anslut Outlook nu'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Anslut Outlook' })).toBeInTheDocument();
  });

  it('stays hidden for everyone else and never asks when a mailbox works', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () =>
        Response.json({
          state: 'connected',
          linked_here: true,
          needs_reauth: false,
          account: { id: 'a', provider: 'microsoft', email_address: 'k@exempel.example' },
        }),
      [OVERVIEW]: () => Response.json(overview({ banner: true })),
    });
    renderApp('/o/exempel/trash');

    await screen.findByRole('heading', { name: 'Papperskorg' });
    await waitFor(() =>
      expect(fetch.mock.calls.some(([url]) => url === '/api/o/exempel/mail/account')).toBe(true),
    );
    expect(screen.queryByText('IT har godkänt Älgamo CRM – anslut Outlook nu')).toBeNull();
    expect(fetch.mock.calls.some(([url]) => url === '/api/o/exempel/mail/admin-consent')).toBe(
      false,
    );
  });
});
