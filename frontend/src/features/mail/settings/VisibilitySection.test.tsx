import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const CARD = {
  state: 'connected',
  linked_here: true,
  link_id: 'l1',
  needs_reauth: false,
  sync_enabled: true,
  sync_failing: false,
  share_level: 'subject',
  account: {
    id: 'a1',
    provider: 'microsoft',
    email_address: 'anna.berg@example.com',
    status: 'active',
    status_reason: null,
    last_synced_at: null,
  },
};
const SETTINGS = {
  backfill_days: 90,
  count_direct_outlook_sends: true,
  default_email_share_level: 'subject',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('VisibilitySection (#80)', () => {
  it('shows the member’s level, saves a new one and lets an admin set the default', async () => {
    const saved: unknown[] = [];
    const defaults: unknown[] = [];
    signedInMember('production', {
      'GET /api/o/exempel/mail/account': () => Response.json(CARD),
      'GET /api/o/exempel/settings/sections/mail': () => Response.json(SETTINGS),
      'PATCH /api/o/exempel/settings/sections/mail': (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        defaults.push(body);
        return Response.json({ ...SETTINGS, ...body });
      },
      'PUT /api/o/exempel/mail/visibility': (init) => {
        const body = JSON.parse(String(init?.body)) as { share_level: string };
        saved.push(body);
        return Response.json({ ...CARD, share_level: body.share_level });
      },
    });
    renderApp('/o/exempel/settings/email');

    const section = await screen.findByRole('region', {
      name: 'Vem i Exempel Förening ser dina e-postmeddelanden?',
    });
    expect(within(section).getByRole('radio', { name: 'Även ämnesraden' })).toBeChecked();
    expect(
      within(section).getByText(
        'Du ser alltid allt i dina egna meddelanden. Ändringen gäller även redan synkade meddelanden.',
      ),
    ).toBeInTheDocument();

    fireEvent.click(within(section).getByRole('radio', { name: 'Hela meddelandet' }));
    await waitFor(() => expect(saved).toEqual([{ share_level: 'full' }]));
    expect(await screen.findByText('Synligheten är sparad')).toBeInTheDocument();
    expect(within(section).getByRole('radio', { name: 'Hela meddelandet' })).toBeChecked();

    const select = await within(section).findByLabelText('Standard för nya anslutningar');
    fireEvent.change(select, { target: { value: 'metadata' } });
    await waitFor(() => expect(defaults).toEqual([{ default_email_share_level: 'metadata' }]));
  });
});
