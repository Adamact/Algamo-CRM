import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { DashboardKpis, OverdueByMember, PipelineByStage, StageBar } from '@/api/dashboard';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockMatchMedia, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

type Handlers = NonNullable<Parameters<typeof signedInMember>[1]>;

const BASE = '/api/o/exempel/dashboard';
const NBSP = ' ';

function stage(key: string, name: string, extra: Partial<StageBar> = {}): StageBar {
  return {
    id: `s-${key}`,
    key,
    name,
    category: 'open',
    probability: 50,
    color: null,
    count: 0,
    value_minor: 0,
    weighted_minor: 0,
    other_currency: [],
    ...extra,
  };
}

const PIPELINE = { id: 'p1', name: 'Försäljning', kind: 'sales' as const, currency: 'SEK' };

const BY_STAGE: PipelineByStage = {
  pipeline: PIPELINE,
  closed_days: 90,
  stages: [
    stage('new_lead', 'Ny lead', { count: 3, value_minor: 1_200_000, weighted_minor: 120_000 }),
    stage('quote_sent', 'Offert skickad', {
      count: 7,
      value_minor: 8_316_000,
      weighted_minor: 4_158_000,
      other_currency: [{ currency: 'EUR', count: 2 }],
    }),
    stage('won', 'Vunnen', { category: 'won', count: 4, value_minor: 990_000 }),
    stage('lost', 'Förlorad', { category: 'lost', count: 1, value_minor: 10_000 }),
  ],
};

const KPIS: DashboardKpis = {
  pipeline: PIPELINE,
  period: { key: 'this_month', start: '2026-12-01', end: '2026-12-31' },
  open_value_minor: 9_516_000,
  open_count: 10,
  open_other_currency: [{ currency: 'EUR', count: 2 }],
  won_value_minor: 990_000,
  won_count: 4,
  won_other_currency: [],
  follow_ups_overdue: 3,
  follow_ups_today: 2,
};

const OVERDUE: OverdueByMember = {
  today: '2026-12-08',
  members: [
    {
      user_id: 'u2',
      name: 'Erik Lund',
      initials: 'EL',
      active: true,
      overdue: 5,
      oldest_working_days: 12,
      today: 1,
      overdue_tasks: 2,
    },
    {
      user_id: 'u9',
      name: 'Karin Ek',
      initials: 'KE',
      active: false,
      overdue: 1,
      oldest_working_days: 30,
      today: 0,
      overdue_tasks: 0,
    },
  ],
};

function open(path: string, handlers: Handlers = {}) {
  const fetchMock = signedInMember('production', {
    'GET /api/o/exempel/pipelines': () =>
      Response.json({
        pipelines: [
          { ...PIPELINE, is_default: true, stages: [] },
          {
            id: 'p2',
            name: 'Sponsring',
            kind: 'sponsorship',
            currency: 'SEK',
            is_default: false,
            stages: [],
          },
        ],
      }),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [
          { id: 'u1', name: 'Anna Berg', email: 'anna@example.com', initials: 'AB' },
          { id: 'u2', name: 'Erik Lund', email: 'erik@example.com', initials: 'EL' },
        ],
      }),
    [`GET ${BASE}/kpis`]: () => Response.json(KPIS),
    [`GET ${BASE}/pipeline`]: () => Response.json(BY_STAGE),
    [`GET ${BASE}/overdue-by-member`]: () => Response.json(OVERDUE),
    ...handlers,
  });
  const app = renderApp(path);
  return { ...app, fetchMock };
}

