import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RecordRow } from '@/api/records';
import type { TimelineItemData } from '@/api/timeline';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG, testSession } from '@/test/renderApp';

import { LogOutreachDialog } from './LogDialogs';
import { RecomputePrompt } from './RecomputePrompt';
import './register';

const NOW = new Date('2026-12-02T15:00:00Z');
const TIMELINE = '/api/o/exempel/timeline/person/p1?limit=50';
const anna = { type: 'user', user_id: 'u1', name: 'Anna Berg', inactive: false, unknown: false };
const erik = { type: 'user', user_id: 'u2', name: 'Erik Lund', inactive: false, unknown: false };
const system = { type: 'system', user_id: null, name: null, inactive: false, unknown: false };

type Handlers = Parameters<typeof mockApi>[0];

function wrap(ui: React.ReactNode, org: unknown = TEST_ORG) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={org as OrgContextValue}>{ui}</OrgReactContext.Provider>
    </QueryClientProvider>,
  );
}

function entry(id: string, at: string, actor: unknown, payload: Record<string, unknown>) {
  return {
    kind: 'follow_up',
    id,
    occurred_at: at,
    actor,
    source: 'ui',
    payload,
  } as unknown as TimelineItemData;
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function posts(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === 'POST')
    .map(([url, init]) => ({ url: String(url), body: bodyOf(init) }));
}

