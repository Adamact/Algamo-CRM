import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

import type { Meeting } from './api';

const ACCOUNT = {
  id: 'a1',
  provider: 'microsoft',
  email_address: 'anna.berg@example.com',
  status: 'active',
  status_reason: null,
  last_synced_at: null,
};
const CARD = {
  state: 'connected',
  linked_here: true,
  link_id: 'l1',
  needs_reauth: false,
  sync_enabled: true,
  sync_failing: false,
  share_level: 'subject',
  account: ACCOUNT,
  calendar: {
    consented: false,
    enabled: false,
    share: 'subject',
    status: null,
    last_synced_at: null,
  },
};
const ENABLED = {
  ...CARD,
  calendar: {
    consented: true,
    enabled: true,
    share: 'subject',
    status: 'synced',
    last_synced_at: '2026-12-01T09:00:00Z',
  },
};
const SETTINGS = { backfill_days: 90, count_direct_outlook_sends: true };

const PERSON_META = {
  entity_type: 'person',
  singular_key: 'entities.person.singular',
  definite_key: 'entities.person.definite',
  href_template: '/o/{org_slug}/people/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('person', 'first_name', 'text', { editor: 'text' })],
};
const PERSON = {
  id: 'p1',
  display_name: 'Åsa Öberg',
  first_name: 'Åsa',
  last_name: 'Öberg',
  company: null,
  company_id: null,
  owner: null,
  owner_user_id: null,
  emails: [],
  tags: [],
  legal_basis: 'legitimate_interest',
  data_source: 'manual',
  collected_at: '2026-11-01T10:00:00Z',
  do_not_contact: false,
  created_at: '2026-11-01T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  deleted_at: null,
};
const MEETING: Meeting = {
  id: 'm1',
  subject: 'Genomgång av offert',
  starts_at: '2027-01-12T13:00:00Z',
  ends_at: '2027-01-12T14:00:00Z',
  is_all_day: false,
  is_cancelled: false,
  is_online_meeting: true,
  recurring: false,
  members: [{ id: 'u1', name: 'Anna Berg' }],
};

function settingsPage(card: unknown, extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/mail/account': () => Response.json(card),
    'GET /api/o/exempel/settings/sections/mail': () => Response.json(SETTINGS),
    ...extra,
  });
}

function personPage(meetings: Meeting[], timeline: unknown[] = []) {
  return signedInMember('production', {
    'GET /api/o/exempel/people/p1': () => Response.json({ person: PERSON }),
    'GET /api/o/exempel/meta/person': () => Response.json(PERSON_META),
    'GET /api/o/exempel/timeline/person/p1': () =>
      Response.json({ items: timeline, next_cursor: null, users: {} }),
    'GET /api/o/exempel/records/deal': () =>
      Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    'GET /api/o/exempel/records/person/p1/meetings': () => Response.json({ meetings }),
  });
}

