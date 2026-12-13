import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { NewsletterSignup, SignupEndpoint } from '@/api/newsletterSignup';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/settings/newsletter/signup-endpoints';
const PAGE = '/o/exempel/settings/newsletter-signup';
// Fictional (R2), low entropy: what the API answers once after a create or a rotation.
const FIRST = 'fiktiv-hemlighet-ett-ett-ett';
const SECOND = 'fiktiv-hemlighet-tva-tva-tva';
const DEFAULT_TEXT = /^Ja, jag vill få Älgamos nyhetsbrev om leverantörsfakturor/;

function endpoint(extra: Partial<SignupEndpoint> = {}): SignupEndpoint {
  return {
    id: 'e1',
    name: 'Nyhetsbrev – exempel.se',
    url: 'https://crm.exempel.se/api/public/newsletter/signup/e1',
    consent_text: 'Ja, jag vill få nyhetsbrevet.',
    consent_text_version: 1,
    doi_template_ref: '12',
    redirect_url: 'https://exempel.se/tack',
    is_active: true,
    previous_secret_valid_until: null,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...extra,
  };
}

function signup(extra: Partial<NewsletterSignup> = {}): NewsletterSignup {
  return {
    id: 's1',
    status: 'confirmed',
    error: null,
    received_at: '2026-12-12T09:00:00Z',
    processed_at: '2026-12-12T09:00:05Z',
    person_id: 'p1',
    person_name: 'Karin Exempelsson',
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

function cacheText(client: ReturnType<typeof renderApp>['client']): string {
  return client
    .getQueryCache()
    .getAll()
    .map((query) => JSON.stringify(query.state.data ?? null))
    .join('');
}

const NO_SIGNUPS = () => Response.json({ signups: [] });

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

beforeEach(() => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn(() => Promise.resolve()) },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Nyhetsbrev → Anmälningsformulär (#147)', () => {
  it('creates an endpoint and shows its secret exactly once', async () => {
    let endpoints: SignupEndpoint[] = [];
    const create = vi.fn((init?: RequestInit) => {
      endpoints = [endpoint({ ...bodyOf(init) })];
      return Response.json({ endpoint: endpoints[0], secret: FIRST }, { status: 201 });
    });
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints }),
      [`POST ${BASE}`]: create,
      [`GET ${BASE}/e1/signups`]: NO_SIGNUPS,
    });
    const { client } = renderApp(PAGE);

    expect(await screen.findByText('Inga anmälningsformulär än.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Nytt anmälningsformulär' }));
    const dialog = screen.getByRole('dialog', { name: 'Nytt anmälningsformulär' });
    // New endpoints start from #143's default text, which the admin may edit.
    expect((within(dialog).getByLabelText('Samtyckestext') as HTMLTextAreaElement).value).toMatch(
      DEFAULT_TEXT,
    );
    fireEvent.change(within(dialog).getByLabelText('Namn'), {
      target: { value: 'Nyhetsbrev – exempel.se' },
    });
    fireEvent.change(within(dialog).getByLabelText('Bekräftelsemall i e-posttjänsten'), {
      target: { value: '12' },
    });
    fireEvent.change(within(dialog).getByLabelText('Sida efter bekräftelse'), {
      target: { value: 'https://exempel.se/tack' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(bodyOf(create.mock.calls[0]?.[0])).toMatchObject({
      name: 'Nyhetsbrev – exempel.se',
      doi_template_ref: '12',
      redirect_url: 'https://exempel.se/tack',
      is_active: true,
    });
    const secret = await screen.findByRole('dialog', {
      name: 'Hemlighet för Nyhetsbrev – exempel.se',
    });
    expect(secret).toHaveAccessibleDescription(
      'Hemligheten visas bara nu. Spara den i webbplatsens servermiljö – aldrig i webbläsarkod.',
    );
    expect(within(secret).getByText(FIRST)).toBeInTheDocument();
    expect(within(secret).getByRole('link', { name: /Så kopplar webbplatsen/ })).toHaveAttribute(
      'href',
      expect.stringContaining('docs/integrations/newsletter-signup.md'),
    );
    fireEvent.click(within(secret).getByRole('button', { name: 'Kopiera' }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith(FIRST));
    expect(cacheText(client)).not.toContain(FIRST);

    fireEvent.click(within(secret).getByRole('button', { name: 'Klar' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.innerHTML).not.toContain(FIRST);
    expect(cacheText(client)).not.toContain(FIRST);
    expect(
      await screen.findByRole('region', { name: 'Nyhetsbrev – exempel.se' }),
    ).toBeInTheDocument();
  });

  it('rotates the secret after a confirmation and says the old one works for 24 h', async () => {
    const rotate = vi.fn(() =>
      Response.json({
        endpoint: endpoint({ previous_secret_valid_until: '2026-12-14T09:00:00Z' }),
        secret: SECOND,
      }),
    );
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints: [endpoint()] }),
      [`POST ${BASE}/e1/rotate-secret`]: rotate,
      [`GET ${BASE}/e1/signups`]: NO_SIGNUPS,
    });
    const { client } = renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Nyhetsbrev – exempel.se' });
    fireEvent.click(within(card).getByRole('button', { name: 'Skapa ny hemlighet' }));
    const confirm = screen.getByRole('alertdialog', {
      name: 'Skapa ny hemlighet för Nyhetsbrev – exempel.se?',
    });
    expect(within(confirm).getByText(/Den gamla fortsätter att gälla i 24 timmar/)).toBeVisible();
    expect(rotate).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Skapa ny hemlighet' }));

    const secret = await screen.findByRole('dialog', {
      name: 'Hemlighet för Nyhetsbrev – exempel.se',
    });
    expect(rotate).toHaveBeenCalledTimes(1);
    expect(within(secret).getByText(SECOND)).toBeInTheDocument();
    expect(
      within(secret).getByText(/Den tidigare hemligheten gäller till .* \(24 timmar\)/),
    ).toBeInTheDocument();
    fireEvent.click(within(secret).getByRole('button', { name: 'Klar' }));
    expect(document.body.innerHTML).not.toContain(SECOND);
    expect(cacheText(client)).not.toContain(SECOND);
  });

  it('refuses a non-https redirect before sending and shows the server 422 inline', async () => {
    const patch = vi.fn(() =>
      Response.json(
        { error: { code: 'invalid_field', field: 'redirect_url', reason: 'https_required' } },
        { status: 422 },
      ),
    );
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints: [endpoint()] }),
      [`PATCH ${BASE}/e1`]: patch,
      [`GET ${BASE}/e1/signups`]: NO_SIGNUPS,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Nyhetsbrev – exempel.se' });
    fireEvent.click(within(card).getByRole('button', { name: 'Ändra Nyhetsbrev – exempel.se' }));
    const dialog = screen.getByRole('dialog', { name: 'Ändra anmälningsformulär' });
    const redirect = within(dialog).getByLabelText('Sida efter bekräftelse');
    fireEvent.change(redirect, { target: { value: 'http://exempel.se/tack' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Ange en adress som börjar med https://.',
    );
    expect(redirect).toHaveAttribute('aria-invalid', 'true');
    expect(patch).not.toHaveBeenCalled();

    // A URL the browser accepts but the server does not: its message, at the field.
    fireEvent.change(redirect, { target: { value: 'https://exempel.se./tack' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Ange en https-adress med ett domännamn.',
    );
  });

  it('shows the new consent text version after a save', async () => {
    let current = endpoint();
    const patch = vi.fn((init?: RequestInit) => {
      current = endpoint({ ...bodyOf(init), consent_text_version: 2 });
      return Response.json({ endpoint: current });
    });
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints: [current] }),
      [`PATCH ${BASE}/e1`]: patch,
      [`GET ${BASE}/e1/signups`]: NO_SIGNUPS,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Nyhetsbrev – exempel.se' });
    expect(within(card).getByText('Version 1')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Ändra Nyhetsbrev – exempel.se' }));
    const dialog = screen.getByRole('dialog', { name: 'Ändra anmälningsformulär' });
    expect(within(dialog).queryByText(/Ändrad text får ett nytt versionsnummer/)).toBeNull();
    fireEvent.change(within(dialog).getByLabelText('Samtyckestext'), {
      target: { value: 'Ja, jag vill få nyhetsbrevet varje månad.' },
    });
    expect(
      within(dialog).getByText(
        'Ändrad text får ett nytt versionsnummer. Tidigare samtycken behåller sin ursprungliga text.',
      ),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(
      await screen.findByText('Anmälningsformuläret är sparat. Samtyckestexten har nu version 2.'),
    ).toBeInTheDocument();
    expect(await within(card).findByText('Version 2')).toBeInTheDocument();
  });

  it('logs recent signups with a Swedish status and the contact by name, never an address', async () => {
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints: [endpoint()] }),
      [`GET ${BASE}/e1/signups`]: () =>
        Response.json({
          signups: [
            signup(),
            signup({ id: 's2', status: 'doi_started', person_name: 'Olle Prov', person_id: 'p2' }),
            signup({
              id: 's3',
              status: 'rejected',
              error: 'honeypot',
              person_id: null,
              person_name: null,
            }),
            signup({ id: 's4', status: 'failed', error: 'esp:auth_failed', person_id: 'p3' }),
          ],
        }),
    });
    renderApp(PAGE);

    const log = await screen.findByRole('table', { name: 'Senaste anmälningar' });
    const rows = within(log).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(4);
    expect(within(rows[0]!).getByText('Bekräftad')).toBeInTheDocument();
    expect(within(rows[0]!).getByRole('link', { name: 'Karin Exempelsson' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p1',
    );
    expect(within(rows[1]!).getByText('Bekräftelse skickad av e-posttjänsten')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Avvisad')).toBeInTheDocument();
    expect(within(rows[2]!).getByText(/fällan för robotar/)).toBeInTheDocument();
    expect(within(rows[2]!).queryByRole('link')).toBeNull();
    expect(within(rows[3]!).getByText(/e-posttjänsten svarade med ett fel/)).toBeInTheDocument();
    // The app shell shows the signed-in user; the page itself shows no address.
    const card = screen.getByRole('region', { name: 'Nyhetsbrev – exempel.se' });
    expect(card.textContent).not.toMatch(/@/);
  });

  it('keeps each organization in its own query keys', async () => {
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ endpoints: [endpoint()] }),
      [`GET ${BASE}/e1/signups`]: NO_SIGNUPS,
    });
    const { client } = renderApp(PAGE);

    await screen.findByText('Inga anmälningar än.');
    const keys = client
      .getQueryCache()
      .getAll()
      .map((query) => query.queryKey)
      .filter((key) => key.includes('signup-endpoints'));
    expect(keys).toHaveLength(2);
    for (const key of keys) expect(key.slice(0, 2)).toEqual(['org', 'exempel']);
  });

  it('is hidden from and blocked for members', async () => {
    const read = vi.fn(() => Response.json({ endpoints: [] }));
    signedInMember('production', {
      'GET /api/o/exempel/context': MEMBER,
      [`GET ${BASE}`]: read,
    });
    renderApp(PAGE);

    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(within(nav).queryByRole('link', { name: /Anmälningsformulär/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Nytt anmälningsformulär' })).toBeNull();
    expect(read).not.toHaveBeenCalled();
  });

  it('says so when the API refuses with 403', async () => {
    signedInMember('production', {
      [`GET ${BASE}`]: () => Response.json({ error: { code: 'forbidden' } }, { status: 403 }),
    });
    renderApp(PAGE);

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByRole('region')).toBeNull();
  });
});
