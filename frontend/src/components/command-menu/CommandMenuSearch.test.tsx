import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { highlight } from '@/components/command-menu/CommandMenu';
import { setCommandRecord } from '@/components/command-menu/registry';
import { closeCreateDialog } from '@/features/command-menu/createDialogs';
import { requestRecordAction, useTakeRecordAction } from '@/features/record-page/recordActions';
import { openCommandMenu } from '@/lib/commandBus';
import { recentRecordsKey } from '@/lib/recentRecords';
import { mockMatchMedia, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const START = '/o/exempel/companies';
const SEARCH = '/api/o/exempel/search';

const MALMO = {
  entity_type: 'company',
  id: 'c1',
  name: 'Malmö Bygg AB',
  city: 'Malmö',
  status: 'Kund',
};
const ASA = {
  entity_type: 'person',
  id: 'p1',
  name: 'Åsa Öberg',
  company: 'Malmö Bygg AB',
  job_title: 'Inköpare',
};
const DEAL = {
  entity_type: 'deal',
  id: 'd1',
  name: 'Attestro Kontroll',
  stage: 'Offert skickad',
  amount_minor: 99000,
  currency: 'SEK',
  amount_interval: 'monthly',
};

function groups(overrides: Record<string, unknown[]> = {}) {
  return { groups: { company: [MALMO], person: [ASA], deal: [DEAL], ...overrides } };
}

beforeEach(() => {
  window.localStorage.clear();
  mockMatchMedia(false);
});

afterEach(() => {
  act(() => {
    closeCreateDialog();
    setCommandRecord(null);
  });
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

async function openMenu() {
  await screen.findByRole('navigation', { name: 'Huvudmeny' });
  act(() => openCommandMenu());
  return screen.findByRole('dialog', { name: 'Kommandomeny' });
}

function type(text: string) {
  fireEvent.change(screen.getByRole('combobox'), { target: { value: text } });
}

describe('highlight', () => {
  it('marks the words without regard to case or diacritics', () => {
    const { container } = render(<p>{highlight('Malmö Bygg AB', 'malmo bygg')}</p>);
    expect([...container.querySelectorAll('mark')].map((m) => m.textContent)).toEqual([
      'Malmö',
      'Bygg',
    ]);
    expect(container.textContent).toBe('Malmö Bygg AB');
  });
});

describe('CommandMenu search (#51)', () => {
  it('groups records with subtitles and opens one with Enter', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${SEARCH}`]: () => Response.json(groups()),
    });
    const { router } = renderApp(START);
    await openMenu();
    type('malmo');

    const companies = await screen.findByRole('group', { name: 'Företag' });
    const option = within(companies).getByRole('option');
    expect(option).toHaveTextContent('Malmö Bygg AB');
    expect(option).toHaveTextContent('Malmö · Kund');
    expect(option.querySelector('mark')?.textContent).toBe('Malmö');
    // The name is one element, not loose runs in the label's flex column (#289).
    const name = option.querySelector('.command-menu__name');
    expect(name).toHaveTextContent(/^Malmö Bygg AB$/);
    expect(name?.querySelector('mark')).not.toBeNull();
    expect(
      within(screen.getByRole('group', { name: 'Kontaktpersoner' })).getByRole('option'),
    ).toHaveTextContent('Malmö Bygg AB · Inköpare');
    expect(
      within(screen.getByRole('group', { name: 'Affärer' })).getByRole('option'),
    ).toHaveTextContent(/Offert skickad · 990\skr\/mån/);
    expect(fetchMock.mock.calls.some(([url]) => url === `${SEARCH}?q=malmo`)).toBe(true);

    // The first result is active; Enter opens it and remembers the visit.
    expect(option).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/companies/c1'));
    expect(JSON.parse(window.localStorage.getItem(recentRecordsKey('u1', 'o1')) ?? '[]')).toEqual([
      'c1',
    ]);
  });

  it('shows Senast besökta for an empty query, resolved through the API', async () => {
    window.localStorage.setItem(recentRecordsKey('u1', 'o1'), JSON.stringify(['p1', 'gone']));
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/search/resolve': () => Response.json({ records: [ASA] }),
    });
    renderApp(START);
    await openMenu();
    const visited = await screen.findByRole('group', { name: 'Senast besökta' });
    expect(
      within(visited)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Åsa ÖbergMalmö Bygg AB · Inköpare']);
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).endsWith('/search/resolve?ids=p1,gone')),
    ).toBe(true);
  });

  it('ignores an answer that arrives after a newer query', async () => {
    let releaseFirst: (() => void) | undefined;
    signedInMember('production', {
      [`GET ${SEARCH}?q=ma`]: () =>
        new Promise<Response>((resolve) => {
          releaseFirst = () =>
            resolve(Response.json(groups({ company: [{ ...MALMO, name: 'Gammalt svar AB' }] })));
        }),
      [`GET ${SEARCH}?q=malmo`]: () => Response.json(groups()),
    });
    renderApp(START);
    await openMenu();
    type('ma');
    await waitFor(() => expect(releaseFirst).toBeDefined());
    type('malmo');
    expect(await screen.findByText('Malmö', { selector: 'mark' })).toBeInTheDocument();
    act(() => releaseFirst?.());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/Gammalt svar AB/)).not.toBeInTheDocument();
  });

  it('gives Läsare no create commands', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['records.read', 'trash.read_own'],
        }),
    });
    renderApp(START);
    await openMenu();
    expect(screen.queryByRole('group', { name: 'Skapa' })).not.toBeInTheDocument();
  });

  it('lists the open record’s commands and runs them', async () => {
    signedInMember();
    renderApp(START);
    const newNote = vi.fn();
    const toggleFavorite = vi.fn(() => Promise.resolve());
    act(() =>
      setCommandRecord({
        entityType: 'company',
        id: 'c1',
        name: 'Malmö Bygg AB',
        isFavorite: false,
        toggleFavorite,
        newNote,
        copyLink: () => Promise.resolve(),
      }),
    );
    await openMenu();
    const record = screen.getByRole('group', { name: 'Den här posten' });
    expect(
      within(record)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Kopiera länk', 'Ny anteckning', 'Lägg till i favoriter']);
    fireEvent.click(within(record).getByRole('option', { name: 'Ny anteckning' }));
    expect(newNote).toHaveBeenCalledOnce();

    await openMenu();
    type('favorit');
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    expect(toggleFavorite).toHaveBeenCalledOnce();
  });
});

describe('record actions', () => {
  it('a tab mounted after the request takes it once', () => {
    requestRecordAction('newNote');
    const handler = vi.fn();
    const { unmount } = renderHook(() => useTakeRecordAction('newNote', handler));
    expect(handler).toHaveBeenCalledOnce();
    unmount();
    renderHook(() => useTakeRecordAction('newNote', handler));
    expect(handler).toHaveBeenCalledOnce();
  });
});
