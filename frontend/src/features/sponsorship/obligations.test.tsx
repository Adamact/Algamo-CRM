import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { isoDate } from '@/lib/format';
import { quickFilters } from '@/pages/ObligationsPage';
import { metaField } from '@/test/metaFields';
import { englishSession, renderApp, signedInMember } from '@/test/renderApp';

const SPONSOR_PIPELINE = {
  id: 'p1',
  name: 'Sponsring',
  kind: 'sponsorship',
  is_default: true,
  currency: 'SEK',
  stages: [
    {
      id: 's1',
      key: 'to_contact',
      name: 'Att kontakta',
      category: 'open',
      probability: 5,
      color: null,
      position: 0,
    },
  ],
};

function obligation(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name: 'Logga på bilen',
    description: 'Logga på bilen',
    type: 'logo_placement',
    status: 'planned',
    due_date: '2026-11-15',
    overdue: true,
    delivered_at: null,
    evidence_url: null,
    notes: null,
    deal_id: 'd1',
    deal: { id: 'd1', name: 'Sponsoravtal', deleted: false },
    company_id: 'c1',
    company: { id: 'c1', name: 'Exempel Sponsor AB', deleted: false },
    season: '2026/27',
    responsible_user_id: 'u1',
    owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
    updated_at: '2026-11-30T10:00:00Z',
    ...extra,
  };
}

const META = {
  entity_type: 'sponsor_obligation',
  singular_key: 'entities.sponsor_obligation.singular',
  definite_key: 'entities.sponsor_obligation.definite',
  href_template: '/o/{org_slug}/motprestationer',
  ownable: 'responsible_user_id',
  fields: [
    metaField('sponsor_obligation', 'description', 'text'),
    metaField('sponsor_obligation', 'company_id', 'relation', { relation_to: 'company' }),
    metaField('sponsor_obligation', 'deal_id', 'relation', {
      relation_to: 'deal',
      label_key: 'fields.sponsor_obligation.deal.label',
    }),
    metaField('sponsor_obligation', 'status', 'select', {
      options: [
        {
          value: 'planned',
          label_key: 'fields.sponsor_obligation.status.planned',
          is_active: true,
        },
        {
          value: 'delivered',
          label_key: 'fields.sponsor_obligation.status.delivered',
          is_active: true,
        },
      ],
    }),
  ],
};

afterEach(async () => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  await i18n.changeLanguage('sv');
});

describe('quickFilters', () => {
  it('builds Försenade from the Stockholm date and open statuses', () => {
    expect(quickFilters('overdue', '2026-12-02')).toEqual([
      { field: 'due_date', op: 'before', value: '2026-12-02' },
      { field: 'status', op: 'any_of', value: ['planned', 'in_progress'] },
    ]);
    expect(quickFilters('noActive', '2026-12-02')).toEqual([
      { field: 'responsible_user_id', op: 'no_active' },
    ]);
  });
});

