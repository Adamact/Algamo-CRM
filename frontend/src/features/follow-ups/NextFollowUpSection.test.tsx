import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { CalendarDay } from '@/api/calendar';
import type { FollowUp } from '@/api/followUps';
import type { RecordRow } from '@/api/records';
import { ToastProvider } from '@/components/toast/Toast';
import { operatorsFor } from '@/lib/filters';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG, testSession } from '@/test/renderApp';

import { chipDates, NextFollowUpSection } from './NextFollowUpSection';

type Handlers = Parameters<typeof mockApi>[0];

// Wednesday 23 December 2026, 10:00 in Stockholm.
const NOW = new Date('2026-12-23T09:00:00Z');
const LIST = '/api/o/exempel/follow-ups';

/** Weekends and 24–26 December are not working days. */
function calendar(from: string, count: number): CalendarDay[] {
  const start = Date.parse(`${from}T00:00:00Z`);
  return Array.from({ length: count }, (_, i) => {
    const day = new Date(start + i * 86_400_000);
    const date = day.toISOString().slice(0, 10);
    const weekend = day.getUTCDay() === 0 || day.getUTCDay() === 6;
    const holiday = ['2026-12-24', '2026-12-25', '2026-12-26'].includes(date);
    return { date, is_working: !weekend && !holiday } as CalendarDay;
  });
}

const FOLLOW_UP: FollowUp = {
  id: 'f1',
  contact_id: 'p1',
  company_id: null,
  deal_id: null,
  owner_user_id: 'u1',
  kind: 'no_reply',
  attempt_number: 1,
  due_date: '2027-01-08',
  original_due_date: '2027-01-08',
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

const MANUAL: FollowUp = {
  ...FOLLOW_UP,
  id: 'f2',
  kind: 'manual',
  attempt_number: null,
  note: 'Ring om budgeten',
};

function person(extra: Record<string, unknown> = {}) {
  return {
    id: 'p1',
    name: 'Åsa Öberg',
    owner_user_id: 'u2',
    next_follow_up_date: null,
    deleted_at: null,
    ...extra,
  } as unknown as RecordRow;
}

function result(followUp: Partial<FollowUp> = {}) {
  return Response.json({
    follow_up: { ...FOLLOW_UP, ...followUp },
    created: null,
    undo_token: null,
    undo_seconds: 0,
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

function renderSection(
  open: FollowUp[],
  record: RecordRow = person(),
  handlers: Handlers = {},
  readOnly = false,
) {
  const fetchMock = mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    [`GET ${LIST}`]: () => Response.json({ follow_ups: open }),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [
          { id: 'u1', name: 'Anna Berg', email: 'anna@example.com', initials: 'AB' },
          { id: 'u2', name: 'Erik Lund', email: 'erik@example.com', initials: 'EL' },
        ],
      }),
    'GET /api/o/exempel/calendar/days': () => Response.json({ days: calendar('2026-12-23', 46) }),
    ...handlers,
  });
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: <NextFollowUpSection entity="person" record={record} readOnly={readOnly} />,
      },
    ],
    { initialEntries: ['/o/exempel/people/p1'] },
  );
  render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
  return fetchMock;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('chipDates', () => {
  it('snaps +2 arbetsdagar, +1 vecka and +1 månad to working days', () => {
    expect(chipDates('2026-12-23', calendar('2026-12-23', 46))).toEqual({
      // Julafton, juldagen, annandagen and the weekend are skipped.
      twoWorkingDays: '2026-12-29',
      week: '2026-12-30',
      // Saturday 23 January moves to Monday.
      month: '2027-01-25',
    });
  });

  it('keeps the last day of a short month', () => {
    expect(chipDates('2027-01-29', []).month).toBe('2027-02-28');
  });
});

