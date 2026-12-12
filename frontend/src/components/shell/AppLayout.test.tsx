import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import type { RouteObject } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { RequireSession } from '@/components/RequireSession';
import { AppLayout, SIDEBAR_COLLAPSED_KEY } from '@/components/shell/AppLayout';
import { RouteErrorBoundary } from '@/components/states/ErrorBoundary';
import { ApiError } from '@/lib/api';
import { onOpenCommandMenu } from '@/lib/commandBus';
import { OrgLayout } from '@/org/OrgLayout';
import { expectNoA11yViolations } from '@/test/a11y';
import {
  mockApi,
  mockMatchMedia,
  noContent,
  renderApp,
  signedInMember,
  unauthorized,
} from '@/test/renderApp';

function signedIn(appEnv = 'production') {
  return signedInMember(appEnv);
}

function mainNav() {
  return screen.getByRole('navigation', { name: 'Huvudmeny' });
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe('AppLayout', () => {
  it.each([
    ['Företag', '/o/exempel/companies', 'Företag'],
    ['Kontaktpersoner', '/o/exempel/people', 'Kontaktpersoner'],
    ['Affärer', '/o/exempel/deals', 'Affärer'],
    // Uppföljning opens "Följ upp idag" (#90).
    ['Uppföljning', '/o/exempel/follow-ups', 'Följ upp idag'],
  ])('navigates to %s and marks it as the current page', async (label, path, heading) => {
    signedIn();
    const { router } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(within(mainNav()).getByRole('link', { name: label }));

    await waitFor(() => expect(router.state.location.pathname).toBe(path));
    expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument();
    expect(within(mainNav()).getByRole('link', { name: label })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const current = within(mainNav())
      .getAllByRole('link')
      .filter((link) => link.getAttribute('aria-current') === 'page');
    expect(current).toHaveLength(1);
    // The tab says which organization this is.
    expect(document.title).toBe(`${heading} · Exempel Förening`);
    // Företag (#34), Kontaktpersoner (#36), Affärer (#37) and Uppföljning (#90) are built; the
    // others are still placeholders.
    if (!['Företag', 'Kontaktpersoner', 'Affärer', 'Uppföljning'].includes(label)) {
      expect(screen.getByText('Kommer snart')).toBeInTheDocument();
    }
  });

  it('shows the sidebar sections, the user and the follow-up badge slot hidden at 0', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/favorites': () => Response.json({ favorites: [] }),
    });
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    expect(screen.getByText('Exempel Förening')).toBeInTheDocument();
    expect(
      await screen.findByText('Stjärnmarkera poster och vyer för att se dem här.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Favoriter')).toBeInTheDocument();
    expect(screen.getByText('Arbetsyta')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Sök/ })).toBeInTheDocument();
    expect(screen.getByText('Anna Berg')).toHaveAttribute(
      'class',
      expect.stringContaining('truncate'),
    );
    expect(screen.queryByText('0')).not.toBeInTheDocument();
    const poweredBy = screen.getByRole('link', { name: /Älgamo Software AB/ });
    expect(poweredBy).toHaveAttribute('href', 'https://algamo.se');
    expect(poweredBy).toHaveAttribute('target', '_blank');
  });

  it('redirects to /login when the session is gone', async () => {
    mockApi({
      'GET /api/auth/session': unauthorized,
      'GET /api/auth/options': () => Response.json({ app_env: 'test', test_login: false }),
    });

    const { router } = renderApp('/o/exempel/deals');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('?return_to=%2Fo%2Fexempel%2Fdeals');
  });

  it('remembers the collapsed sidebar across a reload', async () => {
    signedIn();
    const first = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(screen.getByRole('button', { name: 'Fäll ihop sidofältet' }));
    expect(screen.getByRole('button', { name: 'Fäll ut sidofältet' })).toBeInTheDocument();
    expect(window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY)).toBe('true');
    first.unmount();

    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    expect(screen.getByRole('button', { name: 'Fäll ut sidofältet' })).toBeInTheDocument();
    // Labels stay accessible in the icon rail.
    expect(within(mainNav()).getByRole('link', { name: 'Affärer' })).toBeInTheDocument();
  });

  it('renders expanded when localStorage throws', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError');
    });
    signedIn();
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    const collapse = screen.getByRole('button', { name: 'Fäll ihop sidofältet' });
    fireEvent.click(collapse);

    expect(screen.getByRole('button', { name: 'Fäll ut sidofältet' })).toBeInTheDocument();
  });

  it('signs out through POST /api/auth/logout and lands on /login', async () => {
    const fetchMock = signedInMember('production', { 'POST /api/auth/logout': noContent });
    const { router } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(screen.getByRole('button', { name: /Anna Berg/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Logga ut' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('');
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => url === '/api/auth/logout' && init?.method === 'POST',
      ),
    ).toBe(true);
  });

  it('shows the Swedish 404 page inside the shell', async () => {
    signedIn();
    renderApp('/o/exempel/no/such/page');

    expect(await screen.findByRole('heading', { name: 'Sidan hittades inte' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Till startsidan' })).toHaveAttribute('href', '/');
    expect(mainNav()).toBeInTheDocument();
  });

  it('shows the request id of a thrown ApiError inside the shell', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    signedIn();
    function Boom(): never {
      throw new ApiError(500, 'internal_error', 'abc');
    }
    // The same nesting as src/router.tsx, with one page that throws.
    const withBoom: RouteObject[] = [
      {
        element: <RequireSession />,
        children: [
          {
            path: 'o/:orgSlug',
            element: <OrgLayout />,
            children: [
              {
                element: <AppLayout />,
                children: [
                  {
                    errorElement: <RouteErrorBoundary />,
                    children: [{ path: 'boom', element: <Boom /> }],
                  },
                ],
              },
            ],
          },
        ],
      },
    ];

    renderApp('/o/exempel/boom', withBoom);

    expect(await screen.findByRole('heading', { name: 'Något gick fel' })).toBeInTheDocument();
    expect(screen.getByText('Felkod: abc')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Försök igen' })).toBeInTheDocument();
    expect(mainNav()).toBeInTheDocument();
  });

  it.each([
    ['staging', true],
    ['development', true],
    ['production', false],
    ['test', false],
  ])('shows the test banner for app_env=%s: %s', async (appEnv, shown) => {
    signedIn(appEnv);
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    expect(screen.queryByText('Testmiljö – endast påhittad data') !== null).toBe(shown);
  });

  it('dispatches openCommandMenu once on Ctrl+K and prevents the default', async () => {
    signedIn();
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });
    const handler = vi.fn();
    const unsubscribe = onOpenCommandMenu(handler);

    const event = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true });
    window.dispatchEvent(event);

    expect(handler).toHaveBeenCalledTimes(1);
    expect(event.defaultPrevented).toBe(true);

    // Not while an IME composition is active, and not for a plain "k".
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, isComposing: true }),
    );
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k' }));
    expect(handler).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /Sök/ }));
    expect(handler).toHaveBeenCalledTimes(2);
    unsubscribe();
  });

  it('passes the accessibility check expanded and collapsed', async () => {
    signedIn('staging');
    const { container } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('button', { name: 'Fäll ihop sidofältet' }));
    await expectNoA11yViolations(container);
  });
});

