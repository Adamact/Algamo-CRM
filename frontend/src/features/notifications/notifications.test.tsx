import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AppNotification, NotificationSummary } from '@/api/notifications';
import { notificationText, notificationTime } from '@/features/notifications/notificationText';
import i18n from '@/i18n';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember } from '@/test/renderApp';

type Handlers = NonNullable<Parameters<typeof signedInMember>[1]>;

const SUMMARY = 'GET /api/o/exempel/notifications/summary';
const LIST = 'GET /api/o/exempel/notifications';

function notification(id: string, overrides: Partial<AppNotification> = {}): AppNotification {
  return {
    id,
    type: 'task_assigned',
    params: {},
    link_path: '/uppgifter',
    entity_type: 'task',
    entity_id: `t-${id}`,
    entity_name: 'Ring Örebro Exempel AB',
    entity_deleted: false,
    actor_name: 'Erik Lund',
    read_at: null,
    created_at: '2026-12-03T08:00:00Z',
    ...overrides,
  };
}

function summary(unread: number, followUps = 0, tasks = 0): NotificationSummary {
  return { unread, badges: { follow_ups: followUps, tasks } };
}

const t = i18n.t.bind(i18n);
const text = (overrides: Partial<AppNotification>) =>
  notificationText(t, notification('n', overrides));

function posted(fetchMock: ReturnType<typeof signedInMember>, url: string) {
  return fetchMock.mock.calls.some(([u, init]) => u === url && init?.method === 'POST');
}

async function openApp(handlers: Handlers) {
  const fetchMock = signedInMember('production', handlers);
  const app = renderApp('/o/exempel/companies');
  await screen.findByRole('heading', { name: 'Företag' });
  return { ...app, fetchMock };
}

function bell() {
  return screen.getByRole('button', { name: 'Notiser' });
}

