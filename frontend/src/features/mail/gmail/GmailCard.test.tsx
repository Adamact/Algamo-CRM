import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const GMAIL = '/api/o/exempel/mail/google';
type Json = Record<string, unknown>;

const NOT_CONNECTED = {
  available: true,
  state: 'not_connected',
  linked_here: false,
  link_id: null,
  sync_enabled: false,
  needs_reauth: false,
  account: null,
  sync: null,
};

function connected(extra: Json = {}, account: Json = {}, sync: Json | null = {}) {
  return {
    ...NOT_CONNECTED,
    state: 'connected',
    linked_here: true,
    link_id: 'link-7',
    sync_enabled: true,
    account: {
      id: 'acc-7',
      provider: 'google',
      email_address: 'saga.lind@example.com',
      status: 'active',
      status_reason: null,
      last_synced_at: '2026-12-01T09:30:00Z',
      ...account,
    },
    sync:
      sync === null
        ? null
        : {
            status: 'ok',
            failing: false,
            failure_count: 0,
            retry_after: null,
            last_error: null,
            last_full_sync_at: '2026-12-01T09:00:00Z',
            ...sync,
          },
    ...extra,
  };
}

function fail(code: string, status: number) {
  return () => Response.json({ error: { code, request_id: 'r' } }, { status });
}

async function gmailCard() {
  const title = await screen.findByRole('heading', { name: 'Gmail' });
  return title.closest('section') as HTMLElement;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('GmailCard (#125)', () => {
  it('offers Anslut Gmail with the read-only promise and goes to Google', async () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    signedInMember('production', { [`GET ${GMAIL}`]: () => Response.json(NOT_CONNECTED) });
    renderApp('/o/exempel/settings/email');

    const card = await gmailCard();
    expect(
      within(card).getByText(
        'Älgamo CRM läser bara avsändare, mottagare, ämne och datum. Vi kan aldrig skicka mejl eller läsa innehållet.',
      ),
    ).toBeInTheDocument();
    expect(within(card).getByText(/markeras inte automatiskt som/)).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut Gmail' }));
    expect(assign).toHaveBeenCalledWith('/api/o/exempel/mail/google/connect');
  });

  it('is hidden when the server does not offer Gmail', async () => {
    const fetch = signedInMember('production', {
      [`GET ${GMAIL}`]: () => Response.json({ ...NOT_CONNECTED, available: false }),
    });
    renderApp('/o/exempel/settings/email');

    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === GMAIL)).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole('heading', { name: 'Gmail' })).not.toBeInTheDocument();
  });

  it('says why a connection was refused after the redirect back', async () => {
    signedInMember('production', { [`GET ${GMAIL}`]: () => Response.json(NOT_CONNECTED) });
    renderApp('/o/exempel/settings/email?gmail_error=gmail_forbidden_scope');

    const card = await gmailCard();
    expect(within(card).getByRole('alert')).toHaveTextContent(
      'Kontot har behörigheter som Älgamo CRM inte får använda.',
    );
  });

  it('shows the connected mailbox, its last sync and the failing sync with the next try', async () => {
    signedInMember('production', {
      [`GET ${GMAIL}`]: () =>
        Response.json(
          connected(
            {},
            {},
            { failing: true, retry_after: '2026-12-01T10:30:00Z', status: 'failed' },
          ),
        ),
    });
    renderApp('/o/exempel/settings/email?gmail=connected');

    const card = await gmailCard();
    expect(within(card).getByText('saga.lind@example.com')).toBeInTheDocument();
    expect(await screen.findByText('Gmail är anslutet: saga.lind@example.com')).toBeInTheDocument();
    expect(within(card).getByText(/^Synkningen misslyckades – försöker igen /)).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Synka nu' })).toBeInTheDocument();
  });

  it('asks for Återanslut when the grant expired, also in the banner', async () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    signedInMember('production', {
      [`GET ${GMAIL}`]: () =>
        Response.json(
          connected(
            { state: 'needs_reauth', needs_reauth: true },
            { status: 'needs_reauth', status_reason: 'invalid_grant' },
            { status: 'auth_failed' },
          ),
        ),
    });
    renderApp('/o/exempel/settings/email');

    const card = await gmailCard();
    expect(within(card).getByText('Anslutningen har gått ut')).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: 'Synka nu' })).not.toBeInTheDocument();
    expect(await screen.findAllByText('Gmail-anslutningen har gått ut')).toHaveLength(2);
    fireEvent.click(within(card).getByRole('button', { name: 'Återanslut' }));
    expect(assign).toHaveBeenCalledWith('/api/o/exempel/mail/google/connect');
  });

  it('syncs now at most once a minute and disconnects after confirmation', async () => {
    let calls = 0;
    let current: Json = connected();
    signedInMember('production', {
      [`GET ${GMAIL}`]: () => Response.json(current),
      [`POST ${GMAIL}/sync`]: () => {
        calls += 1;
        return calls === 1 ? Response.json({ queued: true }) : fail('sync_rate_limited', 429)();
      },
      [`POST ${GMAIL}/disconnect`]: () => {
        current = NOT_CONNECTED;
        return Response.json(NOT_CONNECTED);
      },
    });
    renderApp('/o/exempel/settings/email');

    const card = await gmailCard();
    fireEvent.click(await within(card).findByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Synkningen har startat')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Du kan synka en gång i minuten.')).toBeInTheDocument();

    fireEvent.click(within(card).getByRole('button', { name: 'Koppla från Gmail' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Koppla från Gmail?' });
    expect(within(dialog).getByText(/behörigheten hos Google tas bort/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Koppla från Gmail' }));
    await waitFor(() =>
      expect(within(card).getByRole('button', { name: 'Anslut Gmail' })).toBeInTheDocument(),
    );
  });
});
