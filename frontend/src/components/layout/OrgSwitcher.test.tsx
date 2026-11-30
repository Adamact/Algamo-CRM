import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG, testSession } from '@/test/renderApp';

const ORGS = [
  { id: 'o1', name: 'Exempel Förening', slug: 'exempel', role: 'admin', status: 'active' },
  { id: 'o2', name: 'Älgamo Test AB', slug: 'algamo', role: 'member', status: 'active' },
  { id: 'o3', name: 'Partnerföreningen', slug: 'partner', role: 'read_only', status: 'active' },
  { id: 'o4', name: 'Gamla Klubben', slug: 'gamla', role: 'member', status: 'deactivated' },
];

function context(org: (typeof ORGS)[number]) {
  return () =>
    Response.json({
      ...TEST_ORG,
      organization: { ...TEST_ORG.organization, id: org.id, name: org.name, slug: org.slug },
    });
}

function member(organizations = ORGS, extra = {}) {
  return signedInMember('production', {
    'GET /api/me/organizations': () =>
      Response.json({ organizations, last_active_organization_id: 'o1' }),
    'GET /api/o/partner/context': context(ORGS[2]!),
    'GET /api/o/algamo/context': context(ORGS[1]!),
    ...extra,
  });
}

function trigger() {
  return screen.getByRole('button', { name: /Byt organisation/ });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('OrgSwitcher', () => {
  it('lists the active memberships in Swedish order with roles and the current one checked', async () => {
    member();
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(trigger());
    const menu = await screen.findByRole('menu');
    const orgItems = within(menu)
      .getAllByRole('menuitem')
      .filter((item) => item.getAttribute('href')?.endsWith('/companies'));

    expect(orgItems.map((item) => item.textContent)).toEqual([
      'Exempel FöreningAdministratör',
      'PartnerföreningenLäsare',
      'Älgamo Test ABMedlem',
    ]);
    expect(orgItems[0]).toHaveAttribute('aria-current', 'true');
    expect(within(menu).queryByText('Gamla Klubben')).not.toBeInTheDocument();
    expect(
      within(menu).getByRole('menuitem', { name: 'Organisationsinställningar' }),
    ).toBeInTheDocument();
    expect(
      within(menu).queryByRole('menuitem', { name: 'Skapa organisation' }),
    ).not.toBeInTheDocument();
  });

  it('switches to the same section in the other organization', async () => {
    member();
    const { router } = renderApp('/o/exempel/deals');
    await screen.findByRole('heading', { name: 'Affärer' });

    fireEvent.click(trigger());
    fireEvent.click(await screen.findByRole('menuitem', { name: /Partnerföreningen/ }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/partner/deals'));
    expect(
      await screen.findByRole('button', { name: /Byt organisation: Partnerföreningen/ }),
    ).toBeInTheDocument();
  });

  it('shows no list for a single organization but keeps the settings entry', async () => {
    member([ORGS[0]!]);
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(trigger());
    const menu = await screen.findByRole('menu');

    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual(['Organisationsinställningar']);
  });

  it('works with the keyboard', async () => {
    member();
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    trigger().focus();
    fireEvent.keyDown(trigger(), { key: 'ArrowDown' });
    const menu = await screen.findByRole('menu');
    const items = within(menu).getAllByRole('menuitem');
    await waitFor(() => expect(items[0]).toHaveFocus());

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(items[1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    expect(items[items.length - 1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'Home' });
    expect(items[0]).toHaveFocus();

    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger()).toHaveFocus();
  });

  it('offers "Skapa organisation" to platform admins', async () => {
    member(ORGS, {
      'GET /api/auth/session': () => Response.json({ ...testSession(), is_platform_admin: true }),
    });
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(trigger());

    expect(await screen.findByRole('menuitem', { name: 'Skapa organisation' })).toHaveAttribute(
      'href',
      '/admin/organizations',
    );
  });

  it('marks the organization with its accent colour and in the tab title', async () => {
    member(ORGS, {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          organization: { ...TEST_ORG.organization, accent_color: 'teal' },
        }),
    });
    const { container } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    const shell = container.querySelector<HTMLElement>('.shell');
    expect(shell?.style.getPropertyValue('--org-accent')).toBe('#0f766e');
    expect(document.title).toBe('Företag · Exempel Förening');
  });
});
