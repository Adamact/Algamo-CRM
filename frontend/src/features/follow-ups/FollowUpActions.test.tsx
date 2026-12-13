import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { FollowUp } from '@/api/followUps';
import { ToastProvider } from '@/components/toast/Toast';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG, testSession } from '@/test/renderApp';

import { snoozeBase } from './ActionDialogs';
import { FollowUpActionMenu } from './FollowUpActionMenu';

type Handlers = Parameters<typeof mockApi>[0];

const BASE = '/api/o/exempel/follow-ups/f1';

const FOLLOW_UP: FollowUp = {
  id: 'f1',
  contact_id: 'p1',
  company_id: null,
  deal_id: null,
  owner_user_id: 'u1',
  kind: 'no_reply',
  attempt_number: 1,
  due_date: '2026-12-23',
  original_due_date: '2026-12-23',
  status: 'open',
  resolution: null,
  resolution_note: null,
  manually_rescheduled: false,
  snooze_count: 0,
  last_signal: null,
  note: null,
  completed_at: null,
  created_at: '2026-12-16T09:00:00Z',
  updated_at: '2026-12-16T09:00:00.123456Z',
};

function result(followUp: Partial<FollowUp> = {}, token: string | null = 'tok1') {
  return Response.json({
    follow_up: { ...FOLLOW_UP, ...followUp },
    created: null,
    undo_token: token,
    undo_seconds: 10,
  });
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function posts(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === 'POST')
    .map(([url, init]) => ({ url: String(url), body: bodyOf(init) }));
}

