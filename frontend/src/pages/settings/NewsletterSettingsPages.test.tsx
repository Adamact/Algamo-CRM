import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Suppression } from '@/api/newsletter';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const API = '/api/o/exempel';

function suppression(extra: Partial<Suppression> = {}): Suppression {
  return {
    id: 's1',
    hash_prefix: '3fa9c1d27be0',
    reason: 'hard_bounce',
    source: 'esp_bounce',
    note: null,
    created_at: '2026-11-20T09:00:00Z',
    created_by_user_id: null,
    lifted_at: null,
    lifted_by_consent_id: null,
    ...extra,
  };
}

const LIST = {
  items: [
    suppression(),
    suppression({
      id: 's2',
      hash_prefix: '9b81aa04ce77',
      reason: 'manual_opt_out',
      source: 'crm_manual',
      note: 'Ringde och bad om det',
      created_at: '2026-10-01T09:00:00Z',
      lifted_at: '2026-11-01T09:00:00Z',
    }),
  ],
  total: 2,
  limit: 50,
  offset: 0,
};

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Nyhetsbrev (#139)', () => {
  it('lists suppressions without any address and offers no delete', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${API}/newsletter/suppressions`]: () => Response.json(LIST),
    });
    renderApp('/o/exempel/settings/newsletter-suppressions');

    const table = await screen.findByRole('table', { name: 'Spärrade adresser' });
    const rows = within(table).getAllByRole('row');
    expect(rows[1]?.textContent).toContain('3fa9c1d2');
    expect(rows[1]?.textContent).not.toContain('3fa9c1d27be0');
    expect(rows[1]?.textContent).toContain('Studsade');
    expect(rows[1]?.textContent).toContain('E-posttjänsten (studs)');
    expect(rows[1]?.textContent).toContain('2026-11-20');
    expect(rows[2]?.textContent).toContain('Manuellt avregistrerad');
    expect(rows[2]?.textContent).toContain('Upphävd 2026-11-01');
    // The note an admin or member wrote is shown with its row.
    expect(rows[2]?.textContent).toContain('Ringde och bad om det');
    expect(
      screen.getByText(/raderas aldrig, inte ens när en person raderas enligt GDPR/),
    ).toBeTruthy();

    // No address anywhere: not on the page, not in a request the page made. (That the
    // API's responses hold none is #138's test_the_suppression_list_endpoints_*.)
    // (The shell's account menu shows the signed-in user's own address; the page is the
    // settings content.)
    const content = table.closest('.settings__content');
    expect(content).not.toBeNull();
    expect(content?.textContent).not.toMatch(/@/);
    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes('/newsletter/suppressions'))).toBe(true);
    for (const url of urls) expect(url).not.toMatch(/@|%40/);
    expect(screen.queryByRole('button', { name: /Ta bort|Radera|Häv/ })).toBeNull();
  });

  it('says when the list is empty', async () => {
    signedInMember('production', {
      [`GET ${API}/newsletter/suppressions`]: () =>
        Response.json({ items: [], total: 0, limit: 50, offset: 0 }),
    });
    renderApp('/o/exempel/settings/newsletter-suppressions');
    expect(await screen.findByText('Inga spärrade adresser än.')).toBeTruthy();
  });

  it('checks an address and blocks another', async () => {
    const check = vi.fn(() =>
      Response.json({ suppressed: true, reason: 'complaint', created_at: '2026-11-20T09:00:00Z' }),
    );
    const block = vi.fn(() =>
      Response.json(
        { suppression: suppression({ reason: 'admin_block' }), already_suppressed: false },
        { status: 201 },
      ),
    );
    const list = vi.fn(() => Response.json(LIST));
    signedInMember('production', {
      [`GET ${API}/newsletter/suppressions`]: list,
      [`POST ${API}/newsletter/suppressions/check`]: check,
      [`POST ${API}/newsletter/suppressions`]: block,
    });
    renderApp('/o/exempel/settings/newsletter-suppressions');

    const checkForm = await screen.findByRole('form', { name: 'Kontrollera adress' });
    fireEvent.change(within(checkForm).getByLabelText('E-postadress'), {
      target: { value: 'per.holm@exempel.test' },
    });
    fireEvent.click(within(checkForm).getByRole('button', { name: 'Kontrollera' }));
    expect(await within(checkForm).findByRole('status')).toHaveTextContent(
      'Adressen är spärrad sedan 2026-11-20 (Klagomål)',
    );

    const blockForm = screen.getByRole('form', { name: 'Spärra adress' });
    fireEvent.change(within(blockForm).getByLabelText('E-postadress'), {
      target: { value: 'eva.lund@exempel.test' },
    });
    fireEvent.change(within(blockForm).getByLabelText('Anteckning (valfri)'), {
      target: { value: 'Bad om att slippa utskick.' },
    });
    const listCalls = list.mock.calls.length;
    fireEvent.click(within(blockForm).getByRole('button', { name: 'Spärra adress' }));
    await waitFor(() => expect(block).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String((block.mock.calls[0] as unknown as [RequestInit])[0].body))).toEqual({
      email: 'eva.lund@exempel.test',
      note: 'Bad om att slippa utskick.',
    });
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(listCalls));
  });

  it('says so when the address was already blocked, adding nothing', async () => {
    signedInMember('production', {
      [`GET ${API}/newsletter/suppressions`]: () => Response.json(LIST),
      [`POST ${API}/newsletter/suppressions`]: () =>
        Response.json({ suppression: suppression(), already_suppressed: true }),
    });
    renderApp('/o/exempel/settings/newsletter-suppressions');

    const blockForm = await screen.findByRole('form', { name: 'Spärra adress' });
    fireEvent.change(within(blockForm).getByLabelText('E-postadress'), {
      target: { value: 'eva.lund@exempel.test' },
    });
    fireEvent.click(within(blockForm).getByRole('button', { name: 'Spärra adress' }));
    expect(
      await screen.findByText('Adressen var redan spärrad sedan 2026-11-20. Inget har ändrats.'),
    ).toBeInTheDocument();
  });

  it('saves the IP setting', async () => {
    const put = vi.fn(() => Response.json({ settings: { store_consent_ip: true } }));
    signedInMember('production', {
      [`GET ${API}/settings/newsletter/general`]: () =>
        Response.json({ settings: { store_consent_ip: false } }),
      [`PUT ${API}/settings/newsletter/general`]: put,
    });
    renderApp('/o/exempel/settings/newsletter');

    const toggle = await screen.findByRole('checkbox', {
      name: 'Spara IP-adress och webbläsare som bevis på samtycke',
    });
    expect(screen.getByText(/24 månader/)).toBeTruthy();
    fireEvent.click(toggle);
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String((put.mock.calls[0] as unknown as [RequestInit])[0].body))).toEqual({
      store_consent_ip: true,
    });
    await waitFor(() => expect(toggle).toBeChecked());
  });

  it('is hidden from and closed to members', async () => {
    const list = vi.fn(() => Response.json(LIST));
    signedInMember('production', {
      'GET /api/o/exempel/context': MEMBER,
      [`GET ${API}/newsletter/suppressions`]: list,
    });
    renderApp('/o/exempel/settings/newsletter-suppressions');

    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(within(nav).queryByRole('link', { name: /Nyhetsbrev/ })).toBeNull();
    expect(screen.queryByRole('table')).toBeNull();
    expect(list).not.toHaveBeenCalled();
  });
});
