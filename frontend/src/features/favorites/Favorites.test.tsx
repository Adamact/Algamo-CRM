import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Favorite } from '@/api/favorites';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const FAVORITES: Favorite[] = [
  {
    id: 'f1',
    target_type: 'company',
    target_id: 'c1',
    name: 'Örebro Bygg AB',
    object_type: null,
    position: 'a0',
  },
  {
    id: 'f2',
    target_type: 'saved_view',
    target_id: 'v1',
    name: 'Grossister utan kontakt',
    object_type: 'company',
    position: 'a1',
  },
];

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('company', 'name', 'text', { editor: 'text' })],
};

const COMPANY = {
  id: 'c2',
  name: 'Umeå Trä AB',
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

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Favoriter', () => {
  it('lists the member’s favorites with links by type', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/favorites': () => Response.json({ favorites: FAVORITES }),
    });
    renderApp('/o/exempel/companies');

    const list = await screen.findByRole('list', { name: 'Favoriter' });
    expect(within(list).getByRole('link', { name: 'Örebro Bygg AB' })).toHaveAttribute(
      'href',
      '/o/exempel/companies/c1',
    );
    expect(within(list).getByRole('link', { name: 'Grossister utan kontakt' })).toHaveAttribute(
      'href',
      '/o/exempel/companies?view=v1',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Favoriter' }));
    expect(screen.queryByRole('list', { name: 'Favoriter' })).not.toBeInTheDocument();
  });

  it('reorders by drag and drop', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/favorites': () => Response.json({ favorites: FAVORITES }),
      'POST /api/o/exempel/favorites/f2/move': () =>
        Response.json({ favorites: [FAVORITES[1], FAVORITES[0]] }),
    });
    renderApp('/o/exempel/companies');
    const list = await screen.findByRole('list', { name: 'Favoriter' });
    const [first, second] = within(list).getAllByRole('listitem');

    fireEvent.dragStart(second as HTMLElement, { dataTransfer: { effectAllowed: '' } });
    fireEvent.dragOver(first as HTMLElement);
    fireEvent.drop(first as HTMLElement);

    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Favoriter' }))
          .getAllByRole('link')
          .map((link) => link.textContent),
      ).toEqual(['Grossister utan kontakt', 'Örebro Bygg AB']),
    );
    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/f2/move'));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ before_id: 'f1' });
  });

  it('stars a record from its page header', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/favorites': () => Response.json({ favorites: [] }),
      'POST /api/o/exempel/favorites': () =>
        Response.json(
          {
            id: 'f3',
            favorites: [
              {
                id: 'f3',
                target_type: 'company',
                target_id: 'c2',
                name: 'Umeå Trä AB',
                object_type: null,
                position: 'a0',
              },
            ],
          },
          { status: 201 },
        ),
      'GET /api/o/exempel/companies/c2': () => Response.json({ company: COMPANY }),
      'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
      'GET /api/o/exempel/timeline/company/c2': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/records/person': EMPTY,
      'GET /api/o/exempel/records/deal': EMPTY,
      'GET /api/o/exempel/notes': () => Response.json({ notes: [] }),
    });
    renderApp('/o/exempel/companies/c2');

    const star = await screen.findByRole('button', { name: 'Lägg till i favoriter' });
    await waitFor(() => expect(star).toBeEnabled());
    fireEvent.click(star);

    expect(await screen.findByRole('button', { name: 'Ta bort från favoriter' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    const call = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === '/api/o/exempel/favorites' && init?.method === 'POST',
    );
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      target_type: 'company',
      target_id: 'c2',
    });
    expect(
      within(await screen.findByRole('list', { name: 'Favoriter' })).getByRole('link', {
        name: 'Umeå Trä AB',
      }),
    ).toBeInTheDocument();
  });
});
