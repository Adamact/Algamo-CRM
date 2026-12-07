import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { FollowUp, FollowUpQueue, QueueRow } from '@/api/followUps';
import { renderApp, signedInMember } from '@/test/renderApp';

const ORG = '/api/o/exempel';
const QUEUE = `${ORG}/follow-ups/queue`;
const OUTLOOK_URL = 'https://outlook.office365.com/owa/?ItemID=AAMk-f1';

function followUp(id: string, overrides: Partial<FollowUp> = {}): FollowUp {
  return {
    id,
    contact_id: `p-${id}`,
    company_id: null,
    deal_id: null,
    owner_user_id: 'u1',
    kind: 'no_reply',
    attempt_number: 2,
    due_date: '2026-12-03',
    original_due_date: '2026-12-03',
    status: 'open',
    resolution: null,
    resolution_note: null,
    manually_rescheduled: false,
    snooze_count: 0,
    last_signal: null,
    note: null,
    completed_at: null,
    created_at: '2026-11-20T09:00:00Z',
    updated_at: `2026-11-30T09:00:00.123456Z#${id}`,
    ...overrides,
  };
}

function row(id: string, name: string, extra: Partial<QueueRow> = {}): QueueRow {
  return {
    follow_up: followUp(id),
    contact: { id: `p-${id}`, name },
    company: null,
    deal: null,
    owner: { user_id: 'u1', name: 'Anna Berg', initials: 'AB', active: true },
    overdue_working_days: 0,
    last_contact: null,
    draft_opened: false,
    attempts: null,
    draft: { available: true, reason: null },
    ...extra,
  };
}

function queue(rows: QueueRow[]): FollowUpQueue {
  return {
    today: '2026-12-03',
    next_due_date: null,
    max_attempts: 3,
    sections: [
      { key: 'overdue', count: 0, has_more: false, rows: [] },
      { key: 'today', count: rows.length, has_more: false, rows },
      { key: 'upcoming', count: 0, has_more: false, rows: [] },
    ],
  };
}

const LINKED = {
  state: 'connected',
  linked_here: true,
  link_id: 'l1',
  needs_reauth: false,
  sync_enabled: true,
  sync_failing: false,
  account: null,
};

function fakeTab() {
  return { closed: false, opener: window, location: { href: 'about:blank' }, close: vi.fn() };
}

function setup() {
  let opened = false;
  const fetchMock = signedInMember('production', {
    'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
    [`GET ${ORG}/mail/preferences`]: () => Response.json({ default_open_method: 'outlook_web' }),
    [`GET ${ORG}/mail/account`]: () => Response.json(LINKED),
    // The server marks the row once its draft is opened.
    [`GET ${QUEUE}`]: () =>
      Response.json(
        queue([
          row('f1', 'Åsa Öberg', { draft_opened: opened }),
          row('f2', 'Bertil Ek', { draft: { available: false, reason: 'no_email' } }),
        ]),
      ),
    [`GET ${ORG}/follow-ups/queue/contacts/p-f1/recent`]: () =>
      Response.json({
        contact: {
          id: 'p-f1',
          name: 'Åsa Öberg',
          title: null,
          company: null,
          email: 'asa.oberg@example.com',
          phone: null,
          status: null,
        },
        outreach: [],
      }),
    [`POST ${ORG}/follow-ups/f1/draft`]: () => {
      opened = true;
      return Response.json({
        draft_id: 'dr1',
        status: 'created',
        status_reason: null,
        open_method: 'outlook_web',
        url: OUTLOOK_URL,
        reused: false,
        missing: [],
        reconnect: false,
      });
    },
  });
  renderApp('/o/exempel/follow-ups');
  return fetchMock;
}

function draftPosts(fetchMock: ReturnType<typeof signedInMember>) {
  return fetchMock.mock.calls
    .filter(([url, init]) => init?.method === 'POST' && String(url).endsWith('/draft'))
    .map(([url]) => String(url));
}

const press = (key: string) => fireEvent.keyDown(document.activeElement ?? document.body, { key });

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('Öppna utkast in Följ upp idag (#92)', () => {
  it('opens the active row’s draft with o and shows Utkast öppnat afterwards', async () => {
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const fetchMock = setup();
    const today = await screen.findByRole('region', { name: 'Idag 2' });
    expect(within(today).queryByText('Utkast öppnat')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(`${ORG}/mail/account`, expect.anything()),
    );

    press('j');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f1');
    press('o');
    expect(open).toHaveBeenCalledWith('about:blank', '_blank');
    await waitFor(() => expect(tab.location.href).toBe(OUTLOOK_URL));
    expect(draftPosts(fetchMock)).toEqual([`${ORG}/follow-ups/f1/draft`]);
    // The queue is fetched again and the row says its draft is open.
    expect(await within(today).findByText('Utkast öppnat')).toBeInTheDocument();
  });

  it('does not prepare a draft with o on a row without an email address', async () => {
    const open = vi.spyOn(window, 'open');
    const fetchMock = setup();
    await screen.findByRole('region', { name: 'Idag 2' });

    press('j');
    press('j');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f2');
    press('o');
    expect(await screen.findAllByText('Kontakten saknar e-postadress')).not.toHaveLength(0);
    expect(open).not.toHaveBeenCalled();
    expect(draftPosts(fetchMock)).toEqual([]);
  });

  it('offers the draft in the side panel and lists o in Kortkommandon', async () => {
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    const fetchMock = setup();
    await screen.findByRole('region', { name: 'Idag 2' });

    press('j');
    press('Enter');
    const panel = await screen.findByRole('complementary', { name: 'Åsa Öberg' });
    fireEvent.click(within(panel).getByRole('button', { name: 'Öppna utkast' }));
    await waitFor(() => expect(draftPosts(fetchMock)).toEqual([`${ORG}/follow-ups/f1/draft`]));

    press('Escape');
    act(() => (document.activeElement as HTMLElement).blur());
    fireEvent.keyDown(document.body, { key: '?' });
    const help = screen.getByRole('dialog', { name: 'Kortkommandon' });
    expect(within(help).getByText('o')).toBeInTheDocument();
    expect(within(help).getByText('Öppna utkast för raden')).toBeInTheDocument();
  });
});