describe('Nästa uppföljning on a record', () => {
  it('creates a manual follow-up owned by the record owner', async () => {
    const fetchMock = renderSection([], person(), {
      [`POST ${LIST}`]: () => result({ ...MANUAL, due_date: '2026-12-30' }),
    });

    expect(await screen.findByText('Ingen uppföljning')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sätt nästa uppföljning' }));
    const week = await screen.findByRole('button', { name: '+1 vecka' });
    await waitFor(() => expect(week).toBeEnabled());
    fireEvent.click(week);
    expect(screen.getByLabelText('Nästa uppföljning')).toHaveValue('2026-12-30');
    await waitFor(() => expect(screen.getByLabelText('Ansvarig')).toHaveValue('u2'));
    fireEvent.change(screen.getByLabelText('Vad ska följas upp?'), {
      target: { value: 'Skicka offerten' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([
        {
          url: LIST,
          body: {
            contact_id: 'p1',
            due_date: '2026-12-30',
            owner_user_id: 'u2',
            note: 'Skicka offerten',
          },
        },
      ]),
    );
  });

  it('asks to move an automatic follow-up or create a separate reminder', async () => {
    const fetchMock = renderSection([FOLLOW_UP], person({ next_follow_up_date: '2027-01-08' }), {
      [`POST ${LIST}/f1/snooze`]: () => result({ due_date: '2027-01-11' }),
      [`POST ${LIST}`]: () => result({ ...MANUAL, due_date: '2027-01-11' }),
    });

    expect(await screen.findByText(/Automatisk: Uppföljning 1/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Hantera i Följ upp idag' })).toHaveAttribute(
      'href',
      '/o/exempel/uppfoljning',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Ändra' }));
    fireEvent.change(screen.getByLabelText('Nästa uppföljning'), {
      target: { value: '2027-01-11' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    const question = await screen.findByRole('alertdialog');
    expect(question).toHaveTextContent(
      'Det finns redan en automatisk uppföljning (Uppföljning 1, fre 8 jan). Vill du flytta den eller skapa en separat påminnelse?',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Flytta den' }));
    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([
        {
          url: `${LIST}/f1/snooze`,
          body: {
            date: '2027-01-11',
            confirm_non_working: true,
            expected_updated_at: FOLLOW_UP.updated_at,
          },
        },
      ]),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Ändra' }));
    fireEvent.change(screen.getByLabelText('Nästa uppföljning'), {
      target: { value: '2027-01-11' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Skapa separat påminnelse' }));
    await waitFor(() =>
      expect(posts(fetchMock)[1]).toEqual({
        url: LIST,
        body: { contact_id: 'p1', due_date: '2027-01-11', owner_user_id: 'u1' },
      }),
    );
  });

  it('removes a manual reminder after asking', async () => {
    const fetchMock = renderSection([MANUAL], person({ next_follow_up_date: '2027-01-08' }), {
      [`POST ${LIST}/f2/cancel`]: () => result({ ...MANUAL, status: 'cancelled' }),
    });

    expect(await screen.findByText('Ring om budgeten')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Hantera i Följ upp idag' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Ändra' }));
    fireEvent.click(screen.getByRole('button', { name: 'Ta bort' }));
    const question = await screen.findByRole('alertdialog', { name: 'Ta bort påminnelsen?' });
    expect(posts(fetchMock)).toEqual([]);
    fireEvent.click(question.querySelector('button') as HTMLButtonElement);

    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([
        { url: `${LIST}/f2/cancel`, body: { expected_updated_at: MANUAL.updated_at } },
      ]),
    );
  });

  it('is read-only for Läsare', async () => {
    renderSection([MANUAL], person({ next_follow_up_date: '2027-01-08' }), {}, true);

    expect(await screen.findByText('fre 8 jan')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ändra' })).toBeNull();
  });
});

describe('Försenad', () => {
  it('is offered only on deadline fields', () => {
    expect(operatorsFor({ filter_kind: 'date' })).not.toContain('overdue');
    expect(operatorsFor({ filter_kind: 'date', due: true })).toContain('overdue');
    expect(operatorsFor({ filter_kind: 'text', due: true })).not.toContain('overdue');
  });
});
