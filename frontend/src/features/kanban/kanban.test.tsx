import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Board, BoardColumn } from '@/api/dealsBoard';
import type { Deal } from '@/api/deals';
import { configOf, stateOf, withOverrides } from '@/features/views/viewConfig';
import { metaField } from '@/test/metaFields';
import i18n from '@/i18n';
import {
  englishSession,
  mockMatchMedia,
  renderApp,
  signedInMember,
  TEST_ORG,
} from '@/test/renderApp';

import { applyMove, daysSince, isOverdue, neighbours } from './moveLogic';

const META = {
  entity_type: 'deal',
  singular_key: 'entities.deal.singular',
  definite_key: 'entities.deal.definite',
  href_template: '/o/{org_slug}/deals/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('deal', 'name', 'text')],
};

function deal(
  id: string,
  name: string,
  stage: BoardColumn['stage'],
  extra: Partial<Deal> = {},
): Deal {
  return {
    id,
    name,
    pipeline_id: 'p1',
    pipeline_name: 'Försäljning',
    stage_id: stage.id,
    stage: {
      id: stage.id,
      name: stage.name,
      key: stage.key,
      category: stage.category,
      probability: stage.probability,
    },
    amount_minor: 99000,
    currency: 'SEK',
    amount_interval: 'monthly',
    annualized_minor: 1188000,
    expected_close_date: null,
    probability: null,
    effective_probability: 50,
    company_id: 'c1',
    company: { id: 'c1', name: 'Örebro Bygg AB', deleted: false } as Deal['company'],
    primary_contact_id: null,
    primary_contact: null,
    stage_changed_at: new Date(Date.now() - 3 * 86_400_000).toISOString(),
    closed_at: null,
    lost_reason: null,
    description: null,
    position: 'a0',
    owner_user_id: 'u1',
    owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
    created_at: '2026-11-01T10:00:00Z',
    updated_at: '2026-11-20T10:00:00+00:00',
    ...extra,
  };
}

const DEMO = {
  id: 's-demo',
  key: 'demo_done',
  name: 'Demo genomförd',
  category: 'open',
  probability: 50,
  color: null,
} as const;
const QUOTE = { ...DEMO, id: 's-quote', key: 'quote_sent', name: 'Offert skickad' } as const;
const LOST = {
  ...DEMO,
  id: 's-lost',
  key: 'lost',
  name: 'Förlorad',
  category: 'lost',
  probability: 0,
} as const;

function column(stage: BoardColumn['stage'], cards: Deal[], extra: Partial<BoardColumn> = {}) {
  return {
    stage,
    count: cards.length,
    annualized_minor: cards.reduce((sum, c) => sum + (c.annualized_minor ?? 0), 0),
    other_currency: 0,
    cards,
    next_cursor: null,
    ...extra,
  };
}

function board(): Board {
  return {
    pipeline: { id: 'p1', name: 'Försäljning', kind: 'sales', currency: 'SEK' },
    show_closed: false,
    closed_days: 90,
    columns: [
      column(DEMO, [deal('d1', 'Attestro Kontroll', DEMO), deal('d2', 'Attestro Bas', DEMO)]),
      column(QUOTE, [], { other_currency: 1 }),
      column(LOST, [], { count: 2 }),
    ],
  };
}

const BOARD = '/api/o/exempel/deals/board';

function mock(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/meta/deal': () => Response.json(META),
    'GET /api/o/exempel/pipelines': () => Response.json({ pipelines: [] }),
    [`GET ${BOARD}`]: () => Response.json(board()),
    ...extra,
  });
}

function moveCalls(fetchMock: ReturnType<typeof mock>) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => init?.method === 'POST' && String(url).endsWith('/move'),
  );
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('sv');
});

