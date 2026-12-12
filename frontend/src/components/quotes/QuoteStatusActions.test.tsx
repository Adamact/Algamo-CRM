import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Quote } from '@/api/quotes';
import { renderApp, signedInMember } from '@/test/renderApp';
import { emptyTimeline, QUOTE_META, testQuote, testTier } from '@/test/quoteFixtures';

type Handler = (init?: RequestInit) => Response | Promise<Response>;

function routes(quote: Quote, extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: [testTier()] }),
    'GET /api/o/exempel/settings/sections/quotes': () =>
      Response.json({
        default_validity_days: 14,
        sent_stage_id: null,
        expiry_reminder_working_days: 3,
      }),
    'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [QUOTE_META] }),
    'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
    'GET /api/o/exempel/quotes': () => Response.json({ quotes: [quote], next_cursor: null }),
    [`GET /api/o/exempel/quotes/${quote.id}`]: () => Response.json({ quote }),
    [`GET /api/o/exempel/timeline/quote/${quote.id}`]: emptyTimeline,
    ...extra,
  };
}

function statusBody(fetchMock: ReturnType<typeof signedInMember>) {
  const call = fetchMock.mock.calls.find(([url, init]) => {
    return init?.method === 'POST' && String(url).endsWith('/status');
  });
  return call ? (JSON.parse(String(call[1]?.body)) as Record<string, unknown>) : null;
}

