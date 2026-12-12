import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ApiKey } from '@/api/apiKeys';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const KEY: ApiKey = {
  id: 'k1',
  name: 'Hemsidan',
  prefix: 'Ab3dE5gH',
  scopes: ['read'],
  state: 'active',
  expires_at: null,
  last_used_at: '2026-11-30T09:15:00+00:00',
  revoked_at: null,
  created_at: '2026-11-01T08:00:00+00:00',
  created_by: { id: 'u2', name: 'Åsa Öberg', active: false, can_manage_keys: false },
};

// Built at runtime so no key-shaped literal sits in the repository.
const NEW_KEY = ['algcrm', 'Zz9Yy8Xx', 'q'.repeat(43)].join('_');

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ApiKeysPage', () => {
  it('shows the empty state', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/settings/api-keys': () =>
        Response.json({ api_keys: [], review_departed: false }),
    });
    renderApp('/o/exempel/settings/api');

    expect(await screen.findByText('Inga API-nycklar')).toBeInTheDocument();
    expect(screen.queryByText(/Granska nycklar/)).not.toBeInTheDocument();
  });

  it('lists keys with prefix, last use and a creator who has left', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/settings/api-keys': () =>
        Response.json({ api_keys: [KEY], review_departed: true }),
    });
    renderApp('/o/exempel/settings/api');

    const row = (await screen.findByText('Ab3dE5gH')).closest('tr') as HTMLElement;
    expect(within(row).getByText('Hemsidan')).toBeInTheDocument();
    expect(within(row).getByText('Endast läsa')).toBeInTheDocument();
    expect(within(row).getByText('Åsa Öberg (har lämnat)')).toBeInTheDocument();
    expect(within(row).getByText('2026-11-30 10:15')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Granska nycklar skapade av personer som har lämnat eller inte längre är administratörer',
      ),
    ).toBeInTheDocument();
  });

  it('creates a key and shows it once', async () => {
    const post = vi.fn(() =>
      Response.json({ api_key: { ...KEY, id: 'k2', name: 'Rapporter' }, key: NEW_KEY }),
    );
    signedInMember('production', {
      'GET /api/o/exempel/settings/api-keys': () =>
        Response.json({ api_keys: [], review_departed: false }),
      'POST /api/o/exempel/settings/api-keys': post,
    });
    renderApp('/o/exempel/settings/api');

    fireEvent.change(await screen.findByLabelText('Namn'), { target: { value: 'Rapporter' } });
    fireEvent.change(screen.getByLabelText('Behörighet'), { target: { value: 'read_write' } });
    expect(screen.getByText(/Ändringarna syns i historiken/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Giltig till'), { target: { value: '2027-06-30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Skapa API-nyckel' }));

    expect(await screen.findByDisplayValue(NEW_KEY)).toBeInTheDocument();
    expect(screen.getByText('Kopiera nyckeln nu. Den visas bara den här gången.')).toBeVisible();
    const [init] = post.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      name: 'Rapporter',
      access: 'read_write',
      valid_until: '2027-06-30',
    });

    fireEvent.click(screen.getByRole('button', { name: 'Klar' }));
    await waitFor(() => expect(screen.queryByDisplayValue(NEW_KEY)).not.toBeInTheDocument());
  });

  it('revokes a key after confirming', async () => {
    const revoke = vi.fn(() => Response.json({ api_key: { ...KEY, state: 'revoked' } }));
    signedInMember('production', {
      'GET /api/o/exempel/settings/api-keys': () =>
        Response.json({ api_keys: [KEY], review_departed: false }),
      'POST /api/o/exempel/settings/api-keys/k1/revoke': revoke,
    });
    renderApp('/o/exempel/settings/api');

    fireEvent.click(await screen.findByRole('button', { name: 'Återkalla Hemsidan' }));
    expect(screen.getByText(/Program som använder nyckeln slutar fungera direkt/)).toBeVisible();
    expect(revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Återkalla' }));

    await waitFor(() => expect(revoke).toHaveBeenCalled());
    expect(await screen.findByText('Nyckeln är återkallad.')).toBeInTheDocument();
  });

  it('is not in the navigation without api_keys.manage', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'api_keys.manage'),
        }),
    });
    renderApp('/o/exempel/settings/general');

    expect(await screen.findByRole('link', { name: 'Medlemmar' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'API' })).not.toBeInTheDocument();
  });
});