describe('moveLogic', () => {
  it('finds the neighbours among the other cards', () => {
    const cards = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    expect(neighbours(cards, 'c', 1)).toEqual({ after_id: 'a', before_id: 'b' });
    expect(neighbours(cards, 'a', 0)).toEqual({ before_id: 'b' });
    expect(neighbours(cards, 'x', 3)).toEqual({ after_id: 'c' });
    expect(neighbours([], 'x', 0)).toEqual({});
  });

  it('moves a card optimistically with counts and Årsvärde', () => {
    const before = board();
    const moving = before.columns[0]!.cards[1]!;
    const after = applyMove(before, moving, { stageId: QUOTE.id, index: 0 });
    expect(after.columns[0]!.cards.map((c) => c.id)).toEqual(['d1']);
    expect(after.columns[0]!.count).toBe(1);
    expect(after.columns[0]!.annualized_minor).toBe(1188000);
    expect(after.columns[1]!.cards.map((c) => [c.id, c.stage_id])).toEqual([['d2', QUOTE.id]]);
    expect(after.columns[1]!.annualized_minor).toBe(1188000);
    // Into a collapsed closed column: counted, no card.
    const lost = applyMove(before, moving, { stageId: LOST.id, index: 0 });
    expect(lost.columns[2]!.count).toBe(3);
    expect(lost.columns[2]!.cards).toEqual([]);
  });

  it('counts days in the stage and flags a passed close date on open deals', () => {
    expect(daysSince('2026-11-28T12:00:00Z', new Date('2026-12-01T13:00:00Z'))).toBe(3);
    const open = deal('d', 'X', DEMO, { expected_close_date: '2026-11-30' });
    expect(isOverdue(open, '2026-12-01')).toBe(true);
    expect(isOverdue(open, '2026-11-30')).toBe(false);
    expect(
      isOverdue(deal('d', 'X', LOST, { expected_close_date: '2026-11-01' }), '2026-12-01'),
    ).toBe(false);
  });

  it('keeps layout, pipeline and Visa stängda in views and the URL', () => {
    const base = stateOf({ version: 1, layout: 'kanban', pipeline_id: 'p2', show_closed: true }, [
      'name',
    ]);
    expect([base.layout, base.pipelineId, base.showClosed]).toEqual(['kanban', 'p2', true]);
    const state = withOverrides(base, new URLSearchParams('layout=table&pipeline=p3&closed=0'));
    expect([state.layout, state.pipelineId, state.showClosed]).toEqual(['table', 'p3', false]);
    expect(
      configOf({ ...base, pipelineId: null }, {}, { version: 1, pipeline_id: 'p2' }),
    ).toMatchObject({
      layout: 'kanban',
      show_closed: true,
    });
    expect(
      configOf({ ...base, pipelineId: null }, {}, { version: 1, pipeline_id: 'p2' }),
    ).not.toHaveProperty('pipeline_id');
  });
});

