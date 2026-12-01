import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const ACCOUNT = 'GET /api/o/exempel/mail/account';

function card(extra: Record<string, unknown> = {}) {
  return {
    state: 'connected',
    linked_here: true,
    link_id: 'link-1',
    needs_reauth: false,
    sync_enabled: true,
    sync_failing: false,
    account: {
      id: 'acc-1',
      provider: 'microsoft',
      email_address: 'konto@exempel.example',
      status: 'active',
      status_reason: null,
      last_synced_at: '2026-11-30T12:00:00Z',
    },
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SyncSection (#76)', () => {
  it('shows the last sync and asks for a sync now, once a minute', async () => {
    let calls = 0;
    signedInMember('production', {
      [ACCOUNT]: () => Response.json(card()),
      'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
      'POST /api/o/exempel/mail/account/sync': () => {
        calls += 1;
        return calls === 1
          ? Response.json({ queued: true })
          : Response.json(
              { error: { code: 'sync_rate_limited', request_id: 'r' } },
              { status: 429 },
            );
      },
    });
    renderApp('/o/exempel/settings/email');

    expect(await screen.findByText('Senast synkad: 2026-11-30 13:00')).toBeInTheDocument();
    expect(
      screen.getByText('Svar som dina Outlook-regler flyttar till andra mappar syns inte ännu.'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Synkningen har startats.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Du kan synka igen om en minut.')).toBeInTheDocument();
  });

  it('turns syncing off for this organization', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () => Response.json(card()),
      'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
      'PATCH /api/o/exempel/mail/links/link-1': () => Response.json(card({ sync_enabled: false })),
    });
    renderApp('/o/exempel/settings/email');

    const toggle = await screen.findByRole('checkbox', { name: 'Synka e-post i Exempel Förening' });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    const call = fetch.mock.calls.find(([url]) => url === '/api/o/exempel/mail/links/link-1');
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ sync_enabled: false });
  });

  it('tells the user when syncing keeps failing', async () => {
    signedInMember('production', {
      [ACCOUNT]: () => Response.json(card({ sync_failing: true })),
      'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
    });
    renderApp('/o/exempel/settings/email');

    expect(
      await screen.findByText('Synkningen misslyckades – vi försöker igen automatiskt.'),
    ).toBeInTheDocument();
  });

  it('lets admins set the history window', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () => Response.json(card()),
      'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
      'PATCH /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 30 }),
    });
    renderApp('/o/exempel/settings/email');

    const input = await screen.findByLabelText('Hämta historik (dagar)');
    expect(screen.getByText('Hämta historik för de senaste 90 dagarna')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    expect(await screen.findByText('Inställningen har sparats.')).toBeInTheDocument();
    const call = fetch.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/settings/sections/mail' && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ backfill_days: 30 });
  });

  it('hides the history window from members who cannot change settings', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'records.write'] }),
      [ACCOUNT]: () => Response.json(card()),
    });
    renderApp('/o/exempel/settings/email');

    expect(await screen.findByRole('button', { name: 'Synka nu' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Hämta historik (dagar)')).not.toBeInTheDocument();
  });
});
