import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cycleSort, decodeFilters, decodeSort, encodeFilters } from '@/lib/filters';
import { metaField } from '@/test/metaFields';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember } from '@/test/renderApp';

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

function company(id: string, name: string, city: string) {
  return { id, name, status: 'lead', city, created_at: '2026-11-30T10:00:00Z', tags: [] };
}

function urlsOf(fetchMock: ReturnType<typeof signedInMember>): URL[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith('/api/o/exempel/records/company'))
    .map((url) => new URL(url, 'http://localhost'));
}

function table(rows: ReturnType<typeof company>[], total = rows.length) {
  return () => Response.json({ rows, next_cursor: null, total_count: total });
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function mock(rows = [company('c1', 'Örebro Bygg AB', 'Örebro')]) {
  const handler = table(rows);
  return signedInMember('production', {
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/records/company?limit=50': handler,
    // Any other query of the list answers with the same rows.
    'GET /api/o/exempel/records/company': handler,
  });
}

describe('RecordTable', () => {
  it('shows the count and the default columns, and opens a row with Enter', async () => {
    mock();
    const { router } = renderApp('/o/exempel/companies');

    expect(await screen.findByText('1 företag')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /Namn/ })).toBeInTheDocument();
    const cell = screen.getByText('Örebro Bygg AB').closest('td') as HTMLElement;
    cell.focus();
    fireEvent.keyDown(cell, { key: 'Enter' });

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/companies/c1'));
  });

  it('sorts by clicking a header (asc, desc, none) and keeps it in the URL', async () => {
    const fetchMock = mock();
    const { router } = renderApp('/o/exempel/companies');
    const header = await screen.findByRole('button', { name: 'Namn' });

    fireEvent.click(header);
    await waitFor(() => expect(router.state.location.search).toContain('s=name%3Aasc'));
    fireEvent.click(await screen.findByRole('button', { name: /Namn/ }));
    await waitFor(() => expect(router.state.location.search).toContain('s=name%3Adesc'));

    await waitFor(() =>
      expect(urlsOf(fetchMock).some((u) => u.searchParams.get('sort') === 'name:desc')).toBe(true),
    );
    expect(screen.getByRole('columnheader', { name: /Namn/ })).toHaveAttribute(
      'aria-sort',
      'descending',
    );
  });

  it('adds and removes a typed filter chip and lists inactive options last', async () => {
    const fetchMock = mock();
    renderApp('/o/exempel/companies');
    await screen.findByText('Örebro Bygg AB');
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    const picker = screen.getByRole('dialog', { name: 'Lägg till filter' });

    fireEvent.change(within(picker).getByLabelText('Fält'), { target: { value: 'status' } });
    const choices = within(picker).getAllByRole('checkbox');
    expect(choices.map((c) => c.parentElement?.textContent?.trim())).toEqual([
      'Lead',
      'Gammal (inaktiv)',
    ]);
    fireEvent.click(within(picker).getByLabelText('Lead'));
    fireEvent.click(within(picker).getByRole('button', { name: 'Lägg till' }));

    expect(await screen.findByText('Status: är någon av Lead')).toBeInTheDocument();
    await waitFor(() =>
      expect(
        urlsOf(fetchMock).some(
          (u) =>
            u.searchParams.get('filters') ===
            JSON.stringify([{ field: 'status', op: 'any_of', value: ['lead'] }]),
        ),
      ).toBe(true),
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Ta bort filtret Status: är någon av Lead' }),
    );
    expect(screen.queryByText('Status: är någon av Lead')).not.toBeInTheDocument();
  });

  it('narrows the list to the records of an import (#60) until the chip is removed', async () => {
    const fetchMock = mock();
    vi.stubGlobal('fetch', fetchMock);
    renderApp('/o/exempel/companies?import=b1');
    await screen.findByText('Örebro Bygg AB');
    const imported = JSON.stringify([{ field: 'import_batch', op: 'is', value: 'b1' }]);
    expect(urlsOf(fetchMock).some((u) => u.searchParams.get('filters') === imported)).toBe(true);
    expect(screen.getByText('Från importen')).toBeInTheDocument();

    const before = urlsOf(fetchMock).length;
    fireEvent.click(screen.getByRole('button', { name: 'Visa alla poster, inte bara importens' }));
    await waitFor(() => expect(screen.queryByText('Från importen')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(
        urlsOf(fetchMock)
          .slice(before)
          .some((u) => !u.searchParams.has('filters')),
      ).toBe(true),
    );
  });

  it('debounces the search and offers to clear it when nothing matches', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/meta/company': () => Response.json(META),
      'GET /api/o/exempel/records/company?limit=50': table([company('c1', 'Ett AB', 'Umeå')]),
      'GET /api/o/exempel/records/company': table([]),
    });
    renderApp('/o/exempel/companies');
    await screen.findByText('Ett AB');

    fireEvent.change(screen.getByRole('searchbox', { name: 'Sök…' }), { target: { value: 'zz' } });
    expect(urlsOf(fetchMock).some((u) => u.searchParams.get('search') === 'zz')).toBe(false);

    expect(await screen.findByText('Inga träffar')).toBeInTheDocument();
    expect(urlsOf(fetchMock).some((u) => u.searchParams.get('search') === 'zz')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Rensa sökning' }));
    expect(await screen.findByText('Ett AB')).toBeInTheDocument();
  });

  it('hides a column and restores the layout after a reload', async () => {
    mock();
    const first = renderApp('/o/exempel/companies');
    await screen.findByText('Örebro Bygg AB');
    fireEvent.click(screen.getByRole('button', { name: 'Kolumner' }));
    fireEvent.click(screen.getByLabelText('Ort'));
    await waitFor(() =>
      expect(screen.queryByRole('columnheader', { name: /Ort/ })).not.toBeInTheDocument(),
    );
    first.unmount();

    mock();
    renderApp('/o/exempel/companies');

    expect(await screen.findByRole('columnheader', { name: /Namn/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /Ort/ })).not.toBeInTheDocument();
  });

  it('reproduces a shared URL', async () => {
    const fetchMock = mock();
    const filters = JSON.stringify([{ field: 'city', op: 'contains', value: 'umeå' }]);
    renderApp(
      `/o/exempel/companies?q=bygg&s=city%3Adesc&c=name,city&f=${encodeURIComponent(filters)}`,
    );

    expect(await screen.findByText('Ort: innehåller umeå')).toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: 'Sök…' })).toHaveValue('bygg');
    // The data columns; the first header is the bulk selection checkbox (#44).
    const headers = await screen.findAllByRole('columnheader');
    expect(headers.filter((h) => !h.querySelector('input'))).toHaveLength(2);
    const url = urlsOf(fetchMock).at(-1);
    expect(url?.searchParams.get('search')).toBe('bygg');
    expect(url?.searchParams.get('sort')).toBe('city:desc');
  });
});

