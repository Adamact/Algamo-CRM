import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { recentStorageKey } from '@/components/command-menu/CommandMenu';
import { registerCommands } from '@/components/command-menu/registry';
import { closeCreateDialog } from '@/features/command-menu/createDialogs';
import { openCommandMenu } from '@/lib/commandBus';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember } from '@/test/renderApp';

const START = '/o/exempel/companies';

beforeEach(() => {
  window.localStorage.clear();
  mockMatchMedia(false);
});

afterEach(() => {
  act(() => closeCreateDialog());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

async function renderShell(path = START) {
  signedInMember();
  const app = renderApp(path);
  await screen.findByRole('navigation', { name: 'Huvudmeny' });
  return app;
}

async function openMenu() {
  act(() => openCommandMenu());
  return screen.findByRole('dialog', { name: 'Kommandomeny' });
}

function input() {
  return screen.getByRole('combobox', { name: 'Sök eller kör ett kommando…' });
}

function type(text: string) {
  fireEvent.change(input(), { target: { value: text } });
}

function optionNames() {
  return within(screen.getByRole('listbox'))
    .queryAllByRole('option')
    .map((o) => o.textContent);
}

describe('CommandMenu', () => {
  it('opens on openCommandMenu with the groups and no a11y violations', async () => {
    const { container } = await renderShell();
    const dialog = await openMenu();

    expect(input()).toHaveFocus();
    expect(within(dialog).getByRole('group', { name: 'Navigera' })).toBeInTheDocument();
    expect(within(dialog).getByRole('group', { name: 'Skapa' })).toBeInTheDocument();
    expect(within(dialog).getByRole('group', { name: 'Övrigt' })).toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it('navigates with "kontakt" + Enter', async () => {
    const { router } = await renderShell();
    await openMenu();

    type('kontakt');
    fireEvent.keyDown(input(), { key: 'Enter' });

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/people'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.each([
    ['sponsor', 'Gå till Företag'],
    ['kund', 'Gå till Företag'],
    ['foretag', 'Gå till Företag'],
    ['affar', 'Gå till Affärer'],
    ['DEAL', 'Gå till Affärer'],
    ['påminnelse', 'Gå till Uppföljning'],
  ])('finds "%s" → %s', async (query, label) => {
    await renderShell();
    await openMenu();

    type(query);

    expect(optionNames()).toContain(label);
  });

  it('shows "Inga resultat" when nothing matches', async () => {
    await renderShell();
    await openMenu();

    type('qwertyzx');

    expect(screen.getByText('Inga resultat')).toBeInTheDocument();
  });

  it('lists the Skapa commands; Nytt företag opens its dialog (#51)', async () => {
    await renderShell();
    await openMenu();

    const create = screen.getByRole('group', { name: 'Skapa' });
    const options = within(create).getAllByRole('option');
    expect(options.map((o) => o.textContent)).toEqual([
      'Importera poster',
      'Nytt företag',
      'Ny kontaktperson',
      'Snabbregistrera kontakt',
      'Ny affär',
      'Ny uppgift',
      'Skriv e-post till…',
    ]);
    for (const option of options) expect(option).not.toHaveAttribute('aria-disabled', 'true');

    type('nytt foretag');
    fireEvent.keyDown(input(), { key: 'Enter' });

    expect(await screen.findByRole('dialog', { name: 'Nytt företag' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Kommandomeny' })).not.toBeInTheDocument();
  });

  it('moves with the arrow keys over enabled commands only', async () => {
    await renderShell();
    await openMenu();
    type('gå till');

    // Gå till Uppgifter (#41) is registered before the defaults, which start with Översikt.
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent('Gå till Uppgifter');
    fireEvent.keyDown(input(), { key: 'ArrowDown' });
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent('Gå till Översikt');
    fireEvent.keyDown(input(), { key: 'ArrowUp' });
    fireEvent.keyDown(input(), { key: 'ArrowUp' });
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent(
      'Gå till Inställningar',
    );
    expect(input()).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { selected: true }).id,
    );
  });

  it('closes on Esc and returns focus to the previously focused element', async () => {
    await renderShell();
    const search = screen.getByRole('button', { name: /Sök/ });
    search.focus();
    await openMenu();

    fireEvent.keyDown(input(), { key: 'Escape' });

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(search).toHaveFocus());
  });

  it('closes on a click outside', async () => {
    await renderShell();
    const dialog = await openMenu();

    fireEvent.mouseDown(dialog.parentElement!);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('opens with Ctrl+K while typing in an input and prevents the browser shortcut', async () => {
    await renderShell();
    const field = document.createElement('input');
    document.body.appendChild(field);
    field.focus();

    const event = new KeyboardEvent('keydown', {
      key: 'k',
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      field.dispatchEvent(event);
    });

    expect(event.defaultPrevented).toBe(true);
    expect(await screen.findByRole('dialog', { name: 'Kommandomeny' })).toBeInTheDocument();
    field.remove();
  });

  it('shows a registered command in its group until it is unregistered', async () => {
    await renderShell();
    const run = vi.fn();
    let unregister = () => {};
    act(() => {
      unregister = registerCommands([
        {
          id: 'test.fake',
          labelKey: 'commandMenu.commands.goDeals',
          group: 'other',
          keywords: ['fejkkommando'],
          availability: 'global',
          run,
        },
      ]);
    });
    await openMenu();
    type('fejkkommando');

    const other = screen.getByRole('group', { name: 'Övrigt' });
    expect(within(other).getByRole('option')).toHaveTextContent('Gå till Affärer');
    fireEvent.keyDown(input(), { key: 'Enter' });
    expect(run).toHaveBeenCalledOnce();

    act(() => unregister());
    await openMenu();
    type('fejkkommando');
    expect(screen.getByText('Inga resultat')).toBeInTheDocument();
  });

  it('remembers the last used commands per user id', async () => {
    await renderShell();
    await openMenu();
    type('installningar');
    fireEvent.keyDown(input(), { key: 'Enter' });

    expect(JSON.parse(window.localStorage.getItem(recentStorageKey('u1')) ?? '[]')).toEqual([
      'navigate.settings',
    ]);
    await openMenu();
    const recent = screen.getByRole('group', { name: 'Senaste' });
    expect(within(recent).getByRole('option')).toHaveTextContent('Gå till Inställningar');
  });

  it('works when localStorage throws', async () => {
    const { router } = await renderShell();
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied');
    });
    await openMenu();

    type('affar');
    fireEvent.keyDown(input(), { key: 'Enter' });

    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/deals'));
  });
});
