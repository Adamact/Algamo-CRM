import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('company', 'name', 'text'),
    metaField('company', 'status', 'select', {
      options: [
        { value: 'lead', label: 'Lead', is_default: true, is_active: true },
        { value: 'gammal', label: 'Gammal', is_default: false, is_active: false },
      ],
    }),
    metaField('company', 'city', 'text'),
    metaField('company', 'created_at', 'date'),
  ],
};

const ROWS = [
  { id: 'c1', name: 'Örebro Bygg AB', status: 'lead', city: 'Örebro', tags: [] },
  { id: 'c2', name: 'Umeå Trä AB', status: 'lead', city: 'Umeå', tags: [] },
];

const EXPORT = 'POST /api/o/exempel/export/view';

function mock(extra: Record<string, (init: RequestInit | undefined) => Response> = {}) {
  const list = () => Response.json({ rows: ROWS, next_cursor: null, total_count: ROWS.length });
  return signedInMember('production', {
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/records/company': list,
    'GET /api/o/exempel/records/company?limit=50': list,
    [EXPORT]: () =>
      new Response(new Blob(['Namn,Ort\r\n']), {
        headers: { 'Content-Disposition': 'attachment; filename="foretag_2026-12-08.csv"' },
      }),
    ...extra,
  });
}

function sentBody(fetchMock: ReturnType<typeof signedInMember>): Record<string, unknown> {
  const call = fetchMock.mock.calls.find(
    ([url, init]) => String(url) === '/api/o/exempel/export/view' && init?.method === 'POST',
  );
  return JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>;
}

let createObjectURL: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.localStorage.clear();
  createObjectURL = vi.fn(() => 'blob:export');
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Exportera (#64)', () => {
  it('sends the view as the user sees it, with the labels the table shows', async () => {
    const fetchMock = mock();
    const filters = JSON.stringify([{ field: 'city', op: 'contains', value: 'e' }]);
    renderApp(
      `/o/exempel/companies?q=ab&s=city%3Adesc&c=name,city,status&f=${encodeURIComponent(filters)}`,
    );
    await screen.findByText('Örebro Bygg AB');

    fireEvent.click(screen.getByRole('button', { name: 'Exportera' }));
    const dialog = await screen.findByRole('dialog', { name: 'Exportera' });
    expect(within(dialog).getByLabelText('Excel (.xlsx)')).toBeChecked();
    expect(dialog).toHaveTextContent('2 rader exporteras');
    expect(dialog).toHaveTextContent(
      'Filen innehåller personuppgifter. Spara den säkert och radera den när du är klar.',
    );
    await expectNoA11yViolations(dialog);

    fireEvent.click(within(dialog).getByLabelText('CSV (UTF-8, komma)'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Exportera' }));

    expect(await screen.findByText('foretag_2026-12-08.csv har laddats ner.')).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog', { name: 'Exportera' })).toBeNull();
    expect(sentBody(fetchMock)).toMatchObject({
      entity_type: 'company',
      format: 'csv_utf8',
      search: 'ab',
      filters: [{ field: 'city', op: 'contains', value: 'e' }],
      sort: 'city:desc',
      columns: [
        { name: 'name', header: 'Namn' },
        { name: 'city', header: 'Ort' },
        { name: 'status', header: 'Status' },
      ],
      options: { status: { lead: 'Lead', gammal: 'Gammal (inaktiv)' } },
      ids: null,
      title: 'Företag',
      labels: { yes: 'Ja', no: 'Nej' },
    });
  });

  it('adds the hidden columns on request and shows the too-many-rows message', async () => {
    const fetchMock = mock({
      [EXPORT]: () =>
        Response.json(
          { error: { code: 'export_too_many_rows', details: { rows: 20001, max: 20000 } } },
          { status: 422 },
        ),
    });
    renderApp('/o/exempel/companies?c=name');
    await screen.findByText('Örebro Bygg AB');

    fireEvent.click(screen.getByRole('button', { name: 'Exportera' }));
    const dialog = await screen.findByRole('dialog', { name: 'Exportera' });
    fireEvent.click(within(dialog).getByLabelText('Inkludera dolda kolumner'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Exportera' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Vyn har för många rader för export. Filtrera vyn eller använd Exportera all data.',
    );
    const body = sentBody(fetchMock);
    expect((body.columns as { name: string }[]).map((c) => c.name)).toEqual([
      'name',
      'status',
      'city',
      'created_at',
    ]);
  });

  it('exports only the ticked rows from the bulk bar', async () => {
    const fetchMock = mock();
    renderApp('/o/exempel/companies');
    await screen.findByText('Örebro Bygg AB');

    fireEvent.click(screen.getByRole('checkbox', { name: /Örebro Bygg AB/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Exportera markerade' }));
    const dialog = await screen.findByRole('dialog', { name: 'Exportera' });
    expect(within(dialog).getByLabelText('Endast markerade rader (1)')).toBeChecked();
    expect(dialog).toHaveTextContent('1 rad exporteras');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Exportera' }));

    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    expect(sentBody(fetchMock).ids).toEqual(['c1']);
  });

  it('is not offered to a Läsare', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['records.read', 'members.read'],
        }),
      'GET /api/o/exempel/meta/company': () => Response.json(META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({ rows: ROWS, next_cursor: null, total_count: 2 }),
    });
    renderApp('/o/exempel/companies');
    await screen.findByText('Örebro Bygg AB');
    expect(screen.queryByRole('button', { name: 'Exportera' })).toBeNull();
  });
});
