import { fireEvent, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { describeUserAgent } from '@/pages/settings/SecuritySettingsPage';
import { renderApp, signedInMember } from '@/test/renderApp';

const LIST = 'GET /api/me/sessions';
const FIREFOX = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0';
const SAFARI_IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1';

function session(id: string, agent: string | null, current = false) {
  return {
    id,
    auth_method: 'password',
    user_agent: agent,
    created_at: '2026-11-29T23:30:00+00:00',
    last_seen_at: '2026-11-30T08:15:00+00:00',
    current,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('describeUserAgent', () => {
  it('names browser and system', () => {
    expect(describeUserAgent(FIREFOX)).toBe('Firefox · Windows');
    expect(describeUserAgent(SAFARI_IPHONE)).toBe('Safari · iOS');
    expect(describeUserAgent(null)).toBeNull();
  });
});

describe('SecuritySettingsPage', () => {
  it('lists the sessions, marks this device and signs out another one', async () => {
    let sessions = [session('s1', FIREFOX, true), session('s2', SAFARI_IPHONE)];
    const fetch = signedInMember('production', {
      [LIST]: () => Response.json({ sessions }),
      'DELETE /api/me/sessions/s2': () => {
        sessions = sessions.filter((s) => s.id !== 's2');
        return new Response(null, { status: 204 });
      },
    });
    renderApp('/o/exempel/settings/security');

    const current = (await screen.findByText('Firefox · Windows')).closest('tr')!;
    expect(within(current).getByText('Den här enheten')).toBeInTheDocument();
    // Org time zone: 23:30 UTC is 00:30 the next day in Stockholm.
    expect(within(current).getByText('2026-11-30 00:30')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Säkerhet' })).toHaveAttribute('aria-current', 'page');

    fireEvent.click(screen.getByRole('button', { name: 'Logga ut Safari · iOS' }));

    expect(await screen.findByText('Enheten är utloggad.')).toBeInTheDocument();
    expect(screen.queryByText('Safari · iOS')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/me/sessions/s2',
      expect.objectContaining({ method: 'DELETE' }),
    );
  });

  it('signs out every other device', async () => {
    let sessions = [
      session('s1', FIREFOX, true),
      session('s2', SAFARI_IPHONE),
      session('s3', null),
    ];
    signedInMember('production', {
      [LIST]: () => Response.json({ sessions }),
      'POST /api/me/sessions/revoke-others': () => {
        sessions = sessions.filter((s) => s.current);
        return Response.json({ revoked: 2 });
      },
    });
    renderApp('/o/exempel/settings/security');
    await screen.findByText('Okänd webbläsare');

    fireEvent.click(screen.getByRole('button', { name: 'Logga ut från alla andra enheter' }));

    expect(await screen.findByText('Loggade ut 2 andra enheter.')).toBeInTheDocument();
    expect(screen.queryByText('Okänd webbläsare')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Logga ut från alla andra enheter' }),
    ).not.toBeInTheDocument();
  });
});
