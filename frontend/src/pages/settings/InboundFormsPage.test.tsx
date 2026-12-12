import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const BASE = '/api/o/exempel/settings/inbound-forms';
const SECRET = 'fiktiv-hemlighet-som-bara-visas-en-gang';

const PIPELINE = {
  id: 'pl1',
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
      position: 10,
    },
    {
      id: 's2',
      key: 'qualified',
      name: 'Kvalificerad',
      category: 'open',
      probability: 30,
      color: null,
      position: 20,
    },
    {
      id: 's9',
      key: 'won',
      name: 'Vunnen',
      category: 'won',
      probability: 100,
      color: null,
      position: 90,
    },
  ],
};

const ENDPOINT = {
  id: 'e1',
  name: 'Boka demo',
  url: 'https://crm.exempel.test/api/inbound/forms/e1',
  target_pipeline_id: 'pl1',
  target_stage_id: 's1',
  default_owner_user_id: 'u1',
  owner_left: false,
  is_active: true,
  previous_secret_valid_until: null,
  created_at: '2026-12-08T09:00:00Z',
  updated_at: '2026-12-08T09:00:00Z',
};

function handlers(
  endpoints: unknown[],
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return {
    [`GET ${BASE}`]: () => Response.json({ endpoints }),
    'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [PIPELINE] }),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
      }),
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('InboundFormsPage', () => {
  it('creates an endpoint and shows its secret once', async () => {
    const create = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ endpoint: ENDPOINT, secret: SECRET }, { status: 201 }),
    );
    signedInMember('production', handlers([], { [`POST ${BASE}`]: create }));
    renderApp('/o/exempel/settings/inbound-forms');

    expect(await screen.findByText('Inga formulär än')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Nytt formulär' }));
    const form = screen.getByRole('form', { name: 'Nytt formulär' });
    fireEvent.change(within(form).getByLabelText('Namn'), { target: { value: 'Boka demo' } });
    await within(form).findByRole('option', { name: 'Kvalificerad' });
    fireEvent.change(within(form).getByLabelText('Startsteg'), { target: { value: 's2' } });
    // Only open stages can be the start.
    expect(within(form).queryByRole('option', { name: 'Vunnen' })).not.toBeInTheDocument();
    fireEvent.click(within(form).getByRole('button', { name: 'Skapa formulär' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(bodyOf(create.mock.calls[0]?.[0])).toEqual({
      name: 'Boka demo',
      target_pipeline_id: 'pl1',
      target_stage_id: 's2',
      default_owner_user_id: null,
      is_active: true,
    });
    const reveal = await screen.findByRole('region', { name: 'Hemlighet för Boka demo' });
    expect(within(reveal).getByText(SECRET)).toBeInTheDocument();
    expect(within(reveal).getByText(/Den visas bara den här gången/)).toBeInTheDocument();
    fireEvent.click(within(reveal).getByRole('button', { name: 'Klar' }));
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
  });

  it('warns when the Ansvarig has left and renews the secret', async () => {
    const rotate = vi.fn(() =>
      Response.json({
        endpoint: { ...ENDPOINT, previous_secret_valid_until: '2026-12-09T09:00:00Z' },
        secret: SECRET,
      }),
    );
    signedInMember(
      'production',
      handlers([{ ...ENDPOINT, owner_left: true }], { [`POST ${BASE}/e1/rotate-secret`]: rotate }),
    );
    renderApp('/o/exempel/settings/inbound-forms');

    const card = await screen.findByRole('region', { name: 'Boka demo' });
    expect(
      within(card).getByText('Ansvarig har lämnat organisationen – välj en ny'),
    ).toBeInTheDocument();
    expect(within(card).getByText(ENDPOINT.url)).toBeInTheDocument();
    expect(within(card).getByText('Försäljning · Ny lead')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Skapa ny hemlighet' }));

    await waitFor(() => expect(rotate).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(SECRET)).toBeInTheDocument();
  });

  it('lists recent submissions with links and retries a failed one', async () => {
    const retry = vi.fn(() => Response.json({ id: 'sub2', status: 'received' }, { status: 202 }));
    signedInMember(
      'production',
      handlers([ENDPOINT], {
        [`GET ${BASE}/e1/submissions`]: () =>
          Response.json({
            submissions: [
              {
                id: 'sub1',
                received_at: '2026-12-08T09:30:00Z',
                processed_at: '2026-12-08T09:30:05Z',
                status: 'created',
                error: null,
                can_retry: false,
                company: { id: 'c1', name: 'Exempelbolaget AB' },
                person: { id: 'p1', name: 'Åsa Öberg' },
                deal: { id: 'd1', name: 'Demo – Exempelbolaget AB' },
              },
              {
                id: 'sub2',
                received_at: '2026-12-08T09:40:00Z',
                processed_at: '2026-12-08T09:40:02Z',
                status: 'failed',
                error: 'email_suppressed',
                can_retry: true,
                company: null,
                person: null,
                deal: null,
              },
            ],
          }),
        [`POST ${BASE}/e1/submissions/sub2/retry`]: retry,
      }),
    );
    renderApp('/o/exempel/settings/inbound-forms');

    const card = await screen.findByRole('region', { name: 'Boka demo' });
    fireEvent.click(within(card).getByRole('button', { name: 'Senaste inskick' }));
    const table = await within(card).findByRole('table');
    expect(within(table).getByRole('link', { name: 'Demo – Exempelbolaget AB' })).toHaveAttribute(
      'href',
      '/o/exempel/deals/d1',
    );
    expect(within(table).getByRole('link', { name: 'Åsa Öberg' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p1',
    );
    expect(within(table).getByText('Skapad')).toBeInTheDocument();
    expect(
      within(table).getByText(/adressen är spärrad efter en GDPR-radering/),
    ).toBeInTheDocument();
    const buttons = within(table).getAllByRole('button', { name: 'Försök igen' });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]!);

    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  });
});
