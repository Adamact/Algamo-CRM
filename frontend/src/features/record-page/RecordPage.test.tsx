import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { FIELDS_OPEN_KEY } from './RecordPage';

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('company', 'name', 'text', { editor: 'text', group_key: 'companies.groups.basics' }),
    metaField('company', 'status', 'select', {
      editor: 'select',
      group_key: 'companies.groups.basics',
      options: [
        { value: 'lead', label: 'Lead', is_default: true, is_active: true },
        { value: 'customer', label: 'Kund', is_default: false, is_active: true },
      ],
    }),
    metaField('company', 'city', 'text', { editor: 'text', group_key: 'companies.groups.address' }),
    metaField('company', 'created_at', 'date', { editable: false }),
  ],
};

const COMPANY = {
  id: 'c1',
  name: 'Örebro Bygg AB',
  status: 'lead',
  city: null,
  owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
  owner_user_id: 'u1',
  tags: [],
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  created_by: 'Anna Berg',
  updated_by: 'Erik Lund',
  deleted_at: null,
};

const PIPELINE = {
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

const DEAL = {
  id: 'd1',
  name: 'Attestro Kontroll',
  pipeline_id: 'p1',
  stage_id: 's1',
  stage: { id: 's1', name: 'Ny lead', key: 'new_lead', category: 'open', probability: 10 },
  company: { id: 'c1', name: 'Örebro Bygg AB', deleted: false },
  primary_contact: null,
  owner: null,
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  deleted_at: null,
};

const TIMELINE = () => Response.json({ items: [], next_cursor: null, users: {} });
const EMPTY = () => Response.json({ rows: [], next_cursor: null, total_count: 0 });

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function companyPage(extra: Record<string, (init: RequestInit | undefined) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/companies/c1': () => Response.json({ company: COMPANY }),
    'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
    'GET /api/o/exempel/timeline/company/c1': TIMELINE,
    'GET /api/o/exempel/records/person': () =>
      Response.json({
        rows: [{ id: 'p1', display_name: 'Åsa Öberg', job_title: 'Ekonomichef' }],
        next_cursor: null,
        total_count: 1,
      }),
    'GET /api/o/exempel/records/deal': EMPTY,
    ...extra,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('RecordPage', () => {
  it('shows the header, grouped fields, related records and Historik', async () => {
    companyPage();
    renderApp('/o/exempel/companies/c1');

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Örebro Bygg AB' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Lead', { selector: '.record-page__badge' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Grunduppgifter' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Adress' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Ändra Ort:/ })).toHaveTextContent('Lägg till…');
    const people = screen.getByRole('region', { name: 'Kontaktpersoner' });
    expect(await within(people).findByRole('link', { name: 'Åsa Öberg' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p1',
    );
    expect(screen.getByRole('tab', { name: 'Historik' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText(/Skapad .* av Anna Berg/)).toBeInTheDocument();
    expect(screen.getByText(/Senast ändrad .* av Erik Lund/)).toBeInTheDocument();
  });

  it('edits a field in place and reloads the history', async () => {
    const fetchMock = companyPage({
      'PATCH /api/o/exempel/companies/c1': () =>
        Response.json({ company: { ...COMPANY, city: 'Umeå' } }),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('button', { name: /^Ändra Ort:/ }));
    const timelineCalls = () =>
      fetchMock.mock.calls.filter(([url]) => String(url).includes('/timeline/company/c1')).length;
    const before = timelineCalls();

    const input = screen.getByRole('textbox', { name: 'Ort' });
    fireEvent.change(input, { target: { value: 'Umeå' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(timelineCalls()).toBeGreaterThan(before));
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(bodyOf(call?.[1])).toEqual({
      changes: [{ field: 'city', expected: null, value: 'Umeå' }],
    });
  });

  it('shows the banner for a deleted record and restores it', async () => {
    let deleted: string | null = '2026-11-30T12:00:00Z';
    const fetchMock = companyPage({
      'GET /api/o/exempel/companies/c1': () =>
        Response.json({ company: { ...COMPANY, deleted_at: deleted } }),
      'POST /api/o/exempel/records/company/restore': () => {
        deleted = null;
        return Response.json({ restored: ['c1'], failed: [] });
      },
    });
    renderApp('/o/exempel/companies/c1');

    expect(await screen.findByText('Den här posten ligger i papperskorgen')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Ändra Ort:/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ta bort' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Återställ' }));

    await waitFor(() =>
      expect(screen.queryByText('Den här posten ligger i papperskorgen')).not.toBeInTheDocument(),
    );
    expect(
      fetchMock.mock.calls.some(([url]) => url === '/api/o/exempel/records/company/restore'),
    ).toBe(true);
    expect(screen.getByRole('tab', { name: 'Historik' })).toBeInTheDocument();
  });

  it('is read-only for a Läsare', async () => {
    companyPage({
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['records.read', 'members.read'],
        }),
    });
    renderApp('/o/exempel/companies/c1');

    await screen.findByRole('heading', { level: 1, name: 'Örebro Bygg AB' });
    expect(screen.queryByRole('button', { name: /^Ändra / })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ta bort' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '+ Ny kontaktperson' })).not.toBeInTheDocument();
    expect(screen.getAllByTitle('Du har bara läsbehörighet').length).toBeGreaterThan(0);
  });

  it('shows the 404 page for an id from another organization', async () => {
    companyPage({
      'GET /api/o/exempel/companies/c1': () =>
        Response.json({ error: { code: 'not_found' } }, { status: 404 }),
    });
    renderApp('/o/exempel/companies/c1');

    expect(await screen.findByRole('heading', { name: 'Sidan hittades inte' })).toBeInTheDocument();
  });

  it('creates a task linked to the open deal from ⌘K Ny uppgift (#95)', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/deals/d1': () => Response.json({ deal: DEAL, warnings: [] }),
      'GET /api/o/exempel/meta/deal': () =>
        Response.json({ ...COMPANY_META, entity_type: 'deal', fields: [] }),
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [PIPELINE] }),
      'GET /api/o/exempel/timeline/deal/d1': TIMELINE,
      'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
      'POST /api/o/exempel/tasks': () =>
        Response.json({ task: { id: 't1', title: 'Skicka avtal' } }, { status: 201 }),
    });
    renderApp('/o/exempel/deals/d1');
    await screen.findByRole('navigation', { name: 'Steg' });

    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true });
    const menu = await screen.findByRole('dialog', { name: 'Kommandomeny' });
    fireEvent.click(await within(menu).findByRole('option', { name: /Ny uppgift/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Ny uppgift' });
    fireEvent.change(within(dialog).getByLabelText('Titel'), { target: { value: 'Skicka avtal' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => init?.method === 'POST' && url === '/api/o/exempel/tasks',
        ),
      ).toBe(true),
    );
    const call = fetchMock.mock.calls.find(
      ([url, init]) => init?.method === 'POST' && url === '/api/o/exempel/tasks',
    );
    expect(bodyOf(call?.[1])).toMatchObject({
      title: 'Skicka avtal',
      // The open deal, and its company through the dialog's "also link" (#41).
      links: [
        { entity_type: 'deal', id: 'd1' },
        { entity_type: 'company', id: 'c1' },
      ],
    });
  });

  it('moves a deal with the stage stepper and asks why it was lost', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/deals/d1': () => Response.json({ deal: DEAL, warnings: [] }),
      'GET /api/o/exempel/meta/deal': () =>
        Response.json({ ...COMPANY_META, entity_type: 'deal', fields: [] }),
      'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [PIPELINE] }),
      'GET /api/o/exempel/timeline/deal/d1': TIMELINE,
      'POST /api/o/exempel/deals/d1/move': () => Response.json({ deal: DEAL, warnings: [] }),
    });
    renderApp('/o/exempel/deals/d1');
    const stepper = await screen.findByRole('navigation', { name: 'Steg' });

    expect(within(stepper).getByText('Ny lead')).toHaveAttribute('aria-current', 'step');
    fireEvent.click(within(stepper).getByRole('button', { name: 'Flytta till Offert skickad' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => url === '/api/o/exempel/deals/d1/move')).toBe(
        true,
      ),
    );
    const moves = () =>
      fetchMock.mock.calls.filter(([url]) => url === '/api/o/exempel/deals/d1/move');
    expect(bodyOf(moves()[0]?.[1])).toMatchObject({ stage_id: 's2' });

    fireEvent.click(within(stepper).getByRole('button', { name: 'Flytta till Förlorad' }));
    const lost = screen.getByRole('dialog', { name: 'Varför förlorades affären?' });
    fireEvent.change(within(lost).getByLabelText('Förlustorsak'), { target: { value: 'Budget' } });
    fireEvent.click(within(lost).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(moves()).toHaveLength(2));
    expect(bodyOf(moves()[1]?.[1])).toMatchObject({ stage_id: 's4', lost_reason: 'Budget' });
  });
});

