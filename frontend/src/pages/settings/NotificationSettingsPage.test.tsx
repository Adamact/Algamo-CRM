import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NOTIFICATION_TYPES, type NotificationPreference } from '@/api/notifications';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember } from '@/test/renderApp';

const PREFERENCES = '/api/o/exempel/notifications/preferences';

function allOn(): NotificationPreference[] {
  return NOTIFICATION_TYPES.map((type) => ({ type, enabled: type !== 'daily_summary' }));
}

function putBodies(fetchMock: ReturnType<typeof signedInMember>) {
  return fetchMock.mock.calls
    .filter(([url, init]) => url === PREFERENCES && init?.method === 'PUT')
    .map(([, init]) => JSON.parse(String(init?.body)) as unknown);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('NotificationSettingsPage', () => {
  it('shows a switch per type and the no-email promise, and saves each toggle', async () => {
    let stored = allOn();
    const fetchMock = signedInMember('production', {
      [`GET ${PREFERENCES}`]: () => Response.json({ preferences: stored }),
      [`PUT ${PREFERENCES}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as { preferences: NotificationPreference[] };
        stored = stored.map((p) => body.preferences.find((c) => c.type === p.type) ?? p);
        return Response.json({ preferences: stored });
      },
    });
    const { container } = renderApp('/o/exempel/settings/notifications');

    expect(await screen.findByRole('heading', { level: 1, name: 'Notiser' })).toBeInTheDocument();
    expect(
      screen.getByText('Notiser visas bara här i CRM:et. Vi skickar aldrig e-post.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Notiser' })).toHaveAttribute('aria-current', 'page');

    const assigned = await screen.findByRole('switch', { name: 'Tilldelad uppgift' });
    expect(assigned).toBeChecked();
    expect(assigned).toHaveAccessibleDescription('När någon annan tilldelar dig en uppgift.');
    // An admin also gets "Webhook inaktiverad" (#137); everyone "Spamanmälan av nyhetsbrevet" (#142).
    expect(screen.getAllByRole('switch')).toHaveLength(8);
    expect(screen.getByRole('switch', { name: 'Daglig sammanfattning' })).not.toBeChecked();
    await expectNoA11yViolations(container);

    fireEvent.click(assigned);

    await waitFor(() => expect(assigned).not.toBeChecked());
    expect(await screen.findByText('Sparat.')).toBeInTheDocument();
    expect(putBodies(fetchMock)).toEqual([
      { preferences: [{ type: 'task_assigned', enabled: false }] },
    ]);

    fireEvent.click(screen.getByRole('switch', { name: 'Daglig sammanfattning' }));
    await waitFor(() => expect(putBodies(fetchMock)).toHaveLength(2));
    expect(putBodies(fetchMock)[1]).toEqual({
      preferences: [{ type: 'daily_summary', enabled: true }],
    });
    expect(screen.getByRole('switch', { name: 'Daglig sammanfattning' })).toBeChecked();
  });

  it('puts the switch back and says so when saving fails', async () => {
    signedInMember('production', {
      [`GET ${PREFERENCES}`]: () => Response.json({ preferences: allOn() }),
      [`PUT ${PREFERENCES}`]: () =>
        Response.json({ error: { code: 'internal_error' } }, { status: 500 }),
    });
    renderApp('/o/exempel/settings/notifications');

    const reply = await screen.findByRole('switch', { name: 'Svar från kontakt' });
    fireEvent.click(reply);

    expect(await screen.findByText('Det gick inte att spara. Försök igen.')).toBeInTheDocument();
    await waitFor(() => expect(reply).toBeChecked());
  });
});
