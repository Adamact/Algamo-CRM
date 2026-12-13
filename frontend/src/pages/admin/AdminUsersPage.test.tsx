import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockApi, renderApp, testSession } from '@/test/renderApp';

function adminSession(isAdmin = true) {
  return () => Response.json({ ...testSession(), is_platform_admin: isAdmin });
}

const ORGS = {
  organizations: [
    {
      id: 'o1',
      name: 'Exempel Förening',
      slug: 'exempel',
      kind: 'association',
      default_locale: 'sv',
      active_members: 2,
      created_at: '2026-11-20T10:00:00+00:00',
      archived: false,
    },
  ],
};

function user(id: string, name: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    email: `${id}@example.com`,
    name,
    active: true,
    has_password: true,
    has_microsoft: false,
    has_google: false,
    last_login_at: null,
    created_at: '2026-11-20T10:00:00+00:00',
    memberships: [],
    ...overrides,
  };
}

const USERS = {
  users: [
    user('u1', 'Anna Berg'),
    user('u2', 'Bo Ek', {
      memberships: [
        {
          organization_id: 'o1',
          organization_name: 'Exempel Förening',
          organization_slug: 'exempel',
          role: 'admin',
          status: 'active',
        },
      ],
    }),
    user('u3', 'Cia Lind', { active: false, has_password: false }),
    user('u4', 'Dan Google', { has_password: false, has_google: true }),
  ],
};

const RESET = { url: 'https://crm.example.com/reset-password/fiktiv', expires_in_minutes: 60 };

const INVITATION = {
  invitation: {
    id: 'i1',
    email: 'ny@example.com',
    role: 'member',
    message: null,
    require_email_match: true,
    expires_at: '2026-12-15T10:00:00+00:00',
    created_at: '2026-12-01T10:00:00+00:00',
    created_by: null,
    state: 'pending',
  },
  url: 'https://crm.example.com/invite/fiktiv',
  organization: {
    id: 'o1',
    name: 'Exempel Förening',
    slug: 'exempel',
    time_zone: 'Europe/Stockholm',
  },
};

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

function rowOf(name: string) {
  return screen.getByText(name).closest('tr')!;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AdminUsersPage', () => {
  it('is a 404 page for everyone but the platform admin', async () => {
    mockApi({ 'GET /api/auth/session': adminSession(false) });
    renderApp('/admin/users');

    expect(await screen.findByText('Sidan hittades inte')).toBeInTheDocument();
    // The tab names the 404 too, not the page it hides.
    expect(document.title).toBe('Sidan hittades inte · Älgamo CRM');
  });

  it('lists every user with organizations, roles and sign-in, and filters them', async () => {
    mockApi({
      'GET /api/auth/session': adminSession(),
      'GET /api/admin/users': () => Response.json(USERS),
    });
    renderApp('/admin/users');

    await screen.findByText('Bo Ek');
    expect(
      within(rowOf('Bo Ek')).getByText('Exempel Förening · Administratör'),
    ).toBeInTheDocument();
    expect(within(rowOf('Cia Lind')).getByText('Inaktiverat')).toBeInTheDocument();
    expect(within(rowOf('Cia Lind')).getByText('Inte ännu')).toBeInTheDocument();
    // A Google-only user (#124) is not shown as Microsoft.
    expect(within(rowOf('Dan Google')).getByText('Google')).toBeInTheDocument();
    expect(within(rowOf('Dan Google')).queryByText(/Microsoft/)).not.toBeInTheDocument();
    expect(screen.getByText('Anna Berg (du)')).toBeInTheDocument();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'förening' } });

    expect(screen.queryByText('Cia Lind')).not.toBeInTheDocument();
    expect(screen.getByText('Bo Ek')).toBeInTheDocument();
  });

  it('creates a new user as an invitation into a chosen organization and role', async () => {
    const fetch = mockApi({
      'GET /api/auth/session': adminSession(),
      'GET /api/admin/users': () => Response.json(USERS),
      'GET /api/admin/organizations': () => Response.json(ORGS),
      'POST /api/admin/organizations/o1/invitations': () =>
        Response.json(INVITATION, { status: 201 }),
    });
    renderApp('/admin/users');
    await screen.findByText('Bo Ek');

    fireEvent.click(screen.getByRole('button', { name: 'Ny användare' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny användare' });
    fireEvent.change(within(dialog).getByLabelText('E-postadress'), {
      target: { value: 'ny@example.com' },
    });
    await within(dialog).findByRole('option', { name: 'Exempel Förening' });
    fireEvent.change(within(dialog).getByLabelText('Organisation'), { target: { value: 'o1' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa inbjudningslänk' }));

    expect(await within(dialog).findByDisplayValue(INVITATION.url)).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url]) =>
      String(url).endsWith('/admin/organizations/o1/invitations'),
    );
    expect(bodyOf(call?.[1])).toMatchObject({ email: 'ny@example.com', role: 'member' });
  });

  it('adds an existing user to an organization from their row', async () => {
    mockApi({
      'GET /api/auth/session': adminSession(),
      'GET /api/admin/users': () => Response.json(USERS),
      'GET /api/admin/organizations': () => Response.json(ORGS),
    });
    renderApp('/admin/users');
    await screen.findByText('Bo Ek');

    fireEvent.click(screen.getByRole('button', { name: 'Åtgärder för Bo Ek' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Lägg till i organisation' }));

    const dialog = screen.getByRole('dialog', { name: 'Lägg till Bo Ek i en organisation' });
    expect(within(dialog).getByLabelText('E-postadress')).toHaveValue('u2@example.com');
  });

  it('makes a reset link and deactivates after confirming, but never yourself', async () => {
    const fetch = mockApi({
      'GET /api/auth/session': adminSession(),
      'GET /api/admin/users': () => Response.json(USERS),
      'POST /api/admin/users/u2/reset-link': () => Response.json(RESET),
      'POST /api/admin/users/u2/deactivate': () => Response.json({ ok: true }),
    });
    renderApp('/admin/users');
    await screen.findByText('Bo Ek');

    fireEvent.click(screen.getByRole('button', { name: 'Åtgärder för Anna Berg' }));
    expect(screen.queryByRole('menuitem', { name: 'Inaktivera konto' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Åtgärder för Bo Ek' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Länk för nytt lösenord' }));
    const reset = await screen.findByRole('dialog', { name: 'Länk för nytt lösenord till Bo Ek' });
    expect(within(reset).getByRole('textbox')).toHaveValue(RESET.url);
    fireEvent.click(within(reset).getByRole('button', { name: 'Stäng' }));

    fireEvent.click(screen.getByRole('button', { name: 'Åtgärder för Bo Ek' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Inaktivera konto' }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Inaktivera konto' }),
    );

    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        '/api/admin/users/u2/deactivate',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
  });
});
