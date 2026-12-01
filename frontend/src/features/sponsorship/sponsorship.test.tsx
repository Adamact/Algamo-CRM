import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

import { isSeason } from './SponsorshipTab';

const META = {
  entity_type: 'deal',
  singular_key: 'entities.deal.singular',
  definite_key: 'entities.deal.definite',
  href_template: '/o/{org_slug}/deals/{id}',
  ownable: 'owner_user_id',
  fields: [],
};

const STAGES = [
  {
    id: 's1',
    key: 'to_contact',
    name: 'Att kontakta',
    category: 'open',
    probability: 5,
    color: null,
    position: 0,
  },
];

function pipeline(kind: 'sales' | 'sponsorship') {
  return {
    id: 'p1',
    name: kind === 'sales' ? 'Försäljning' : 'Sponsring',
    kind,
    is_default: true,
    currency: 'SEK',
    stages: STAGES,
  };
}

function deal(kind: 'sales' | 'sponsorship', extra: Record<string, unknown> = {}) {
  return {
    id: 'd1',
    name: 'Sponsoravtal Exempel AB',
    pipeline_id: 'p1',
    pipeline_kind: kind,
    stage_id: 's1',
    stage: { id: 's1', name: 'Att kontakta', key: 'to_contact', category: 'open', probability: 5 },
    company: null,
    primary_contact: null,
    owner: null,
    currency: 'SEK',
    amount_minor: 3_500_000,
    amount_interval: 'one_time',
    season: '2026/27',
    sponsorship_package_id: 'pk1',
    sponsorship_package: { id: 'pk1', name: 'Guld', is_active: true },
    contribution_count: 2,
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-30T10:00:00Z',
    deleted_at: null,
    ...extra,
  };
}

const CONTRIBUTIONS = [
  {
    id: 'c1',
    deal_id: 'd1',
    type: 'money',
    description: 'Kontant',
    estimated_value_minor: 2_000_000,
    status: 'promised',
    received_at: null,
    position: 1,
  },
  {
    id: 'c2',
    deal_id: 'd1',
    type: 'product',
    description: 'Material',
    estimated_value_minor: 1_500_000,
    status: 'received',
    received_at: '2026-11-30',
    position: 2,
  },
];

const PACKAGES = [
  {
    id: 'pk1',
    name: 'Guld',
    description: null,
    min_amount_minor: null,
    default_obligations: [],
    position: 1,
    is_active: true,
  },
  {
    id: 'pk2',
    name: 'Silver',
    description: null,
    min_amount_minor: null,
    default_obligations: [],
    position: 2,
    is_active: true,
  },
];

function dealPage(
  kind: 'sales' | 'sponsorship',
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return signedInMember('production', {
    'GET /api/o/exempel/deals/d1': () => Response.json({ deal: deal(kind), warnings: [] }),
    'GET /api/o/exempel/meta/deal': () => Response.json(META),
    'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [pipeline(kind)] }),
    'GET /api/o/exempel/timeline/deal/d1': () =>
      Response.json({ items: [], next_cursor: null, users: {} }),
    'GET /api/o/exempel/deals/d1/contributions': () =>
      Response.json({ contributions: CONTRIBUTIONS }),
    'GET /api/o/exempel/sponsorship-packages': () => Response.json({ packages: PACKAGES }),
    ...extra,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('isSeason', () => {
  it('takes consecutive years only', () => {
    expect(isSeason('2026/27')).toBe(true);
    expect(isSeason('2099/00')).toBe(true);
    expect(isSeason('')).toBe(true);
    expect(isSeason('2026/28')).toBe(false);
    expect(isSeason('26/27')).toBe(false);
  });
});

describe('Sponsring on a deal (#49)', () => {
  it('lists contributions with the total and adds one', async () => {
    const fetchMock = dealPage('sponsorship', {
      'POST /api/o/exempel/deals/d1/contributions': () =>
        Response.json({ contribution: { ...CONTRIBUTIONS[0], id: 'c3' } }, { status: 201 }),
    });
    renderApp('/o/exempel/deals/d1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Sponsring' }));

    expect(await screen.findByText('Material')).toBeInTheDocument();
    expect(
      screen.getByText(/Totalt: 35\s000\skr \(varav mottaget 15\s000\skr\)/),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Paket')).toHaveValue('pk1');
    expect(screen.getByLabelText('Säsong')).toHaveValue('2026/27');

    fireEvent.click(screen.getByRole('button', { name: 'Lägg till bidrag' }));
    fireEvent.change(screen.getByLabelText('Typ'), { target: { value: 'service' } });
    fireEvent.change(screen.getByLabelText('Beskrivning'), { target: { value: 'Bearbetning' } });
    fireEvent.change(screen.getByLabelText('Uppskattat värde'), { target: { value: '8 000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      type: 'service',
      description: 'Bearbetning',
      estimated_value_minor: 800000,
      status: 'promised',
      received_at: null,
    });
  });

  it('has no Sponsring tab on a sales deal', async () => {
    dealPage('sales');
    renderApp('/o/exempel/deals/d1');
    expect(await screen.findByRole('tab', { name: 'Historik' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Sponsring' })).not.toBeInTheDocument();
  });
});

describe('Sponsorpaket settings (#49)', () => {
  it('is listed only with a sponsorship pipeline and creates packages', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [pipeline('sponsorship')] }),
      'GET /api/o/exempel/sponsorship-packages': () => Response.json({ packages: PACKAGES }),
      'POST /api/o/exempel/sponsorship-packages': () =>
        Response.json({ package: { ...PACKAGES[0], id: 'pk3', name: 'Platina' } }, { status: 201 }),
    });
    renderApp('/o/exempel/settings/sponsor-packages');
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(await within(nav).findByRole('link', { name: 'Sponsorpaket' })).toBeInTheDocument();
    expect(await screen.findByText('Silver')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Nytt paket' }));
    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Platina' } });
    fireEvent.change(screen.getByLabelText('Minsta belopp'), { target: { value: '50 000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      name: 'Platina',
      description: null,
      min_amount_minor: 5_000_000,
      default_obligations: [],
    });
  });

  it('is not listed without a sponsorship pipeline', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [pipeline('sales')] }),
    });
    renderApp('/o/exempel/settings/general');
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    await within(nav).findByRole('link', { name: 'Allmänt' });
    expect(within(nav).queryByRole('link', { name: 'Sponsorpaket' })).not.toBeInTheDocument();
  });
});
