import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/lib/api';
import { startOrganization } from '@/org/useOrg';
import {
  mockApi,
  renderApp,
  signedInMember,
  TEST_ORG,
  testSession,
  unauthorized,
} from '@/test/renderApp';

afterEach(() => {
  vi.unstubAllGlobals();
});

type Membership = { id: string; name: string; slug: string; status: 'active' | 'deactivated' };

function member(memberships: Membership[], lastActive: string | null = null) {
  const orgs = Object.fromEntries(
    memberships.map((m) => [
      `GET /api/o/${m.slug}/context`,
      () =>
        Response.json({
          ...TEST_ORG,
          organization: { ...TEST_ORG.organization, id: m.id, name: m.name, slug: m.slug },
        }),
    ]),
  );
  return mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    'GET /api/me/organizations': () =>
      Response.json({
        organizations: memberships.map((m) => ({ ...m, role: 'member' })),
        last_active_organization_id: lastActive,
      }),
    ...orgs,
  });
}

describe('startOrganization', () => {
  const a = { id: 'a', name: 'Östra AB', slug: 'ostra', role: 'member', status: 'active' as const };
  const b = { id: 'b', name: 'Algamo', slug: 'algamo', role: 'member', status: 'active' as const };
  const z = { id: 'z', name: 'Zeta', slug: 'zeta', role: 'member', status: 'active' as const };
  const off = { ...b, id: 'off', slug: 'off', status: 'deactivated' as const };

  it('prefers the last active organization while that membership is active', () => {
    expect(startOrganization({ organizations: [a, b], last_active_organization_id: 'a' })).toBe(a);
    expect(startOrganization({ organizations: [a, off], last_active_organization_id: 'off' })).toBe(
      a,
    );
  });

  it('otherwise takes the first active one in Swedish order (Ö after Z)', () => {
    expect(startOrganization({ organizations: [a, z, b], last_active_organization_id: null })).toBe(
      b,
    );
    expect(startOrganization({ organizations: [a, z], last_active_organization_id: null })).toBe(z);
  });

  it('returns null without an active membership', () => {
    expect(startOrganization({ organizations: [off], last_active_organization_id: null })).toBe(
      null,
    );
  });
});

describe('App routes', () => {
  it('sends a user without memberships to /no-organization', async () => {
    member([]);

    const { router } = renderApp('/');

    expect(
      await screen.findByText(
        'Du är inte medlem i någon organisation ännu. Be en administratör om en inbjudningslänk.',
      ),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/no-organization');
  });

  it('sends a user with one membership to its follow-up page', async () => {
    member([{ id: 'o1', name: 'Exempel Förening', slug: 'exempel', status: 'active' }]);

    const { router } = renderApp('/');

    expect(await screen.findByRole('heading', { name: 'Följ upp idag' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/o/exempel/follow-ups');
    expect(screen.getByText('Exempel Förening')).toBeInTheDocument();
  });

  it('sends a user with several memberships to the last active one', async () => {
    member(
      [
        { id: 'o1', name: 'Algamo', slug: 'algamo', status: 'active' },
        { id: 'o2', name: 'Partnerföreningen', slug: 'partner', status: 'active' },
      ],
      'o2',
    );

    const { router } = renderApp('/');

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/partner/follow-ups'));
  });

  it('sends an anonymous user to /login with the page to return to', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
    });

    const { router } = renderApp('/o/exempel/companies?q=a');

    expect(
      await screen.findByRole('heading', { name: 'Logga in på Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(router.state.location.search).toBe('?return_to=%2Fo%2Fexempel%2Fcompanies%3Fq%3Da');
  });

  it('sends the user to /login when any request returns 401', async () => {
    let signedIn = true;
    signedInMember('production', {
      'GET /api/auth/session': () => (signedIn ? Response.json(testSession()) : unauthorized()),
      'GET /api/companies': unauthorized,
    });
    const { router, client } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    signedIn = false;
    await client
      .fetchQuery({ queryKey: ['companies'], queryFn: () => api('/companies') })
      .catch(() => undefined);

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('?return_to=%2Fo%2Fexempel%2Fcompanies');
  });

  it('shows "Sidan finns inte" for an organization the user is not a member of', async () => {
    signedInMember('production', {
      'GET /api/o/annan/context': () =>
        Response.json({ error: { code: 'not_found', request_id: 'r' } }, { status: 404 }),
    });

    renderApp('/o/annan/companies');

    expect(await screen.findByRole('heading', { name: 'Sidan finns inte' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Till startsidan' })).toHaveAttribute('href', '/');
  });

  it('explains a deactivated membership', async () => {
    signedInMember('production', {
      'GET /api/o/gammal/context': () =>
        Response.json(
          {
            error: {
              code: 'membership_deactivated',
              organization_name: 'Gamla Föreningen',
              request_id: 'r',
            },
          },
          { status: 403 },
        ),
    });

    renderApp('/o/gammal/companies');

    expect(
      await screen.findByRole('heading', {
        name: 'Ditt medlemskap i Gamla Föreningen är inaktiverat. Kontakta en administratör.',
      }),
    ).toBeInTheDocument();
  });

  it('shows two organizations independently in two tabs', async () => {
    member([
      { id: 'o1', name: 'Algamo', slug: 'algamo', status: 'active' },
      { id: 'o2', name: 'Partnerföreningen', slug: 'partner', status: 'active' },
    ]);

    const first = renderApp('/o/algamo/companies');
    const second = renderApp('/o/partner/deals');

    const tabOne = within(first.container);
    const tabTwo = within(second.container);
    expect(await tabOne.findByRole('heading', { name: 'Företag' })).toBeInTheDocument();
    expect(await tabTwo.findByRole('heading', { name: 'Affärer' })).toBeInTheDocument();
    expect(tabOne.getByText('Algamo')).toBeInTheDocument();
    expect(tabTwo.getByText('Partnerföreningen')).toBeInTheDocument();
    expect(tabOne.getByRole('link', { name: 'Affärer' })).toHaveAttribute(
      'href',
      '/o/algamo/deals',
    );
    expect(tabTwo.getByRole('link', { name: 'Företag' })).toHaveAttribute(
      'href',
      '/o/partner/companies',
    );
  });
});