async function openPanel(id = 'q1') {
  renderApp(`/o/exempel/quotes?quote=${id}`);
  return within(await screen.findByRole('complementary', { name: /OFF-2026/ }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('offert status actions (#121)', () => {
  it('offers only the allowed actions and sends with the version it read', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    const sent = testQuote({
      status: 'sent',
      sent_at: '2026-12-02T09:00:00+00:00',
      updated_at: '2026-12-02T09:00:00+00:00',
      allowed_actions: ['accept', 'reject', 'withdraw', 'new_version'],
    });
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json({ quote: sent, deal_moved: true }),
    });
    const panel = await openPanel();
    const actions = within(await panel.findByRole('group', { name: 'Status för offerten' }));
    expect(actions.getByRole('button', { name: 'Återkalla' })).toBeInTheDocument();
    expect(actions.queryByRole('button', { name: 'Markera som accepterad' })).toBeNull();
    expect(actions.queryByRole('button', { name: 'Ny version' })).toBeNull();

    fireEvent.click(actions.getByRole('button', { name: 'Markera som skickad' }));
    expect(await screen.findByText('Offerten markerades som skickad')).toBeInTheDocument();
    expect(statusBody(fetchMock)).toEqual({
      action: 'send',
      expected_updated_at: quote.updated_at,
    });
    expect(
      await actions.findByRole('button', { name: 'Markera som accepterad' }),
    ).toBeInTheDocument();
  });

  it('says why a draft whose Giltig till has passed cannot be marked as sent', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json(
          { error: { code: 'invalid_field', field: 'valid_until', reason: 'in_the_past' } },
          { status: 422 },
        ),
    });
    const panel = await openPanel();
    const actions = within(await panel.findByRole('group', { name: 'Status för offerten' }));
    fireEvent.click(actions.getByRole('button', { name: 'Markera som skickad' }));
    // Not lost: the direct action has no field to show it at, so it is a toast.
    expect(
      await screen.findByText(
        'Giltig till har redan passerat. Ändra datumet innan du markerar offerten som skickad.',
      ),
    ).toBeInTheDocument();
  });

  it('asks whether the deal is won before accepting', async () => {
    const quote = testQuote({
      status: 'sent',
      allowed_actions: ['accept', 'reject', 'withdraw', 'new_version'],
    });
    const accepted = testQuote({ status: 'accepted', allowed_actions: ['new_version'] });
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json({ quote: accepted, deal_moved: true }),
    });
    const panel = await openPanel();
    fireEvent.click(await panel.findByRole('button', { name: 'Markera som accepterad' }));
    const dialog = within(await screen.findByRole('alertdialog'));
    expect(dialog.getByText('Vill du flytta affären till Vunnen?')).toBeInTheDocument();
    // Nothing is sent until the member answers.
    expect(statusBody(fetchMock)).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: 'Ja' }));
    await waitFor(() =>
      expect(statusBody(fetchMock)).toEqual({
        action: 'accept',
        move_deal_to_won: true,
        expected_updated_at: quote.updated_at,
      }),
    );
  });

  it('needs an Orsak to mark a quote as rejected', async () => {
    const quote = testQuote({
      status: 'sent',
      allowed_actions: ['accept', 'reject', 'withdraw', 'new_version'],
    });
    const rejected = testQuote({
      status: 'rejected',
      decision_reason: 'För dyrt i år',
      allowed_actions: ['new_version'],
    });
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json({ quote: rejected, deal_moved: false }),
    });
    const panel = await openPanel();
    fireEvent.click(await panel.findByRole('button', { name: 'Markera som avböjd' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Markera som avböjd' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Markera som avböjd' }));
    expect(await dialog.findByText('Ange en orsak')).toBeInTheDocument();
    expect(statusBody(fetchMock)).toBeNull();

    fireEvent.change(dialog.getByLabelText('Orsak'), { target: { value: 'För dyrt i år' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Markera som avböjd' }));
    expect(await panel.findByText('Orsak: För dyrt i år')).toBeInTheDocument();
    expect(statusBody(fetchMock)).toEqual({
      action: 'reject',
      reason: 'För dyrt i år',
      expected_updated_at: quote.updated_at,
    });
  });

  it('sends an expired quote again only with a new Giltig till', async () => {
    const quote = testQuote({
      status: 'expired',
      valid_until: '2026-11-30',
      allowed_actions: ['send', 'new_version'],
    });
    signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json(
          {
            error: {
              code: 'invalid_field',
              field: 'valid_until',
              reason: 'not_in_future',
              request_id: 'r1',
            },
          },
          { status: 422 },
        ),
    });
    const panel = await openPanel();
    fireEvent.click(await panel.findByRole('button', { name: 'Skicka igen' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Skicka igen' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Skicka igen' }));
    expect(await dialog.findByText('Giltig till måste vara efter idag')).toBeInTheDocument();
  });

  it('says so when someone else changed the quote first', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    signedInMember('production', {
      ...routes(quote),
      'POST /api/o/exempel/quotes/q1/status': () =>
        Response.json({ error: { code: 'stale_write', request_id: 'r1' } }, { status: 409 }),
    });
    const panel = await openPanel();
    fireEvent.click(await panel.findByRole('button', { name: 'Återkalla' }));
    expect(await panel.findByRole('alert')).toHaveTextContent(
      'Offerten har ändrats av någon annan',
    );
  });

  it('links the versions both ways and needs a Kontaktperson for Förbered e-post', async () => {
    const quote = testQuote({
      status: 'rejected',
      allowed_actions: [],
      supersedes: { id: 'q0', quote_number: 'OFF-2026-0000', deleted: false },
      superseded_by: { id: 'q2', quote_number: 'OFF-2026-0002' },
    });
    signedInMember('production', routes(quote));
    const panel = await openPanel();
    expect(await panel.findByText('Ersatt av')).toBeInTheDocument();
    expect(panel.getByRole('button', { name: 'OFF-2026-0002' })).toBeInTheDocument();
    expect(panel.getByRole('button', { name: 'OFF-2026-0000' })).toBeInTheDocument();
    expect(panel.getByRole('button', { name: 'Förbered e-post' })).toBeDisabled();
    expect(
      panel.getByText('Välj en kontaktperson på offerten för att förbereda e-post.'),
    ).toBeInTheDocument();
  });
});
