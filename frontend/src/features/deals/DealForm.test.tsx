import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Deal, Pipeline } from '@/api/deals';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const PIPELINE: Pipeline = {
  id: 'p1',
  name: 'Försäljning',
  kind: 'sales',
  is_default: true,
  currency: 'SEK',
  stages: [
    {
      id: 's1',
      key: 'new_lead',
      name: 'Ny lead',
      category: 'open',
      probability: 10,
      color: null,
      position: 0,
    },
    {
      id: 's2',
      key: 'quote_sent',
      name: 'Offert skickad',
      category: 'open',
      probability: 70,
      color: null,
      position: 1,
    },
    {
      id: 's3',
      key: 'won',
      name: 'Vunnen',
      category: 'won',
      probability: 100,
      color: null,
      position: 2,
    },
    {
      id: 's4',
      key: 'lost',
      name: 'Förlorad',
      category: 'lost',
      probability: 0,
      color: null,
      position: 3,
    },
  ],
};

const DEAL: Deal = {
  id: 'd1',
  name: 'Exempelgrossisten AB',
  pipeline_id: 'p1',
  pipeline_name: 'Försäljning',
  stage_id: 's2',
  stage: { id: 's2', name: 'Offert skickad', key: 'quote_sent', category: 'open', probability: 70 },
  amount_minor: 99_000,
  currency: 'SEK',
  amount_interval: 'monthly',
  annualized_minor: 1_188_000,
  expected_close_date: '2026-12-24',
  probability: null,
  effective_probability: 70,
  company_id: 'c1',
  company: { id: 'c1', name: 'Exempelgrossisten AB', deleted: false },
  primary_contact_id: null,
  primary_contact: null,
  stage_changed_at: '2026-11-30T10:00:00Z',
  closed_at: null,
  lost_reason: null,
  description: null,
  position: 'a0',
  owner_user_id: 'u1',
  owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
};

const LIST = '/api/o/exempel/records/deal?limit=50';

const META = {
  entity_type: 'deal',
  singular_key: 'entities.deal.singular',
  definite_key: 'entities.deal.definite',
  href_template: '/o/{org_slug}/deals/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('deal', 'name', 'text'),
    metaField('deal', 'stage_id', 'relation', { relation_to: 'pipeline_stage' }),
    metaField('deal', 'amount_minor', 'money_minor'),
    metaField('deal', 'owner_user_id', 'user'),
  ],
};
const plain = (text: string | null | undefined) => (text ?? '').replace(/[\u00a0\u202f]/g, ' ');

function handlers(extra: Record<string, () => Response> = {}) {
  return {
    [`GET ${LIST}`]: () => Response.json({ rows: [DEAL], next_cursor: null, total_count: 1 }),
    'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [PIPELINE] }),
    'GET /api/o/exempel/meta/deal': () => Response.json(META),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
      }),
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('DealsPage', () => {
  it('lists deals with stage and the sv-SE value per month', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/deals');

    const row = (await screen.findByText('Exempelgrossisten AB')).closest('tr');
    const cells = within(row as HTMLElement);
    expect(cells.getByText('Offert skickad')).toBeInTheDocument();
    expect(plain(cells.getByText(/kr\/mån/).textContent)).toBe('990 kr/mån');
  });
});

describe('DealForm', () => {
  it('parses the amount, defaults stage and currency and sends öre', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/deals': () =>
          Response.json({ deal: DEAL, warnings: ['contact_other_company'] }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/deals');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny affär' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny affär' });
    await within(dialog).findByRole('option', { name: 'Ny lead' });
    fireEvent.change(within(dialog).getByLabelText('Namn'), {
      target: { value: 'Attestro Kontroll' },
    });
    const amount = within(dialog).getByLabelText('Värde');

    fireEvent.change(amount, { target: { value: '990.50.1' } });
    fireEvent.blur(amount);
    expect(
      within(dialog).getByText('Ange ett belopp, t.ex. 990 eller 1 990,50.'),
    ).toBeInTheDocument();
    fireEvent.change(amount, { target: { value: '1\u00a0990,50 kr' } });
    fireEvent.blur(amount);
    expect(amount).toHaveValue('1 990,50');
    fireEvent.change(within(dialog).getByLabelText('Period'), { target: { value: 'monthly' } });
    expect(within(dialog).getByLabelText('Steg')).toHaveValue('s1');
    expect(within(dialog).getByLabelText('Sannolikhet (%)')).toHaveAttribute('placeholder', '10');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa affär' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/deals' && init?.method === 'POST',
    );
    expect(bodyOf(call?.[1])).toMatchObject({
      name: 'Attestro Kontroll',
      stage_id: 's1',
      pipeline_id: 'p1',
      amount_minor: 199_050,
      amount_interval: 'monthly',
      currency: 'SEK',
      owner_user_id: 'u1',
    });
    expect(
      await screen.findByText('Kontaktpersonen hör till ett annat företag'),
    ).toBeInTheDocument();
  });

  it('asks why a deal was lost; Avbryt cancels and Spara sends the reason', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/deals': () =>
          Response.json({ deal: DEAL, warnings: [] }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/deals');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny affär' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny affär' });
    await within(dialog).findByRole('option', { name: 'Förlorad' });
    fireEvent.change(within(dialog).getByLabelText('Namn'), {
      target: { value: 'Förlorad affär' },
    });
    fireEvent.change(within(dialog).getByLabelText('Steg'), { target: { value: 's4' } });

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa affär' }));
    let lost = screen.getByRole('dialog', { name: 'Varför förlorades affären?' });
    fireEvent.click(within(lost).getByRole('button', { name: 'Avbryt' }));
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa affär' }));
    lost = screen.getByRole('dialog', { name: 'Varför förlorades affären?' });
    fireEvent.change(within(lost).getByLabelText('Förlustorsak'), {
      target: { value: 'För dyrt' },
    });
    fireEvent.click(within(lost).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(call?.[1])).toMatchObject({ stage_id: 's4', lost_reason: 'För dyrt' });
  });
});