function calls(fetchMock: ReturnType<typeof signedInMember>, path: string) {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith(path))
    .map((url) => new URL(url, 'http://localhost').searchParams.toString());
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Översikt', () => {
  it('shows the tiles, the stages as a table and the overdue follow-ups per member', async () => {
    const { container, fetchMock } = open('/o/exempel/oversikt?tabell=1');

    expect(await screen.findByRole('heading', { level: 1, name: 'Översikt' })).toBeVisible();
    const tiles = screen.getByRole('region', { name: 'Nyckeltal' });
    expect(await within(tiles).findByText('95 160 kr')).toBeInTheDocument();
    expect(within(tiles).getByText('10')).toBeInTheDocument();
    expect(within(tiles).getByText('Ej inräknat: 2 affärer i EUR')).toBeInTheDocument();
    expect(within(tiles).getByText('4 affärer · 2026-12-01 – 2026-12-31')).toBeInTheDocument();
    expect(
      within(tiles).getByRole('link', { name: 'Följ upp idag: 5 uppföljningar' }),
    ).toHaveAttribute('href', '/o/exempel/follow-ups?ansvarig=alla');
    expect(within(tiles).getByText('3 försenade · 2 idag')).toBeInTheDocument();

    // Pipeline per steg as a table: won and lost hidden until "Visa vunna/förlorade".
    const chart = screen.getByRole('region', { name: /Pipeline per steg/ });
    expect(within(chart).getByText('Nuläge')).toBeInTheDocument();
    const rows = within(chart).getAllByRole('row').slice(1);
    expect(rows.map((row) => row.textContent)).toEqual([
      `Ny lead312${NBSP}000${NBSP}kr1${NBSP}200${NBSP}kr`,
      `Offert skickad783${NBSP}160${NBSP}kr41${NBSP}580${NBSP}kr`,
    ]);
    const quote = within(chart).getByRole('link', { name: 'Offert skickad' });
    const href = new URL(quote.getAttribute('href')!, 'http://localhost');
    expect(href.pathname).toBe('/o/exempel/deals');
    expect(href.searchParams.get('layout')).toBe('table');
    expect(JSON.parse(href.searchParams.get('f')!)).toEqual([
      { field: 'stage_id', op: 'is', value: 's-quote_sent' },
    ]);
    expect(within(chart).getByText('Ej inräknat: 2 affärer i EUR')).toBeInTheDocument();
    fireEvent.click(within(chart).getByRole('checkbox', { name: 'Visa vunna/förlorade' }));
    expect(await within(chart).findByRole('link', { name: 'Vunnen' })).toBeInTheDocument();
    expect(within(chart).getByRole('link', { name: 'Förlorad' })).toBeInTheDocument();

    const overdue = screen.getByRole('region', { name: 'Försenade uppföljningar per användare' });
    const memberRows = within(overdue).getAllByRole('row').slice(1);
    expect(memberRows.map((row) => row.querySelector('th')?.textContent)).toEqual([
      'Erik Lund',
      'Karin EkInaktiv',
    ]);
    expect(
      within(memberRows[0]!)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['5', '12', '1', '2', 'Överlämna ansvar']);
    expect(within(overdue).getByRole('link', { name: 'Erik Lund' })).toHaveAttribute(
      'href',
      '/o/exempel/follow-ups?ansvarig=u2&sektion=forsenade',
    );
    expect(
      within(overdue).getByRole('link', { name: 'Överlämna ansvar från Karin Ek' }),
    ).toHaveAttribute('href', '/o/exempel/settings/members/u9/handover');

    expect(calls(fetchMock, `${BASE}/kpis`)[0]).toBe('owner=all&period=this_month');
    await expectNoA11yViolations(container);
  });

  it('applies Ansvarig to every widget and the period only to the tiles', async () => {
    const { fetchMock } = open('/o/exempel/oversikt?tabell=1');
    await screen.findByRole('link', { name: 'Offert skickad' });

    fireEvent.change(screen.getByLabelText('Ansvarig'), { target: { value: 'jag' } });
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/pipeline`)).toContain('owner=me&period=this_month'),
    );
    expect(calls(fetchMock, `${BASE}/overdue-by-member`)).toContain('owner=me&period=this_month');
    expect(calls(fetchMock, `${BASE}/kpis`)).toContain('owner=me&period=this_month');
    const quote = screen.getByRole('link', { name: 'Offert skickad' });
    const filters = JSON.parse(
      new URL(quote.getAttribute('href')!, 'http://localhost').searchParams.get('f')!,
    ) as unknown;
    expect(filters).toEqual([
      { field: 'stage_id', op: 'is', value: 's-quote_sent' },
      { field: 'owner_user_id', op: 'me' },
    ]);

    const pipelineCalls = calls(fetchMock, `${BASE}/pipeline`).length;
    fireEvent.change(screen.getByLabelText('Period'), { target: { value: 'i-ar' } });
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/kpis`)).toContain('owner=me&period=this_year'),
    );
    expect(calls(fetchMock, `${BASE}/pipeline`)).toHaveLength(pipelineCalls);

    // Anpassad waits for both dates before it asks.
    fireEvent.change(screen.getByLabelText('Period'), { target: { value: 'anpassad' } });
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Välj både från- och till-datum för Vunnet i perioden.',
    );
    fireEvent.change(screen.getByLabelText('Från'), { target: { value: '2026-01-01' } });
    fireEvent.change(screen.getByLabelText('Till'), { target: { value: '2026-03-31' } });
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/kpis`)).toContain(
        'owner=me&period=custom&from=2026-01-01&to=2026-03-31',
      ),
    );

    fireEvent.change(screen.getByLabelText('Pipeline'), { target: { value: 'p2' } });
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/pipeline`)).toContain(
        'pipeline_id=p2&owner=me&period=this_month',
      ),
    );
  });

  it('shows the stages as a list at phone width and switches the measure', async () => {
    mockMatchMedia(true);
    open('/o/exempel/oversikt');
    const chart = await screen.findByRole('region', { name: /Pipeline per steg/ });
    const quote = await within(chart).findByRole('link', { name: /Offert skickad/ });
    expect(quote).toHaveTextContent('Offert skickad7');

    fireEvent.click(within(chart).getByRole('button', { name: 'Värde' }));
    expect(within(chart).getByRole('button', { name: 'Värde' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(chart).getByRole('link', { name: /Offert skickad/ })).toHaveTextContent(
      'Offert skickad83 160 kr',
    );
    fireEvent.click(within(chart).getByRole('button', { name: 'Viktat värde' }));
    expect(within(chart).getByRole('link', { name: /Offert skickad/ })).toHaveTextContent(
      'Offert skickad41 580 kr',
    );
  });

  it('shows the empty states and offers Skapa affär', async () => {
    open('/o/exempel/oversikt', {
      [`GET ${BASE}/pipeline`]: () =>
        Response.json({ ...BY_STAGE, stages: BY_STAGE.stages.map((s) => ({ ...s, count: 0 })) }),
      [`GET ${BASE}/overdue-by-member`]: () => Response.json({ today: '2026-12-08', members: [] }),
    });

    expect(await screen.findByText('Inga affärer ännu')).toBeInTheDocument();
    expect(await screen.findByText('Inga försenade uppföljningar')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa affär' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('hides Överlämna ansvar from members who may not hand over', async () => {
    open('/o/exempel/oversikt', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: ['records.read', 'records.write', 'handover.own'],
        }),
    });
    const overdue = await screen.findByRole('region', {
      name: 'Försenade uppföljningar per användare',
    });
    await within(overdue).findByRole('link', { name: 'Erik Lund' });
    expect(within(overdue).queryByText('Överlämna ansvar')).not.toBeInTheDocument();
  });

  it('is in the sidebar', async () => {
    open('/o/exempel/oversikt');
    expect(await screen.findByRole('link', { name: 'Översikt' })).toHaveAttribute(
      'href',
      '/o/exempel/oversikt',
    );
  });
});
