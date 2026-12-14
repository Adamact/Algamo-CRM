import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { FollowUp, FollowUpQueue, QueueRow, QueueSection } from '@/api/followUps';
import type { Task } from '@/api/tasks';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

type Handlers = NonNullable<Parameters<typeof signedInMember>[1]>;

const QUEUE = '/api/o/exempel/follow-ups/queue';
const BULK = '/api/o/exempel/follow-ups/bulk';

function followUp(id: string, overrides: Partial<FollowUp> = {}): FollowUp {
  return {
    id,
    contact_id: `p-${id}`,
    company_id: null,
    deal_id: null,
    owner_user_id: 'u1',
    kind: 'no_reply',
    attempt_number: 1,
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

function row(
  id: string,
  name: string,
  overrides: Partial<FollowUp> = {},
  extra: Partial<QueueRow> = {},
): QueueRow {
  return {
    follow_up: followUp(id, overrides),
    contact: { id: `p-${id}`, name },
    company: null,
    deal: null,
    owner: { user_id: 'u1', name: 'Anna Berg', initials: 'AB', active: true },
    overdue_working_days: 0,
    last_contact: null,
    draft_opened: false,
    attempts: null,
    ...extra,
  };
}

function section(key: string, rows: QueueRow[], count = rows.length, hasMore = false) {
  return { key, count, has_more: hasMore, rows } satisfies QueueSection;
}

function queue(sections: QueueSection[], extra: Partial<FollowUpQueue> = {}): FollowUpQueue {
  return { today: '2026-12-03', next_due_date: null, max_attempts: 3, sections, ...extra };
}

const OVERDUE = row(
  'f1',
  'Åsa Öberg',
  { due_date: '2026-12-01', attempt_number: 2, snooze_count: 3, last_signal: 'auto_reply' },
  {
    company: { id: 'c1', name: 'Örebro Exempel AB' },
    deal: { id: 'd1', name: 'Årsavtal' },
    overdue_working_days: 2,
    last_contact: {
      occurred_at: '2026-11-24T10:00:00Z',
      channel: 'phone',
      working_days_ago: 4,
      subject: null,
    },
    draft_opened: true,
  },
);
const OVERDUE_2 = row('f2', 'Bertil Ek', {
  due_date: '2026-12-02',
  kind: 'final_review',
  attempt_number: null,
  last_signal: 'bounce',
});
const TODAY = row('f3', 'Cecilia Holm', {
  kind: 'manual',
  attempt_number: null,
  note: 'Ring om mässan',
});
const UPCOMING = row('f4', 'David Lind', { due_date: '2026-12-07' });
const OWNERLESS = row(
  'f5',
  'Eva Nord',
  { owner_user_id: 'u9' },
  { owner: { user_id: 'u9', name: 'Karin Ek', initials: 'KE', active: false } },
);

const FULL = queue([
  section('overdue', [OVERDUE, OVERDUE_2], 63, true),
  section('today', [TODAY]),
  section('upcoming', [UPCOMING]),
]);

function getCalls(fetchMock: ReturnType<typeof signedInMember>, path: string) {
  return fetchMock.mock.calls
    .map(([url, init]) => ({ url: String(url), init }))
    .filter(({ url, init }) => (init?.method ?? 'GET') === 'GET' && url.startsWith(path))
    .map(({ url }) => new URL(url, 'http://localhost').searchParams);
}

function postBody(fetchMock: ReturnType<typeof signedInMember>, path: string) {
  const call = fetchMock.mock.calls.find(
    ([url, init]) => init?.method === 'POST' && String(url) === path,
  );
  return call?.[1]?.body ? (JSON.parse(String(call[1].body)) as unknown) : undefined;
}

function open(path: string, handlers: Handlers) {
  const fetchMock = signedInMember('production', {
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [
          { id: 'u1', name: 'Anna Berg', email: 'anna@example.com', initials: 'AB' },
          { id: 'u2', name: 'Erik Lund', email: 'erik@example.com', initials: 'EL' },
        ],
      }),
    ...handlers,
  });
  const app = renderApp(path);
  return { ...app, fetchMock };
}