async function openPanel() {
  fireEvent.click(bell());
  return screen.findByRole('dialog', { name: 'Notiser' });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('notificationText', () => {
  it('renders every type in Swedish from type, counts and names', () => {
    expect(text({})).toBe('Erik Lund tilldelade dig uppgiften Ring Örebro Exempel AB');
    expect(text({ type: 'task_due', entity_name: 'Skicka offert', actor_name: null })).toBe(
      'Uppgiften Skicka offert ska göras idag',
    );
    expect(
      text({ type: 'reply_received', entity_type: 'person', entity_name: 'Anna Exempelsson' }),
    ).toBe('Anna Exempelsson svarade');
    expect(
      text({ type: 'follow_ups_reassigned', actor_name: 'Sara Holm', params: { count: 12 } }),
    ).toBe('Sara Holm överlät 12 uppföljningar till dig');
    expect(
      text({ type: 'follow_ups_reassigned', actor_name: 'Sara Holm', params: { count: 1 } }),
    ).toBe('Sara Holm överlät en uppföljning till dig');
    expect(
      text({ type: 'follow_ups_reassigned', actor_name: 'Sara Holm', params: { records: 5 } }),
    ).toBe('Sara Holm lämnade över 5 poster till dig');
    expect(text({ type: 'final_review_due', params: { count: 2 } })).toBe(
      '2 sista avstämningar väntar på dig',
    );
    expect(text({ type: 'final_review_due', params: { count: 1 } })).toBe(
      '1 sista avstämning väntar på dig',
    );
    expect(text({ type: 'daily_summary', params: { due: 5, overdue: 2, tasks: 3 } })).toBe(
      'Dagens uppföljning: 5 att följa upp (2 försenade) · 3 uppgifter att göra',
    );
    expect(text({ type: 'daily_summary', params: { due: 1, overdue: 1, tasks: 1 } })).toBe(
      'Dagens uppföljning: 1 att följa upp (1 försenad) · 1 uppgift att göra',
    );
    expect(text({ type: 'daily_summary', params: { due: 4, overdue: 0, tasks: 0 } })).toBe(
      'Dagens uppföljning: 4 att följa upp · 0 uppgifter att göra',
    );
  });

  it('falls back for a missing actor, a gone record and an unknown type', () => {
    expect(text({ actor_name: null })).toBe(
      'Någon tilldelade dig uppgiften Ring Örebro Exempel AB',
    );
    // The server leaves out a deleted record's name.
    expect(text({ type: 'reply_received', entity_name: null, entity_deleted: true })).toBe(
      '(borttaget) svarade',
    );
    // A live contact with neither a name nor an email is not called deleted.
    expect(text({ type: 'reply_received', entity_name: null })).toBe('(utan namn) svarade');
    expect(text({ type: 'something_new' as AppNotification['type'] })).toBe('Ny notis');
  });

  it('shows a short time: Nyss, minutes, hours, then the day', () => {
    const now = new Date('2026-12-03T10:00:00Z');
    const at = (iso: string) => notificationTime(t, iso, now, 'Europe/Stockholm');
    expect(at('2026-12-03T09:59:30Z')).toBe('Nyss');
    expect(at('2026-12-03T09:55:00Z')).toBe('för 5 min sedan');
    expect(at('2026-12-03T07:00:00Z')).toBe('för 3 tim sedan');
    expect(at('2026-12-01T10:00:00Z')).toBe('1 dec');
    expect(at('2025-11-30T10:00:00Z')).toBe('30 nov 2025');
  });
});

describe('NotificationBell', () => {
  it('shows the unread count from the summary, and nothing at 0', async () => {
    await openApp({ [SUMMARY]: () => Response.json(summary(3)) });

    await waitFor(() => expect(bell()).toHaveAccessibleDescription('3 olästa notiser'));
    expect(within(bell()).getByText('3')).toBeInTheDocument();
    expect(bell()).toHaveAttribute('aria-expanded', 'false');
  });

  it('caps the badge at 99+ but keeps the exact count for screen readers', async () => {
    await openApp({ [SUMMARY]: () => Response.json(summary(120)) });

    await waitFor(() => expect(bell()).toHaveAccessibleDescription('120 olästa notiser'));
    expect(within(bell()).getByText('99+')).toBeInTheDocument();
  });

  it('lists the notifications newest first, marks unread ones and passes axe', async () => {
    const { container } = await openApp({
      [SUMMARY]: () => Response.json(summary(1)),
      [LIST]: () =>
        Response.json({
          notifications: [
            notification('n1', {
              type: 'reply_received',
              entity_type: 'person',
              entity_name: 'Anna Exempelsson',
              link_path: '/people/p1',
            }),
            notification('n2', {
              type: 'daily_summary',
              params: { due: 5, overdue: 2, tasks: 3 },
              link_path: '/follow-ups',
              entity_type: null,
              entity_id: null,
              entity_name: null,
              actor_name: null,
              read_at: '2026-12-03T09:00:00Z',
            }),
          ],
          next_cursor: null,
        }),
    });

    const panel = await openPanel();
    expect(bell()).toHaveAttribute('aria-expanded', 'true');
    expect(panel).toHaveFocus();

    const items = await within(panel).findAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Anna Exempelsson svarade');
    expect(items[0]).toHaveClass('notification-item--unread');
    expect(within(items[0]!).getByText('Oläst')).toBeInTheDocument();
    expect(items[1]).toHaveTextContent(
      'Dagens uppföljning: 5 att följa upp (2 försenade) · 3 uppgifter att göra',
    );
    expect(items[1]).not.toHaveClass('notification-item--unread');
    expect(within(panel).getByRole('link', { name: 'Inställningar för notiser' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/notifications',
    );

    await expectNoA11yViolations(container);
  });

  it('marks an item read and opens its page inside the organization', async () => {
    const { fetchMock, router } = await openApp({
      [SUMMARY]: () => Response.json(summary(1)),
      [LIST]: () =>
        Response.json({
          notifications: [
            notification('n1', {
              type: 'reply_received',
              entity_type: 'person',
              entity_name: 'Anna Exempelsson',
              link_path: '/people/p1',
            }),
          ],
          next_cursor: null,
        }),
      'POST /api/o/exempel/notifications/n1/read': () =>
        Response.json(notification('n1', { read_at: '2026-12-03T10:00:00Z' })),
    });

    const panel = await openPanel();
    fireEvent.click(await within(panel).findByText('Anna Exempelsson svarade'));

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/people/p1'));
    await waitFor(() =>
      expect(posted(fetchMock, '/api/o/exempel/notifications/n1/read')).toBe(true),
    );
    expect(screen.queryByRole('dialog', { name: 'Notiser' })).not.toBeInTheDocument();
  });

  it('does not navigate to a deleted record and says so', async () => {
    const { fetchMock, router } = await openApp({
      [SUMMARY]: () => Response.json(summary(1)),
      [LIST]: () =>
        Response.json({
          notifications: [
            notification('n1', {
              type: 'reply_received',
              entity_type: 'person',
              entity_name: null,
              entity_deleted: true,
              link_path: '/people/p9',
            }),
          ],
          next_cursor: null,
        }),
      'POST /api/o/exempel/notifications/n1/read': () =>
        Response.json(
          notification('n1', { entity_deleted: true, read_at: '2026-12-03T10:00:00Z' }),
        ),
    });

    const panel = await openPanel();
    const item = await within(panel).findByRole('button', { name: /\(borttaget\) svarade/ });
    fireEvent.click(item);

    expect(await screen.findByText('Posten är borttagen')).toBeInTheDocument();
    await waitFor(() =>
      expect(posted(fetchMock, '/api/o/exempel/notifications/n1/read')).toBe(true),
    );
    expect(router.state.location.pathname).toBe('/o/exempel/companies');
    expect(screen.getByRole('dialog', { name: 'Notiser' })).toBeInTheDocument();
  });

  it('marks all read with Markera alla som lästa', async () => {
    let readAll = false;
    const { fetchMock } = await openApp({
      [SUMMARY]: () => Response.json(summary(readAll ? 0 : 2)),
      [LIST]: () =>
        Response.json({
          notifications: [
            notification('n1', { read_at: readAll ? '2026-12-03T10:00:00Z' : null }),
            notification('n2', { read_at: readAll ? '2026-12-03T10:00:00Z' : null }),
          ],
          next_cursor: null,
        }),
      'POST /api/o/exempel/notifications/read-all': () => {
        readAll = true;
        return Response.json({ updated: 2 });
      },
    });
    await waitFor(() => expect(bell()).toHaveAccessibleDescription('2 olästa notiser'));

    const panel = await openPanel();
    await within(panel).findAllByText('Oläst');
    fireEvent.click(within(panel).getByRole('button', { name: 'Markera alla som lästa' }));

    await waitFor(() =>
      expect(posted(fetchMock, '/api/o/exempel/notifications/read-all')).toBe(true),
    );
    await waitFor(() => expect(within(panel).queryByText('Oläst')).not.toBeInTheDocument());
    await waitFor(() => expect(bell()).not.toHaveAttribute('aria-describedby'));
    expect(within(panel).getByRole('button', { name: 'Markera alla som lästa' })).toBeDisabled();
  });

  it('loads the next page with Visa fler', async () => {
    const { fetchMock } = await openApp({
      [LIST]: () =>
        Response.json({
          notifications: [notification('n1', { entity_name: 'Första' })],
          next_cursor: 'c2',
        }),
      [`${LIST}?cursor=c2`]: () =>
        Response.json({
          notifications: [notification('n2', { entity_name: 'Andra' })],
          next_cursor: null,
        }),
    });

    const panel = await openPanel();
    await within(panel).findByText('Erik Lund tilldelade dig uppgiften Första');
    fireEvent.click(within(panel).getByRole('button', { name: 'Visa fler' }));

    expect(
      await within(panel).findByText('Erik Lund tilldelade dig uppgiften Andra'),
    ).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Visa fler' })).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([url]) => url === '/api/o/exempel/notifications?cursor=c2'),
    ).toBe(true);
  });

  it('shows Inga notiser, and closes on Esc (focus back on the bell) and outside clicks', async () => {
    await openApp({
      [LIST]: () => Response.json({ notifications: [], next_cursor: null }),
    });

    const panel = await openPanel();
    expect(await within(panel).findByText('Inga notiser')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Markera alla som lästa' })).toBeDisabled();

    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Notiser' })).not.toBeInTheDocument();
    expect(bell()).toHaveFocus();

    await openPanel();
    fireEvent.pointerDown(screen.getByRole('heading', { name: 'Företag' }));
    expect(screen.queryByRole('dialog', { name: 'Notiser' })).not.toBeInTheDocument();
  });
});

describe('Sidebar badges', () => {
  it('shows my follow-up and task counts on Uppföljning and Uppgifter', async () => {
    await openApp({ [SUMMARY]: () => Response.json(summary(0, 5, 2)) });
    const nav = screen.getByRole('navigation', { name: 'Huvudmeny' });

    const followUps = within(nav).getByRole('link', { name: 'Uppföljning' });
    const tasks = within(nav).getByRole('link', { name: 'Uppgifter' });
    await waitFor(() => expect(followUps).toHaveAccessibleDescription('5 uppföljningar att göra'));
    expect(within(followUps).getByText('5')).toBeInTheDocument();
    expect(tasks).toHaveAccessibleDescription('2 uppgifter att göra');
    expect(within(tasks).getByText('2')).toBeInTheDocument();
    expect(bell()).not.toHaveAttribute('aria-describedby');
  });
});

describe('NotificationBell in the mobile drawer', () => {
  it('opens the panel without closing the drawer; Esc closes only the panel', async () => {
    mockMatchMedia(true);
    const { router } = await openApp({
      [SUMMARY]: () => Response.json(summary(1)),
      [LIST]: () =>
        Response.json({
          notifications: [notification('n1', { link_path: '/uppgifter' })],
          next_cursor: null,
        }),
      'POST /api/o/exempel/notifications/n1/read': () =>
        Response.json(notification('n1', { read_at: '2026-12-03T10:00:00Z' })),
    });

    fireEvent.click(screen.getByRole('button', { name: 'Öppna meny' }));
    const drawer = screen.getByRole('dialog', { name: 'Meny' });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Notiser' }));
    const panel = await within(drawer).findByRole('dialog', { name: 'Notiser' });
    expect(screen.getByRole('dialog', { name: 'Meny' })).toBeInTheDocument();

    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Notiser' })).not.toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Meny' })).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', { name: 'Notiser' }));
    const reopened = await within(drawer).findByRole('dialog', { name: 'Notiser' });
    fireEvent.click(
      await within(reopened).findByText(
        'Erik Lund tilldelade dig uppgiften Ring Örebro Exempel AB',
      ),
    );

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/uppgifter'));
    expect(screen.queryByRole('dialog', { name: 'Meny' })).not.toBeInTheDocument();
  });
});
