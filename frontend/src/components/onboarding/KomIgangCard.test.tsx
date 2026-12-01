import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const ONBOARDING = 'GET /api/o/exempel/onboarding';

function body(done: [boolean, boolean], dismissed = false) {
  return {
    dismissed,
    steps: [
      {
        id: 'settings',
        label_key: 'onboarding.steps.settings',
        href: '/o/exempel/settings/general',
        done: done[0],
      },
      {
        id: 'invite',
        label_key: 'onboarding.steps.invite',
        href: '/o/exempel/settings/members',
        done: done[1],
      },
    ],
    done: done.filter(Boolean).length,
    total: 2,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('KomIgangCard', () => {
  it('shows the steps with progress and links on the start page', async () => {
    signedInMember('production', { [ONBOARDING]: () => Response.json(body([true, false])) });
    renderApp('/o/exempel/follow-ups');

    expect(await screen.findByRole('heading', { name: 'Kom igång' })).toBeInTheDocument();
    expect(screen.getByText('1 av 2 klara')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Bjud in medlemmar' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/members',
    );
  });

  it('is hidden on other pages and when the API has no steps for the caller', async () => {
    const fetch = signedInMember('production', {
      [ONBOARDING]: () => Response.json({ dismissed: false, steps: [], done: 0, total: 0 }),
    });
    renderApp('/o/exempel/follow-ups');
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith('/api/o/exempel/onboarding', expect.anything()),
    );
    expect(screen.queryByRole('heading', { name: 'Kom igång' })).not.toBeInTheDocument();
  });

  it('is dismissed for the organization with Dölj', async () => {
    signedInMember('production', {
      [ONBOARDING]: () => Response.json(body([false, false])),
      'POST /api/o/exempel/onboarding/dismiss': () => Response.json(body([false, false], true)),
    });
    renderApp('/o/exempel/follow-ups');

    fireEvent.click(await screen.findByRole('button', { name: 'Dölj' }));

    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: 'Kom igång' })).not.toBeInTheDocument(),
    );
  });

  it('says "Allt klart!" once, then hides', async () => {
    signedInMember('production', { [ONBOARDING]: () => Response.json(body([true, true])) });
    const first = renderApp('/o/exempel/follow-ups');
    expect(await screen.findByText('Allt klart!')).toBeInTheDocument();
    first.unmount();

    renderApp('/o/exempel/follow-ups');
    await screen.findByRole('main');
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText('Allt klart!')).not.toBeInTheDocument();
  });

  it('can be shown again from Allmänt', async () => {
    let dismissed = true;
    signedInMember('production', {
      [ONBOARDING]: () => Response.json(body([false, false], dismissed)),
      'POST /api/o/exempel/onboarding/restore': () => {
        dismissed = false;
        return Response.json(body([false, false]));
      },
      'GET /api/o/exempel/settings/general': () =>
        Response.json({
          name: 'Exempel Förening',
          slug: 'exempel',
          kind: 'association',
          default_locale: 'sv',
          time_zone: 'Europe/Stockholm',
          currency: 'SEK',
          accent_color: 'slate',
          updated_at: '2026-11-30T10:00:00+00:00',
          updated_by: null,
          can_change_slug: false,
        }),
    });
    const { router } = renderApp('/o/exempel/settings/general');

    fireEvent.click(await screen.findByRole('button', { name: 'Visa Kom igång igen' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/follow-ups'));
    expect(await screen.findByRole('heading', { name: 'Kom igång' })).toBeInTheDocument();
  });
});