function region(name: string) {
  return screen.getByRole('region', { name });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('Följ upp idag', () => {
  it('renders the sections with counts and the rows', async () => {
    const { fetchMock, container } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
    });

    expect(await screen.findByRole('heading', { level: 1, name: 'Följ upp idag' })).toBeVisible();
    const overdue = await screen.findByRole('region', { name: 'Försenade 63' });
    expect(region('Idag 1')).toBeInTheDocument();
    expect(region('Kommande 1')).toBeInTheDocument();

    const first = within(overdue).getAllByRole('listitem')[0]!;
    expect(within(first).getByRole('link', { name: 'Åsa Öberg' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p-f1',
    );
    expect(within(first).getByRole('link', { name: 'Örebro Exempel AB' })).toHaveAttribute(
      'href',
      '/o/exempel/companies/c1',
    );
    expect(within(first).getByRole('link', { name: 'Affär: Årsavtal' })).toBeInTheDocument();
    expect(within(first).getByText('Uppföljning 2 av 3')).toBeInTheDocument();
    expect(within(first).getByText('Försenad 2 arbetsdagar')).toBeInTheDocument();
    expect(
      within(first).getByText('Senast kontaktad: tis 24 nov (4 arbetsdagar sedan) · Telefon'),
    ).toBeInTheDocument();
    expect(within(first).getByText('Utkast öppnat')).toBeInTheDocument();
    expect(within(first).getByText('Frånvaromeddelande')).toBeInTheDocument();
    expect(within(first).getByText('Snoozad 3 gånger')).toBeInTheDocument();
    expect(within(first).getByText('Ansvarig: Anna Berg')).toBeInTheDocument();
    // The actions of #91.
    expect(within(first).getByRole('group', { name: /Åsa Öberg/ })).toBeInTheDocument();

    expect(screen.getByText('Inget svar efter 3 uppföljningar')).toBeInTheDocument();
    expect(screen.getByText('Studsade – kontrollera adressen')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Avsluta – inget svar' })).toBeInTheDocument();
    const today = region('Idag 1');
    expect(within(today).getByText('Påminnelse')).toBeInTheDocument();
    expect(within(today).getByText('Idag', { selector: '.queue-row__due' })).toBeVisible();
    expect(within(today).getByText('Ring om mässan')).toBeInTheDocument();

    expect(getCalls(fetchMock, QUEUE)[0]?.toString()).toBe('owner=me&kind=all&tasks=true');
    await expectNoA11yViolations(container);
  });

  it('adds the last email subject when the member may see it (#384)', async () => {
    const lastEmail = (subject: string | null) => ({
      occurred_at: '2026-11-24T10:00:00Z',
      channel: 'email' as const,
      working_days_ago: 4,
      subject,
    });
    const shown = row('f7', 'Gustav Ås', {}, { last_contact: lastEmail('Offert på takarbete') });
    const hidden = row('f8', 'Hanna Öst', {}, { last_contact: lastEmail(null) });
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(queue([section('today', [shown, hidden])])),
    });

    const today = await screen.findByRole('region', { name: 'Idag 2' });
    const [first, second] = within(today).getAllByRole('listitem');
    expect(
      within(first!).getByText(
        'Senast kontaktad: tis 24 nov (4 arbetsdagar sedan) · E-post · ”Offert på takarbete”',
      ),
    ).toBeInTheDocument();
    // A subject the sender's share level hides leaves the line as it is.
    expect(
      within(second!).getByText('Senast kontaktad: tis 24 nov (4 arbetsdagar sedan) · E-post'),
    ).toBeInTheDocument();
  });

  it('opens Försenade in full from Översikt (sektion=forsenade)', async () => {
    const extra = row('f9', 'Gustav Ås', { due_date: '2026-11-02' }, { overdue_working_days: 22 });
    open('/o/exempel/follow-ups?ansvarig=u2&sektion=forsenade', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      [`GET ${QUEUE}?owner=u2&kind=all&section=overdue`]: () =>
        Response.json(
          queue([section('overdue', [extra, OVERDUE, OVERDUE_2], 63), section('today', [TODAY])]),
        ),
    });

    expect(await screen.findByRole('link', { name: 'Gustav Ås' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Visa fler' })).not.toBeInTheDocument();
  });

  it('fetches the whole Försenade section with Visa fler', async () => {
    const extra = row('f9', 'Gustav Ås', { due_date: '2026-11-02' }, { overdue_working_days: 22 });
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      [`GET ${QUEUE}?owner=me&kind=all&section=overdue`]: () =>
        Response.json(
          queue([section('overdue', [extra, OVERDUE, OVERDUE_2], 63), section('today', [TODAY])]),
        ),
    });

    fireEvent.click(await screen.findByRole('button', { name: 'Visa fler' }));

    expect(await screen.findByRole('link', { name: 'Gustav Ås' })).toBeInTheDocument();
    expect(screen.getByText('Försenad 22 arbetsdagar')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Visa fler' })).not.toBeInTheDocument();
    expect(getCalls(fetchMock, QUEUE).map((params) => params.get('section'))).toContain('overdue');
  });

  it('keeps Kommande collapsed until it is expanded, grouped by day', async () => {
    open('/o/exempel/follow-ups', { [`GET ${QUEUE}`]: () => Response.json(FULL) });

    const toggle = await screen.findByRole('button', { name: 'Kommande 1' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('link', { name: 'David Lind' })).not.toBeInTheDocument();

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('heading', { level: 3, name: 'mån 7 dec' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'David Lind' })).toBeInTheDocument();
  });

  it('writes the filters to the URL and the query', async () => {
    const { fetchMock, router } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
    });

    const owner = await screen.findByLabelText('Ansvarig');
    await screen.findByRole('option', { name: 'Erik Lund' });
    fireEvent.change(owner, { target: { value: 'alla' } });
    fireEvent.change(screen.getByLabelText('Typ'), { target: { value: 'manuella' } });
    fireEvent.change(screen.getByLabelText('Sök namn eller företag'), { target: { value: 'ö' } });

    await waitFor(() =>
      expect(new URLSearchParams(router.state.location.search).get('q')).toBe('ö'),
    );
    const search = new URLSearchParams(router.state.location.search);
    expect(search.get('ansvarig')).toBe('alla');
    expect(search.get('typ')).toBe('manuella');
    await waitFor(() =>
      expect(getCalls(fetchMock, QUEUE).at(-1)?.toString()).toBe(
        'owner=all&kind=manual&q=%C3%B6&tasks=true',
      ),
    );

    fireEvent.change(owner, { target: { value: 'u2' } });
    await waitFor(() => expect(getCalls(fetchMock, QUEUE).at(-1)?.get('owner')).toBe('u2'));
    fireEvent.change(owner, { target: { value: 'mina' } });
    await waitFor(() =>
      expect(new URLSearchParams(router.state.location.search).has('ansvarig')).toBe(false),
    );
  });

  it('reads the filters from the URL after a reload', async () => {
    const { fetchMock } = open(
      '/o/exempel/follow-ups?ansvarig=alla&typ=automatiska&q=%C3%96rebro',
      { [`GET ${QUEUE}`]: () => Response.json(FULL) },
    );

    await screen.findByRole('region', { name: 'Försenade 63' });
    expect(screen.getByLabelText('Ansvarig')).toHaveValue('alla');
    expect(screen.getByLabelText('Typ')).toHaveValue('automatiska');
    expect(screen.getByLabelText('Sök namn eller företag')).toHaveValue('Örebro');
    expect(getCalls(fetchMock, QUEUE)[0]?.toString()).toBe(
      'owner=all&kind=automatic&q=%C3%96rebro&tasks=true',
    );
  });

  it('snoozes the selected rows in one request and reports skipped rows with undo', async () => {
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      [`POST ${BULK}`]: () =>
        Response.json({
          batch_id: 'b1',
          applied: ['f1'],
          skipped: [{ id: 'f3', reason: 'stale_write' }],
          undo_token: 'tok9',
          undo_seconds: 10,
        }),
      'POST /api/o/exempel/follow-ups/undo/tok9': () => Response.json({ ok: true }),
    });

    fireEvent.click(await screen.findByLabelText('Välj Åsa Öberg'));
    fireEvent.click(screen.getByLabelText('Välj Cecilia Holm'));
    const bar = region('Massåtgärder');
    expect(within(bar).getByText('2 valda')).toBeInTheDocument();
    // No bulk skip and no bulk drafts (R9).
    expect(within(bar).queryByRole('button', { name: 'Hoppa över' })).not.toBeInTheDocument();

    fireEvent.click(within(bar).getByRole('button', { name: 'Snooza' }));
    const dialog = await screen.findByRole('dialog', { name: 'Snooza 2 uppföljningar' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Imorgon' }));

    expect(
      await screen.findByText('1 av 2 uppdaterade', { selector: '.queue-result__message' }),
    ).toBeInTheDocument();
    // Announced through the page's always-mounted live region.
    expect(
      screen.getAllByRole('status').some((el) => el.textContent === '1 av 2 uppdaterade'),
    ).toBe(true);
    expect(postBody(fetchMock, BULK)).toEqual({
      action: 'snooze',
      items: [
        { id: 'f1', expected_updated_at: OVERDUE.follow_up.updated_at },
        { id: 'f3', expected_updated_at: TODAY.follow_up.updated_at },
      ],
      params: { preset: 'tomorrow' },
    });
    expect(screen.queryByRole('region', { name: 'Massåtgärder' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Visa detaljer' }));
    expect(
      screen.getByText('Cecilia Holm: ändrad av någon annan sedan sidan laddades'),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Ångra' }));
    expect(await screen.findByText('Ändringen ångrades')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          init?.method === 'POST' && String(url) === '/api/o/exempel/follow-ups/undo/tok9',
      ),
    ).toBe(true);
  });

  it('selects a whole section and reassigns it with the single-row form', async () => {
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      [`POST ${BULK}`]: () =>
        Response.json({
          batch_id: 'b2',
          applied: ['f1', 'f2'],
          skipped: [],
          undo_token: null,
          undo_seconds: 10,
        }),
    });

    fireEvent.click(await screen.findByLabelText('Markera alla i sektionen Försenade'));
    const bar = region('Massåtgärder');
    expect(within(bar).getByText('2 valda')).toBeInTheDocument();
    fireEvent.click(within(bar).getByRole('button', { name: 'Byt ansvarig' }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Byt ansvarig för 2 uppföljningar',
    });
    await within(dialog).findByRole('option', { name: 'Erik Lund' });
    fireEvent.change(within(dialog).getByLabelText('Ny ansvarig'), { target: { value: 'u2' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Tilldela' }));

    expect(
      await screen.findByText('2 av 2 uppdaterade', { selector: '.queue-result__message' }),
    ).toBeInTheDocument();
    // Announced through the page's always-mounted live region.
    expect(
      screen.getAllByRole('status').some((el) => el.textContent === '2 av 2 uppdaterade'),
    ).toBe(true);
    expect(postBody(fetchMock, BULK)).toMatchObject({
      action: 'reassign',
      params: { owner_user_id: 'u2' },
    });
    expect(screen.queryByRole('button', { name: 'Visa detaljer' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ångra' })).not.toBeInTheDocument();
  });

  it('moves with j and k, selects with x, opens the panel with Enter and shows ?', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      'GET /api/o/exempel/follow-ups/queue/contacts/p-f2/recent': () =>
        Response.json({
          contact: {
            id: 'p-f2',
            name: 'Bertil Ek',
            title: 'Marknadschef',
            company: { id: 'c2', name: 'Exempel AB' },
            email: 'bertil@example.com',
            phone: null,
            status: 'Kontaktad',
          },
          outreach: [
            {
              id: 'e2',
              type: 'sent',
              channel: 'phone',
              occurred_at: '2026-11-25T10:00:00Z',
              source: 'manual',
              subject: 'Ringde om avtalet',
            },
            {
              id: 'e1',
              type: 'sent',
              channel: 'email',
              occurred_at: '2026-11-24T10:00:00Z',
              source: 'graph',
              subject: null,
            },
          ],
        }),
    });
    await screen.findByRole('region', { name: 'Försenade 63' });
    const press = (key: string) =>
      fireEvent.keyDown(document.activeElement ?? document.body, { key });

    press('j');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f1');
    press('j');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f2');
    press('j');
    press('k');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f2');

    press('x');
    expect(screen.getByLabelText('Välj Bertil Ek')).toBeChecked();
    // A focused checkbox is not a text field: the shortcuts keep working.
    screen.getByLabelText('Välj Bertil Ek').focus();
    press('k');
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f1');
    press('j');

    press('Enter');
    const panel = await screen.findByRole('complementary', { name: 'Bertil Ek' });
    expect(within(panel).getByText('Marknadschef')).toBeInTheDocument();
    expect(within(panel).getByText(/Skickat · E-post/)).toBeInTheDocument();
    // A call the member logged by hand reads "Loggat", never "Skickat" (R1).
    expect(within(panel).getByText(/Loggat utskick · Telefon/)).toBeInTheDocument();
    expect(within(panel).queryByText(/Skickat · Telefon/)).not.toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Öppna kontakt' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p-f2',
    );

    // Keys typed in a field are text, not shortcuts.
    const searchField = screen.getByLabelText('Sök namn eller företag');
    searchField.focus();
    fireEvent.keyDown(searchField, { key: '?' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    press('Escape');
    act(() => (document.activeElement as HTMLElement).blur());
    fireEvent.keyDown(document.body, { key: '?' });
    const help = screen.getByRole('dialog', { name: 'Kortkommandon' });
    expect(within(help).getByText('Nästa rad')).toBeInTheDocument();
    // While a dialog is open, j does not move the rows.
    fireEvent.keyDown(document.body, { key: 'j' });
    expect(document.activeElement).not.toHaveAttribute('data-queue-row');
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says when the next follow-up is due when nothing is due today', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () =>
        Response.json(
          queue([section('overdue', []), section('today', []), section('upcoming', [UPCOMING])], {
            next_due_date: '2026-12-04',
          }),
        ),
    });

    expect(await screen.findByText('Inget att följa upp idag')).toBeInTheDocument();
    expect(screen.getByText('Nästa uppföljning: fre 4 dec')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Kommande 1' })).toBeInTheDocument();
  });

  it('says so when nothing is planned', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () =>
        Response.json(
          queue([section('overdue', []), section('today', []), section('upcoming', [])]),
        ),
    });

    expect(await screen.findByText('Inga planerade uppföljningar')).toBeInTheDocument();
    expect(screen.queryByText('Inget att följa upp idag')).not.toBeInTheDocument();
  });

  it('leaves out Utan aktiv ansvarig with Mina', async () => {
    const withOwnerless = queue([...FULL.sections, section('ownerless', [OWNERLESS])]);
    open('/o/exempel/follow-ups', { [`GET ${QUEUE}`]: () => Response.json(withOwnerless) });
    await screen.findByRole('region', { name: 'Försenade 63' });
    expect(screen.queryByRole('region', { name: /Utan aktiv ansvarig/ })).not.toBeInTheDocument();
  });

  it('lists the ownerless rows with Alla and links admins to the handover wizard', async () => {
    const withOwnerless = queue([...FULL.sections, section('ownerless', [OWNERLESS])]);
    open('/o/exempel/follow-ups?ansvarig=alla', {
      [`GET ${QUEUE}`]: () => Response.json(withOwnerless),
    });

    const ownerless = await screen.findByRole('region', { name: 'Utan aktiv ansvarig 1' });
    expect(within(ownerless).getByRole('link', { name: 'Eva Nord' })).toBeInTheDocument();
    expect(
      within(ownerless).getByRole('link', { name: 'Överlämna ansvar från Karin Ek' }),
    ).toHaveAttribute('href', '/o/exempel/settings/members/u9/handover');
  });

  it('hides the handover link and the checkboxes from members without the permissions', async () => {
    const withOwnerless = queue([...FULL.sections, section('ownerless', [OWNERLESS])]);
    open('/o/exempel/follow-ups?ansvarig=alla', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['records.read'],
        }),
      [`GET ${QUEUE}`]: () => Response.json(withOwnerless),
    });

    const ownerless = await screen.findByRole('region', { name: 'Utan aktiv ansvarig 1' });
    expect(within(ownerless).queryByRole('link', { name: /Överlämna ansvar/ })).toBeNull();
    // Only "Visa uppgifter": no row or section checkboxes.
    expect(screen.getAllByRole('checkbox').map((box) => box.getAttribute('type'))).toHaveLength(1);
    expect(screen.getByRole('checkbox', { name: 'Visa uppgifter' })).toBeChecked();
    expect(screen.queryByRole('button', { name: 'Snooza' })).not.toBeInTheDocument();
  });
});

