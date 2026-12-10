import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { noContent, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';
import { testQuote, testTier } from '@/test/quoteFixtures';

const TIERS = [
  testTier(),
  testTier({ id: 't2', name: 'Kontroll 100', default_amount_minor: 99_000, position: 2 }),
];

function adminPage(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: TIERS }),
    // Kontroll 300 is on a quote, Kontroll 100 on none.
    'GET /api/o/exempel/quotes?tier_id=t1&limit=1': () =>
      Response.json({ quotes: [testQuote()], next_cursor: null }),
    'GET /api/o/exempel/quotes?tier_id=t2&limit=1': () =>
      Response.json({ quotes: [], next_cursor: null }),
    'GET /api/o/exempel/settings/sections/quotes': () =>
      Response.json({
        default_validity_days: 30,
        sent_stage_id: null,
        expiry_reminder_working_days: 3,
      }),
    ...extra,
  });
}

function calls(fetchMock: ReturnType<typeof signedInMember>, method: string) {
  return fetchMock.mock.calls.filter(([, init]) => init?.method === method);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Offertnivåer (#120)', () => {
  it('offers only "Inaktivera" for a tier in use and deletes an unused one', async () => {
    const fetchMock = adminPage({
      'DELETE /api/o/exempel/quote-tiers/t2': noContent,
      'PATCH /api/o/exempel/quote-tiers/t1': () =>
        Response.json({ tier: { ...TIERS[0], is_active: false } }),
    });
    renderApp('/o/exempel/settings/quote-tiers');
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(within(nav).getByRole('link', { name: 'Offertnivåer' })).toBeInTheDocument();

    const list = await screen.findByRole('list', { name: 'Offertnivåer' });
    const [used, unused] = within(list).getAllByRole('listitem');
    await within(unused!).findByRole('button', { name: 'Ta bort' });
    expect(within(used!).queryByRole('button', { name: 'Ta bort' })).not.toBeInTheDocument();
    expect(
      within(used!).getByText('Används av offerter – kan inaktiveras men inte tas bort'),
    ).toBeInTheDocument();

    fireEvent.click(within(used!).getByRole('button', { name: 'Inaktivera' }));
    await waitFor(() => expect(calls(fetchMock, 'PATCH')).toHaveLength(1));
    expect(JSON.parse(String(calls(fetchMock, 'PATCH')[0]?.[1]?.body))).toEqual({
      is_active: false,
    });

    fireEvent.click(within(unused!).getByRole('button', { name: 'Ta bort' }));
    await waitFor(() => expect(calls(fetchMock, 'DELETE')).toHaveLength(1));
    expect(calls(fetchMock, 'DELETE')[0]?.[0]).toBe('/api/o/exempel/quote-tiers/t2');
  });

  it('says so when a tier came into use before it was deleted', async () => {
    adminPage({
      'GET /api/o/exempel/quotes?tier_id=t1&limit=1': () =>
        Response.json({ quotes: [], next_cursor: null }),
      'DELETE /api/o/exempel/quote-tiers/t1': () =>
        Response.json({ error: { code: 'tier_in_use', request_id: 'r' } }, { status: 409 }),
    });
    renderApp('/o/exempel/settings/quote-tiers');
    const list = await screen.findByRole('list', { name: 'Offertnivåer' });
    const [first] = within(list).getAllByRole('listitem');
    fireEvent.click(await within(first!).findByRole('button', { name: 'Ta bort' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Nivån används – inaktivera den i stället',
    );
  });

  it('creates a tier with a Swedish amount and reorders with the arrows', async () => {
    const fetchMock = adminPage({
      'POST /api/o/exempel/quote-tiers': () =>
        Response.json({ tier: testTier({ id: 't3', name: 'Enterprise' }) }, { status: 201 }),
      'POST /api/o/exempel/quote-tiers/reorder': () =>
        Response.json({ tiers: [TIERS[1], TIERS[0]] }),
    });
    renderApp('/o/exempel/settings/quote-tiers');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny nivå' }));
    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Enterprise' } });
    fireEvent.change(screen.getByLabelText('Standardbelopp'), { target: { value: '12 500,50' } });
    fireEvent.change(screen.getByLabelText('Fakturor per månad'), { target: { value: '1500' } });
    const form = screen.getByLabelText('Namn').closest('form')!;
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(calls(fetchMock, 'POST').some(([url]) => url === '/api/o/exempel/quote-tiers')).toBe(
        true,
      ),
    );
    const create = calls(fetchMock, 'POST').find(([url]) => url === '/api/o/exempel/quote-tiers');
    expect(JSON.parse(String(create?.[1]?.body))).toEqual({
      name: 'Enterprise',
      description: null,
      default_amount_minor: 1_250_050,
      currency: 'SEK',
      billing_period: 'monthly',
      invoice_quota_per_month: 1500,
      binding_months: null,
    });

    fireEvent.click(await screen.findByRole('button', { name: 'Flytta ner Kontroll 300' }));
    await waitFor(() =>
      expect(
        calls(fetchMock, 'POST').some(([url]) => url === '/api/o/exempel/quote-tiers/reorder'),
      ).toBe(true),
    );
    const reorder = calls(fetchMock, 'POST').find(
      ([url]) => url === '/api/o/exempel/quote-tiers/reorder',
    );
    expect(JSON.parse(String(reorder?.[1]?.body))).toEqual({ ids: ['t2', 't1'] });
  });

  it('saves the validity and the expiry reminder settings (#121)', async () => {
    const fetchMock = adminPage({
      'PATCH /api/o/exempel/settings/sections/quotes': () =>
        Response.json({
          default_validity_days: 14,
          sent_stage_id: null,
          expiry_reminder_working_days: 5,
        }),
    });
    renderApp('/o/exempel/settings/quote-tiers');
    const days = await screen.findByLabelText('Offerten gäller i (dagar)');
    expect(days).toHaveValue(30);
    const reminder = screen.getByLabelText(
      'Påminn om offert X arbetsdagar före sista giltighetsdag',
    );
    expect(reminder).toHaveValue(3);
    fireEvent.change(days, { target: { value: '14' } });
    fireEvent.change(reminder, { target: { value: '31' } });
    const save = within(days.closest('form')!).getByRole('button', { name: 'Spara' });
    fireEvent.click(save);
    expect(
      await screen.findByText('Ange ett antal arbetsdagar mellan 0 och 30'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, 'PATCH')).toHaveLength(0);
    fireEvent.change(reminder, { target: { value: '5' } });
    fireEvent.click(save);
    expect(await screen.findByText('Inställningarna sparades')).toBeInTheDocument();
    expect(JSON.parse(String(calls(fetchMock, 'PATCH')[0]?.[1]?.body))).toEqual({
      default_validity_days: 14,
      sent_stage_id: null,
      expiry_reminder_working_days: 5,
    });
  });

  it('is hidden from members who are not admins', async () => {
    const permissions = TEST_ORG.permissions.filter((p) => p !== 'org.settings.update');
    signedInMember('production', {
      'GET /api/o/exempel/context': () => Response.json({ ...TEST_ORG, permissions }),
    });
    renderApp('/o/exempel/settings/quote-tiers');
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    await within(nav).findByRole('link', { name: 'Allmänt' });
    expect(within(nav).queryByRole('link', { name: 'Offertnivåer' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Offertnivåer' })).not.toBeInTheDocument();
    // Offerter itself is for everyone.
    expect(screen.getByRole('link', { name: 'Offerter' })).toBeInTheDocument();
  });
});