describe('RecordPage on a phone (#132)', () => {
  beforeEach(() => {
    window.localStorage.clear();
    mockMatchMedia(true);
  });

  it('collapses Uppgifter and remembers it', async () => {
    companyPage();
    const { container } = renderApp('/o/exempel/companies/c1');
    await screen.findByRole('heading', { level: 1, name: 'Örebro Bygg AB' });

    // The timeline's own "Uppgifter" filter is a button too; the toggle is the expandable one.
    const toggle = screen.getByRole('button', { name: 'Uppgifter', expanded: true });
    expect(screen.getByRole('complementary', { name: 'Uppgifter' })).toBeVisible();
    expect(screen.getByRole('tablist', { name: 'Flikar' })).toBeInTheDocument();
    await expectNoA11yViolations(container);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('complementary', { name: 'Uppgifter' })).not.toBeInTheDocument();
    expect(window.localStorage.getItem(FIELDS_OPEN_KEY)).toBe('false');
    // Historik stays one tap away.
    expect(screen.getByRole('tab', { name: 'Historik' })).toBeInTheDocument();
  });

  it('edits a field full screen with the same request as on a desktop', async () => {
    const fetchMock = companyPage({
      'PATCH /api/o/exempel/companies/c1': () =>
        Response.json({ company: { ...COMPANY, city: 'Umeå' } }),
    });
    renderApp('/o/exempel/companies/c1');
    const edit = await screen.findByRole('button', { name: /^Ändra Ort:/ });
    const timelineCalls = () =>
      fetchMock.mock.calls.filter(([url]) => String(url).includes('/timeline/company/c1')).length;
    const before = timelineCalls();

    fireEvent.click(edit);
    const editor = screen.getByRole('dialog', { name: 'Ort' });
    await expectNoA11yViolations(document.body);
    const input = within(editor).getByRole('textbox', { name: 'Ort' });
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: 'Umeå' } });
    fireEvent.click(within(editor).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(bodyOf(call?.[1])).toEqual({
      changes: [{ field: 'city', expected: null, value: 'Umeå' }],
    });
    // The field history on the timeline is reloaded, as on a desktop.
    await waitFor(() => expect(timelineCalls()).toBeGreaterThan(before));
    expect(screen.getByRole('button', { name: /^Ändra Ort:/ })).toHaveFocus();
  });

  it('closes the full-screen editor without saving', async () => {
    const fetchMock = companyPage();
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('button', { name: /^Ändra Ort:/ }));
    const editor = screen.getByRole('dialog', { name: 'Ort' });
    fireEvent.click(within(editor).getByRole('button', { name: 'Avbryt' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
  });
});