describe('Motprestationer page (#50)', () => {
  it('lists obligations, marks overdue rows and applies a quick filter', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [SPONSOR_PIPELINE] }),
      'GET /api/o/exempel/meta/sponsor_obligation': () => Response.json(META),
      'GET /api/o/exempel/records/sponsor_obligation': () =>
        Response.json({ rows: [obligation('o1')], next_cursor: null, total_count: 1 }),
    });
    const { router } = renderApp('/o/exempel/motprestationer');

    expect(await screen.findByText('1 motprestation')).toBeInTheDocument();
    const row = screen.getByText('Logga på bilen').closest('tr');
    expect(row).toHaveClass('record-table__row--overdue');
    // Sponsor and Affär show the names the API presents (Affär was empty until #392).
    expect(within(row!).getByText('Exempel Sponsor AB')).toBeInTheDocument();
    expect(within(row!).getByText('Sponsoravtal')).toBeInTheDocument();
    // The sidebar shows the page for an organization with a sponsorship pipeline.
    expect(screen.getByRole('link', { name: 'Motprestationer' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Mina' }));
    await waitFor(() => expect(router.state.location.search).toContain('f='));
    expect(screen.getByRole('button', { name: 'Mina' })).toHaveAttribute('aria-pressed', 'true');
    // Obligations have no saved views (#392): never asked for, so no 422 on every load.
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/views'))).toBe(false);
  });

  it('builds Overdue and the seasons from an ISO today in the English UI (#395)', async () => {
    signedInMember('production', {
      'GET /api/auth/session': englishSession,
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [SPONSOR_PIPELINE] }),
      'GET /api/o/exempel/meta/sponsor_obligation': () => Response.json(META),
      'GET /api/o/exempel/records/sponsor_obligation': () =>
        Response.json({ rows: [obligation('o1')], next_cursor: null, total_count: 1 }),
    });
    const { router } = renderApp('/o/exempel/motprestationer');

    const season = await screen.findByRole('combobox', { name: /season/i });
    const options = within(season)
      .getAllByRole('option')
      .map((o) => o.textContent ?? '');
    // Seasons around this one, not "NaN/NaN".
    const year = Number(isoDate().slice(0, 4));
    expect(options.some((o) => o.includes('NaN'))).toBe(false);
    expect(options).toContain(`${year}/${String((year + 1) % 100).padStart(2, '0')}`);

    fireEvent.click(screen.getByRole('button', { name: 'Overdue' }));
    await waitFor(() => expect(router.state.location.search).toContain('f='));
    const filters = JSON.parse(new URLSearchParams(router.state.location.search).get('f') ?? '[]');
    expect(filters[0]).toEqual({ field: 'due_date', op: 'before', value: isoDate() });
  });

  it('is not in the sidebar without a sponsorship pipeline', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/pipelines': () =>
        Response.json({ pipelines: [{ ...SPONSOR_PIPELINE, kind: 'sales' }] }),
    });
    renderApp('/o/exempel/companies');
    await screen.findByRole('navigation', { name: 'Huvudmeny' });
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: 'Motprestationer' })).not.toBeInTheDocument(),
    );
  });
});

describe('Motprestationer on a sponsorship deal (#50)', () => {
  function dealPage(extra: Record<string, (init?: RequestInit) => Response> = {}) {
    return signedInMember('production', {
      'GET /api/o/exempel/deals/d1': () =>
        Response.json({
          deal: {
            id: 'd1',
            name: 'Sponsoravtal',
            pipeline_id: 'p1',
            pipeline_kind: 'sponsorship',
            stage_id: 's1',
            stage: {
              id: 's1',
              name: 'Att kontakta',
              key: 'to_contact',
              category: 'open',
              probability: 5,
            },
            company: null,
            primary_contact: null,
            owner: null,
            currency: 'SEK',
            season: '2026/27',
            sponsorship_package_id: 'pk1',
            sponsorship_package: { id: 'pk1', name: 'Guld', is_active: true },
            contribution_count: 0,
            created_at: '2026-11-20T10:00:00Z',
            updated_at: '2026-11-30T10:00:00Z',
            deleted_at: null,
          },
          warnings: [],
        }),
      'GET /api/o/exempel/meta/deal': () =>
        Response.json({ ...META, entity_type: 'deal', fields: [] }),
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [SPONSOR_PIPELINE] }),
      'GET /api/o/exempel/timeline/deal/d1': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/deals/d1/contributions': () => Response.json({ contributions: [] }),
      'GET /api/o/exempel/sponsorship-packages': () => Response.json({ packages: [] }),
      'GET /api/o/exempel/deals/d1/obligations': () =>
        Response.json({ obligations: [obligation('o1')], default_season_start: '2026-09-01' }),
      ...extra,
    });
  }

  it('changes the status inline and creates from the package', async () => {
    const fetchMock = dealPage({
      'PATCH /api/o/exempel/obligations/o1': () =>
        Response.json({ sponsor_obligation: obligation('o1', { status: 'delivered' }) }),
      'POST /api/o/exempel/deals/d1/obligations/from-package': () =>
        Response.json({ created: [obligation('o2')], obligations: [] }),
    });
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Sponsring' }));

    const status = await screen.findByRole('combobox', { name: 'Status för Logga på bilen' });
    fireEvent.change(status, { target: { value: 'delivered' } });
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(true),
    );
    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({
      changes: [{ field: 'status', expected: 'planned', value: 'delivered' }],
    });

    fireEvent.click(screen.getByRole('button', { name: 'Skapa från paket' }));
    const dialog = await screen.findByRole('dialog', { name: 'Skapa från paket' });
    expect(within(dialog).getByLabelText('Säsongsstart')).toHaveValue('2026-09-01');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).endsWith('/obligations/from-package')),
      ).toBe(true),
    );
    expect(await screen.findByText('1 motprestation skapades')).toBeInTheDocument();
  });
});