describe('KanbanBoard', () => {
  it('shows columns with counts, Årsvärde and cards, and switches back to the table', async () => {
    mock({
      'GET /api/o/exempel/records/deal': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    });
    const { router } = renderApp('/o/exempel/deals?layout=kanban');

    const demo = await screen.findByRole('region', { name: /Demo genomförd/ });
    expect(within(demo).getByText('2')).toBeInTheDocument();
    expect(within(demo).getByText(/Årsvärde 23\s760\skr/)).toBeInTheDocument();
    expect(within(demo).getAllByText('Örebro Bygg AB')).toHaveLength(2);
    expect(within(demo).getAllByText(/990\skr\/mån/)).toHaveLength(2);
    expect(within(demo).getAllByText('3 dagar i steget')).toHaveLength(2);
    const quote = screen.getByRole('region', { name: /Offert skickad/ });
    // Written out under the sum, not only a tooltip (#334).
    expect(
      within(quote).getByText('1 affär i annan valuta än SEK räknas inte med'),
    ).toBeInTheDocument();
    // Lost is collapsed: its count, no cards.
    expect(
      within(screen.getByRole('region', { name: /Förlorad/ })).getByText('2'),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Tabell' }));
    await waitFor(() => expect(router.state.location.search).not.toContain('layout=kanban'));
  });

  it('shows Nästa uppföljning on cards: red when overdue, Ingen uppföljning when missing', async () => {
    const late = deal('d1', 'Attestro Kontroll', DEMO, { next_follow_up_date: '2026-01-05' });
    const ahead = deal('d2', 'Attestro Bas', DEMO, { next_follow_up_date: '2099-12-04' });
    const none = deal('d3', 'Attestro Plus', DEMO, { next_follow_up_date: null });
    const lost = deal('d4', 'Attestro Gammal', LOST, { next_follow_up_date: null });
    mock({
      [`GET ${BOARD}`]: () =>
        Response.json({
          ...board(),
          show_closed: true,
          columns: [column(DEMO, [late, ahead, none]), column(LOST, [lost])],
        }),
    });
    renderApp('/o/exempel/deals?layout=kanban');

    const demo = await screen.findByRole('region', { name: /Demo genomförd/ });
    expect(within(demo).getByText('Följ upp 5 jan')).toHaveClass('kanban-card__follow-up--late');
    expect(within(demo).getByText('Följ upp 4 dec')).not.toHaveClass(
      'kanban-card__follow-up--late',
    );
    expect(within(demo).getAllByText('Ingen uppföljning')).toHaveLength(1);
    // A lost deal needs no next step.
    expect(
      within(screen.getByRole('region', { name: /Förlorad/ })).queryByText('Ingen uppföljning'),
    ).toBeNull();
  });

  it('flags overdue follow-ups the same way in the English UI (#395)', async () => {
    // "today" was "14 Dec 2026" in English, compared as a string with ISO dates.
    const late = deal('d1', 'Attestro Kontroll', DEMO, { next_follow_up_date: '2026-01-05' });
    const ahead = deal('d2', 'Attestro Bas', DEMO, { next_follow_up_date: '2099-12-04' });
    mock({
      'GET /api/auth/session': englishSession,
      [`GET ${BOARD}`]: () => Response.json({ ...board(), columns: [column(DEMO, [late, ahead])] }),
    });
    renderApp('/o/exempel/deals?layout=kanban');

    const demo = await screen.findByRole('region', { name: /Demo genomförd/ });
    expect(within(demo).getByText(/5 Jan/)).toHaveClass('kanban-card__follow-up--late');
    expect(within(demo).getByText(/4 Dec/)).not.toHaveClass('kanban-card__follow-up--late');
  });

  it('flags a deal whose contact is suppressed with "Spärrad för utskick" (#139)', async () => {
    const contact = (name: string, suppressed: boolean) => ({
      id: name,
      name,
      deleted: false,
      do_not_contact: false,
      newsletter_suppressed: suppressed,
    });
    const blocked = deal('d1', 'Attestro Kontroll', DEMO, {
      primary_contact_id: 'Per Holm',
      primary_contact: contact('Per Holm', true),
    });
    const fine = deal('d2', 'Attestro Bas', DEMO, {
      primary_contact_id: 'Åsa Öberg',
      primary_contact: contact('Åsa Öberg', false),
    });
    mock({
      [`GET ${BOARD}`]: () =>
        Response.json({ ...board(), columns: [column(DEMO, [blocked, fine])] }),
    });
    renderApp('/o/exempel/deals?layout=kanban');

    const demo = await screen.findByRole('region', { name: /Demo genomförd/ });
    expect(within(demo).getAllByText('Spärrad för utskick')).toHaveLength(1);
    expect(within(demo).getByText('Per Holm')).toBeInTheDocument();
    expect(within(demo).queryByText('Åsa Öberg')).not.toBeInTheDocument();
  });

  it('sends Visa stängda to the server and shows the 90-day note', async () => {
    const fetchMock = mock();
    const { router } = renderApp('/o/exempel/deals?layout=kanban');
    fireEvent.click(await screen.findByLabelText('Visa stängda'));
    await waitFor(() => expect(router.state.location.search).toContain('closed=1'));
    expect(
      await screen.findByText('Visar affärer stängda de senaste 90 dagarna'),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes('show_closed=true'))).toBe(
        true,
      ),
    );
  });

  it('moves a card with Flytta till steg and its neighbours', async () => {
    const fetchMock = mock({
      'POST /api/o/exempel/deals/d2/move': () =>
        Response.json({ deal: deal('d2', 'Attestro Bas', QUOTE), warnings: [] }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    fireEvent.click(await screen.findByRole('button', { name: 'Fler val för Attestro Bas' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Offert skickad' }));

    await waitFor(() => expect(moveCalls(fetchMock)).toHaveLength(1));
    const body = JSON.parse(String(moveCalls(fetchMock)[0]![1]?.body)) as Record<string, unknown>;
    expect(body).toEqual({ stage_id: QUOTE.id, expected_updated_at: '2026-11-20T10:00:00+00:00' });
  });

  it('asks why a deal was lost, and Avbryt cancels the move', async () => {
    const fetchMock = mock({
      'POST /api/o/exempel/deals/d1/move': () =>
        Response.json({ deal: deal('d1', 'Attestro Kontroll', LOST), warnings: [] }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    fireEvent.click(await screen.findByRole('button', { name: 'Fler val för Attestro Kontroll' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Förlorad' }));
    expect(
      await screen.findByRole('dialog', { name: 'Varför förlorades affären?' }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));
    expect(moveCalls(fetchMock)).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'Fler val för Attestro Kontroll' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Förlorad' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'För dyrt' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(moveCalls(fetchMock)).toHaveLength(1));
    expect(JSON.parse(String(moveCalls(fetchMock)[0]![1]?.body))).toMatchObject({
      stage_id: LOST.id,
      lost_reason: 'För dyrt',
    });
  });

  it('rolls back and explains a conflicting move', async () => {
    mock({
      'POST /api/o/exempel/deals/d1/move': () =>
        Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    fireEvent.click(await screen.findByRole('button', { name: 'Fler val för Attestro Kontroll' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Offert skickad' }));
    expect(
      await screen.findByText('Affären har ändrats av någon annan – tavlan har uppdaterats.'),
    ).toBeInTheDocument();
    const demo = screen.getByRole('region', { name: /Demo genomförd/ });
    await waitFor(() => expect(within(demo).getByText('Attestro Kontroll')).toBeInTheDocument());
  });

  it('gives Läsare no menu and no dragging', async () => {
    mock({
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'read_only', title: null },
          permissions: ['records.read'],
        }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    expect(await screen.findAllByText('Attestro Kontroll')).not.toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Fler val för/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Flytta / })).not.toBeInTheDocument();
  });
});

describe('KanbanBoard on a phone (#132)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('moves a card with the visible Flytta till… menu', async () => {
    const fetchMock = mock({
      'POST /api/o/exempel/deals/d2/move': () =>
        Response.json({ deal: deal('d2', 'Attestro Bas', QUOTE), warnings: [] }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    const menu = await screen.findByRole('button', { name: 'Flytta till… – Attestro Bas' });
    expect(menu).toHaveTextContent('Flytta till…');
    fireEvent.click(menu);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Offert skickad' }));

    await waitFor(() => expect(moveCalls(fetchMock)).toHaveLength(1));
    // Column headers keep their count and Årsvärde.
    const demo = screen.getByRole('region', { name: /Demo genomförd/ });
    expect(within(demo).getByText(/Årsvärde/)).toBeInTheDocument();
  });

  it('shows the conflict toast when someone else moved the deal first', async () => {
    mock({
      'POST /api/o/exempel/deals/d1/move': () =>
        Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });
    renderApp('/o/exempel/deals?layout=kanban');
    fireEvent.click(
      await screen.findByRole('button', { name: 'Flytta till… – Attestro Kontroll' }),
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Flytta till Offert skickad' }));
    expect(
      await screen.findByText('Affären har ändrats av någon annan – tavlan har uppdaterats.'),
    ).toBeInTheDocument();
  });

  it('lets writers drag cards on a touch screen (long press, TouchSensor)', async () => {
    mock();
    renderApp('/o/exempel/deals?layout=kanban');
    const name = await screen.findByText('Attestro Kontroll');
    // #45 kept cards static on phones; now they are sortable, lifted by a 250 ms press.
    expect(name.closest('li')).not.toHaveAttribute('role');
    expect(
      within(name.closest('li')!).getByRole('button', { name: 'Flytta Attestro Kontroll' }),
    ).toHaveAttribute('aria-roledescription', 'flyttbart kort');
  });
});