describe('AppLayout on a phone (375px)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('hides the sidebar behind a drawer that closes on navigation and on Esc', async () => {
    signedIn();
    const { router, container } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    expect(screen.queryByRole('navigation', { name: 'Huvudmeny' })).not.toBeInTheDocument();
    const menuButton = screen.getByRole('button', { name: 'Öppna meny' });

    fireEvent.click(menuButton);
    const drawer = screen.getByRole('dialog', { name: 'Meny' });
    expect(within(drawer).getByRole('link', { name: 'Affärer' })).toBeInTheDocument();
    await expectNoA11yViolations(container);

    fireEvent.click(within(drawer).getByRole('link', { name: 'Affärer' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/deals'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    fireEvent.click(menuButton);
    expect(screen.getByRole('dialog', { name: 'Meny' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(menuButton).toHaveFocus();
  });

  it('shows the unread notification count on Meny while the drawer is closed (#96)', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/notifications/summary': () =>
        Response.json({ unread: 3, badges: { follow_ups: 0, tasks: 0 } }),
    });
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    // The count is in the name as well as on the button (WCAG 2.5.3, label in name).
    const menuButton = await screen.findByRole('button', { name: 'Öppna meny, 3 olästa notiser' });
    expect(menuButton).toHaveTextContent('Meny 3');
  });

  it('traps focus inside the open drawer', async () => {
    signedIn();
    renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    fireEvent.click(screen.getByRole('button', { name: 'Öppna meny' }));
    const drawer = screen.getByRole('dialog', { name: 'Meny' });
    const close = within(drawer).getByRole('button', { name: 'Stäng meny' });
    expect(close).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    const focusable = drawer.querySelectorAll('a[href], button:not([disabled])');
    expect(focusable[focusable.length - 1]).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Tab' });
    expect(close).toHaveFocus();
  });

  it('opens the command menu full screen from Sök and closes it with a button (#132)', async () => {
    signedIn();
    const { container } = renderApp('/o/exempel/companies');
    await screen.findByRole('heading', { name: 'Företag' });

    const search = screen.getByRole('button', { name: 'Sök' });
    fireEvent.click(search);
    const menu = await screen.findByRole('dialog', { name: 'Kommandomeny' });
    expect(within(menu).getByRole('combobox')).toHaveFocus();
    await expectNoA11yViolations(container);

    fireEvent.click(within(menu).getByRole('button', { name: 'Stäng sökningen' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
