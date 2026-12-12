import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Task } from '@/api/tasks';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';
import { formatDate } from '@/lib/format';

function task(id: string, title: string, extra: Partial<Task> = {}): Task {
  return {
    id,
    title,
    description: null,
    due_date: null,
    status: 'todo',
    bucket: 'no_date',
    assignee_user_id: 'u1',
    assignee: { id: 'u1', name: 'Anna Berg', active: true },
    completed_at: null,
    links: [
      {
        id: `l-${id}`,
        entity_type: 'company',
        record_id: 'c1',
        name: 'Örebro Bygg AB',
        deleted: false,
      },
    ],
    created_at: '2026-11-30T09:00:00Z',
    updated_at: '2026-11-30T09:00:00Z',
    ...extra,
  };
}

const OVERDUE = task('t1', 'Skicka referenscase', { due_date: '2026-11-20', bucket: 'overdue' });
const TODAY = task('t2', 'Boka demo', { due_date: '2026-12-01', bucket: 'today' });
const LATER = task('t3', 'Skicka avtalsförslag', {
  bucket: 'no_date',
  links: [{ id: 'l3', entity_type: 'person', record_id: 'p1', name: 'Åsa Öberg', deleted: true }],
});
const DONE = task('t4', 'Ring Åsa', { status: 'done', completed_at: '2026-11-30T10:00:00Z' });

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('company', 'name', 'text', { editor: 'text' })],
};

const COMPANY = {
  id: 'c1',
  name: 'Örebro Bygg AB',
  status: 'lead',
  owner: null,
  tags: [],
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  created_by: 'Anna Berg',
  updated_by: 'Anna Berg',
  deleted_at: null,
};

const EMPTY = () => Response.json({ rows: [], next_cursor: null, total_count: 0 });

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function urls(fetchMock: ReturnType<typeof signedInMember>, prefix: string): URL[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith(prefix))
    .map((url) => new URL(url, 'http://localhost'));
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Uppgifter page', () => {
  it('groups open tasks by due date and shows deleted links unclickable', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [OVERDUE, TODAY, LATER] }),
    });
    renderApp('/o/exempel/uppgifter');

    const overdue = await screen.findByRole('region', { name: 'Försenade' });
    expect(within(overdue).getByText('Skicka referenscase')).toBeInTheDocument();
    expect(document.title).toBe('Uppgifter · Exempel Förening');
    expect(within(overdue).getByText(/Försenad,/)).toHaveClass('tasks__due--overdue');
    expect(
      within(screen.getByRole('region', { name: 'I dag' })).getByText('Boka demo'),
    ).toBeInTheDocument();
    const noDate = screen.getByRole('region', { name: 'Utan datum' });
    expect(within(noDate).queryByRole('link', { name: /Åsa Öberg/ })).not.toBeInTheDocument();
    expect(within(noDate).getByText('Åsa Öberg (borttaget)')).toBeInTheDocument();
    expect(urls(fetchMock, '/api/o/exempel/tasks')[0]?.searchParams.get('assignee')).toBe('me');

    expect(urls(fetchMock, '/api/o/exempel/tasks')[0]?.searchParams.get('done_days')).toBe('30');
    expect(screen.getByRole('tab', { name: 'Mina uppgifter' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    // Ansvarig är inaktiv is for admins, on Alla.
    expect(screen.queryByRole('checkbox', { name: 'Ansvarig är inaktiv' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Alla' }));
    await waitFor(() =>
      expect(urls(fetchMock, '/api/o/exempel/tasks').at(-1)?.searchParams.get('assignee')).toBe(
        'all',
      ),
    );
  });

  it('keeps Klara collapsed below the open groups, newest first', async () => {
    const older = task('t5', 'Skicka logotyp', {
      status: 'done',
      completed_at: '2026-11-25T10:00:00Z',
    });
    signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [older, TODAY, DONE] }),
    });
    renderApp('/o/exempel/uppgifter');

    const today = await screen.findByRole('region', { name: 'I dag' });
    expect(within(today).queryByText('Ring Åsa')).not.toBeInTheDocument();
    const details = screen.getByText('Klara').closest('details') as HTMLElement;
    expect(details).not.toHaveAttribute('open');
    expect(
      [...details.querySelectorAll('.tasks__title')].map((title) => title.textContent),
    ).toEqual(['Ring Åsa', 'Skicka logotyp']);
  });

  it('shows the empty text above Klara when nothing is open', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [DONE] }),
    });
    renderApp('/o/exempel/uppgifter');
    expect(
      await screen.findByText('Inga uppgifter här. Skapa en med Ny uppgift.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Klara')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Utan datum' })).not.toBeInTheDocument();
  });

  it('shows the empty state', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [] }),
    });
    renderApp('/o/exempel/uppgifter');
    expect(
      await screen.findByText('Inga uppgifter här. Skapa en med Ny uppgift.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Klara')).not.toBeInTheDocument();
  });

  it('completes a task with its checkbox', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [TODAY] }),
      'POST /api/o/exempel/tasks/t2/complete': () =>
        Response.json({ task: { ...TODAY, status: 'done' } }),
    });
    renderApp('/o/exempel/uppgifter');
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Markera Boka demo som klar' }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url) === '/api/o/exempel/tasks/t2/complete'),
      ).toBe(true),
    );
  });

  it('creates a task from ⌘K-less Ny uppgift with a chosen company', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [] }),
      'GET /api/o/exempel/members/assignable': () =>
        Response.json({
          members: [
            { id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' },
          ],
        }),
      'GET /api/o/exempel/companies': () =>
        Response.json({
          companies: [{ ...COMPANY, owner_user_id: null }],
          total: 1,
          limit: 20,
          offset: 0,
        }),
      'POST /api/o/exempel/tasks': () => Response.json({ task: TODAY }, { status: 201 }),
    });
    renderApp('/o/exempel/uppgifter');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny uppgift' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny uppgift' });
    fireEvent.change(within(dialog).getByLabelText('Titel'), { target: { value: 'Boka demo' } });
    fireEvent.change(within(dialog).getByLabelText('Förfallodatum'), {
      target: { value: '2026-12-05' },
    });
    expect(within(dialog).getByRole('button', { name: 'Spara' })).toBeDisabled();
    const company = within(dialog).getByRole('combobox', { name: 'Koppla till företag' });
    fireEvent.change(company, { target: { value: 'Öre' } });
    fireEvent.click(await within(dialog).findByRole('option', { name: /Örebro Bygg AB/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(call?.[1])).toEqual({
      title: 'Boka demo',
      description: null,
      due_date: '2026-12-05',
      assignee_user_id: 'u1',
      links: [{ entity_type: 'company', id: 'c1' }],
    });
  });
});

