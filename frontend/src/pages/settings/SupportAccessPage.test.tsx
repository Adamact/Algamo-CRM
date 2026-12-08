import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { actorName } from '@/components/timeline/TimelineItem';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/support-access';
const ADMIN = { id: 'pa1', name: 'Adam Support' };

const GRANT = {
  id: 'g1',
  granted_to: ADMIN,
  granted_by: { id: 'u1', name: 'Ägaren Exempel' },
  level: 'read_only',
  reason: 'Importen ser konstig ut',
  starts_at: '2026-12-08T09:00:00Z',
  expires_at: '2026-12-08T11:00:00Z',
  revoked_at: null,
  revoked_by: null,
  session_started_at: null,
  status: 'active',
};

const OWNER = {
  ...TEST_ORG,
  membership: { role: 'owner', title: null },
  permissions: [...TEST_ORG.permissions, 'support.grant'],
};

function page(grants: unknown[], canGrant = true) {
  return () =>
    Response.json({
      grants,
      platform_admins: [ADMIN],
      durations: [1, 2, 8, 24],
      default_hours: 2,
      can_grant: canGrant,
    });
}

function bodyOf(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SupportAccessPage', () => {
  it('lets an owner grant access with a level, a duration and a reason', async () => {
    const create = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ grant: GRANT }, { status: 201 }),
    );
    signedInMember('production', {
      'GET /api/o/exempel/context': () => Response.json(OWNER),
      [`GET ${BASE}`]: page([]),
      [`POST ${BASE}`]: create,
    });
    renderApp('/o/exempel/settings/support');

    const form = await screen.findByRole('form', { name: 'Ge supportåtkomst' });
    expect(screen.getByText('Ingen supportåtkomst har getts än.')).toBeInTheDocument();
    fireEvent.click(within(form).getByLabelText('Läsa och ändra'));
    fireEvent.change(within(form).getByLabelText('Varaktighet'), { target: { value: '8' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Ge supportåtkomst' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent('Skriv en anledning.');
    expect(create).not.toHaveBeenCalled();

    fireEvent.change(within(form).getByLabelText('Anledning'), {
      target: { value: 'Importen ser konstig ut' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Ge supportåtkomst' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(bodyOf(create.mock.calls[0]?.[0])).toEqual({
      granted_to_user_id: 'pa1',
      level: 'read_write',
      hours: 8,
      reason: 'Importen ser konstig ut',
    });
  });

  it('lists grants and revokes an active one', async () => {
    const revoke = vi.fn(() => Response.json({ grant: { ...GRANT, status: 'revoked' } }));
    signedInMember('production', {
      'GET /api/o/exempel/context': () => Response.json(OWNER),
      [`GET ${BASE}`]: page([
        GRANT,
        { ...GRANT, id: 'g0', status: 'expired', session_started_at: '2026-12-01T09:05:00Z' },
      ]),
      [`POST ${BASE}/g1/revoke`]: revoke,
    });
    renderApp('/o/exempel/settings/support');

    const table = await screen.findByRole('table');
    expect(within(table).getByText('Aktiv')).toBeInTheDocument();
    expect(within(table).getByText('Utgången')).toBeInTheDocument();
    expect(within(table).getAllByText('Endast läsa')).toHaveLength(2);
    const buttons = within(table).getAllByRole('button', { name: /Återkalla/ });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]!);

    await waitFor(() => expect(revoke).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('Supportåtkomsten återkallades.')).toBeInTheDocument();
  });

  it('shows admins the list without the form', async () => {
    signedInMember('production', { [`GET ${BASE}`]: page([GRANT], false) });
    renderApp('/o/exempel/settings/support');

    expect(
      await screen.findByText('Bara ägare kan ge och återkalla supportåtkomst.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Återkalla/ })).not.toBeInTheDocument();
  });
});

describe('support sessions', () => {
  it('shows the red banner and lists the organization under Supportåtkomst', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['members.read', 'records.read'],
          support: { level: 'read_only', expires_at: '2026-12-08T13:30:00Z' },
        }),
      'GET /api/me/organizations': () =>
        Response.json({
          organizations: [],
          last_active_organization_id: null,
          support: [
            {
              id: 'o1',
              name: 'Exempel Förening',
              slug: 'exempel',
              level: 'read_only',
              expires_at: '2026-12-08T13:30:00Z',
            },
          ],
        }),
    });
    renderApp('/o/exempel/companies');

    expect(
      await screen.findByText('Supportåtkomst – går ut 2026-12-08 14:30 (Endast läsa)'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Byt organisation/ }));
    const group = await screen.findByRole('group', { name: 'Supportåtkomst' });
    expect(within(group).getByRole('menuitem', { name: /Exempel Förening/ })).toHaveAttribute(
      'aria-current',
      'true',
    );
  });

  it('names the support actor "{namn} (support)" in history', () => {
    expect(
      actorName({
        type: 'support',
        user_id: 'pa1',
        name: 'Adam Support',
        inactive: true,
        unknown: false,
      }),
    ).toBe('Adam Support (support)');
  });
});
