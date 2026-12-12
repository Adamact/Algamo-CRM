import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember, TEST_ORG, testSession } from '@/test/renderApp';

const PREFERENCES = '/api/me/preferences';
const PAGE = '/o/exempel/settings/profile';

function putBodies(fetchMock: ReturnType<typeof signedInMember>) {
  return fetchMock.mock.calls
    .filter(([url, init]) => url === PREFERENCES && init?.method === 'PUT')
    .map(([, init]) => JSON.parse(String(init?.body)) as unknown);
}

function session(locale: string | null) {
  const base = testSession();
  return { ...base, user: { ...base.user, locale } };
}

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('sv');
});

describe('ProfileSettingsPage (#134)', () => {
  it("follows the organization's language until the user picks one, then redraws in it", async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/auth/session': () => Response.json(session(null)),
      [`PUT ${PREFERENCES}`]: (init) =>
        Response.json({ ui_font: 'system', ...JSON.parse(String(init?.body)) }),
    });
    const { container } = renderApp(PAGE);

    expect(await screen.findByRole('heading', { level: 1, name: 'Profil' })).toBeInTheDocument();
    const group = screen.getByRole('group', { name: 'Språk' });
    expect(
      within(group)
        .getAllByRole('radio')
        .map((radio) => radio.getAttribute('value')),
    ).toEqual(['org', 'sv', 'en']);
    expect(
      screen.getByRole('radio', { name: 'Organisationens standardspråk (Svenska)' }),
    ).toBeChecked();
    expect(screen.getByText('English')).toHaveAttribute('lang', 'en');
    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('radio', { name: 'English' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Profile' })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('en');
    expect(screen.getByRole('radio', { name: 'English' })).toBeChecked();
    expect(screen.getByText('Your language is saved.')).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('radio', { name: "The organisation's default language (Svenska)" }),
    );

    expect(await screen.findByRole('heading', { level: 1, name: 'Profil' })).toBeInTheDocument();
    expect(putBodies(fetchMock)).toEqual([{ locale: 'en' }, { locale: null }]);
  });

  it("uses the organization's standard language when the user has no choice", async () => {
    signedInMember('production', {
      'GET /api/auth/session': () => Response.json(session(null)),
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, organization: { ...TEST_ORG.organization, locale: 'en' } }),
    });
    renderApp(PAGE);

    expect(await screen.findByRole('heading', { level: 1, name: 'Profile' })).toBeInTheDocument();
    expect(
      screen.getByRole('radio', { name: "The organisation's default language (English)" }),
    ).toBeChecked();
  });

  it("puts the user's choice before the organization's", async () => {
    signedInMember('production', {
      'GET /api/auth/session': () => Response.json(session('sv')),
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, organization: { ...TEST_ORG.organization, locale: 'en' } }),
    });
    renderApp(PAGE);

    await waitFor(() => expect(screen.getByRole('radio', { name: 'Svenska' })).toBeChecked());
    expect(screen.getByRole('heading', { level: 1, name: 'Profil' })).toBeInTheDocument();
  });
});