describe('filter and sort encoding', () => {
  it('round-trips and drops display labels for the server', () => {
    const filters = [
      { field: 'company_id', op: 'is', value: 'c1', label: 'Ett AB' },
      { field: 'owner_user_id', op: 'me', value: 'ignored' },
    ];
    expect(JSON.parse(encodeFilters(filters))).toEqual([
      { field: 'company_id', op: 'is', value: 'c1' },
      { field: 'owner_user_id', op: 'me' },
    ]);
    expect(decodeFilters('inte json')).toEqual([]);
    expect(decodeSort('name:asc,city:desc,a:asc,b:asc')).toHaveLength(3);
    expect(cycleSort([], 'name')).toEqual([{ field: 'name', desc: false }]);
    expect(cycleSort([{ field: 'name', desc: false }], 'name')).toEqual([
      { field: 'name', desc: true },
    ]);
    expect(cycleSort([{ field: 'name', desc: true }], 'name')).toEqual([]);
  });
});

describe('RecordTable on a phone (#132)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('shows cards with the name and the first three columns, and a tap opens the record', async () => {
    mock([{ ...company('c1', 'Örebro Bygg AB', 'Örebro'), status: 'gammal' }]);
    const { router, container } = renderApp('/o/exempel/companies');

    const card = (await screen.findByRole('link', { name: 'Örebro Bygg AB' })).closest('li');
    expect(card).not.toBeNull();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    // Etikett: värde for Status, Ort and Skapad; the name is the card's heading.
    const terms = within(card as HTMLElement)
      .getAllByRole('term')
      .map((term) => term.textContent);
    expect(terms).toEqual(['Status', 'Ort', 'Skapad']);
    expect(within(card as HTMLElement).getByText('Gammal (inaktiv)')).toBeInTheDocument();
    // No inline editing and no bulk selection on a phone.
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Kolumner' })).not.toBeInTheDocument();
    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('link', { name: 'Örebro Bygg AB' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/companies/c1'));
  });

  it('applies filters and sort from the Filter och sortering sheet', async () => {
    const fetchMock = mock();
    const { router } = renderApp('/o/exempel/companies');
    await screen.findByRole('link', { name: 'Örebro Bygg AB' });

    const open = screen.getByRole('button', { name: 'Filter och sortering' });
    fireEvent.click(open);
    const sheet = screen.getByRole('dialog', { name: 'Filter och sortering' });
    expect(within(sheet).getByRole('button', { name: 'Stäng' })).toHaveFocus();
    await expectNoA11yViolations(document.body);

    fireEvent.click(within(sheet).getByRole('button', { name: 'Filter' }));
    const picker = within(sheet).getByRole('dialog', { name: 'Lägg till filter' });
    fireEvent.change(within(picker).getByLabelText('Fält'), { target: { value: 'status' } });
    fireEvent.click(within(picker).getByLabelText('Lead'));
    fireEvent.click(within(picker).getByRole('button', { name: 'Lägg till' }));
    expect(await within(sheet).findByText('Status: är någon av Lead')).toBeInTheDocument();

    fireEvent.click(within(sheet).getByRole('button', { name: 'Sortera' }));
    fireEvent.click(within(sheet).getByRole('button', { name: 'Lägg till sortering' }));

    await waitFor(() => expect(router.state.location.search).toContain('s=name%3Aasc'));
    await waitFor(() =>
      expect(
        urlsOf(fetchMock).some(
          (u) =>
            u.searchParams.get('filters') ===
              JSON.stringify([{ field: 'status', op: 'any_of', value: ['lead'] }]) &&
            u.searchParams.get('sort') === 'name:asc',
        ),
      ).toBe(true),
    );

    fireEvent.click(within(sheet).getByRole('button', { name: 'Visa resultat' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const reopen = screen.getByRole('button', { name: 'Filter och sortering (2)' });
    expect(reopen).toHaveFocus();
  });

  it('reuses the desktop copy when nothing matches', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/meta/company': () => Response.json(META),
      'GET /api/o/exempel/records/company': table([]),
    });
    const filters = JSON.stringify([{ field: 'city', op: 'contains', value: 'umeå' }]);
    const { router } = renderApp(`/o/exempel/companies?f=${encodeURIComponent(filters)}`);

    expect(await screen.findByText('Inga träffar')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Rensa filter' }));
    await waitFor(() => expect(router.state.location.search).not.toContain('f='));
    expect(await screen.findByText('Inga företag ännu.', { exact: false })).toBeInTheDocument();
  });
});
