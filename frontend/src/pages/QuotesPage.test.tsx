import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { filtersFromParams } from '@/pages/QuotesPage';
import {
  englishSession,
  mockApi,
  renderApp,
  signedInMember,
  testSession,
  TEST_ORG,
} from '@/test/renderApp';
import { testQuote, testTier } from '@/test/quoteFixtures';

const TIERS = [
  testTier(),
  testTier({ id: 't2', name: 'Enterprise', position: 2 }),
  testTier({ id: 't3', name: 'Gammal nivå', is_active: false, position: 3 }),
];

const QUOTES = [
  testQuote(),
  testQuote({
    id: 'q2',
    quote_number: 'OFF-2026-0002',
    title: 'Enterprise – offert',
    tier_id: 't3',
    tier: { id: 't3', name: 'Gammal nivå', is_active: false },
    owner_user_id: 'u9',
    owner: { id: 'u9', name: 'Bo Ek', active: false },
    status: 'sent',
    amount_minor: 1_250_050,
    billing_period: 'one_time',
  }),
  testQuote({
    id: 'q3',
    quote_number: 'OFF-2026-0003',
    title: 'Sponsoravtal – offert',
    tier_id: null,
    tier: null,
    sponsorship_package_id: 'pk1',
    sponsorship_package: { id: 'pk1', name: 'Guld', is_active: true },
    owner_user_id: null,
    owner: null,
  }),
];

const tiers = () => Response.json({ tiers: TIERS });
const members = () =>
  Response.json({
    members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
  });

function listUrls(fetchMock: ReturnType<typeof mockApi>, slug = 'exempel'): string[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith(`/api/o/${slug}/quotes?`));
}

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('sv');
});

describe('filtersFromParams', () => {
  it('turns "före" and "efter" into exclusive bounds and caps the days', () => {
    expect(filtersFromParams(new URLSearchParams('valid=before&date=2026-12-31'))).toMatchObject({
      validTo: '2026-12-30',
      validFrom: null,
    });
    expect(filtersFromParams(new URLSearchParams('valid=after&date=2026-12-31'))).toMatchObject({
      validFrom: '2027-01-01',
      validTo: null,
    });
    expect(filtersFromParams(new URLSearchParams('valid=within&days=9999'))).toMatchObject({
      validWithinDays: 3650,
    });
    expect(
      filtersFromParams(new URLSearchParams('status=sent&status=bogus&missing=1')),
    ).toMatchObject({ statuses: ['sent'], ownerMissing: true });
  });
});

