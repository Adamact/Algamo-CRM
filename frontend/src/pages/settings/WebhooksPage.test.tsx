import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const BASE = '/api/o/exempel/settings/webhooks';
const SECRET = 'whsec_fiktiv-hemlighet-som-bara-visas-en-gang';
const EVENT_TYPES = [
  'company.created',
  'company.updated',
  'company.deleted',
  'company.restored',
  'deal.created',
  'deal.updated',
  'deal.deleted',
  'deal.restored',
  'deal.stage_changed',
];

const ENDPOINT = {
  id: 'w1',
  name: 'Ekonomisystemet',
  url: 'https://hooks.exempel.test/crm',
  event_types: ['deal.stage_changed'],
  is_active: true,
  disabled_reason: null,
  consecutive_failures: 0,
  gdpr_confirmed_at: '2026-12-08T09:00:00Z',
  created_at: '2026-12-08T09:00:00Z',
  updated_at: '2026-12-08T09:00:00Z',
};

const DELIVERY = {
  id: 'd1',
  event_id: 'evt_0123',
  event_type: 'deal.stage_changed',
  entity_type: 'deal',
  entity_id: 'deal1',
  attempt: 8,
  status: 'dead',
  next_attempt_at: null,
  response_status: 500,
  response_snippet: 'Internt fel',
  created_at: '2026-12-08T09:00:00Z',
  delivered_at: null,
};

function handlers(
  endpoints: unknown[],
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return {
    [`GET ${BASE}`]: () => Response.json({ endpoints, event_types: EVENT_TYPES }),
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('WebhooksPage', () => {
  it('needs the GDPR confirmation, creates a webhook and shows its secret once', async () => {
    const create = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ endpoint: ENDPOINT, secret: SECRET }, { status: 201 }),
    );
    signedInMember('production', handlers([], { [`POST ${BASE}`]: create }));
    renderApp('/o/exempel/settings/webhooks');

    expect(await screen.findByText('Inga webhooks')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Lägg till webhook' }));
    const form = screen.getByRole('form', { name: 'Lägg till webhook' });
    fireEvent.change(within(form).getByLabelText('Namn'), {
      target: { value: 'Ekonomisystemet' },
    });
    fireEvent.change(within(form).getByLabelText('Adress (https)'), {
      target: { value: ENDPOINT.url },
    });
    const deals = within(form).getByRole('group', { name: 'Affärer' });
    fireEvent.click(within(deals).getByLabelText('Bytt steg'));
    const create_ = within(form).getByRole('button', { name: 'Skapa webhook' });
    expect(create_).toBeDisabled();
    fireEvent.click(
      within(form).getByLabelText(/Jag förstår att data skickas till en extern mottagare/),
    );
    expect(create_).toBeEnabled();
    fireEvent.click(create_);

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(bodyOf(create.mock.calls[0]?.[0])).toEqual({
      name: 'Ekonomisystemet',
      url: ENDPOINT.url,
      event_types: ['deal.stage_changed'],
      gdpr_confirmed: true,
    });
    const reveal = await screen.findByRole('region', { name: 'Hemlighet för Ekonomisystemet' });
    expect(within(reveal).getByText(SECRET)).toBeInTheDocument();
    fireEvent.click(within(reveal).getByRole('button', { name: 'Klar' }));
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
  });

  it('explains a refused private address', async () => {
    signedInMember(
      'production',
      handlers([], {
        [`POST ${BASE}`]: () =>
          Response.json(
            { error: { code: 'invalid_field', field: 'url', reason: 'private_address' } },
            { status: 422 },
          ),
      }),
    );
    renderApp('/o/exempel/settings/webhooks');

    fireEvent.click(await screen.findByRole('button', { name: 'Lägg till webhook' }));
    const form = screen.getByRole('form', { name: 'Lägg till webhook' });
    fireEvent.change(within(form).getByLabelText('Namn'), { target: { value: 'Intern' } });
    fireEvent.change(within(form).getByLabelText('Adress (https)'), {
      target: { value: 'https://intern.exempel.test/' },
    });
    fireEvent.click(within(form).getByLabelText('Skapad', { selector: '[value="deal.created"]' }));
    fireEvent.click(
      within(form).getByLabelText(/Jag förstår att data skickas till en extern mottagare/),
    );
    fireEvent.click(within(form).getByRole('button', { name: 'Skapa webhook' }));

    expect(
      await screen.findByText(
        'Adressen går till ett internt eller privat nät. Använd en publik adress.',
      ),
    ).toBeInTheDocument();
  });

  it('shows an auto-disabled webhook, its deliveries and retries a dead one', async () => {
    const retry = vi.fn(() =>
      Response.json({ delivery: { ...DELIVERY, status: 'pending' } }, { status: 202 }),
    );
    signedInMember(
      'production',
      handlers(
        [
          {
            ...ENDPOINT,
            is_active: false,
            disabled_reason: 'consecutive_failures',
            consecutive_failures: 20,
          },
        ],
        {
          [`GET ${BASE}/w1/deliveries`]: () => Response.json({ deliveries: [DELIVERY] }),
          [`POST ${BASE}/deliveries/d1/retry`]: retry,
        },
      ),
    );
    renderApp('/o/exempel/settings/webhooks');

    const card = await screen.findByRole('region', { name: /Ekonomisystemet/ });
    expect(
      within(card).getByText(/Inaktiverades efter 20 misslyckade leveranser/),
    ).toBeInTheDocument();
    expect(within(card).getByText('Affärer · Bytt steg')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Aktivera' })).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Leveranser' }));
    const table = await within(card).findByRole('table', { name: 'Leveranser' });
    expect(within(table).getByText('Gav upp')).toBeInTheDocument();
    expect(within(table).getByText(/Internt fel/)).toBeInTheDocument();
    fireEvent.click(within(table).getByRole('button', { name: 'Försök igen' }));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  });

  it('sends a test event and deletes after a confirmation', async () => {
    const test = vi.fn(() => Response.json({ delivery_id: 'd2' }, { status: 202 }));
    const remove = vi.fn(() => new Response(null, { status: 204 }));
    signedInMember(
      'production',
      handlers([ENDPOINT], {
        [`POST ${BASE}/w1/test`]: test,
        [`DELETE ${BASE}/w1`]: remove,
        [`GET ${BASE}/w1/deliveries`]: () => Response.json({ deliveries: [] }),
      }),
    );
    renderApp('/o/exempel/settings/webhooks');

    const card = await screen.findByRole('region', { name: 'Ekonomisystemet' });
    fireEvent.click(within(card).getByRole('button', { name: 'Skicka testhändelse' }));
    await waitFor(() => expect(test).toHaveBeenCalledTimes(1));

    fireEvent.click(within(card).getByRole('button', { name: 'Ta bort' }));
    expect(remove).not.toHaveBeenCalled();
    expect(within(card).getByText(/Ta bort webhooken Ekonomisystemet\?/)).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Ta bort' }));
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
  });
});
