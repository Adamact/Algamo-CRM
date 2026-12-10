import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SavedView } from '@/api/views';
import { metaField } from '@/test/metaFields';
import { mockMatchMedia, renderApp, signedInMember } from '@/test/renderApp';

const META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('company', 'name', 'text'),
    metaField('company', 'city', 'text'),
    metaField('company', 'owner_user_id', 'user'),
  ],
};

function view(id: string, name: string, extra: Partial<SavedView> = {}): SavedView {
  return {
    id,
    object_type: 'company',
    name,
    layout: 'table',
    visibility: 'organization',
    is_system: false,
    owner_user_id: null,
    position: 1,
    config: { version: 1, search: '', filters: [], sorts: [], columns: [] },
    can_edit: true,
    updated_at: '2026-12-01T08:00:00Z',
    ...extra,
  };
}

const ALLA = view('v1', 'Alla företag', { is_system: true, position: 0 });
const MINA = view('v2', 'Mina företag', {
  config: {
    version: 1,
    search: '',
    filters: [{ field: 'owner_user_id', op: 'me' }],
    sorts: [],
    columns: [],
  },
});

function recordUrls(fetchMock: ReturnType<typeof signedInMember>): URL[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith('/api/o/exempel/records/company'))
    .map((url) => new URL(url, 'http://localhost'));
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function mock(views: SavedView[], extra: Record<string, (init?: RequestInit) => Response> = {}) {
  const rows = () =>
    Response.json({
      rows: [{ id: 'c1', name: 'Örebro Bygg AB', city: 'Örebro', tags: [] }],
      next_cursor: null,
      total_count: 1,
    });
  return signedInMember('production', {
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/records/company': rows,
    'GET /api/o/exempel/views': () => Response.json({ views }),
    'GET /api/o/exempel/favorites': () => Response.json({ favorites: [] }),
    ...extra,
  });
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ViewSwitcher', () => {
  it('starts on the system view and switches to Mina företag', async () => {
    const fetchMock = mock([ALLA, MINA]);
    const { router } = renderApp('/o/exempel/companies');

    fireEvent.click(await screen.findByRole('button', { name: /Alla företag/ }));
    expect(screen.getByRole('group', { name: 'Delade vyer' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Mina företag' }));

    await waitFor(() => expect(router.state.location.search).toBe('?view=v2'));
    await waitFor(() =>
      expect(recordUrls(fetchMock).at(-1)?.searchParams.get('filters')).toBe(
        JSON.stringify([{ field: 'owner_user_id', op: 'me' }]),
      ),
    );
    expect(window.localStorage.getItem('crm.view.exempel.u1.company')).toBe('v2');
  });

  it('shows the unsaved badge, resets the view and updates it', async () => {
    const fetchMock = mock([ALLA, MINA], {
      'PATCH /api/o/exempel/views/v2': () => Response.json({ view: MINA }),
    });
    const { router } = renderApp('/o/exempel/companies?view=v2');
    const search = await screen.findByRole('searchbox', { name: 'Sök…' });
    await screen.findByRole('button', { name: /Mina företag/ });
    expect(screen.queryByRole('img', { name: 'Osparade ändringar i vyn' })).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'bygg' } });
    expect(
      await screen.findByRole('img', { name: 'Osparade ändringar i vyn' }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Återställ vy' }));
    await waitFor(() => expect(router.state.location.search).toBe('?view=v2'));
    expect(search).toHaveValue('');

    fireEvent.change(search, { target: { value: 'umeå' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Uppdatera vy' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(bodyOf(call?.[1])).toMatchObject({
      config: { version: 1, search: 'umeå', filters: [{ field: 'owner_user_id', op: 'me' }] },
    });
  });

  it('drops a field that no longer exists, with a notice', async () => {
    const stale = view('v3', 'Gammal vy', {
      config: {
        version: 1,
        filters: [{ field: 'borttaget', op: 'contains', value: 'x' }],
        columns: [{ key: 'name' }, { key: 'borttaget' }],
      },
    });
    const fetchMock = mock([ALLA, stale]);
    renderApp('/o/exempel/companies?view=v3');

    expect(
      await screen.findByText(
        'Vissa kolumner eller filter finns inte längre och har tagits bort från vyn.',
      ),
    ).toBeInTheDocument();
    // The data columns; the first header is the bulk selection checkbox (#44).
    const headers = await screen.findAllByRole('columnheader');
    expect(headers.filter((h) => !h.querySelector('input'))).toHaveLength(1);
    expect(recordUrls(fetchMock).every((url) => !url.searchParams.has('filters'))).toBe(true);
  });

  it('saves the current state as a new private view', async () => {
    const created = view('v9', 'Grossister', { visibility: 'private' });
    const fetchMock = mock([ALLA], {
      'POST /api/o/exempel/views': () => Response.json({ view: created }, { status: 201 }),
    });
    renderApp('/o/exempel/companies');
    const search = await screen.findByRole('searchbox', { name: 'Sök…' });
    await screen.findByRole('button', { name: /Alla företag/ });
    fireEvent.change(search, { target: { value: 'gross' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Spara som ny vy' }));
    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Grossister' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(call?.[1])).toMatchObject({
      object_type: 'company',
      name: 'Grossister',
      visibility: 'private',
      config: { search: 'gross' },
    });
  });

  it('has no rename or delete for a system view', async () => {
    mock([ALLA]);
    renderApp('/o/exempel/companies');
    await screen.findByRole('button', { name: /Alla företag/ });
    fireEvent.click(screen.getByRole('button', { name: 'Vyval' }));

    expect(screen.getByRole('menuitem', { name: 'Duplicera' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Byt namn' })).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Ta bort vy' })).not.toBeInTheDocument();
  });
});

describe('ViewSwitcher on a phone (#132)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('picks a view from a select, and Uppdatera vy saves filters from the sheet', async () => {
    const fetchMock = mock([ALLA, MINA], {
      'PATCH /api/o/exempel/views/v2': () => Response.json({ view: MINA }),
    });
    const { router } = renderApp('/o/exempel/companies');

    const select = await screen.findByRole('combobox', { name: 'Vy' });
    expect(select).toHaveValue('v1');
    fireEvent.change(select, { target: { value: 'v2' } });
    await waitFor(() => expect(router.state.location.search).toBe('?view=v2'));

    fireEvent.click(screen.getByRole('button', { name: /^Filter och sortering/ }));
    const sheet = screen.getByRole('dialog', { name: 'Filter och sortering' });
    fireEvent.click(within(sheet).getByRole('button', { name: 'Filter' }));
    const picker = within(sheet).getByRole('dialog', { name: 'Lägg till filter' });
    fireEvent.change(within(picker).getByLabelText('Fält'), { target: { value: 'city' } });
    fireEvent.change(within(picker).getByLabelText('Värde'), { target: { value: 'umeå' } });
    fireEvent.click(within(picker).getByRole('button', { name: 'Lägg till' }));
    fireEvent.click(within(sheet).getByRole('button', { name: 'Visa resultat' }));

    fireEvent.click(await screen.findByRole('button', { name: 'Uppdatera vy' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(bodyOf(call?.[1])).toMatchObject({
      config: {
        filters: [
          { field: 'owner_user_id', op: 'me' },
          { field: 'city', op: 'contains', value: 'umeå' },
        ],
      },
    });
  });

  it('offers + Ny vy in the view menu', async () => {
    mock([ALLA]);
    renderApp('/o/exempel/companies');
    await screen.findByRole('combobox', { name: 'Vy' });
    fireEvent.click(screen.getByRole('button', { name: 'Vyval' }));
    fireEvent.click(screen.getByRole('menuitem', { name: '+ Ny vy' }));
    expect(await screen.findByRole('dialog', { name: 'Ny vy' })).toBeInTheDocument();
  });
});
