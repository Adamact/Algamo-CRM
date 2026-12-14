import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { renderApp, signedInMember } from '@/test/renderApp';
import { emptyTimeline, QUOTE_META, testQuote, testTier } from '@/test/quoteFixtures';

import { defaultQuoteTitle, validUntilFrom } from './QuotePanel';

type Handler = (init?: RequestInit) => Response | Promise<Response>;

const DEAL = {
  id: 'd1',
  name: 'Attestro Kontroll',
  pipeline_id: 'p1',
  pipeline_kind: 'sales',
  stage_id: 's1',
  stage: { id: 's1', name: 'Att kontakta', key: 'to_contact', category: 'open', probability: 5 },
  company_id: 'c1',
  company: { id: 'c1', name: 'Ängsbacka AB', deleted: false },
  primary_contact_id: null,
  primary_contact: null,
  owner_user_id: 'u1',
  owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
  currency: 'SEK',
  amount_minor: 99_000,
  amount_interval: 'one_time',
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  deleted_at: null,
};

const DEAL_META = {
  entity_type: 'deal',
  singular_key: 'entities.deal.singular',
  definite_key: 'entities.deal.definite',
  href_template: '/o/{org_slug}/deals/{id}',
  ownable: 'owner_user_id',
  fields: [],
};

const TIERS = [
  testTier(),
  testTier({
    id: 't2',
    name: 'Kontroll 100',
    default_amount_minor: 99_000,
    invoice_quota_per_month: 100,
    binding_months: null,
    position: 2,
  }),
  testTier({ id: 't3', name: 'Gammal nivå', is_active: false, position: 3 }),
];

const common: Record<string, Handler> = {
  'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: TIERS }),
  'GET /api/o/exempel/settings/sections/quotes': () =>
    Response.json({ default_validity_days: 14, sent_stage_id: null }),
  'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [QUOTE_META] }),
  'GET /api/o/exempel/members/assignable': () =>
    Response.json({
      members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
    }),
};

function body(fetchMock: ReturnType<typeof signedInMember>, method: string) {
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === method);
  return JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>;
}

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('sv');
});

describe('helpers', () => {
  it('starts the validity from today in Stockholm', () => {
    // 23:30 UTC on 8 December is already 9 December in Stockholm.
    expect(validUntilFrom(30, new Date('2026-12-08T23:30:00Z'))).toBe('2027-01-08');
    expect(validUntilFrom(0, new Date('2026-12-08T10:00:00Z'))).toBe('2026-12-08');
  });

  it('starts the validity the same way in the English UI (#395)', async () => {
    // It used to split "8 Dec 2026" on "-" and throw RangeError while rendering.
    await i18n.changeLanguage('en');
    expect(validUntilFrom(30, new Date('2026-12-08T23:30:00Z'))).toBe('2027-01-08');
    expect(validUntilFrom(0, new Date('2026-12-08T10:00:00Z'))).toBe('2026-12-08');
  });

  it('writes the default title like the API', () => {
    expect(defaultQuoteTitle('Attestro Kontroll')).toBe('Attestro Kontroll – offert');
  });
});

