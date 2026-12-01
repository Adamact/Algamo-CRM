import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { noContent, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/email-templates';

function template(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name: 'Första kontakt',
    purpose: 'outreach',
    attempt_number: null,
    language: 'sv',
    subject: 'Hej {kontakt.fornamn}',
    body: 'Hej {kontakt.fornamn},\n\nVi hörs!',
    is_default: true,
    created_at: '2026-11-30T10:00:00Z',
    updated_at: '2026-11-30T12:00:00Z',
    updated_by_user_id: 'u2',
    deleted_at: null,
    ...extra,
  };
}

const MEMBERS = {
  members: [{ id: 'm2', user_id: 'u2', name: 'Karin Söderberg', status: 'active' }],
};

function handlers(
  templates: unknown[],
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return {
    [`GET ${BASE}`]: () => Response.json({ templates }),
    'GET /api/o/exempel/members': () => Response.json(MEMBERS),
    'GET /api/o/exempel/mail/account': () =>
      Response.json({
        state: 'not_connected',
        account: null,
        linked_here: false,
        link_id: null,
        needs_reauth: false,
      }),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('EmailTemplatesPage', () => {
  it('lists templates with purpose, language, default, time and editor', async () => {
    signedInMember('production', handlers([template('t1')]));
    renderApp('/o/exempel/settings/email-templates');

    expect(await screen.findByRole('heading', { name: 'E-postmallar' })).toBeInTheDocument();
    const row = (await screen.findByRole('button', { name: 'Första kontakt' })).closest('tr')!;
    expect(within(row).getByText('Första kontakt', { selector: 'td' })).toBeInTheDocument();
    expect(within(row).getByText('Svenska')).toBeInTheDocument();
    expect(within(row).getByText('Standard')).toBeInTheDocument();
    expect(within(row).getByText('2026-11-30 13:00')).toBeInTheDocument();
    expect(await within(row).findByText('Karin Söderberg')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'E-postmallar' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('shows the empty state with Ny mall', async () => {
    signedInMember('production', handlers([]));
    renderApp('/o/exempel/settings/email-templates');

    expect(
      await screen.findByText(
        'Inga mallar ännu. Skapa din första mall för att snabba upp utskicken.',
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Ny mall' }).length).toBeGreaterThan(0);
  });

  it('duplicates a template', async () => {
    const fetch = signedInMember(
      'production',
      handlers([template('t1')], {
        [`POST ${BASE}/t1/duplicate`]: () =>
          Response.json(
            { template: template('t2', { name: 'Första kontakt (kopia)' }) },
            { status: 201 },
          ),
      }),
    );
    renderApp('/o/exempel/settings/email-templates');

    fireEvent.click(await screen.findByRole('button', { name: 'Duplicera Första kontakt' }));
    expect(await screen.findByText('Mallen har duplicerats.')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      `${BASE}/t1/duplicate`,
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('deletes after a confirmation and restores from the Papperskorg', async () => {
    const fetch = signedInMember(
      'production',
      handlers([template('t1')], {
        [`DELETE ${BASE}/t1`]: noContent,
        [`GET ${BASE}?include_deleted=true`]: () =>
          Response.json({
            templates: [
              template('t9', { name: 'Gammal mall', deleted_at: '2026-11-29T10:00:00Z' }),
            ],
          }),
        [`POST ${BASE}/t9/restore`]: () => Response.json({ template: template('t9') }),
      }),
    );
    renderApp('/o/exempel/settings/email-templates');

    fireEvent.click(await screen.findByRole('button', { name: 'Ta bort Första kontakt' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Ta bort mallen Första kontakt?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ta bort' }));
    expect(await screen.findByText('Mallen har flyttats till papperskorgen.')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(`${BASE}/t1`, expect.objectContaining({ method: 'DELETE' }));

    fireEvent.click(screen.getByRole('checkbox', { name: 'Papperskorg' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Återställ Gammal mall' }));
    expect(await screen.findByText('Mallen har återställts.')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      `${BASE}/t9/restore`,
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('creates a template and opens it', async () => {
    const fetch = signedInMember(
      'production',
      handlers([], {
        [`GET ${BASE}/variables`]: () => Response.json({ variables: [] }),
        [`POST ${BASE}/preview`]: () =>
          Response.json({
            subject: 'Hej',
            body_text: 'Hej',
            body_html: '<p>Hej</p>',
            missing: [],
            unknown: [],
          }),
        [`POST ${BASE}`]: () =>
          Response.json(
            { template: template('t5', { name: 'Ny sponsorförfrågan' }) },
            { status: 201 },
          ),
      }),
    );
    renderApp('/o/exempel/settings/email-templates?mall=ny');

    fireEvent.change(await screen.findByLabelText('Namn'), {
      target: { value: 'Ny sponsorförfrågan' },
    });
    fireEvent.change(screen.getByLabelText('Ämne'), { target: { value: 'Hej' } });
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    expect(await screen.findByText('Mallen har sparats.')).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url, init]) => url === BASE && init?.method === 'POST');
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      name: 'Ny sponsorförfrågan',
      purpose: 'outreach',
      language: 'sv',
      subject: 'Hej',
      body: 'Hej',
    });
  });

  it('read-only members see no save, delete or restore actions', async () => {
    const readOnly = {
      ...TEST_ORG,
      membership: { role: 'read_only', title: null },
      permissions: ['records.read', 'members.read'],
    };
    signedInMember(
      'production',
      handlers([template('t1')], {
        'GET /api/o/exempel/context': () => Response.json(readOnly),
        [`GET ${BASE}?include_deleted=true`]: () =>
          Response.json({
            templates: [
              template('t1'),
              template('t9', { name: 'Gammal mall', deleted_at: '2026-11-29T10:00:00Z' }),
            ],
          }),
        [`GET ${BASE}/variables`]: () => Response.json({ variables: [] }),
        [`POST ${BASE}/preview`]: () =>
          Response.json({
            subject: 'Hej',
            body_text: 'Hej',
            body_html: '<p>Hej</p>',
            missing: [],
            unknown: [],
          }),
      }),
    );
    renderApp('/o/exempel/settings/email-templates');

    expect(await screen.findByRole('button', { name: 'Första kontakt' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ny mall' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Ta bort Första kontakt' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Duplicera Första kontakt' }),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Papperskorg' }));
    expect(await screen.findByText('Gammal mall')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Återställ Gammal mall' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Första kontakt' }));
    expect(await screen.findByTestId('template-preview')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText('Namn')).toBeDisabled());
  });
});
