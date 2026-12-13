import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RecordRow } from '@/api/records';
import type { TimelineItemData } from '@/api/timeline';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import type { EmailDraftItem, EmailItem, EmailMessageItem } from '@/features/mail/api';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG, testSession } from '@/test/renderApp';

import { groupThreads, RecordEmailTab } from './RecordEmailTab';
import './register';

const NOW = new Date('2026-12-02T15:00:00Z');
const TIMELINE = '/api/o/exempel/timeline/person/p1?limit=50';
const EMAILS = '/api/o/exempel/records/person/p1/emails?filter=all';
const PERSON = { id: 'p1', name: 'Bertil Bok', deleted_at: null } as unknown as RecordRow;
const system = { type: 'system', user_id: null, name: null, inactive: false, unknown: false };

function message(overrides: Partial<EmailMessageItem> = {}): EmailMessageItem {
  return {
    type: 'message',
    id: 'm1',
    at: '2026-12-01T09:00:00Z',
    event: 'received',
    direction: 'inbound',
    subject: 'SV: Sponsring 2027',
    body_preview: 'Hej Anna, det låter bra.',
    conversation_id: 'conv-1',
    sent_at: '2026-12-01T09:00:00Z',
    received_at: '2026-12-01T09:00:00Z',
    has_attachments: false,
    from: {
      role: 'from',
      address: 'bertil@exempel-grossisten.example',
      name: 'Bertil Bok',
      contact_id: 'p1',
      contact_name: 'Bertil Bok',
      member_user_id: null,
    },
    to: [{ role: 'to', address: 'anna@example.com', name: 'Anna Berg', member_user_id: 'u1' }],
    cc: [],
    web_link: null,
    shared_by_user_id: 'u2',
    shared_by_name: 'Erik Lund',
    redacted: null,
    access: 'full',
    ...overrides,
  };
}

const DRAFT: EmailDraftItem = {
  type: 'draft',
  id: 'd1',
  at: '2026-11-30T09:00:00Z',
  event: 'draft',
  status: 'not_sent_yet',
  subject: 'Förslag',
  to: ['bertil@exempel-grossisten.example'],
  cc: [],
  user_id: 'u1',
  contact_id: 'p1',
  deal_id: null,
  sent_at: null,
};

function wrap(ui: React.ReactNode) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          {ui}
        </OrgReactContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function entry(item: EmailItem): TimelineItemData {
  const { at, ...payload } = item;
  return {
    kind: 'email',
    id: item.id,
    occurred_at: at ?? '',
    actor: system,
    source: 'email-sync',
    payload,
  } as unknown as TimelineItemData;
}