describe('Offerter (#120)', () => {
  it('lists the quotes with tier, amount, status and "(har lämnat)"', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
    });
    renderApp('/o/exempel/quotes');

    expect(await screen.findByRole('heading', { name: 'Offerter' })).toBeInTheDocument();
    const table = await screen.findByRole('table');
    const rows = within(table).getAllByRole('row');
    expect(within(rows[1]!).getByText('OFF-2026-0001')).toBeInTheDocument();
    expect(within(rows[1]!).getByRole('link', { name: 'Ängsbacka AB' })).toHaveAttribute(
      'href',
      '/o/exempel/companies/c1',
    );
    expect(within(rows[1]!).getByRole('link', { name: 'Attestro Kontroll' })).toHaveAttribute(
      'href',
      '/o/exempel/deals/d1',
    );
    expect(within(rows[1]!).getByText(/1\s990\skr\/mån/)).toBeInTheDocument();
    expect(within(rows[1]!).getByText('Utkast')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Bo Ek (har lämnat)')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Gammal nivå (inaktiv)')).toBeInTheDocument();
    expect(within(rows[2]!).getByText(/12\s500,50\skr/)).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Skickad')).toBeInTheDocument();
    // A sponsorship deal's quote shows its package as the level.
    expect(within(rows[3]!).getByText('Guld')).toBeInTheDocument();
    expect(within(rows[3]!).getByText('Ingen ansvarig')).toBeInTheDocument();
    // The sidebar entry.
    expect(screen.getByRole('link', { name: 'Offerter' })).toHaveAttribute(
      'href',
      '/o/exempel/quotes',
    );
  });

  it('filters on status, tier, owner, validity and "Ansvarig saknas eller har lämnat"', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
    });
    renderApp('/o/exempel/quotes');
    await screen.findByRole('table');
    expect(listUrls(fetchMock).at(-1)).toBe(
      '/api/o/exempel/quotes?limit=50&sort=created_at&order=desc',
    );

    fireEvent.click(screen.getByRole('checkbox', { name: 'Skickad' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Utkast' }));
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('status=draft&status=sent'));

    fireEvent.change(await screen.findByLabelText('Nivå'), { target: { value: 't2' } });
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('tier_id=t2'));

    await screen.findByRole('option', { name: 'Anna Berg' });
    fireEvent.change(screen.getByLabelText('Ansvarig'), { target: { value: 'u1' } });
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('owner_user_id=u1'));

    fireEvent.change(screen.getByLabelText('Giltig till'), { target: { value: 'within' } });
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('valid_within_days=30'));
    fireEvent.change(screen.getByLabelText('Antal dagar'), { target: { value: '7' } });
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('valid_within_days=7'));

    fireEvent.change(screen.getByLabelText('Giltig till'), { target: { value: 'before' } });
    fireEvent.change(screen.getByLabelText('Datum'), { target: { value: '2027-01-01' } });
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('valid_until_to=2026-12-31'));

    fireEvent.click(screen.getByRole('checkbox', { name: 'Ansvarig saknas eller har lämnat' }));
    await waitFor(() => expect(listUrls(fetchMock).at(-1)).toContain('owner_missing=true'));
  });

  it('sorts on a column: ascending, descending, then newest first again', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
    });
    const { router } = renderApp('/o/exempel/quotes');
    await screen.findByRole('table');
    fireEvent.click(screen.getByRole('button', { name: 'Belopp' }));
    await waitFor(() =>
      expect(listUrls(fetchMock).at(-1)).toContain('sort=amount_minor&order=asc'),
    );
    expect(screen.getByRole('columnheader', { name: /Belopp/ })).toHaveAttribute(
      'aria-sort',
      'ascending',
    );
    fireEvent.click(screen.getByRole('button', { name: /Belopp/ }));
    await waitFor(() =>
      expect(listUrls(fetchMock).at(-1)).toContain('sort=amount_minor&order=desc'),
    );
    // The third click goes back to the default order (cached: newest first).
    fireEvent.click(screen.getByRole('button', { name: /Belopp/ }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(screen.getByRole('columnheader', { name: /Belopp/ })).not.toHaveAttribute('aria-sort');
  });

  it('pages with "Visa fler" through the cursor', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: [QUOTES[0]], next_cursor: 'abc' }),
      'GET /api/o/exempel/quotes?limit=50&sort=created_at&order=desc&cursor=abc': () =>
        Response.json({ quotes: [QUOTES[1]], next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
    });
    renderApp('/o/exempel/quotes');
    fireEvent.click(await screen.findByRole('button', { name: 'Visa fler' }));
    expect(await screen.findByText('OFF-2026-0002')).toBeInTheDocument();
    expect(listUrls(fetchMock)).toContain(
      '/api/o/exempel/quotes?limit=50&sort=created_at&order=desc&cursor=abc',
    );
  });

  it('has an empty state, and one for a filter with "Rensa filter"', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: [], next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
    });
    const first = renderApp('/o/exempel/quotes');
    expect(
      await screen.findByText('Inga offerter än. Skapa en offert från en affär.'),
    ).toBeInTheDocument();
    first.unmount();

    renderApp('/o/exempel/quotes?missing=1&status=sent');
    expect(await screen.findByText('Inga offerter matchar filtret')).toBeInTheDocument();
    const clear = screen.getAllByRole('button', { name: 'Rensa filter' });
    fireEvent.click(clear[clear.length - 1]!);
    expect(
      await screen.findByText('Inga offerter än. Skapa en offert från en affär.'),
    ).toBeInTheDocument();
    expect(listUrls(fetchMock).at(-1)).toBe(
      '/api/o/exempel/quotes?limit=50&sort=created_at&order=desc',
    );
  });

  it('opens a quote in the English UI (#395)', async () => {
    // The panel's "valid until" default used to throw while rendering in English.
    signedInMember('production', {
      'GET /api/auth/session': englishSession,
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quotes/q2': () => Response.json({ quote: QUOTES[1] }),
      'GET /api/o/exempel/timeline/quote/q2': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
      'GET /api/o/exempel/settings/sections/quotes': () =>
        Response.json({ default_validity_days: 30, sent_stage_id: null }),
    });
    renderApp('/o/exempel/quotes?quote=q2');
    const panel = await screen.findByRole('complementary', { name: /OFF-2026-0002/ });
    expect(within(panel).getByRole('button', { name: 'Close the quote' })).toBeInTheDocument();
  });

  it('opens a quote from its row and closes it again', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quotes/q2': () => Response.json({ quote: QUOTES[1] }),
      'GET /api/o/exempel/timeline/quote/q2': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/exempel/members/assignable': members,
      'GET /api/o/exempel/settings/sections/quotes': () =>
        Response.json({ default_validity_days: 30, sent_stage_id: null }),
    });
    const { router } = renderApp('/o/exempel/quotes');
    fireEvent.click(await screen.findByRole('button', { name: 'OFF-2026-0002' }));
    const panel = await screen.findByRole('complementary', { name: /OFF-2026-0002/ });
    expect(router.state.location.search).toBe('?quote=q2');
    fireEvent.click(within(panel).getByRole('button', { name: 'Stäng offerten' }));
    await waitFor(() =>
      expect(
        screen.queryByRole('complementary', { name: /OFF-2026-0002/ }),
      ).not.toBeInTheDocument(),
    );
  });

  it('shows only the active organization and forgets the other one’s quotes on switching', async () => {
    const partner = {
      ...TEST_ORG,
      organization: {
        ...TEST_ORG.organization,
        id: 'o2',
        name: 'Partnerföreningen',
        slug: 'partner',
      },
    };
    const theirs = testQuote({
      id: 'q7',
      quote_number: 'OFF-2026-0007',
      title: 'Partnerns offert',
    });
    mockApi({
      'GET /api/auth/session': () => Response.json(testSession()),
      'GET /api/o/exempel/context': () => Response.json(TEST_ORG),
      'GET /api/o/partner/context': () => Response.json(partner),
      'GET /api/me/organizations': () =>
        Response.json({
          organizations: [
            {
              id: 'o1',
              name: 'Exempel Förening',
              slug: 'exempel',
              role: 'admin',
              status: 'active',
            },
            {
              id: 'o2',
              name: 'Partnerföreningen',
              slug: 'partner',
              role: 'admin',
              status: 'active',
            },
          ],
          last_active_organization_id: 'o1',
        }),
      'GET /api/o/exempel/quotes': () => Response.json({ quotes: QUOTES, next_cursor: null }),
      'GET /api/o/exempel/quote-tiers': tiers,
      'GET /api/o/partner/quotes': () => Response.json({ quotes: [theirs], next_cursor: null }),
      'GET /api/o/partner/quote-tiers': () =>
        Response.json({ tiers: [testTier({ id: 't9', name: 'Partnernivå' })] }),
    });
    const { router, client } = renderApp('/o/exempel/quotes');
    expect(await screen.findByText('OFF-2026-0001')).toBeInTheDocument();
    expect(client.getQueryCache().findAll({ queryKey: ['org', 'exempel', 'quotes'] })).not.toEqual(
      [],
    );

    await router.navigate('/o/partner/quotes');
    expect(await screen.findByText('OFF-2026-0007')).toBeInTheDocument();
    expect(screen.queryByText('OFF-2026-0001')).not.toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Partnernivå' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Kontroll 300' })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(client.getQueryCache().findAll({ queryKey: ['org', 'exempel', 'quotes'] })).toEqual(
        [],
      ),
    );
    expect(client.getQueryCache().findAll({ queryKey: ['org', 'exempel', 'quote-tiers'] })).toEqual(
      [],
    );
  });
});
