import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const FOLDERS = '/api/o/exempel/mail/folders';

const card = {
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
    last_synced_at: null,
  },
};

function tree(selected: string[] = [], missing: string[] = []) {
  const folder = (id: string, name: string, parent: string | null, wellKnown: string | null) => ({
    id,
    name,
    parent_id: parent,
    well_known: wellKnown,
    locked: wellKnown !== null,
    selected: wellKnown !== null || selected.includes(id),
  });
  return {
    folders: [
      folder('inbox', 'Inkorgen', null, 'inbox'),
      folder('kunder', 'Kunder', 'inbox', null),
      folder('sponsorer', 'Sponsorer', null, null),
      folder('sentitems', 'Skickat', null, 'sentitems'),
    ],
    missing,
    max_extra: 1,
  };
}

function handlers(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    'GET /api/o/exempel/mail/account': () => Response.json(card),
    'GET /api/o/exempel/settings/sections/mail': () => Response.json({ backfill_days: 90 }),
    'GET /api/o/exempel/mail/exclusions': () => Response.json({ exclusions: [] }),
    [`GET ${FOLDERS}`]: () => Response.json(tree()),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('FoldersSection (#83)', () => {
  it('shows the tree with Inbox and Sent Items locked', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/settings/email');

    const inbox = await screen.findByRole('checkbox', { name: 'Inkorgen' });
    expect(inbox).toBeChecked();
    expect(inbox).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Skickat' })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Kunder' })).not.toBeChecked();
  });

  it('saves the chosen folders', async () => {
    const fetch = signedInMember(
      'production',
      handlers({ [`PUT ${FOLDERS}`]: () => Response.json(tree(['kunder'])) }),
    );
    renderApp('/o/exempel/settings/email');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Kunder' }));
    const section = screen
      .getByRole('heading', { name: 'Synka även dessa mappar' })
      .closest('section')!;
    fireEvent.click(within(section).getByRole('button', { name: 'Spara' }));
    expect(await screen.findByText('Mapparna har sparats.')).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url, init]) => url === FOLDERS && init?.method === 'PUT');
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ folder_ids: ['kunder'] });
  });

  it('refuses more folders than allowed', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/settings/email');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Kunder' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Sponsorer' }));
    expect(await screen.findByText('Du kan välja högst 1 mappar')).toBeInTheDocument();
    const section = screen
      .getByRole('heading', { name: 'Synka även dessa mappar' })
      .closest('section')!;
    await waitFor(() =>
      expect(within(section).getByRole('button', { name: 'Spara' })).toBeDisabled(),
    );
  });

  it('tells the user when a folder is gone', async () => {
    signedInMember(
      'production',
      handlers({ [`GET ${FOLDERS}`]: () => Response.json(tree([], ['Kunder'])) }),
    );
    renderApp('/o/exempel/settings/email');
    expect(
      await screen.findByText('Mappen Kunder finns inte längre och synkas inte'),
    ).toBeInTheDocument();
  });
});