async function calendarSection() {
  return screen.findByRole('region', { name: 'Kalender' });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('CalendarSection (#127)', () => {
  it('offers "Anslut kalender" with a connected mailbox and says what is read', async () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    settingsPage(CARD);
    renderApp('/o/exempel/settings/email');
    const section = await calendarSection();
    expect(within(section).getByText(/aldrig innehåll eller bilagor/)).toBeInTheDocument();
    fireEvent.click(within(section).getByRole('button', { name: 'Anslut kalender' }));
    expect(assign).toHaveBeenCalledWith('/api/o/exempel/mail/microsoft/connect?calendar=1');
  });

  it('asks for Outlook first without a mailbox', async () => {
    settingsPage({ ...CARD, state: 'not_connected', linked_here: false, account: null });
    renderApp('/o/exempel/settings/email');
    const section = await calendarSection();
    expect(
      within(section).getByText('Anslut Outlook först för att kunna ansluta kalendern.'),
    ).toBeInTheDocument();
    expect(within(section).queryByRole('button', { name: 'Anslut kalender' })).toBeNull();
  });

  it('explains a missing grant and an admin consent', async () => {
    settingsPage({ ...ENABLED, calendar: { ...ENABLED.calendar, status: 'needs_consent' } });
    renderApp('/o/exempel/settings/email?calendar_error=scope_missing');
    const section = await calendarSection();
    expect(within(section).getByText(/Microsoft gav inte åtkomst till kalendern/)).toBeVisible();
    expect(within(section).getByText(/administratör behöver godkänna/)).toBeVisible();
  });

  it('saves what the organization sees', async () => {
    const saved: unknown[] = [];
    settingsPage(ENABLED, {
      'PUT /api/o/exempel/calendar/share': (init) => {
        const body = JSON.parse(String(init?.body)) as { share: string };
        saved.push(body);
        return Response.json({ ...ENABLED, calendar: { ...ENABLED.calendar, share: body.share } });
      },
    });
    renderApp('/o/exempel/settings/email');
    const section = await calendarSection();
    expect(within(section).getByRole('radio', { name: 'Tid, deltagare och ämne' })).toBeChecked();
    fireEvent.click(within(section).getByRole('radio', { name: 'Visa bara tid och deltagare' }));
    await waitFor(() => expect(saved).toEqual([{ share: 'time_only' }]));
    expect(
      within(section).getByRole('radio', { name: 'Visa bara tid och deltagare' }),
    ).toBeChecked();
  });

  it('disconnects and removes the meetings when asked', async () => {
    const sent: unknown[] = [];
    settingsPage(ENABLED, {
      'POST /api/o/exempel/calendar/disconnect': (init) => {
        sent.push(JSON.parse(String(init?.body)));
        return Response.json({ ...CARD, removed: 3 });
      },
    });
    renderApp('/o/exempel/settings/email');
    const section = await calendarSection();
    fireEvent.click(within(section).getByRole('button', { name: 'Koppla från kalender' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Koppla från kalendern?' });
    expect(
      within(dialog).getByRole('radio', { name: 'Behåll mötena på kundkorten' }),
    ).toBeChecked();
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Ta bort mina synkade möten' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Koppla från kalender' }));
    await waitFor(() => expect(sent).toEqual([{ keep_meetings: false }]));
    expect(await screen.findByText('Kalendern är frånkopplad.')).toBeInTheDocument();
    expect(
      await within(section).findByRole('button', { name: 'Anslut kalender' }),
    ).toBeInTheDocument();
  });
});

describe('Meetings on a contact (#127)', () => {
  it('shows "Kommande möten" and the meeting on the timeline', async () => {
    personPage(
      [MEETING, { ...MEETING, id: 'm2', subject: null, is_cancelled: true, members: [] }],
      [
        {
          kind: 'meeting',
          id: 'm1',
          occurred_at: MEETING.starts_at,
          actor: { type: 'system', user_id: null, name: null, inactive: false, unknown: false },
          source: 'email-sync',
          payload: MEETING,
        },
      ],
    );
    renderApp('/o/exempel/people/p1');
    const box = await screen.findByRole('region', { name: 'Kommande möten' });
    expect(within(box).getByText('Möte: Genomgång av offert')).toBeInTheDocument();
    expect(within(box).getByText('Inställt möte')).toBeInTheDocument();
    expect(within(box).getAllByText('Onlinemöte')).toHaveLength(2);
    expect(within(box).getByText('Med: Anna Berg')).toBeInTheDocument();
    expect(within(box).getAllByText(/14:00–15:00/)).toHaveLength(2);
    expect(await screen.findByRole('button', { name: 'Möten' })).toBeInTheDocument();
  });

  it('shows no box without upcoming meetings', async () => {
    personPage([]);
    renderApp('/o/exempel/people/p1');
    await screen.findByRole('heading', { name: 'Åsa Öberg', level: 1 });
    expect(screen.queryByRole('region', { name: 'Kommande möten' })).toBeNull();
  });
});
