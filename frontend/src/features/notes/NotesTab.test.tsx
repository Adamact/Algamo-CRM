import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('company', 'name', 'text', { editor: 'text', group_key: 'companies.groups.basics' }),
  ],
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

const NOTE = {
  id: 'n1',
  title: 'Möte om Attestro',
  body: {
    type: 'doc',
    content: [{ type: 'paragraph', content: [{ type: 'text', text: 'Bra möte.' }] }],
  },
  preview: 'Bra möte.',
  author: 'Anna Berg',
  author_id: 'u1',
  links: [
    { id: 'l1', entity_type: 'company', record_id: 'c1', name: 'Örebro Bygg AB', deleted: false },
  ],
  created_at: '2026-11-30T09:00:00Z',
  updated_at: '2026-11-30T09:00:00Z',
};

const EMPTY = () => Response.json({ rows: [], next_cursor: null, total_count: 0 });

function page(extra: Record<string, (init: RequestInit | undefined) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/companies/c1': () => Response.json({ company: COMPANY }),
    'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
    'GET /api/o/exempel/timeline/company/c1': () =>
      Response.json({ items: [], next_cursor: null, users: {} }),
    'GET /api/o/exempel/records/person': EMPTY,
    'GET /api/o/exempel/records/deal': EMPTY,
    'GET /api/o/exempel/notes': () => Response.json({ notes: [NOTE] }),
    ...extra,
  });
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.clear();
});

describe('Anteckningar', () => {
  it('lists the notes of the record with their links', async () => {
    page();
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Anteckningar' }));

    const item = (await screen.findByText('Möte om Attestro')).closest('li');
    expect(item).not.toBeNull();
    expect(within(item!).getByText('Bra möte.')).toBeInTheDocument();
    expect(within(item!).getByRole('link', { name: /Örebro Bygg AB/ })).toHaveAttribute(
      'href',
      '/o/exempel/companies/c1',
    );
  });

  it('creates a note linked to the record', async () => {
    const fetchMock = page({
      'POST /api/o/exempel/notes': () => Response.json({ note: NOTE }, { status: 201 }),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Anteckningar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ny anteckning' }));
    fireEvent.change(screen.getByLabelText('Rubrik'), { target: { value: 'Uppföljning' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(call?.[1])).toMatchObject({
      title: 'Uppföljning',
      links: [{ entity_type: 'company', id: 'c1' }],
    });
  });

  it('shows who saved in between when an autosave conflicts', async () => {
    page({
      'PATCH /api/o/exempel/notes/n1': () =>
        Response.json(
          { error: { code: 'note_conflict', changed_by: 'Erik Lund' } },
          { status: 409 },
        ),
    });
    renderApp('/o/exempel/companies/c1');
    fireEvent.click(await screen.findByRole('tab', { name: 'Anteckningar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Fler val' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Redigera' }));
    const title = screen.getByLabelText('Rubrik');
    fireEvent.change(title, { target: { value: 'Ny rubrik' } });
    fireEvent.blur(title);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Anteckningen har ändrats av Erik Lund',
    );
    expect(screen.getByLabelText('Rubrik')).toHaveValue('Ny rubrik');
  });
});

describe('Historik filters', () => {
  it('asks for the chosen kinds and remembers the related toggle', async () => {
    const fetchMock = page();
    renderApp('/o/exempel/companies/c1');
    const toggle = await screen.findByRole('checkbox', {
      name: 'Visa händelser från relaterade poster',
    });
    expect(toggle).toBeChecked();

    const kinds = () =>
      fetchMock.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.includes('/timeline/company/c1'))
        .map((url) => new URL(url, 'http://x').searchParams.get('kinds'));

    fireEvent.click(screen.getByRole('button', { name: 'Anteckningar' }));
    await waitFor(() => expect(kinds()).toContain('note,related'));
    fireEvent.click(toggle);
    await waitFor(() => expect(kinds()).toContain('note'));
    expect(window.localStorage.getItem('crm.timeline.related.u1.company')).toBe('false');
  });

  it('labels a related event with its source record', async () => {
    page({
      'GET /api/o/exempel/timeline/company/c1': () =>
        Response.json({
          items: [
            {
              kind: 'related',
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
              payload: {
                source_entity_type: 'deal',
                source_id: 'd1',
                source_name: 'Attestro 300',
                source_deleted: false,
                action: 'updated',
                field: 'stage_id',
                old: 's1',
                new: 's2',
                old_label: 'Ny lead',
                new_label: 'Offert skickad',
                relation: null,
              },
            },
          ],
          next_cursor: null,
          users: {},
        }),
    });
    renderApp('/o/exempel/companies/c1');

    const link = await screen.findByRole('link', { name: 'Attestro 300 (affär)' });
    expect(link).toHaveAttribute('href', '/o/exempel/deals/d1');
    expect(screen.getByText(/Ny lead → Offert skickad/)).toBeInTheDocument();
  });
});
