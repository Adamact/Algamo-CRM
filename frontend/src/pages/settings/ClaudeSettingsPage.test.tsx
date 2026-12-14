import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ClaudeGrant, ClaudeOverview } from '@/api/claudeConnector';
import { renderApp, signedInMember } from '@/test/renderApp';

const PATH = '/api/o/exempel/claude-connector';
const URL = 'https://crm.example.test/api/mcp';

const OWN: ClaudeGrant = {
  id: 'g1',
  user: { id: 'u1', name: 'Anna Berg' },
  client_name: 'Claude',
  scopes: ['crm.read'],
  created_at: '2026-12-14T08:00:00+00:00',
  last_used_at: null,
};
const OTHER: ClaudeGrant = {
  ...OWN,
  id: 'g2',
  user: { id: 'u2', name: 'Åsa Öberg' },
  last_used_at: '2026-12-14T09:15:00+00:00',
};

function overview(patch: Partial<ClaudeOverview> = {}): ClaudeOverview {
  return {
    enabled: false,
    write_enabled: false,
    url: URL,
    can_manage: true,
    grants: [],
    ...patch,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ClaudeSettingsPage (#391)', () => {
  it('lets an admin switch Claude on and then shows the address and the steps', async () => {
    const put = vi.fn(() => Response.json({ ...overview({ enabled: true }), revoked: 0 }));
    signedInMember('production', {
      [`GET ${PATH}`]: () => Response.json(overview()),
      [`PUT ${PATH}`]: put,
    });
    renderApp('/o/exempel/settings/claude');

    const toggle = await screen.findByRole('switch', { name: 'Tillåt Claude i organisationen' });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/behandlas av Anthropic/)).toBeInTheDocument();
    expect(screen.queryByDisplayValue(URL)).not.toBeInTheDocument();

    expect(screen.queryByRole('switch', { name: /ändringar/ })).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(await screen.findByText('Claude är påslaget.')).toBeInTheDocument();
    const [init] = put.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ enabled: true });
    expect(screen.getByRole('switch', { name: 'Tillåt Claude i organisationen' })).toBeChecked();
    expect(screen.getByLabelText('Adress till connectorn')).toHaveValue(URL);
    expect(screen.getByText(/Inställningar → Connectors/)).toBeInTheDocument();
  });

  it('asks before switching off when members are connected', async () => {
    const put = vi.fn(() => Response.json({ ...overview(), revoked: 2 }));
    signedInMember('production', {
      [`GET ${PATH}`]: () => Response.json(overview({ enabled: true, grants: [OWN, OTHER] })),
      [`PUT ${PATH}`]: put,
    });
    renderApp('/o/exempel/settings/claude');

    const row = (await screen.findByText('Åsa Öberg')).closest('tr') as HTMLElement;
    expect(within(row).getByText('2026-12-14 10:15')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('switch', { name: 'Tillåt Claude i organisationen' }));
    expect(put).not.toHaveBeenCalled();
    expect(screen.getByText('2 anslutningar kopplas från direkt.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Stäng av' }));

    expect(await screen.findByText('Claude är avstängt.')).toBeInTheDocument();
    const [init] = put.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ enabled: false });
    expect(screen.getByRole('switch')).not.toBeChecked();
  });

  it('lets an admin allow changes through Claude and shows what each connection may do', async () => {
    const put = vi.fn(() =>
      Response.json({ ...overview({ enabled: true, write_enabled: true }), revoked: 0 }),
    );
    const writer: ClaudeGrant = { ...OTHER, scopes: ['crm.read', 'crm.write'] };
    signedInMember('production', {
      [`GET ${PATH}`]: () => Response.json(overview({ enabled: true, grants: [OWN, writer] })),
      [`PUT ${PATH}`]: put,
    });
    renderApp('/o/exempel/settings/claude');

    const own = (await screen.findByText('Aldrig')).closest('tr') as HTMLElement;
    expect(within(own).getByText('Läsa')).toBeInTheDocument();
    const other = screen.getByText('Åsa Öberg').closest('tr') as HTMLElement;
    expect(within(other).getByText('Läsa och ändra')).toBeInTheDocument();

    const write = screen.getByRole('switch', { name: 'Tillåt ändringar via Claude' });
    expect(write).not.toBeChecked();
    fireEvent.click(write);
    expect(await screen.findByText('Ändringar via Claude är tillåtna.')).toBeInTheDocument();
    const [init] = put.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ write_enabled: true });
    expect(screen.getByRole('switch', { name: 'Tillåt ändringar via Claude' })).toBeChecked();
  });

  it('shows a member their own connections and that an admin switches Claude on', async () => {
    signedInMember('production', {
      [`GET ${PATH}`]: () => Response.json(overview({ can_manage: false })),
    });
    renderApp('/o/exempel/settings/claude');

    expect(
      await screen.findByText(/Claude är inte påslaget i den här organisationen/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Dina anslutningar' })).toBeInTheDocument();
    expect(screen.getByText('Inga anslutningar ännu.')).toBeInTheDocument();
  });

  it('disconnects a connection after confirming', async () => {
    const revoke = vi.fn(() => Response.json(overview({ enabled: true, can_manage: false })));
    signedInMember('production', {
      [`GET ${PATH}`]: () =>
        Response.json(overview({ enabled: true, can_manage: false, grants: [OWN] })),
      [`POST ${PATH}/grants/g1/revoke`]: revoke,
    });
    renderApp('/o/exempel/settings/claude');

    const row = (await screen.findByText('Aldrig')).closest('tr') as HTMLElement;
    fireEvent.click(within(row).getByRole('button', { name: 'Koppla från' }));
    expect(
      within(row).getByText('Du måste ansluta igen för att använda Claude.'),
    ).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Koppla från' }));

    expect(await screen.findByText('Frånkopplad.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Inga anslutningar ännu.')).toBeInTheDocument());
    expect(revoke).toHaveBeenCalledTimes(1);
  });
});
