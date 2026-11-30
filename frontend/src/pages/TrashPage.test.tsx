import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { useDeleteWithUndo } from '@/components/records/UndoToast';
import { ToastProvider } from '@/components/toast/Toast';
import i18n from '@/i18n';
import { createQueryClient } from '@/lib/queryClient';
import { openCommandMenu } from '@/lib/commandBus';
import { OrgReactContext } from '@/org/useOrg';
import { mockApi, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const TRASH = '/api/o/exempel/trash';
const RESTORE = '/api/o/exempel/records/company/restore';

function item(id: string, name: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    entity_type: 'company',
    label_key: 'entities.company',
    name,
    deleted_at: '2026-03-01T13:05:00+00:00',
    deleted_by: { id: 'u1', name: 'Anna Berg', active: true },
    ...overrides,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

beforeAll(() => {
  i18n.addResourceBundle(
    'sv',
    'translation',
    { entities: { company: { singular: 'företag', definite: 'företaget' } } },
    true,
    true,
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('TrashPage', () => {
  it('lists deleted records with type, who and when', async () => {
    signedInMember('production', {
      [`GET ${TRASH}`]: () =>
        Response.json({
          items: [
            item('c1', 'Örebro Bygg AB'),
            item('c2', 'Gamla Sponsorn', {
              deleted_by: { id: 'u2', name: 'Sara Nordström', active: false },
            }),
          ],
          next_cursor: null,
        }),
    });

    renderApp('/o/exempel/trash');

    const row = (await screen.findByText('Örebro Bygg AB')).closest('tr')!;
    expect(within(row).getByText('Företag')).toBeInTheDocument();
    expect(within(row).getByText('Anna Berg')).toBeInTheDocument();
    // 13:05 UTC is 14:05 in Stockholm (CET).
    expect(within(row).getByText('2026-03-01 14:05')).toBeInTheDocument();
    expect(screen.getByText('Sara Nordström (inaktiv)')).toBeInTheDocument();
    expect(document.title).toBe('Papperskorg · Exempel Förening');
  });

  it('shows the empty state', async () => {
    signedInMember('production', {
      [`GET ${TRASH}`]: () => Response.json({ items: [], next_cursor: null }),
    });

    renderApp('/o/exempel/trash');

    expect(await screen.findByText('Papperskorgen är tom.')).toBeInTheDocument();
  });

  it('restores a row and removes it from the list', async () => {
    let restored = false;
    const fetchMock = signedInMember('production', {
      [`GET ${TRASH}`]: () =>
        Response.json({ items: restored ? [] : [item('c1', 'Örebro Bygg AB')], next_cursor: null }),
      [`POST ${RESTORE}`]: () => {
        restored = true;
        return Response.json({ restored: ['c1'], failed: [] });
      },
    });
    renderApp('/o/exempel/trash');

    fireEvent.click(await screen.findByRole('button', { name: 'Återställ Örebro Bygg AB' }));

    expect(await screen.findByText('1 post återställdes')).toBeInTheDocument();
    expect(await screen.findByText('Papperskorgen är tom.')).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([url]) => url === RESTORE);
    expect(bodyOf(call?.[1])).toEqual({ ids: ['c1'] });
  });

  it('reports a partial bulk restore per row', async () => {
    signedInMember('production', {
      [`GET ${TRASH}`]: () =>
        Response.json({
          items: [item('c1', 'Krock AB'), item('c2', 'Fin AB')],
          next_cursor: null,
        }),
      [`POST ${RESTORE}`]: () =>
        Response.json({
          restored: ['c2'],
          failed: [{ id: 'c1', code: 'restore_conflict', field: 'name', field_label_key: null }],
        }),
    });
    renderApp('/o/exempel/trash');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Markera Krock AB' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Markera Fin AB' }));
    fireEvent.click(screen.getByRole('button', { name: 'Återställ markerade (2)' }));

    expect(await screen.findByText('1 återställdes, 1 kunde inte återställas')).toBeInTheDocument();
    expect(
      screen.getByText('Kan inte återställa: det finns redan en aktiv post med samma name.'),
    ).toBeInTheDocument();
  });

  it('asks about a deleted parent and can restore both', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${TRASH}`]: () =>
        Response.json({ items: [item('p1', 'Anna Kontakt')], next_cursor: null }),
      [`POST ${RESTORE}`]: (init) =>
        bodyOf(init).restore_parents === undefined
          ? Response.json(
              {
                error: {
                  code: 'needs_parent_restore',
                  parent_type: 'company',
                  parent_id: 'c9',
                  parent_name: 'Örebro Bygg AB',
                },
              },
              { status: 409 },
            )
          : Response.json({ restored: ['p1'], failed: [] }),
    });
    renderApp('/o/exempel/trash');

    fireEvent.click(await screen.findByRole('button', { name: 'Återställ Anna Kontakt' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent(
      'Kopplad företag ”Örebro Bygg AB” ligger också i papperskorgen. Återställ båda?',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Återställ båda' }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([url]) => url === RESTORE).map(([, init]) => bodyOf(init)),
      ).toEqual([{ ids: ['p1'] }, { ids: ['p1'], restore_parents: true }]),
    );
  });

  it('searches the name', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${TRASH}`]: () => Response.json({ items: [], next_cursor: null }),
      [`GET ${TRASH}?q=%C3%B6rebro`]: () =>
        Response.json({ items: [item('c1', 'Örebro Bygg AB')], next_cursor: null }),
    });
    renderApp('/o/exempel/trash');
    await screen.findByText('Papperskorgen är tom.');

    fireEvent.change(screen.getByRole('searchbox', { name: 'Sök i papperskorgen' }), {
      target: { value: 'örebro' },
    });

    expect(await screen.findByText('Örebro Bygg AB')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => url === `${TRASH}?q=%C3%B6rebro`)).toBe(true);
  });

  it('is not there for a Läsare: no sidebar item, no page, no command', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
    });

    renderApp('/o/exempel/trash');

    expect(await screen.findByRole('heading', { name: 'Sidan hittades inte' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Papperskorg' })).not.toBeInTheDocument();
    openCommandMenu();
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'papperskorg' } });
    expect(screen.queryByRole('option', { name: /Papperskorg/ })).not.toBeInTheDocument();
  });

  it('is in the sidebar and the command menu for members', async () => {
    signedInMember('production', {
      [`GET ${TRASH}`]: () => Response.json({ items: [], next_cursor: null }),
    });

    renderApp('/o/exempel/companies');

    expect(await screen.findByRole('link', { name: 'Papperskorg' })).toHaveAttribute(
      'href',
      '/o/exempel/trash',
    );
    openCommandMenu();
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'papperskorg' } });
    expect(screen.getByRole('option', { name: /Gå till Papperskorg/ })).toBeInTheDocument();
  });
});

function DeleteButton() {
  const deleteWithUndo = useDeleteWithUndo();
  return (
    <button
      type="button"
      onClick={() =>
        void deleteWithUndo({ entityType: 'company', labelKey: 'entities.company', ids: ['c1'] })
      }
    >
      Ta bort
    </button>
  );
}

describe('useDeleteWithUndo', () => {
  it('shows the undo toast and restores on Ångra', async () => {
    const fetchMock = mockApi({
      'POST /api/o/exempel/records/company/delete': () => Response.json({ deleted: 1 }),
      [`POST ${RESTORE}`]: () => Response.json({ restored: ['c1'], failed: [] }),
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <OrgReactContext.Provider value={TEST_ORG}>
            <ToastProvider>
              <DeleteButton />
            </ToastProvider>
          </OrgReactContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Ta bort' }));

    expect(await screen.findByText('Företaget flyttades till papperskorgen')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ångra' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([url]) => url === RESTORE).map(([, init]) => bodyOf(init)),
      ).toEqual([{ ids: ['c1'], restore_parents: false }]),
    );
  });
});
