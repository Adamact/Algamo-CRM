import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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
        { value: 'customer', label: 'Kund', is_default: false, is_active: true },
      ],
    }),
    metaField('company', 'city', 'text'),
  ],
};

function company(id: string, name: string) {
  return { id, name, status: 'lead', city: 'Umeå', tags: [] };
}

const ROWS = [company('c1', 'Ängsbacka AB'), company('c2', 'Björkvik AB')];

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

function handlers(
  bulk: (init?: RequestInit) => Response,
  extra: Record<string, (init?: RequestInit) => Response> = {},
  total = ROWS.length,
) {
  const list = () => Response.json({ rows: ROWS, next_cursor: null, total_count: total });
  return {
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/records/company': list,
    'POST /api/o/exempel/records/company/bulk': bulk,
    ...extra,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Bulk actions', () => {
  it('changes the status of the ticked rows and undoes it', async () => {
    const bulk = vi.fn((init?: RequestInit) => {
      const body = bodyOf(init);
      if (body.action === 'restore_values') {
        return Response.json({ matched: 2, updated: 1, skipped: 1, undo: null });
      }
      return Response.json({
        matched: 2,
        updated: 2,
        skipped: 0,
        undo: { entity_type: 'company', items: [{ id: 'c1' }, { id: 'c2' }] },
      });
    });
    signedInMember('production', handlers(bulk));
    renderApp('/o/exempel/companies');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Markera Ängsbacka AB' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Markera Björkvik AB' }));
    const bar = screen.getByRole('region', { name: 'Massåtgärder' });
    expect(within(bar).getByText('2 markerade')).toBeInTheDocument();
    fireEvent.click(within(bar).getByRole('button', { name: 'Ändra status' }));
    const dialog = screen.getByRole('dialog', { name: 'Ändra status för 2 poster' });
    fireEvent.change(within(dialog).getByLabelText('Ny status'), {
      target: { value: 'customer' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Utför' }));

    await waitFor(() => expect(bulk).toHaveBeenCalledTimes(1));
    expect(bodyOf(bulk.mock.calls[0]?.[0])).toEqual({
      selection: { ids: ['c1', 'c2'] },
      action: 'set_status',
      params: { value: 'customer' },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Ångra' }));
    await waitFor(() => expect(bulk).toHaveBeenCalledTimes(2));
    expect(bodyOf(bulk.mock.calls[1]?.[0])).toEqual({
      action: 'restore_values',
      params: { items: [{ id: 'c1' }, { id: 'c2' }] },
    });
    expect(
      await screen.findByText('1 post hade ändrats av någon annan och ångrades inte.'),
    ).toBeInTheDocument();
  });

  it('selects every matching row through the filters and confirms a delete', async () => {
    const bulk = vi.fn(() => Response.json({ matched: 120, updated: 120, skipped: 0, undo: null }));
    signedInMember('production', handlers(bulk, {}, 120));
    renderApp('/o/exempel/companies');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Markera alla på sidan' }));
    fireEvent.click(screen.getByRole('button', { name: 'Markera alla 120 som matchar' }));
    const bar = screen.getByRole('region', { name: 'Massåtgärder' });
    expect(within(bar).getByText('120 markerade')).toBeInTheDocument();
    fireEvent.click(within(bar).getByRole('button', { name: 'Ta bort' }));
    const dialog = screen.getByRole('dialog', { name: 'Ta bort 120 företag?' });
    expect(within(dialog).getByText('De kan återställas från papperskorgen.')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ta bort' }));

    await waitFor(() => expect(bulk).toHaveBeenCalled());
    const [init] = bulk.mock.calls[0] as unknown as [RequestInit];
    expect(bodyOf(init)).toMatchObject({
      selection: { filter_snapshot: { search: '', filters: [] } },
      action: 'delete',
    });
  });

  it('caps "Markera alla" at 2 000 rows', async () => {
    signedInMember('production', handlers(vi.fn(), {}, 2500));
    renderApp('/o/exempel/companies');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Markera alla på sidan' }));

    expect(
      screen.getByText('Begränsa urvalet med filter (max 2000 åt gången).'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /som matchar/ })).toBeNull();
  });

  it('shows no checkboxes to a Läsare', async () => {
    signedInMember(
      'production',
      handlers(vi.fn(), {
        'GET /api/o/exempel/context': () =>
          Response.json({
            ...TEST_ORG,
            membership: { role: 'read_only', title: null },
            permissions: ['records.read', 'members.read'],
          }),
      }),
    );
    renderApp('/o/exempel/companies');

    expect(await screen.findByText('Ängsbacka AB')).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).toBeNull();
  });
});