const PERSON = { id: 'p1', name: 'Åsa Öberg', deleted_at: null } as unknown as RecordRow;
const DEAL = {
  id: 'd1',
  name: 'Årsavtal',
  deleted_at: null,
  primary_contact: { id: 'p1', name: 'Åsa Öberg', deleted: false },
} as unknown as RecordRow;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('follow-up entries on the timeline', () => {
  function renderTimeline(
    items: TimelineItemData[],
    extra: Handlers = {},
    org: unknown = TEST_ORG,
  ) {
    const fetchMock = mockApi({
      'GET /api/auth/session': () => Response.json(testSession()),
      'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [] }),
      [`GET ${TIMELINE}`]: () => Response.json({ items, next_cursor: null, users: {} }),
      ...extra,
    });
    wrap(<RecordTimeline entityType="person" entityId="p1" now={NOW} />, org);
    return fetchMock;
  }

  it('renders every entry type, and says loggat rather than skickat', async () => {
    renderTimeline([
      entry('e10', '2026-12-02T14:00:00Z', anna, {
        event: 'next_date_set',
        kind: 'manual',
        due_date: '2027-01-15',
      }),
      entry('e9', '2026-12-02T13:00:00Z', system, {
        event: 'closed',
        resolution: 'stage_reached',
        stage: 'Möte bokat',
      }),
      entry('e8', '2026-12-02T12:00:00Z', system, { event: 'closed', resolution: 'replied' }),
      entry('e7', '2026-12-02T11:00:00Z', anna, {
        event: 'reply_logged',
        event_id: 'ev2',
        channel: 'linkedin',
        voided: false,
      }),
      entry('e6', '2026-12-01T12:00:00Z', system, { event: 'final_review', attempts: 3 }),
      entry('e5', '2026-12-01T11:00:00Z', system, { event: 'auto_reply' }),
      entry('e4', '2026-12-01T10:00:00Z', system, { event: 'bounce' }),
      entry('e3', '2026-11-30T12:00:00Z', system, {
        event: 'closed',
        resolution: 'stage_reached',
      }),
      entry('e2', '2026-11-30T11:00:00Z', anna, {
        event: 'scheduled',
        kind: 'no_reply',
        attempt: 1,
        due_date: '2026-12-04',
      }),
      entry('e1', '2026-11-30T10:00:00Z', anna, {
        event: 'outreach_logged',
        event_id: 'ev1',
        channel: 'phone',
        subject: 'Ringde om avtal',
        voided: false,
      }),
    ]);

    expect(
      await screen.findByText(/Anna Berg loggade ett utskick \(Telefon\)/),
    ).toBeInTheDocument();
    expect(screen.getByText('Ringde om avtal')).toBeInTheDocument();
    expect(screen.getByText(/Uppföljning 1 schemalagd till 2026-12-04/)).toBeInTheDocument();
    expect(
      screen.getByText(/Anna Berg satte nästa uppföljning till fre 15 jan/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg loggade ett svar \(LinkedIn\)/)).toBeInTheDocument();
    expect(screen.getByText(/Svar mottaget – uppföljningen avslutad/)).toBeInTheDocument();
    expect(screen.getByText(/Inget svar efter 3 uppföljningar/)).toBeInTheDocument();
    expect(screen.getByText(/Frånvaromeddelande mottaget/)).toBeInTheDocument();
    expect(screen.getByText(/Meddelandet kunde inte levereras/)).toBeInTheDocument();
    expect(screen.getByText(/affären nådde ett stoppsteg/)).toBeInTheDocument();
    expect(screen.getByText(/affären flyttades till Möte bokat/)).toBeInTheDocument();
    expect(screen.queryByText(/skickat|skickade/i)).not.toBeInTheDocument();
  });

  it('lets the member who logged an entry void it with a reason', async () => {
    const fetchMock = renderTimeline(
      [
        entry('e2', '2026-12-02T11:00:00Z', erik, {
          event: 'outreach_logged',
          event_id: 'ev2',
          channel: 'email',
          voided: false,
        }),
        entry('e1', '2026-12-02T10:00:00Z', anna, {
          event: 'reply_logged',
          event_id: 'ev1',
          channel: 'phone',
          voided: false,
        }),
      ],
      { 'POST /api/o/exempel/outreach-events/ev1/void': () => Response.json({ ok: true }) },
      // A member who is not an admin: only their own entry can be voided.
      { ...TEST_ORG, permissions: ['records.read', 'records.write'] },
    );

    const mine = (await screen.findByText(/Anna Berg loggade ett svar/)).closest('li')!;
    const theirs = screen.getByText(/Erik Lund loggade ett utskick/).closest('li')!;
    await waitFor(() =>
      expect(within(mine).getByRole('button', { name: 'Makulera' })).toBeInTheDocument(),
    );
    expect(within(theirs).queryByRole('button', { name: 'Makulera' })).not.toBeInTheDocument();

    fireEvent.click(within(mine).getByRole('button', { name: 'Makulera' }));
    const dialog = screen.getByRole('dialog', { name: 'Makulera händelsen' });
    expect(within(dialog).getByText(/öppnas inte automatiskt igen/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Makulera' })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Anledning'), {
      target: { value: ' Fel kontakt ' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Makulera' }));

    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([
        { url: '/api/o/exempel/outreach-events/ev1/void', body: { reason: 'Fel kontakt' } },
      ]),
    );
  });

  it('shows a voided entry struck out with who voided it and why', async () => {
    renderTimeline([
      entry('e2', '2026-12-02T11:00:00Z', erik, {
        event: 'voided',
        event_id: 'ev1',
        voided_type: 'sent',
        reason: 'fel kontakt',
      }),
      entry('e1', '2026-12-02T10:00:00Z', anna, {
        event: 'outreach_logged',
        event_id: 'ev1',
        channel: 'phone',
        subject: 'Ringde',
        voided: true,
      }),
    ]);

    expect(
      await screen.findByText(/Händelsen makulerades av Erik Lund \(Anledning: fel kontakt\)/),
    ).toBeInTheDocument();
    const struck = screen.getByText(/loggade ett utskick \(Telefon\) \(makulerad\)/).closest('li')!;
    expect(within(struck).getByText('Ringde')).toHaveClass('follow-ups__voided');
    expect(within(struck).queryByRole('button', { name: 'Makulera' })).not.toBeInTheDocument();
  });
});

describe('Logga utskick and Logga svar', () => {
  it('logs a call on a contact and says when the follow-up is due', async () => {
    const onClose = vi.fn();
    const fetchMock = mockApi({
      'POST /api/o/exempel/people/p1/outreach-log': () =>
        Response.json({
          event_id: 'ev1',
          occurred_at: '2026-12-02T10:00:00Z',
          follow_up: { id: 'f1', kind: 'no_reply', attempt_number: 1, due_date: '2026-12-08' },
        }),
    });
    wrap(<LogOutreachDialog mode="outreach" entity="person" record={PERSON} onClose={onClose} />);

    const dialog = screen.getByRole('dialog', { name: 'Logga utskick' });
    expect(within(dialog).getByText('Till Åsa Öberg')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Kanal')).toHaveValue('phone');
    fireEvent.change(within(dialog).getByLabelText('Ämne'), {
      target: { value: 'Ringde om avtal' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    expect(
      await within(dialog).findByText('Loggat. Uppföljning 1 är schemalagd till 2026-12-08.'),
    ).toBeInTheDocument();
    // Today is left out, so the server stamps the time.
    expect(posts(fetchMock)).toEqual([
      {
        url: '/api/o/exempel/people/p1/outreach-log',
        body: { channel: 'phone', subject: 'Ringde om avtal' },
      },
    ]);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Stäng' }));
    expect(onClose).toHaveBeenCalled();
  });

  it('takes focus and closes on Escape (#286)', () => {
    mockApi({});
    const onClose = vi.fn();
    wrap(<LogOutreachDialog mode="outreach" entity="person" record={PERSON} onClose={onClose} />);
    const dialog = screen.getByRole('dialog', { name: 'Logga utskick' });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('refuses a future date without calling the server', async () => {
    const fetchMock = mockApi({});
    wrap(<LogOutreachDialog mode="outreach" entity="person" record={PERSON} onClose={vi.fn()} />);
    const dialog = screen.getByRole('dialog', { name: 'Logga utskick' });
    fireEvent.change(within(dialog).getByLabelText('Datum'), { target: { value: '2099-01-01' } });
    // The date field's own max stops a click; a submit that gets past it is refused too.
    fireEvent.submit(dialog);

    expect(
      await within(dialog).findByText('Datumet kan inte ligga i framtiden.'),
    ).toBeInTheDocument();
    expect(posts(fetchMock)).toEqual([]);
  });

  it('logs on a deal for its contact person, and a reply with an earlier date', async () => {
    const onClose = vi.fn();
    const fetchMock = mockApi({
      'POST /api/o/exempel/deals/d1/outreach-log': () =>
        Response.json({ event_id: 'ev1', occurred_at: '2026-12-02T10:00:00Z', follow_up: null }),
      'POST /api/o/exempel/people/p1/reply-log': () =>
        Response.json({ event_id: 'ev2', occurred_at: '2026-11-30T12:00:00Z', follow_up: null }),
    });
    const first = wrap(
      <LogOutreachDialog mode="outreach" entity="deal" record={DEAL} onClose={onClose} />,
    );
    expect(screen.getByText('Till Åsa Öberg, på affären Årsavtal')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Kanal'), { target: { value: 'linkedin' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    first.unmount();

    wrap(<LogOutreachDialog mode="reply" entity="deal" record={DEAL} onClose={onClose} />);
    const dialog = screen.getByRole('dialog', { name: 'Logga svar' });
    expect(within(dialog).queryByLabelText('Ämne')).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('Datum'), { target: { value: '2020-01-15' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(2));

    expect(posts(fetchMock)).toEqual([
      {
        url: '/api/o/exempel/deals/d1/outreach-log',
        body: { channel: 'linkedin', contact_id: 'p1' },
      },
      {
        url: '/api/o/exempel/people/p1/reply-log',
        body: { date: '2020-01-15', channel: 'email', deal_id: 'd1' },
      },
    ]);
  });

  it('cannot log on a deal without a contact person', () => {
    mockApi({});
    wrap(
      <LogOutreachDialog
        mode="outreach"
        entity="deal"
        record={{ ...DEAL, primary_contact: null } as unknown as RecordRow}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Affären saknar kontaktperson');
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
  });
});

describe('Räkna om öppna uppföljningar', () => {
  const BASE = '/api/o/exempel/follow-ups/recompute';

  it('asks only when something would move, and reports how many moved', async () => {
    let polls = 0;
    const fetchMock = mockApi({
      [`GET ${BASE}/preview`]: () => Response.json({ count: 2 }),
      [`POST ${BASE}`]: () => Response.json({ batch_id: 'b1', flagged: 2, queued: true }),
      [`GET ${BASE}/status?batch_id=b1`]: () => {
        polls += 1;
        return Response.json({ done: true, changed: 2 });
      },
    });
    wrap(<RecomputePrompt saved />);

    const dialog = await screen.findByRole('dialog', { name: 'Räkna om öppna uppföljningar?' });
    expect(within(dialog).getByText('2 uppföljningar får nytt datum.')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ja, räkna om' }));

    expect(await screen.findByText('2 uppföljningar fick nytt datum')).toBeInTheDocument();
    expect(polls).toBe(1);
    expect(posts(fetchMock)).toEqual([{ url: BASE, body: undefined }]);
  });

  it('changes nothing on Nej, and does not ask when nothing would move', async () => {
    const fetchMock = mockApi({ [`GET ${BASE}/preview`]: () => Response.json({ count: 1 }) });
    const first = wrap(<RecomputePrompt saved />);
    fireEvent.click(await screen.findByRole('button', { name: 'Nej, gäller bara nya' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(posts(fetchMock)).toEqual([]);
    first.unmount();

    const quiet = mockApi({ [`GET ${BASE}/preview`]: () => Response.json({ count: 0 }) });
    wrap(<RecomputePrompt saved />);
    await waitFor(() => expect(quiet).toHaveBeenCalled());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    const unsaved = mockApi({});
    wrap(<RecomputePrompt saved={false} />);
    expect(unsaved).not.toHaveBeenCalled();
  });
});