function renderMenu(handlers: Handlers, followUp: FollowUp = FOLLOW_UP, org: unknown = TEST_ORG) {
  const fetchMock = mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    ...handlers,
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={org as OrgContextValue}>
        <ToastProvider>
          <FollowUpActionMenu followUp={followUp} name="Åsa Öberg" />
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('follow-up actions', () => {
  it('takes focus into the snooze dialog and gives it back on Escape (#286)', async () => {
    renderMenu({});
    const opener = screen.getByRole('button', { name: 'Snooza' });
    opener.focus();
    fireEvent.click(opener);
    const dialog = await screen.findByRole('dialog', { name: 'Snooza uppföljningen' });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it('snoozes to tomorrow with the concurrency token and undoes from the toast', async () => {
    const fetchMock = renderMenu({
      [`POST ${BASE}/snooze`]: () =>
        result({ due_date: '2026-12-28', manually_rescheduled: true, snooze_count: 1 }),
      'POST /api/o/exempel/follow-ups/undo/tok1': () => Response.json({ ok: true }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Snooza' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imorgon' }));

    expect(await screen.findByText('Uppföljningen snoozades till mån 28 dec')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(posts(fetchMock)[0]).toEqual({
      url: `${BASE}/snooze`,
      body: { preset: 'tomorrow', expected_updated_at: FOLLOW_UP.updated_at },
    });

    fireEvent.click(screen.getByRole('button', { name: 'Ångra' }));
    expect(await screen.findByText('Ändringen ångrades')).toBeInTheDocument();
    expect(posts(fetchMock).map((call) => call.url)).toContain(
      '/api/o/exempel/follow-ups/undo/tok1',
    );
  });

  it('says so when the undo has expired', async () => {
    renderMenu({
      [`POST ${BASE}/mark-replied`]: () => result({ status: 'replied' }),
      'POST /api/o/exempel/follow-ups/undo/tok1': () =>
        Response.json({ error: { code: 'not_found' } }, { status: 404 }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Markera som besvarad' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ångra' }));
    expect(await screen.findByText('Det gick inte att ångra längre.')).toBeInTheDocument();
  });

  it('shows where each preset leads, counted from the due date of an upcoming row (#349)', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-12T09:00:00Z'));
    try {
      const fetchMock = renderMenu(
        {
          'GET /api/o/exempel/calendar/snooze-dates': () =>
            Response.json({
              tomorrow: '2026-12-18',
              two_working_days: '2026-12-21',
              next_week: '2026-12-21',
            }),
        },
        { ...FOLLOW_UP, due_date: '2026-12-17' },
      );

      fireEvent.click(screen.getByRole('button', { name: 'Snooza' }));
      expect(await screen.findByRole('button', { name: 'Imorgon fre 18 dec' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Om 2 arbetsdagar mån 21 dec' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Nästa vecka mån 21 dec' })).toBeVisible();
      expect(fetchMock.mock.calls.map(([url]) => String(url))).toContain(
        '/api/o/exempel/calendar/snooze-dates?due=2026-12-17',
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('counts the presets from one day only when every row shares it (#349)', () => {
    const today = '2026-12-12';
    expect(snoozeBase(today, ['2026-12-17'])).toBe('2026-12-17');
    expect(snoozeBase(today, ['2026-12-01', today])).toBe(today);
    expect(snoozeBase(today, ['2026-12-17', '2026-12-17'])).toBe('2026-12-17');
    expect(snoozeBase(today, ['2026-12-01', '2026-12-17'])).toBeNull();
    expect(snoozeBase(today, [])).toBe(today);
  });

  it('shows the conflict toast when someone else already handled the row', async () => {
    renderMenu({
      [`POST ${BASE}/snooze`]: () =>
        Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Snooza' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Nästa vecka' }));

    expect(
      await screen.findByText('Någon annan har redan hanterat den här uppföljningen'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('asks before snoozing to a day off picked in the calendar', async () => {
    const days = Array.from({ length: 42 }, (_, index) => {
      const date = new Date(Date.UTC(2026, 11, 21 + index)).toISOString().slice(0, 10);
      const off = date === '2026-12-24';
      return {
        date,
        is_working: !off,
        reason: off ? { kind: 'holiday', key: 'julafton', label: null } : null,
      };
    });
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-23T09:00:00Z'));
    try {
      const fetchMock = renderMenu({
        'GET /api/o/exempel/calendar/days': () => Response.json({ days }),
        [`POST ${BASE}/snooze`]: () => result({ due_date: '2026-12-24' }),
      });

      fireEvent.click(screen.getByRole('button', { name: 'Snooza' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Välj datum...' }));
      const julafton = await screen.findByRole('button', {
        name: 'tors 24 dec, ledig dag: Julafton',
      });
      expect(screen.getByRole('table', { name: 'december 2026 – januari 2027' })).toBeVisible();
      expect(screen.getByRole('columnheader', { name: 'mån' })).toBeInTheDocument();
      fireEvent.click(julafton);
      expect(
        screen.getByText('Det här är en ledig dag (Julafton). Välj ändå?'),
      ).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Välj ändå' }));

      await waitFor(() =>
        expect(posts(fetchMock)[0]?.body).toEqual({
          date: '2026-12-24',
          confirm_non_working: true,
          expected_updated_at: FOLLOW_UP.updated_at,
        }),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('completes without scheduling the next follow-up when the box is unchecked', async () => {
    const fetchMock = renderMenu({
      [`POST ${BASE}/complete`]: () => result({ status: 'done' }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Markera som klar' }));
    expect(await screen.findByRole('dialog', { name: 'Hur har du kontaktat dem?' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('Kanal'), { target: { value: 'linkedin' } });
    fireEvent.click(screen.getByLabelText('Schemalägg nästa uppföljning'));
    fireEvent.click(screen.getAllByRole('button', { name: 'Markera som klar' }).at(-1)!);

    expect(await screen.findByText('Uppföljningen markerades som klar')).toBeInTheDocument();
    expect(posts(fetchMock)[0]?.body).toEqual({
      channel: 'linkedin',
      schedule_next: false,
      expected_updated_at: FOLLOW_UP.updated_at,
    });
  });

  it('ends the sequence with a reason when skipping', async () => {
    const fetchMock = renderMenu({
      'GET /api/o/exempel/settings/follow-ups': () => Response.json({ next_wait_working_days: 5 }),
      [`POST ${BASE}/skip`]: () => result({ status: 'skipped' }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Hoppa över' }));
    expect(
      await screen.findByLabelText(
        'Hoppa över det här försöket – nästa uppföljning om 5 arbetsdagar',
      ),
    ).toBeChecked();
    fireEvent.click(screen.getByLabelText('Avsluta uppföljningen för Åsa Öberg'));
    fireEvent.change(screen.getByLabelText('Anledning'), {
      target: { value: 'ringde istället' },
    });
    fireEvent.click(screen.getAllByRole('button', { name: 'Hoppa över' }).at(-1)!);

    expect(await screen.findByText('Uppföljningen hoppades över')).toBeInTheDocument();
    expect(posts(fetchMock)[0]?.body).toEqual({
      mode: 'end_sequence',
      reason: 'ringde istället',
      expected_updated_at: FOLLOW_UP.updated_at,
    });
  });

  it('reassigns to another assignable member', async () => {
    const member = (id: string, name: string) => ({
      id,
      name,
      email: `${id}@example.com`,
      initials: name.slice(0, 1),
    });
    const fetchMock = renderMenu({
      // The server lists only active members who can edit records.
      'GET /api/o/exempel/members/assignable': () =>
        Response.json({ members: [member('u1', 'Anna Berg'), member('u2', 'Erik Lund')] }),
      [`POST ${BASE}/reassign`]: () => result({ owner_user_id: 'u2' }),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Tilldela' }));
    const select = await screen.findByLabelText('Ny ansvarig');
    await screen.findByRole('option', { name: 'Erik Lund' });
    expect(screen.queryByRole('option', { name: 'Anna Berg' })).not.toBeInTheDocument();
    fireEvent.change(select, { target: { value: 'u2' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Tilldela' }).at(-1)!);

    expect(
      await screen.findByText('Uppföljningen tilldelades en annan medlem'),
    ).toBeInTheDocument();
    expect(posts(fetchMock)[0]?.body).toEqual({
      owner_user_id: 'u2',
      expected_updated_at: FOLLOW_UP.updated_at,
    });
  });

  it('offers close or continue on a final review, and opens snooze with the s key', async () => {
    const fetchMock = renderMenu(
      { [`POST ${BASE}/close-sequence`]: () => result({ status: 'done' }, null) },
      { ...FOLLOW_UP, kind: 'final_review', attempt_number: null },
    );

    expect(screen.queryByRole('button', { name: 'Markera som klar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Hoppa över' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Avsluta – inget svar' }));
    expect(await screen.findByText('Uppföljningen avslutades utan svar')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ångra' })).not.toBeInTheDocument();
    expect(posts(fetchMock)[0]?.url).toBe(`${BASE}/close-sequence`);

    fireEvent.keyDown(screen.getByRole('group', { name: /Åsa Öberg/ }), { key: 's' });
    expect(await screen.findByRole('dialog', { name: 'Snooza uppföljningen' })).toBeVisible();
  });

  it('removes a manual reminder directly', async () => {
    const fetchMock = renderMenu(
      { [`POST ${BASE}/cancel`]: () => result({ status: 'cancelled' }) },
      { ...FOLLOW_UP, kind: 'manual', attempt_number: null },
    );

    expect(screen.queryByRole('button', { name: 'Hoppa över' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ta bort påminnelsen' }));
    expect(await screen.findByText('Påminnelsen togs bort')).toBeInTheDocument();
    expect(posts(fetchMock)[0]?.url).toBe(`${BASE}/cancel`);
  });

  it('shows no actions to a member who cannot edit records', () => {
    renderMenu({}, FOLLOW_UP, {
      ...TEST_ORG,
      membership: { role: 'read_only', title: null },
      permissions: TEST_ORG.permissions.filter((permission) => permission !== 'records.write'),
    });
    expect(screen.queryByRole('button', { name: 'Snooza' })).not.toBeInTheDocument();
  });
});