function renderTimeline(items: EmailItem[], extra: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [] }),
    [`GET ${TIMELINE}`]: () =>
      Response.json({ items: items.map(entry), next_cursor: null, users: {} }),
    ...extra,
  });
  wrap(<RecordTimeline entityType="person" entityId="p1" now={NOW} />);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('email on the timeline (#80)', () => {
  it('names each kind of item and the draft status', async () => {
    renderTimeline([
      message({ id: 'm3', event: 'reply' }),
      message({ id: 'm2', event: 'bounce' }),
      message({ id: 'm1', event: 'sent', direction: 'outbound' }),
      DRAFT,
    ]);
    expect(await screen.findByText(/Svar mottaget/)).toBeInTheDocument();
    expect(screen.getByText(/E-post studsade/)).toBeInTheDocument();
    expect(screen.getByText(/E-post skickad/)).toBeInTheDocument();
    expect(screen.getByText(/Utkast skapat/)).toBeInTheDocument();
    expect(screen.getByText('Ej skickat ännu')).toBeInTheDocument();
    // The contact is a link to their page; the member is a plain chip.
    expect(screen.getAllByRole('link', { name: 'Bertil Bok' })[0]).toHaveAttribute(
      'href',
      '/o/exempel/people/p1',
    );
  });

  it('says a Gmail compose draft was opened, never that it was sent (#124)', async () => {
    renderTimeline([{ ...DRAFT, id: 'd2', open_method: 'gmail' }]);
    expect(await screen.findByText(/Utkast öppnat i Gmail/)).toBeInTheDocument();
    expect(screen.getByText('Ej skickat ännu')).toBeInTheDocument();
    expect(screen.queryByText(/E-post skickad/)).toBeNull();
    expect(screen.queryByText(/Utkast skapat/)).toBeNull();
  });

  it('shows the placeholders for hidden subject and body, and no Outlook link', async () => {
    renderTimeline([
      message({
        id: 'm1',
        subject: null,
        body_preview: null,
        redacted: 'subject_and_body',
        access: 'metadata',
      }),
      message({ id: 'm2', body_preview: null, redacted: 'body', access: 'subject' }),
    ]);
    expect(await screen.findByText('Ämnet är dolt')).toBeInTheDocument();
    expect(screen.getAllByText('Innehållet delas inte av Erik Lund')).toHaveLength(2);
    expect(screen.queryByText('Visa hela meddelandet')).not.toBeInTheDocument();
    expect(screen.queryByText('Öppna i Outlook')).not.toBeInTheDocument();
  });

  it('shows a body with HTML in it as literal text', async () => {
    const payload = '<script>alert("x")</script><b>Hej</b>\nRad två';
    renderTimeline([message({ web_link: 'https://outlook.example/m1', access: 'owner' })], {
      'GET /api/o/exempel/emails/m1': () =>
        Response.json({ message: message({ body_text: payload }), users: {} }),
    });
    expect(await screen.findByRole('link', { name: 'Öppna i Outlook' })).toHaveAttribute(
      'href',
      'https://outlook.example/m1',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Visa hela meddelandet' }));
    const body = await screen.findByText(/alert\("x"\)/);
    expect(body.textContent).toBe(payload);
    expect(document.querySelector('script')).toBeNull();
    expect(document.querySelector('.email-item__body b')).toBeNull();
  });
});

describe('the E-post tab (#80)', () => {
  it('collapses a conversation of three or more messages and expands it', async () => {
    const thread = [
      message({ id: 'm4', conversation_id: 'conv-1', at: '2026-12-01T12:00:00Z' }),
      message({ id: 'm3', conversation_id: 'conv-1', at: '2026-12-01T11:00:00Z' }),
      message({ id: 'm2', conversation_id: 'conv-1', at: '2026-12-01T10:00:00Z' }),
    ];
    mockApi({
      [`GET ${EMAILS}`]: () =>
        Response.json({
          items: [...thread, message({ id: 'm1', conversation_id: 'conv-2' }), DRAFT],
          next_cursor: null,
          users: {},
          mailbox_linked: true,
        }),
    });
    wrap(<RecordEmailTab entity="person" record={PERSON} />);

    const toggle = await screen.findByRole('button', {
      name: 'Tråd: SV: Sponsring 2027 (3 meddelanden)',
    });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    // The single message and the draft are shown as they are.
    expect(screen.getAllByText('SV: Sponsring 2027')).toHaveLength(1);
    fireEvent.click(toggle);
    expect(screen.getByRole('button', { name: 'Dölj tråden' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getAllByText('SV: Sponsring 2027')).toHaveLength(4);
  });

  it('filters and offers Anslut Outlook when the member has no mailbox here', async () => {
    const fetchMock = mockApi({
      [`GET ${EMAILS}`]: () =>
        Response.json({ items: [], next_cursor: null, users: {}, mailbox_linked: false }),
      'GET /api/o/exempel/records/person/p1/emails?filter=drafts': () =>
        Response.json({ items: [DRAFT], next_cursor: null, users: {}, mailbox_linked: false }),
    });
    wrap(<RecordEmailTab entity="person" record={PERSON} />);

    expect(
      await screen.findByText(
        'Anslut Outlook för att se e-post med den här kontakten automatiskt.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Anslut Outlook' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/email',
    );
    const filters = screen.getByRole('group', { name: 'Visa' });
    fireEvent.click(within(filters).getByRole('button', { name: 'Utkast' }));
    expect(await screen.findByText('Förslag')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/o/exempel/records/person/p1/emails?filter=drafts',
      expect.anything(),
    );
  });

  it('offers Skriv e-post when the mailbox is linked but nothing is found', async () => {
    mockApi({
      [`GET ${EMAILS}`]: () =>
        Response.json({ items: [], next_cursor: null, users: {}, mailbox_linked: true }),
    });
    wrap(<RecordEmailTab entity="person" record={PERSON} />);
    expect(await screen.findByText('Inga e-postmeddelanden ännu.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Skriv e-post' })).toBeInTheDocument();
  });
});

describe('groupThreads', () => {
  it('groups only runs of three or more in the same conversation', () => {
    const items = [
      message({ id: 'a', conversation_id: 'x' }),
      message({ id: 'b', conversation_id: 'x' }),
      message({ id: 'c', conversation_id: 'y' }),
      message({ id: 'd', conversation_id: 'y' }),
      message({ id: 'e', conversation_id: 'y' }),
      DRAFT,
      message({ id: 'f', conversation_id: null }),
    ];
    expect(
      groupThreads(items).map((g) => (g.kind === 'single' ? g.item.id : g.items.length)),
    ).toEqual(['a', 'b', 3, 'd1', 'f']);
  });
});
