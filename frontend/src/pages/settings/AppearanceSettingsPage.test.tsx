import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { applyRememberedUiFont, UI_FONT_STORAGE_KEY } from '@/lib/uiFont';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember, testSession } from '@/test/renderApp';

const PREFERENCES = '/api/me/preferences';
const PAGE = '/o/exempel/settings/appearance';

function putBodies(fetchMock: ReturnType<typeof signedInMember>) {
  return fetchMock.mock.calls
    .filter(([url, init]) => url === PREFERENCES && init?.method === 'PUT')
    .map(([, init]) => JSON.parse(String(init?.body)) as unknown);
}

function sessionWithFont(font: string) {
  const session = testSession();
  return { ...session, user: { ...session.user, ui_font: font } };
}

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.font;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AppearanceSettingsPage', () => {
  it('offers every font in a fieldset, applies the account font and saves a new one', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/auth/session': () => Response.json(sessionWithFont('legible')),
      [`PUT ${PREFERENCES}`]: (init) => Response.json(JSON.parse(String(init?.body))),
    });
    const { container } = renderApp(PAGE);

    expect(await screen.findByRole('heading', { level: 1, name: 'Utseende' })).toBeInTheDocument();
    const group = screen.getByRole('group', { name: 'Typsnitt' });
    const radios = within(group).getAllByRole('radio');
    expect(radios.map((radio) => radio.getAttribute('value'))).toEqual([
      'system',
      'serif',
      'rounded',
      'legible',
      'mono',
    ]);
    // Native radios sharing one name: one tab stop, arrow keys move the choice.
    expect(new Set(radios.map((radio) => radio.getAttribute('name'))).size).toBe(1);
    // The account's font is checked and drawn.
    expect(screen.getByRole('radio', { name: 'Lättläst' })).toBeChecked();
    expect(document.documentElement.dataset.font).toBe('legible');
    // Each name is a preview in its own font.
    expect(screen.getByText('Klassisk')).toHaveClass('appearance__preview--serif');
    expect(screen.getByRole('radio', { name: 'Klassisk' })).toHaveAccessibleDescription(
      'Typsnitt med klackar, som i en bok.',
    );

    fireEvent.click(screen.getByRole('radio', { name: 'Klassisk' }));

    expect(document.documentElement.dataset.font).toBe('serif');
    expect(await screen.findByText('Typsnittet är sparat.')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Klassisk' })).toBeChecked();
    expect(putBodies(fetchMock)).toEqual([{ ui_font: 'serif' }]);
    expect(window.localStorage.getItem(UI_FONT_STORAGE_KEY)).toBe('serif');
    await expectNoA11yViolations(container);
  });

  it('goes back to the saved font and shows the error when saving fails', async () => {
    signedInMember('production', {
      'GET /api/auth/session': () => Response.json(sessionWithFont('system')),
      [`PUT ${PREFERENCES}`]: () =>
        Response.json(
          {
            error: { code: 'invalid_field', field: 'ui_font', reason: 'invalid', request_id: 'r' },
          },
          { status: 422 },
        ),
    });
    renderApp(PAGE);

    fireEvent.click(await screen.findByRole('radio', { name: 'Jämnbred' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Det typsnittet finns inte. Välj ett av alternativen.',
    );
    await waitFor(() => expect(document.documentElement.dataset.font).toBe('system'));
    expect(screen.getByRole('radio', { name: 'Standard' })).toBeChecked();
  });
});

describe('applyRememberedUiFont', () => {
  it('starts with the font this device remembered, and the default otherwise', () => {
    window.localStorage.setItem(UI_FONT_STORAGE_KEY, 'rounded');
    applyRememberedUiFont();
    expect(document.documentElement.dataset.font).toBe('rounded');

    window.localStorage.setItem(UI_FONT_STORAGE_KEY, 'comic-sans');
    applyRememberedUiFont();
    expect(document.documentElement.dataset.font).toBe('system');
  });
});