describe('Förfallodatum on a non-working day', () => {
  function open(day: object) {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [] }),
      'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
      'GET /api/o/exempel/calendar/days': () => Response.json({ days: [day] }),
    });
    renderApp('/o/exempel/uppgifter');
    return fetchMock;
  }

  async function pick(date: string) {
    fireEvent.click(await screen.findByRole('button', { name: 'Ny uppgift' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny uppgift' });
    fireEvent.change(within(dialog).getByLabelText('Förfallodatum'), { target: { value: date } });
    return dialog;
  }

  it('warns with the name of the holiday and lets the user keep the date', async () => {
    const fetchMock = open({
      date: '2026-12-24',
      is_working: false,
      reason: { kind: 'afton', key: 'julafton', label: null },
    });
    const dialog = await pick('2026-12-24');

    expect(
      await within(dialog).findByText('Det här är en ledig dag (Julafton). Välj ändå?'),
    ).toBeInTheDocument();
    const [request] = urls(fetchMock, '/api/o/exempel/calendar/days');
    expect(request?.searchParams.get('from')).toBe('2026-12-24');
    expect(request?.searchParams.get('to')).toBe('2026-12-24');

    fireEvent.click(within(dialog).getByRole('button', { name: 'Välj ändå' }));
    expect(within(dialog).queryByText(/ledig dag/)).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText('Förfallodatum')).toHaveValue('2026-12-24');
  });

  it('names a weekend day and clears the date on Välj annat datum', async () => {
    open({
      date: '2026-12-05',
      is_working: false,
      reason: { kind: 'weekend', key: null, label: null },
    });
    const dialog = await pick('2026-12-05');

    expect(
      await within(dialog).findByText('Det här är en ledig dag (lördag). Välj ändå?'),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Välj annat datum' }));
    expect(within(dialog).getByLabelText('Förfallodatum')).toHaveValue('');
    expect(within(dialog).queryByText(/ledig dag/)).not.toBeInTheDocument();
  });

  it('uses the label of a day the organization closed itself', async () => {
    open({
      date: '2026-07-15',
      is_working: false,
      reason: { kind: 'org', key: null, label: 'Sommarstängt' },
    });
    const dialog = await pick('2026-07-15');
    expect(
      await within(dialog).findByText('Det här är en ledig dag (Sommarstängt). Välj ändå?'),
    ).toBeInTheDocument();
  });

  it('says nothing on a working day', async () => {
    const fetchMock = open({ date: '2026-12-07', is_working: true, reason: null });
    const dialog = await pick('2026-12-07');
    await waitFor(() => expect(urls(fetchMock, '/api/o/exempel/calendar/days')).toHaveLength(1));
    expect(within(dialog).queryByText(/ledig dag/)).not.toBeInTheDocument();
  });
});

describe('Uppgifter tab', () => {
  function recordPage(extra: Record<string, (init?: RequestInit) => Response> = {}) {
    return signedInMember('production', {
      'GET /api/o/exempel/companies/c1': () => Response.json({ company: COMPANY }),
      'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
      'GET /api/o/exempel/timeline/company/c1': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/records/person': EMPTY,
      'GET /api/o/exempel/records/deal': EMPTY,
      'GET /api/o/exempel/notes': () => Response.json({ notes: [] }),
      'GET /api/o/exempel/favorites': () => Response.json({ favorites: [] }),
      'GET /api/o/exempel/tasks': () => Response.json({ tasks: [TODAY, DONE] }),
      ...extra,
    });
  }

  it('lists Att göra and Klara and creates a task linked to the record', async () => {
    const fetchMock = recordPage({
      'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
      'POST /api/o/exempel/tasks': () => Response.json({ task: TODAY }, { status: 201 }),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Uppgifter' }));

    expect(
      within(await screen.findByRole('region', { name: 'Att göra' })).getByText('Boka demo'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Klara' })).getByText('Ring Åsa'),
    ).toBeInTheDocument();
    expect(urls(fetchMock, '/api/o/exempel/tasks')[0]?.searchParams.get('company_id')).toBe('c1');

    fireEvent.click(screen.getByRole('button', { name: 'Ny uppgift' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny uppgift' });
    fireEvent.change(within(dialog).getByLabelText('Titel'), {
      target: { value: 'Skicka offert' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(call?.[1])).toMatchObject({
      title: 'Skicka offert',
      links: [{ entity_type: 'company', id: 'c1' }],
    });
  });

  it('renders task events on the record history', async () => {
    recordPage({
      'GET /api/o/exempel/timeline/company/c1': () =>
        Response.json({
          items: [
            {
              kind: 'task',
              id: 'e1',
              occurred_at: '2026-11-30T10:00:00Z',
              actor: {
                type: 'user',
                user_id: 'u1',
                name: 'Anna Berg',
                inactive: false,
                unknown: false,
              },
              source: 'ui',
              payload: { task_id: 't4', event: 'completed', title: 'Ring Åsa' },
            },
          ],
          next_cursor: null,
          users: {},
        }),
    });
    renderApp('/o/exempel/companies/c1');
    expect(await screen.findByText('Anna Berg slutförde uppgiften Ring Åsa')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Uppgifter' })).toBeInTheDocument();
  });

  it('renders every task event of #95 as a sentence', async () => {
    const actor = {
      type: 'user',
      user_id: 'u1',
      name: 'Anna Berg',
      inactive: false,
      unknown: false,
    };
    const events: [string, Record<string, unknown>][] = [
      ['reopened', {}],
      ['due_date', { due_date: '2026-12-17' }],
      ['due_date', { due_date: null }],
      ['reassigned', { assignee_user_id: 'u2', assignee_name: 'Erik Lund' }],
      ['reassigned', { assignee_user_id: null, assignee_name: null }],
      ['deleted', {}],
      ['restored', {}],
      ['linked', {}],
    ];
    recordPage({
      'GET /api/o/exempel/timeline/company/c1': () =>
        Response.json({
          items: events.map(([event, extra], index) => ({
            kind: 'task',
            id: `e${index}`,
            occurred_at: `2026-11-30T1${index}:00:00Z`,
            actor,
            source: 'ui',
            payload: { task_id: 't4', event, title: 'Posta sponsorinlägg', ...extra },
          })),
          next_cursor: null,
          users: {},
        }),
    });
    renderApp('/o/exempel/companies/c1');
    const title = 'Posta sponsorinlägg';
    for (const sentence of [
      `Anna Berg öppnade uppgiften ${title} igen`,
      `Anna Berg ändrade förfallodatum för uppgiften ${title} till ${formatDate('2026-12-17')}`,
      `Anna Berg tog bort förfallodatumet för uppgiften ${title}`,
      `Anna Berg bytte ansvarig för uppgiften ${title} till Erik Lund`,
      `Anna Berg tog bort ansvarig för uppgiften ${title}`,
      `Anna Berg flyttade uppgiften ${title} till papperskorgen`,
      `Anna Berg återställde uppgiften ${title}`,
      `Uppgiften ${title} kopplades hit`,
    ]) {
      expect(await screen.findByText(sentence)).toBeInTheDocument();
    }
  });
});