function task(id: string, title: string, overrides: Partial<Task> = {}): Task {
  return {
    id,
    title,
    description: null,
    due_date: '2026-12-03',
    status: 'todo',
    bucket: 'today',
    assignee_user_id: 'u1',
    assignee: { id: 'u1', name: 'Anna Berg', active: true },
    completed_at: null,
    links: [],
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

const TASKS = [
  task('t1', 'Ring tillbaka', {
    due_date: '2026-12-01',
    bucket: 'overdue',
    links: [
      {
        id: 'l1',
        entity_type: 'company',
        record_id: 'c1',
        name: 'Örebro Exempel AB',
        deleted: false,
      },
    ],
  }),
  task('t2', 'Posta sponsorinlägg', {
    links: [
      { id: 'l2', entity_type: 'deal', record_id: 'd9', name: 'Sponsoravtal', deleted: true },
    ],
  }),
];

function withTasks(tasks: Task[]): FollowUpQueue {
  return queue([
    section('overdue', [OVERDUE]),
    section('today', [TODAY]),
    { key: 'tasks', count: tasks.length, has_more: false, rows: [], tasks },
    section('upcoming', [UPCOMING]),
  ]);
}

describe('Följ upp idag: Uppgifter (#95)', () => {
  afterEach(() => vi.useRealTimers());

  it('lists the tasks due today or before after Idag and completes one from the queue', async () => {
    let remaining = TASKS;
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(withTasks(remaining)),
      'POST /api/o/exempel/tasks/t1/complete': () => {
        remaining = TASKS.slice(1);
        return Response.json({ task: { ...TASKS[0], status: 'done' } });
      },
    });

    const tasks = await screen.findByRole('region', { name: 'Uppgifter 2' });
    const headings = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent);
    expect(headings.indexOf('Uppgifter 2')).toBe(headings.indexOf('Idag 1') + 1);
    expect(within(tasks).getByText('Ring tillbaka')).toBeInTheDocument();
    expect(within(tasks).getByRole('link', { name: 'Örebro Exempel AB' })).toBeInTheDocument();
    // A linked record in the Papperskorg is marked and not a link.
    expect(within(tasks).getByText('Sponsoravtal (borttaget)')).toBeInTheDocument();
    expect(within(tasks).queryByRole('link', { name: /Sponsoravtal/ })).not.toBeInTheDocument();
    // Not part of the follow-up selection.
    expect(within(tasks).queryByRole('checkbox', { name: /^Välj/ })).not.toBeInTheDocument();

    fireEvent.click(
      within(tasks).getByRole('checkbox', { name: 'Markera Ring tillbaka som klar' }),
    );
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            init?.method === 'POST' && String(url) === '/api/o/exempel/tasks/t1/complete',
        ),
      ).toBe(true),
    );
    expect(await screen.findByRole('region', { name: 'Uppgifter 1' })).toBeInTheDocument();
    expect(screen.queryByText('Ring tillbaka')).not.toBeInTheDocument();
  });

  it('turns Visa uppgifter off in the URL, which a reload keeps', async () => {
    const { fetchMock, router } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}?owner=me&kind=all&tasks=true`]: () => Response.json(withTasks(TASKS)),
      [`GET ${QUEUE}`]: () => Response.json(FULL),
    });

    await screen.findByRole('region', { name: 'Uppgifter 2' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Visa uppgifter' }));
    await waitFor(() =>
      expect(new URLSearchParams(router.state.location.search).get('visa_uppgifter')).toBe('nej'),
    );
    await waitFor(() => expect(getCalls(fetchMock, QUEUE).at(-1)?.has('tasks')).toBe(false));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: /^Uppgifter/ })).not.toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole('checkbox', { name: 'Visa uppgifter' }));
    await waitFor(() =>
      expect(new URLSearchParams(router.state.location.search).has('visa_uppgifter')).toBe(false),
    );
  });

  it('starts with Visa uppgifter off when the URL says so', async () => {
    const { fetchMock } = open('/o/exempel/follow-ups?visa_uppgifter=nej', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
    });

    await screen.findByRole('region', { name: 'Försenade 63' });
    expect(screen.getByRole('checkbox', { name: 'Visa uppgifter' })).not.toBeChecked();
    expect(getCalls(fetchMock, QUEUE)[0]?.toString()).toBe('owner=me&kind=all');
  });

  it('leaves x to a focused task checkbox instead of the last active row', async () => {
    open('/o/exempel/follow-ups', { [`GET ${QUEUE}`]: () => Response.json(withTasks(TASKS)) });
    const tasks = await screen.findByRole('region', { name: 'Uppgifter 2' });
    fireEvent.keyDown(document.body, { key: 'j' });
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f1');

    const box = within(tasks).getByRole('checkbox', { name: 'Markera Ring tillbaka som klar' });
    box.focus();
    fireEvent.keyDown(box, { key: 'x' });
    expect(screen.getByLabelText('Välj Åsa Öberg')).not.toBeChecked();
    // j still moves through the follow-up rows from there.
    fireEvent.keyDown(box, { key: 'j' });
    expect(document.activeElement).toHaveAttribute('data-queue-row', 'f3');
  });

  it('is not empty while tasks are due', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () =>
        Response.json(
          queue([
            section('overdue', []),
            section('today', []),
            { key: 'tasks', count: 1, has_more: false, rows: [], tasks: [TASKS[0] as Task] },
            section('upcoming', []),
          ]),
        ),
    });

    await screen.findByRole('region', { name: 'Uppgifter 1' });
    expect(screen.queryByText('Inget att följa upp idag')).not.toBeInTheDocument();
    await expectNoA11yViolations(document.body);
  });
});

describe('Följ upp idag on a phone (#132)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('shows one card per follow-up with Öppna utkast first and no bulk selection', async () => {
    const { container } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
    });
    const overdue = await screen.findByRole('region', { name: 'Försenade 63' });
    const first = within(overdue).getAllByRole('listitem')[0]!;

    // Name, company, the reason and the last contact.
    expect(within(first).getByRole('link', { name: 'Åsa Öberg' })).toBeInTheDocument();
    expect(within(first).getByRole('link', { name: 'Örebro Exempel AB' })).toBeInTheDocument();
    expect(within(first).getByText('Försenad 2 arbetsdagar')).toBeInTheDocument();
    expect(within(first).getByText(/^Senast kontaktad: tis 24 nov/)).toBeInTheDocument();

    const actions = within(first).getByRole('group', { name: /Åsa Öberg/ });
    const buttons = within(actions)
      .getAllByRole('button')
      .map((button) => button.textContent);
    expect(buttons.slice(0, 3)).toEqual(['Öppna utkast', 'Snooza', 'Markera som klar']);

    // "Visa uppgifter" stays; the row and section checkboxes go.
    expect(screen.queryByRole('checkbox', { name: /^Välj / })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /^Markera alla/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Kortkommandon (?)' })).not.toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it('snoozes a card from its own Snooza button', async () => {
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      'POST /api/o/exempel/follow-ups/f1/snooze': () =>
        Response.json({
          follow_up: { ...OVERDUE.follow_up, due_date: '2026-12-04' },
          created: null,
          undo_token: 'tok1',
          undo_seconds: 10,
        }),
    });
    const overdue = await screen.findByRole('region', { name: 'Försenade 63' });
    const first = within(overdue).getAllByRole('listitem')[0]!;
    fireEvent.click(within(first).getByRole('button', { name: 'Snooza' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imorgon' }));

    await waitFor(() =>
      expect(postBody(fetchMock, '/api/o/exempel/follow-ups/f1/snooze')).toEqual({
        preset: 'tomorrow',
        expected_updated_at: OVERDUE.follow_up.updated_at,
      }),
    );
  });

  it('opens Snabbvy full screen and closes it again', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      'GET /api/o/exempel/follow-ups/queue/contacts/p-f1/recent': () =>
        Response.json({
          contact: {
            id: 'p-f1',
            name: 'Åsa Öberg',
            title: null,
            company: null,
            email: null,
            phone: null,
            status: null,
          },
          outreach: [],
        }),
    });
    await screen.findByRole('region', { name: 'Försenade 63' });
    const preview = screen.getByRole('button', { name: 'Snabbvy för Åsa Öberg' });
    preview.focus();
    fireEvent.click(preview);

    const sheet = await screen.findByRole('dialog', { name: 'Sammanfattning av kontakten' });
    expect(
      await within(sheet).findByRole('complementary', { name: 'Åsa Öberg' }),
    ).toBeInTheDocument();
    await expectNoA11yViolations(document.body);
    fireEvent.click(within(sheet).getByRole('button', { name: 'Stäng panelen' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(preview).toHaveFocus();
  });

  it('says Inget att följa upp idag when nothing is due', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () =>
        Response.json(
          queue([section('overdue', []), section('today', []), section('upcoming', [UPCOMING])], {
            next_due_date: '2026-12-04',
          }),
        ),
    });
    expect(await screen.findByText('Inget att följa upp idag')).toBeInTheDocument();
  });
});

describe('offert reminders in Följ upp idag (#121)', () => {
  it('shows the quote and its date, and why no draft can be prepared', async () => {
    const reminder = row(
      'f8',
      'Åsa Öberg',
      {
        kind: 'quote_expiry',
        attempt_number: null,
        contact_id: null,
        quote_id: 'q1',
        quote_valid_until: '2026-12-08',
      },
      {
        contact: null,
        company: { id: 'c1', name: 'Örebro Exempel AB' },
        quote: {
          id: 'q1',
          quote_number: 'OFF-2026-0001',
          title: 'Årsavtal',
          valid_until: '2026-12-08',
          contact_deleted: true,
        },
        draft: { available: false, reason: 'contact_deleted' },
      },
    );
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(queue([section('today', [reminder])])),
    });
    const today = await screen.findByRole('region', { name: 'Idag 1' });
    const item = within(within(today).getAllByRole('listitem')[0]!);
    expect(item.getByText(/^Offerten går ut/)).toBeInTheDocument();
    expect(item.getByRole('link', { name: 'Offert OFF-2026-0001: Årsavtal' })).toHaveAttribute(
      'href',
      '/o/exempel/quotes?quote=q1',
    );
    expect(item.getAllByText('Kontaktpersonen är borttagen').length).toBeGreaterThan(0);
    expect(item.getByRole('button', { name: 'Öppna utkast' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    // A reminder is marked Klar; there is no reply to mark and no sequence to skip.
    expect(item.getByRole('button', { name: 'Markera som klar' })).toBeInTheDocument();
    expect(item.queryByRole('button', { name: 'Markera som besvarad' })).toBeNull();
  });
});

describe('Förslag (#128)', () => {
  const SUGGESTION = {
    id: 's1',
    kind: 'suggestion',
    status: 'pending',
    reason: null,
    meeting_starts_at: '2027-01-12T09:00:00Z',
    meeting_cancelled_at: null,
    deal: { id: 'd1', name: 'Attestro Kontroll' },
    stage: { id: 'st1', name: 'Möte bokat' },
    contact: { id: 'p1', name: 'Bertil Öberg' },
  };
  const NOTICE = {
    ...SUGGESTION,
    id: 's2',
    kind: 'cancelled',
    status: 'accepted',
    reason: 'auto',
    meeting_cancelled_at: '2027-01-10T09:00:00Z',
    deal: { id: 'd2', name: 'Sponsring 2027' },
    contact: null,
  };

  it('shows suggestions and notices at the top and moves or dismisses them', async () => {
    const { fetchMock } = open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      'GET /api/o/exempel/stage-suggestions': () =>
        Response.json({ suggestions: [SUGGESTION, NOTICE] }),
      'POST /api/o/exempel/stage-suggestions/s1/accept': () =>
        Response.json({ ...SUGGESTION, kind: 'decided', status: 'accepted' }),
      'POST /api/o/exempel/stage-suggestions/s2/dismiss': () =>
        Response.json({ ...NOTICE, kind: 'decided' }),
    });

    const section = await screen.findByRole('region', { name: 'Förslag 2' });
    const [first, second] = within(section).getAllByRole('status');
    expect(first).toHaveTextContent(
      'Attestro Kontroll: Möte bokat 2027-01-12 10:00 med Bertil Öberg. Flytta affären till Möte bokat?',
    );
    expect(within(first!).getByRole('link', { name: 'Attestro Kontroll' })).toHaveAttribute(
      'href',
      '/o/exempel/deals/d1',
    );
    expect(second).toHaveTextContent('Mötet 2027-01-12 10:00 ställdes in.');

    fireEvent.click(within(first!).getByRole('button', { name: 'Flytta' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            init?.method === 'POST' && String(url) === '/api/o/exempel/stage-suggestions/s1/accept',
        ),
      ).toBe(true),
    );
    fireEvent.click(within(second!).getByRole('button', { name: 'OK' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            init?.method === 'POST' &&
            String(url) === '/api/o/exempel/stage-suggestions/s2/dismiss',
        ),
      ).toBe(true),
    );
  });

  it('hides the section without suggestions', async () => {
    open('/o/exempel/follow-ups', {
      [`GET ${QUEUE}`]: () => Response.json(FULL),
      'GET /api/o/exempel/stage-suggestions': () => Response.json({ suggestions: [] }),
    });
    await screen.findByRole('region', { name: 'Försenade 63' });
    expect(screen.queryByRole('region', { name: /Förslag/ })).toBeNull();
  });
});
