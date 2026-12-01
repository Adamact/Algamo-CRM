import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const LIST = '/api/o/exempel/members?status=active';

function member(id: string, name: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    user_id: `u-${id}`,
    name,
    email: `${id}@example.com`,
    title: null,
    role: 'member',
    status: 'active',
    joined_at: '2026-01-10T09:00:00+00:00',
    last_seen_at: null,
    previous_role: null,
    owned_records: 0,
    is_self: false,
    ...overrides,
  };
}

const MEMBERS = [
  member('m1', 'Bertil Själv', { role: 'admin', is_self: true }),
  member('m2', 'Zoran Zec', { owned_records: 4 }),
  member('m3', 'Åsa Öberg', { role: 'owner' }),
];

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function rowOf(name: string) {
  return screen.getByText(name).closest('tr')!;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('MembersPage', () => {
  it('lists members with roles in the order the server sorts them', async () => {
    signedInMember('production', { [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }) });

    renderApp('/o/exempel/settings/members');

    await screen.findByText('Zoran Zec');
    const names = screen
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell')[0]!.textContent);
    expect(names).toEqual(['Bertil Själv', 'Zoran Zec', 'Åsa Öberg']);
    expect(within(rowOf('Åsa Öberg')).getByText('Ägare')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Medlemmar' })).toHaveAttribute('aria-current', 'page');
  });

  it('switches tabs and shows the empty state for deactivated members', async () => {
    signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
      'GET /api/o/exempel/members?status=deactivated': () => Response.json({ members: [] }),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Zoran Zec');

    fireEvent.click(screen.getByRole('tab', { name: 'Inaktiverade' }));

    expect(await screen.findByText('Inga inaktiverade medlemmar.')).toBeInTheDocument();
  });

  it('changes a role; an admin cannot grant Ägare; Läsare warns about owned records', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
      'PATCH /api/o/exempel/members/m2': () =>
        Response.json(member('m2', 'Zoran Zec', { role: 'read_only' })),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Zoran Zec');

    fireEvent.click(
      within(rowOf('Zoran Zec')).getByRole('button', { name: 'Åtgärder för Zoran Zec' }),
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Ändra roll' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('radio', { name: /Ägare/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('radio', { name: /Läsare/ }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Zoran Zec är ansvarig för 4 poster men kan inte redigera som Läsare. Överlämna ansvaret?',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) => url === '/api/o/exempel/members/m2' && init?.method === 'PATCH',
      );
      expect(bodyOf(call?.[1])).toEqual({ role: 'read_only' });
    });
  });

  it('makes a password reset link only for members the server allows', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () =>
        Response.json({
          members: [
            MEMBERS[0],
            member('m2', 'Zoran Zec', { can_reset_password: true }),
            member('m4', 'Pia Flera', { can_reset_password: false }),
          ],
        }),
      'POST /api/o/exempel/members/m2/reset-link': () =>
        Response.json({
          url: 'https://crm.example.com/reset-password/fiktiv',
          expires_in_minutes: 60,
        }),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Zoran Zec');

    fireEvent.click(
      within(rowOf('Pia Flera')).getByRole('button', { name: 'Åtgärder för Pia Flera' }),
    );
    expect(
      screen.queryByRole('menuitem', { name: 'Länk för nytt lösenord' }),
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(rowOf('Zoran Zec')).getByRole('button', { name: 'Åtgärder för Zoran Zec' }),
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Länk för nytt lösenord' }));

    const dialog = await screen.findByRole('dialog', {
      name: 'Länk för nytt lösenord till Zoran Zec',
    });
    expect(within(dialog).getByRole('textbox')).toHaveValue(
      'https://crm.example.com/reset-password/fiktiv',
    );
    expect(within(dialog).getByText(/gäller i 60 minuter/)).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Öppna i e-post' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^mailto:m2@example\.com\?subject=/),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/o/exempel/members/m2/reset-link',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('deactivates after confirming', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
      'POST /api/o/exempel/members/m2/deactivate': () => Response.json({ ok: true }),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Zoran Zec');

    fireEvent.click(
      within(rowOf('Zoran Zec')).getByRole('button', { name: 'Åtgärder för Zoran Zec' }),
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Inaktivera' }));
    const dialog = screen.getByRole('alertdialog');
    expect(dialog).toHaveTextContent(
      'Inaktivera Zoran Zec? Personen förlorar åtkomst direkt. Poster och historik finns kvar.',
    );
    expect(dialog).toHaveTextContent('Personen är ansvarig för 4 poster.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Inaktivera' }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => url === '/api/o/exempel/members/m2/deactivate'),
      ).toBe(true),
    );
  });

  it('shows the last-owner rule when leaving is refused', async () => {
    signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
      'POST /api/o/exempel/members/leave': () =>
        Response.json({ error: { code: 'last_owner' } }, { status: 409 }),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Bertil Själv');

    fireEvent.click(
      within(rowOf('Bertil Själv')).getByRole('button', { name: 'Åtgärder för Bertil Själv' }),
    );
    expect(screen.queryByRole('menuitem', { name: 'Ändra roll' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Lämna organisation' }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Lämna organisation' }),
    );

    expect(await screen.findByText('Organisationen måste ha minst en ägare.')).toBeInTheDocument();
  });

  it('gives members and readers the list without action menus', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
      [`GET ${LIST}`]: () =>
        Response.json({ members: MEMBERS.map((m) => ({ ...m, is_self: false })) }),
    });

    renderApp('/o/exempel/settings/members');

    await screen.findByText('Zoran Zec');
    expect(screen.queryByRole('button', { name: /Åtgärder för/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: /Titel för/ })).not.toBeInTheDocument();
  });
});
