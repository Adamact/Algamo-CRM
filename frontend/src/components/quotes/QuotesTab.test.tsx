import { fireEvent, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';
import { emptyTimeline, testQuote, testTier } from '@/test/quoteFixtures';

const QUOTES = [
  testQuote({ id: 'q2', quote_number: 'OFF-2026-0002', title: 'Andra offerten' }),
  testQuote(),
];

function meta(entity: string) {
  return {
    entity_type: entity,
    singular_key: `entities.${entity}.singular`,
    definite_key: `entities.${entity}.definite`,
    href_template: '/o/{org_slug}/x/{id}',
    ownable: 'owner_user_id',
    fields: [],
  };
}

function deal(extra: Record<string, unknown> = {}) {
  return {
    id: 'd1',
    name: 'Attestro Kontroll',
    pipeline_id: 'p1',
    pipeline_kind: 'sales',
    stage_id: 's1',
    stage: { id: 's1', name: 'Att kontakta', key: 'to_contact', category: 'open', probability: 5 },
    company_id: 'c1',
    company: { id: 'c1', name: 'Ängsbacka AB', deleted: false },
    primary_contact: null,
    owner: null,
    currency: 'SEK',
    amount_minor: 99_000,
    amount_interval: 'one_time',
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-30T10:00:00Z',
    deleted_at: null,
    ...extra,
  };
}

const COMPANY = {
  id: 'c1',
  name: 'Ängsbacka AB',
  status: 'customer',
  owner: null,
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  deleted_at: null,
};

function dealPage(
  quotes: unknown[],
  dealExtra: Record<string, unknown> = {},
  permissions?: string[],
) {
  return signedInMember('production', {
    ...(permissions
      ? { 'GET /api/o/exempel/context': () => Response.json({ ...TEST_ORG, permissions }) }
      : {}),
    'GET /api/o/exempel/deals/d1': () => Response.json({ deal: deal(dealExtra), warnings: [] }),
    'GET /api/o/exempel/meta/deal': () => Response.json(meta('deal')),
    'GET /api/o/exempel/timeline/deal/d1': emptyTimeline,
    'GET /api/o/exempel/deals/d1/quotes': () => Response.json({ quotes }),
    'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: [testTier()] }),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the Offerter tabs (#120)', () => {
  it('lists the deal’s quotes newest first with "Ny offert"', async () => {
    dealPage(QUOTES);
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    const table = await screen.findByRole('table');
    const rows = within(table).getAllByRole('row');
    expect(within(rows[1]!).getByText('OFF-2026-0002')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('OFF-2026-0001')).toBeInTheDocument();
    expect(within(rows[2]!).getByText('Kontroll 300')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ny offert' })).toBeEnabled();
  });

  it('lists a company’s quotes across its deals, read and open', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/companies/c1': () => Response.json({ company: COMPANY }),
      'GET /api/o/exempel/meta/company': () => Response.json(meta('company')),
      'GET /api/o/exempel/timeline/company/c1': emptyTimeline,
      'GET /api/o/exempel/companies/c1/quotes': () => Response.json({ quotes: QUOTES }),
      'GET /api/o/exempel/quotes/q2': () => Response.json({ quote: QUOTES[0] }),
      'GET /api/o/exempel/timeline/quote/q2': emptyTimeline,
      'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: [testTier()] }),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    const table = await screen.findByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Affär' })).toBeInTheDocument();
    expect(within(table).getAllByText('Attestro Kontroll')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Ny offert' })).not.toBeInTheDocument();

    fireEvent.click(within(table).getByRole('button', { name: 'OFF-2026-0002' }));
    const panel = await screen.findByRole('complementary', { name: /OFF-2026-0002/ });
    expect(await within(panel).findByLabelText('Rubrik')).toHaveValue('Andra offerten');
  });

  it('has empty states on the deal and the company', async () => {
    dealPage([]);
    const first = renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    expect(await screen.findByText('Inga offerter än')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ny offert' })).toBeInTheDocument();
    first.unmount();
    vi.unstubAllGlobals();

    signedInMember('production', {
      'GET /api/o/exempel/companies/c1': () => Response.json({ company: COMPANY }),
      'GET /api/o/exempel/meta/company': () => Response.json(meta('company')),
      'GET /api/o/exempel/timeline/company/c1': emptyTimeline,
      'GET /api/o/exempel/companies/c1/quotes': () => Response.json({ quotes: [] }),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    expect(await screen.findByText('Inga offerter än')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ny offert' })).not.toBeInTheDocument();
  });

  it('explains why a deal without a company cannot get a quote', async () => {
    dealPage([], { company_id: null, company: null });
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    expect(await screen.findByRole('button', { name: 'Ny offert' })).toBeDisabled();
    expect(screen.getByText(/Affären saknar kund/)).toBeInTheDocument();
  });

  it('has no "Ny offert" for a Läsare', async () => {
    dealPage([], {}, ['records.read']);
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Offerter' }));
    expect(await screen.findByText('Inga offerter än')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ny offert' })).not.toBeInTheDocument();
  });
});