describe('Ny offert on a deal (#120)', () => {
  it('prefills from the tier, keeps every field editable and sends öre', async () => {
    const created = testQuote({ id: 'q9', quote_number: 'OFF-2026-0009' });
    const fetchMock = signedInMember('production', {
      ...common,
      'GET /api/o/exempel/deals/d1': () => Response.json({ deal: DEAL, warnings: [] }),
      'GET /api/o/exempel/meta/deal': () => Response.json(DEAL_META),
      'GET /api/o/exempel/timeline/deal/d1': emptyTimeline,
      'GET /api/o/exempel/deals/d1/quotes': () => Response.json({ quotes: [] }),
      'POST /api/o/exempel/quotes': () => Response.json({ quote: created }, { status: 201 }),
      'GET /api/o/exempel/quotes/q9': () => Response.json({ quote: created }),
      'GET /api/o/exempel/timeline/quote/q9': emptyTimeline,
    });
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    expect(await screen.findByText('Inga offerter än')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ny offert' }));

    const panel = within(await screen.findByRole('complementary', { name: 'Ny offert' }));
    expect(panel.getByText('Utkast')).toBeInTheDocument();
    expect(await panel.findByLabelText('Rubrik')).toHaveValue('Attestro Kontroll – offert');
    // The deal's amount until a tier is chosen; valid until today + the setting (14 days).
    expect(panel.getByLabelText('Belopp')).toHaveValue('990');
    await waitFor(() =>
      expect(panel.getByLabelText('Giltig till')).toHaveValue(validUntilFrom(14)),
    );
    // Inactive tiers cannot be chosen for a new quote.
    expect(panel.queryByRole('option', { name: /Gammal nivå/ })).not.toBeInTheDocument();

    fireEvent.change(panel.getByLabelText('Nivå'), { target: { value: 't1' } });
    expect(panel.getByLabelText('Belopp')).toHaveValue('1 990');
    expect(panel.getByLabelText('Betalningsperiod')).toHaveValue('monthly');
    expect(panel.getByLabelText('Fakturor per månad')).toHaveValue('300');
    expect(panel.getByLabelText('Bindningstid (månader)')).toHaveValue('12');

    // Still editable after the prefill.
    fireEvent.change(panel.getByLabelText('Belopp'), { target: { value: '12 500,50' } });
    fireEvent.change(panel.getByLabelText('Bindningstid (månader)'), { target: { value: '24' } });
    fireEvent.click(panel.getByRole('button', { name: 'Skapa offert' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    expect(body(fetchMock, 'POST')).toEqual({
      deal_id: 'd1',
      title: 'Attestro Kontroll – offert',
      tier_id: 't1',
      amount_minor: 1_250_050,
      currency: 'SEK',
      billing_period: 'monthly',
      value_description: null,
      invoice_volume_per_month: 300,
      binding_months: 24,
      valid_until: validUntilFrom(14),
      contact_person_id: null,
      owner_user_id: 'u1',
      notes: null,
    });
    // The panel turns into the new quote's own panel.
    expect(await screen.findByRole('complementary', { name: /OFF-2026-0009/ })).toBeInTheDocument();
  });

  it('refuses a negative amount in Swedish without calling the API', async () => {
    const fetchMock = signedInMember('production', {
      ...common,
      'GET /api/o/exempel/deals/d1': () => Response.json({ deal: DEAL, warnings: [] }),
      'GET /api/o/exempel/meta/deal': () => Response.json(DEAL_META),
      'GET /api/o/exempel/timeline/deal/d1': emptyTimeline,
      'GET /api/o/exempel/deals/d1/quotes': () => Response.json({ quotes: [] }),
    });
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ny offert' }));
    const panel = within(await screen.findByRole('complementary', { name: 'Ny offert' }));
    await waitFor(() => expect(panel.getByLabelText('Giltig till')).not.toHaveValue(''));
    fireEvent.change(panel.getByLabelText('Belopp'), { target: { value: '-500' } });
    fireEvent.click(panel.getByRole('button', { name: 'Skapa offert' }));
    expect(await panel.findByText('Beloppet kan inte vara negativt')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  });
});

describe('editing a quote (#120)', () => {
  it('sends only the changes with the version it read and keeps the input on 409', async () => {
    const quote = testQuote();
    const newer = testQuote({ title: 'Ändrad av Bo', updated_at: '2026-12-02T09:00:00+00:00' });
    let reads = 0;
    const fetchMock = signedInMember('production', {
      ...common,
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: [quote], next_cursor: null }),
      'GET /api/o/exempel/quotes/q1': () => {
        reads += 1;
        return Response.json({ quote: reads > 1 ? newer : quote });
      },
      'GET /api/o/exempel/timeline/quote/q1': emptyTimeline,
      'PATCH /api/o/exempel/quotes/q1': () =>
        Response.json({ error: { code: 'stale_write', request_id: 'r1' } }, { status: 409 }),
    });
    renderApp('/o/exempel/quotes?quote=q1');
    const panel = within(await screen.findByRole('complementary', { name: /OFF-2026-0001/ }));
    expect(await panel.findByLabelText('Rubrik')).toHaveValue('Attestro Kontroll – offert');

    fireEvent.change(panel.getByLabelText('Rubrik'), { target: { value: 'Min rubrik' } });
    fireEvent.change(panel.getByLabelText('Belopp'), { target: { value: '2 490' } });
    fireEvent.click(panel.getByRole('button', { name: 'Spara' }));

    const message = 'Offerten har ändrats av någon annan – ladda om för att se ändringarna';
    expect(await panel.findByRole('alert')).toHaveTextContent(message);
    // The toast says it too, and nothing the user typed is lost.
    expect(screen.getAllByText(message).length).toBeGreaterThanOrEqual(2);
    expect(panel.getByLabelText('Rubrik')).toHaveValue('Min rubrik');
    expect(panel.getByLabelText('Belopp')).toHaveValue('2 490');
    expect(body(fetchMock, 'PATCH')).toEqual({
      values: { title: 'Min rubrik', amount_minor: 249_000 },
      expected_updated_at: quote.updated_at,
    });

    // "Ladda om" shows the other user's version.
    fireEvent.click(panel.getByRole('button', { name: 'Ladda om' }));
    await waitFor(() => expect(panel.getByLabelText('Rubrik')).toHaveValue('Ändrad av Bo'));
    expect(panel.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the quote’s own history with old → new', async () => {
    signedInMember('production', {
      ...common,
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: [], next_cursor: null }),
      'GET /api/o/exempel/quotes/q1': () => Response.json({ quote: testQuote() }),
      'GET /api/o/exempel/timeline/quote/q1': () =>
        Response.json({
          items: [
            {
              kind: 'history',
              id: 'e1',
              occurred_at: '2026-12-01T11:00:00Z',
              actor: {
                type: 'user',
                user_id: 'u1',
                name: 'Anna Berg',
                inactive: false,
                unknown: false,
              },
              source: 'ui',
              payload: {
                action: 'updated',
                entity_type: 'quote',
                event_count: 1,
                changes: [{ field: 'title', old: 'Utkast 1', new: 'Attestro Kontroll – offert' }],
              },
            },
          ],
          next_cursor: null,
          users: { u1: { name: 'Anna Berg', inactive: false, unknown: false } },
        }),
    });
    renderApp('/o/exempel/quotes?quote=q1');
    const panel = within(await screen.findByRole('complementary', { name: /OFF-2026-0001/ }));
    expect(await panel.findByText(/Anna Berg ändrade Rubrik/)).toBeInTheDocument();
  });

  it('shows a removed member as "(har lämnat)" and the inactive tier', async () => {
    signedInMember('production', {
      ...common,
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: [], next_cursor: null }),
      'GET /api/o/exempel/quotes/q1': () =>
        Response.json({
          quote: testQuote({
            tier_id: 't3',
            tier: { id: 't3', name: 'Gammal nivå', is_active: false },
            owner_user_id: 'u9',
            owner: { id: 'u9', name: 'Bo Ek', active: false },
          }),
        }),
      'GET /api/o/exempel/timeline/quote/q1': emptyTimeline,
    });
    renderApp('/o/exempel/quotes?quote=q1');
    const panel = within(await screen.findByRole('complementary', { name: /OFF-2026-0001/ }));
    expect(
      panel.getByText('Bo Ek har lämnat organisationen. Välj en ny ansvarig.'),
    ).toBeInTheDocument();
    await waitFor(() => expect(panel.getByLabelText('Nivå')).toHaveValue('t3'));
    expect(panel.getByRole('option', { name: 'Gammal nivå (inaktiv)' })).toBeInTheDocument();
  });
});
