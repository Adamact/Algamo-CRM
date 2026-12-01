import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockApi, renderApp, testSession } from '@/test/renderApp';

const LIST = 'GET /api/admin/organizations';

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
      active_members: 3,
      created_at: '2026-11-20T10:00:00+00:00',
      archived: false,
    },
  ],
};

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AdminOrganizationsPage', () => {
  it('is a 404 page for everyone but the platform admin', async () => {
    mockApi({ 'GET /api/auth/session': adminSession(false) });
    renderApp('/admin/organizations');

    expect(await screen.findByText('Sidan hittades inte')).toBeInTheDocument();
  });

  it('lists organizations without record data', async () => {
    mockApi({ 'GET /api/auth/session': adminSession(), [LIST]: () => Response.json(ORGS) });
    renderApp('/admin/organizations');

    const row = (await screen.findByText('Exempel Förening')).closest('tr')!;
    expect(within(row).getByText('exempel')).toBeInTheDocument();
    expect(within(row).getByText('Förening')).toBeInTheDocument();
    expect(within(row).getByText('3')).toBeInTheDocument();
  });

  it('suggests the address from the name, creates the org and shows the owner link', async () => {
    const fetch = mockApi({
      'GET /api/auth/session': adminSession(),
      [LIST]: () => Response.json(ORGS),
      'GET /api/admin/organizations/slug-availability?name=%C3%96rebro+Exempel': () =>
        Response.json({ slug: 'orebro-exempel', available: true, reason: null }),
      'POST /api/admin/organizations': () =>
        Response.json(
          {
            organization: {
              id: 'o2',
              name: 'Örebro Exempel',
              slug: 'orebro-exempel',
              kind: 'company',
              default_locale: 'sv',
              template: 'sales_b2b',
            },
            owner_membership: false,
            invitation: {
              id: 'i1',
              email: 'agare@example.com',
              role: 'owner',
              expires_at: '2026-12-15T10:00:00+00:00',
              url: 'https://crm.example.com/invite/fiktiv',
            },
          },
          { status: 201 },
        ),
    });
    renderApp('/admin/organizations');
    await screen.findByText('Exempel Förening');

    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Örebro Exempel' } });
    await waitFor(() => expect(screen.getByLabelText('Adress')).toHaveValue('orebro-exempel'));
    fireEvent.change(screen.getByLabelText('Första ägarens e-postadress'), {
      target: { value: 'agare@example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Skapa organisation' }));

    expect(await screen.findByText('Örebro Exempel är skapad')).toBeInTheDocument();
    expect(screen.getByDisplayValue('https://crm.example.com/invite/fiktiv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Kopiera länk' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Öppna i e-post' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^mailto:agare@example\.com\?/),
    );
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(bodyOf(post[1] as RequestInit)).toEqual({
      name: 'Örebro Exempel',
      slug: 'orebro-exempel',
      kind: 'company',
      locale: 'sv',
      template: 'sales_b2b',
      owner_email: 'agare@example.com',
      admin_is_owner: false,
    });
  });

  it('says when the address is taken or reserved', async () => {
    mockApi({
      'GET /api/auth/session': adminSession(),
      [LIST]: () => Response.json(ORGS),
      'GET /api/admin/organizations/slug-availability?name=Exempel': () =>
        Response.json({ slug: 'exempel', available: false, reason: 'slug_taken' }),
      'GET /api/admin/organizations/slug-availability?slug=admin': () =>
        Response.json({ slug: 'admin', available: false, reason: 'slug_reserved' }),
    });
    renderApp('/admin/organizations');
    await screen.findByText('Exempel Förening');

    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Exempel' } });
    expect(await screen.findByText('Adressen är upptagen')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Adress'), { target: { value: 'admin' } });
    expect(await screen.findByText('Adressen är reserverad')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Skapa organisation' })).toBeDisabled();
  });

  it('offers the first organization on /no-organization to the platform admin', async () => {
    mockApi({
      'GET /api/auth/session': adminSession(),
      'GET /api/me/organizations': () =>
        Response.json({ organizations: [], last_active_organization_id: null }),
    });
    renderApp('/no-organization');

    expect(
      await screen.findByRole('link', { name: 'Skapa din första organisation' }),
    ).toHaveAttribute('href', '/admin/organizations');
  });
});
