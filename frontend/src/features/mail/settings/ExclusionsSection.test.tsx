import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { noContent, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/mail/exclusions';

function exclusion(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    scope: 'personal',
    pattern: 'rut@exempel-revisor.test',
    reason: 'Revisorn',
    purge_status: 'done',
    purged_count: 0,
    created_at: '2026-11-30T12:00:00Z',
    ...extra,
  };
}

function handlers(list: unknown[], extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    'GET /api/o/exempel/mail/account': () =>
      Response.json({
        state: 'not_connected',
        account: null,
        linked_here: false,
        link_id: null,
        needs_reauth: false,
        sync_enabled: false,
        sync_failing: false,
      }),
    'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
    [`GET ${BASE}`]: () => Response.json({ exclusions: list }),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ExclusionsSection (#78)', () => {
  it('lists the personal exclusions with the help text', async () => {
    signedInMember('production', handlers([exclusion('e1')]));
    renderApp('/o/exempel/settings/email');

    const list = await screen.findByRole('list', { name: 'Adresser som aldrig synkas' });
    expect(within(list).getByText('rut@exempel-revisor.test')).toBeInTheDocument();
    expect(
      screen.getByText('Gäller bara din egen brevlåda i Exempel Förening.'),
    ).toBeInTheDocument();
  });

  it('validates the pattern before asking the server', async () => {
    const fetch = signedInMember('production', handlers([]));
    renderApp('/o/exempel/settings/email');

    const [input] = await screen.findAllByLabelText('Adress eller @domän');
    fireEvent.change(input!, { target: { value: 'inte en adress' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Lägg till' })[0]!);
    expect(
      await screen.findByText('Ange en e-postadress eller en domän som börjar med @'),
    ).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalledWith(`${BASE}/dry-run`, expect.anything());
  });

  it('confirms the purge count before adding', async () => {
    const fetch = signedInMember(
      'production',
      handlers([], {
        [`POST ${BASE}/dry-run`]: () => Response.json({ count: 3 }),
        [`POST ${BASE}`]: () =>
          Response.json(
            { exclusion: exclusion('e2', { purge_status: 'pending' }) },
            { status: 201 },
          ),
      }),
    );
    renderApp('/o/exempel/settings/email');

    const [input] = await screen.findAllByLabelText('Adress eller @domän');
    fireEvent.change(input!, { target: { value: '@Exempel-Revisor.test' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Lägg till' })[0]!);
    const dialog = await screen.findByRole('alertdialog', { name: 'Radera synkad e-post?' });
    expect(
      within(dialog).getByText(
        '3 redan synkade meddelanden kommer att raderas permanent från CRM:et. Det går inte att ångra.',
      ),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Radera och lägg till' }));
    expect(await screen.findByText('Adressen synkas inte längre.')).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url, init]) => url === BASE && init?.method === 'POST');
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      pattern: '@Exempel-Revisor.test',
      reason: null,
      scope: 'personal',
    });
  });

  it('shows the server refusing the own address', async () => {
    signedInMember(
      'production',
      handlers([], {
        [`POST ${BASE}/dry-run`]: () => Response.json({ count: 0 }),
        [`POST ${BASE}`]: () =>
          Response.json({ error: { code: 'own_address', request_id: 'r' } }, { status: 422 }),
      }),
    );
    renderApp('/o/exempel/settings/email');

    const [input] = await screen.findAllByLabelText('Adress eller @domän');
    fireEvent.change(input!, { target: { value: 'anna.berg@example.com' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Lägg till' })[0]!);
    expect(await screen.findByText('Du kan inte undanta din egen adress.')).toBeInTheDocument();
  });

  it('shows purge progress and removes an exclusion', async () => {
    const fetch = signedInMember(
      'production',
      handlers([exclusion('e3', { purge_status: 'running', purged_count: 500 })], {
        [`DELETE ${BASE}/e3`]: noContent,
      }),
    );
    renderApp('/o/exempel/settings/email');

    expect(
      await screen.findByText('Raderar synkad e-post … (500 meddelanden hittills)'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ta bort rut@exempel-revisor.test' }));
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        `${BASE}/e3`,
        expect.objectContaining({ method: 'DELETE' }),
      ),
    );
  });

  it('shows the org-wide list to admins only', async () => {
    signedInMember('production', handlers([exclusion('o1', { scope: 'org' })]));
    const { unmount } = renderApp('/o/exempel/settings/email');
    expect(
      await screen.findByRole('heading', {
        name: 'Adresser som aldrig synkas för hela organisationen',
      }),
    ).toBeInTheDocument();
    unmount();
    vi.unstubAllGlobals();

    signedInMember('production', {
      ...handlers([exclusion('o1', { scope: 'org' })]),
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'records.write'] }),
    });
    renderApp('/o/exempel/settings/email');
    expect(
      await screen.findByRole('heading', { name: 'Adresser som aldrig synkas' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Adresser som aldrig synkas för hela organisationen' }),
    ).not.toBeInTheDocument();
  });
});
