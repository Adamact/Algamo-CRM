import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { registerSettingsSection } from '@/settings/registry';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const GENERAL = '/api/o/exempel/settings/general';

function general(overrides: Record<string, unknown> = {}) {
  return {
    name: 'Exempel Förening',
    slug: 'exempel',
    kind: 'association',
    default_locale: 'sv',
    time_zone: 'Europe/Stockholm',
    currency: 'SEK',
    accent_color: 'slate',
    updated_at: '2026-03-01T10:00:00+00:00',
    updated_by: { id: 'u1', name: 'Anna Berg' },
    can_edit: true,
    can_change_slug: false,
    ...overrides,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('GeneralSettingsPage', () => {
  it('saves changes, confirms inline and updates the sidebar', async () => {
    let name = 'Exempel Förening';
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, organization: { ...TEST_ORG.organization, name } }),
      [`GET ${GENERAL}`]: () => Response.json(general({ name })),
      [`PATCH ${GENERAL}`]: (init) => {
        name = String(bodyOf(init).name);
        return Response.json(general({ name, updated_at: '2026-03-01T11:00:00+00:00' }));
      },
    });
    const { router } = renderApp('/o/exempel/settings');

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/settings/general'));
    const input = await screen.findByLabelText('Organisationsnamn');
    expect(screen.getByText(/Senast ändrad av Anna Berg/)).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'Örebro Förening' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: /Byt organisation: Örebro Förening/ }),
      ).toBeInTheDocument(),
    );
    expect(screen.getByRole('status')).toHaveTextContent('Inställningarna sparades');
    const patch = fetchMock.mock.calls.find(
      ([url, init]) => url === GENERAL && init?.method === 'PATCH',
    );
    expect(bodyOf(patch?.[1])).toEqual({
      name: 'Örebro Förening',
      expected_updated_at: '2026-03-01T10:00:00+00:00',
    });
  });

  it('shows the form read-only without org.settings.update', async () => {
    signedInMember('production', {
      [`GET ${GENERAL}`]: () => Response.json(general({ can_edit: false })),
    });

    renderApp('/o/exempel/settings/general');

    expect(await screen.findByLabelText('Organisationsnamn')).toBeDisabled();
    expect(screen.getByLabelText('Valuta')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
    expect(
      screen.getByText('Bara ägare och administratörer kan ändra inställningarna.'),
    ).toBeInTheDocument();
  });

  it('shows the conflict message when someone else saved first', async () => {
    signedInMember('production', {
      [`GET ${GENERAL}`]: () => Response.json(general()),
      [`PATCH ${GENERAL}`]: () =>
        Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });
    renderApp('/o/exempel/settings/general');

    fireEvent.change(await screen.findByLabelText('Valuta'), { target: { value: 'EUR' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Posten har ändrats av någon annan. Ladda om för att se de senaste ändringarna.',
    );
  });

  it('lets the owner change the address with a check and a warning', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${GENERAL}`]: () => Response.json(general({ can_change_slug: true })),
      'GET /api/o/exempel/settings/slug-availability?slug=upptagen': () =>
        Response.json({ available: false, reason: 'slug_taken' }),
      'GET /api/o/exempel/settings/slug-availability?slug=ny-adress': () =>
        Response.json({ available: true, reason: null }),
      'PATCH /api/o/exempel/settings/slug': () => Response.json({ slug: 'ny-adress' }),
      'GET /api/o/ny-adress/context': () =>
        Response.json({
          ...TEST_ORG,
          organization: { ...TEST_ORG.organization, slug: 'ny-adress' },
        }),
      'GET /api/o/ny-adress/settings/general': () =>
        Response.json(general({ slug: 'ny-adress', can_change_slug: true })),
    });
    const { router } = renderApp('/o/exempel/settings/general');
    const slug = await screen.findByLabelText('Adress');

    fireEvent.change(slug, { target: { value: 'upptagen' } });
    expect(await screen.findByText('Adressen används redan.')).toBeInTheDocument();

    fireEvent.change(slug, { target: { value: 'ny-adress' } });
    expect(
      await screen.findByText('Gamla länkar och bokmärken slutar fungera.'),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Byt adress' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Byt adress' }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/o/ny-adress/settings/general'),
    );
    const patch = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/settings/slug' && init?.method === 'PATCH',
    );
    expect(bodyOf(patch?.[1])).toEqual({ slug: 'ny-adress' });
  });

  it('shows a registered section only to users with its permission', async () => {
    const unregister = registerSettingsSection({
      id: 'test-members',
      labelKey: 'settings.sections.general',
      path: 'test-members',
      permission: 'members.manage',
      order: 20,
      element: <p>Testsektion</p>,
    });
    try {
      signedInMember('production', {
        [`GET ${GENERAL}`]: () => Response.json(general()),
        'GET /api/o/exempel/context': () =>
          Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
      });
      renderApp('/o/exempel/settings/test-members');

      expect(
        await screen.findByRole('heading', { name: 'Sidan hittades inte' }),
      ).toBeInTheDocument();
      expect(screen.getAllByRole('link', { name: 'Allmänt' })).toHaveLength(1);
    } finally {
      unregister();
    }
  });

  it('shows a registered section to admins', async () => {
    const unregister = registerSettingsSection({
      id: 'test-members',
      labelKey: 'settings.sections.general',
      path: 'test-members',
      permission: 'members.manage',
      order: 20,
      element: <p>Testsektion</p>,
    });
    try {
      signedInMember('production', { [`GET ${GENERAL}`]: () => Response.json(general()) });
      renderApp('/o/exempel/settings/test-members');

      expect(await screen.findByText('Testsektion')).toBeInTheDocument();
    } finally {
      unregister();
    }
  });
});
