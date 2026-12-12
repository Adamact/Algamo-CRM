import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  DashboardKpis,
  Funnel,
  LeadSources,
  OverdueByMember,
  PipelineByStage,
  ReplyRate,
  SourceRow,
  StageBar,
} from '@/api/dashboard';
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

const FUNNEL: Funnel = {
  pipeline: PIPELINE,
  period: { key: 'this_month', start: '2026-12-01', end: '2026-12-31' },
  unit: 'company',
  include_inbound: false,
  last_step_label: 'Kund',
  min_units: 5,
  enough_data: true,
  steps: [
    { key: 'contacted', count: 10, of_top: 1, of_previous: null },
    { key: 'replied', count: 4, of_top: 0.4, of_previous: 0.4 },
    { key: 'meeting', count: 3, of_top: 0.3, of_previous: 0.75 },
    { key: 'offer', count: 2, of_top: 0.2, of_previous: 0.6667 },
    { key: 'won', count: 1, of_top: 0.1, of_previous: 0.5 },
  ],
  reply_rate: 0.4,
};

const REPLIES: ReplyRate = {
  contacted: 10,
  replied: 4,
  min_units: 5,
  enough_data: true,
  reply_rate: 0.4,
  attempts: [
    { key: 'first', reached: 10, replied: 2, rate: 0.2 },
    { key: 'follow_up_1', reached: 7, replied: 1, rate: 0.1429 },
    { key: 'follow_up_2', reached: 4, replied: 1, rate: null },
    { key: 'follow_up_3_plus', reached: 0, replied: 0, rate: null },
  ],
  median_working_days: 2,
  replies_measured: 4,
};

function source(value: string | null, label: string | null, contacted: number): SourceRow {
  return { value, label, contacted, replied: 1, meeting: 1, offer: 0, won: 0, reply_rate: null };
}

const SOURCES: LeadSources = {
  available: true,
  last_step_label: 'Kund',
  min_units: 5,
  rows: [source('google_search', 'Google-sökning', 3), source(null, null, 2)],
  total: { ...source(null, null, 5), replied: 2, meeting: 2, reply_rate: 0.4 },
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
    [`GET ${BASE}/funnel`]: () => Response.json(FUNNEL),
    [`GET ${BASE}/reply-rate`]: () => Response.json(REPLIES),
    [`GET ${BASE}/lead-sources`]: () => Response.json(SOURCES),
    [`GET ${BASE}/goals`]: () => Response.json({ today: '2026-12-08', goals: [] }),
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

  it('shows the funnel, the replies and Per källa, and lists the units of a step', async () => {
    const { container, fetchMock } = open('/o/exempel/oversikt', {
      [`GET ${BASE}/funnel/units`]: () =>
        Response.json({
          step: 'replied',
          total: 2,
          truncated: false,
          units: [
            { type: 'company', id: 'c1', name: 'Bolag 1 AB', inbound: false, since: '' },
            { type: 'person', id: 'p9', name: 'Åsa Öberg', inbound: true, since: '' },
          ],
        }),
    });
    const funnel = await screen.findByRole('region', { name: 'Tratt' });
    const steps = await within(funnel).findAllByRole('button', { name: /Visa listan/ });
    expect(steps).toHaveLength(5);
    // The visible text is the name, the rates included: no aria-label hides them (#291).
    for (const step of steps) expect(step).not.toHaveAttribute('aria-label');
    expect(
      within(funnel).getByRole('button', { name: 'Kontaktade: 10. Visa listan' }),
    ).toBeInTheDocument();
    expect(
      within(funnel).getByRole('button', {
        name: /^Svarat: 4, 40\s% från föregående · 40\s% av kontaktade\. Visa listan$/,
      }),
    ).toBeInTheDocument();
    expect(
      within(funnel).getByText(/^75\s% från föregående · 30\s% av kontaktade$/),
    ).toBeInTheDocument();
    expect(calls(fetchMock, `${BASE}/funnel`)[0]).toBe('owner=all&period=this_month');

    // The definition is on the card: "ever reached", so a lost deal still counts.
    expect(within(funnel).getByText(/någon gång har nått steget/)).toBeInTheDocument();

    const replies = screen.getByRole('region', { name: 'Svar' });
    expect(within(replies).getByText(/^40\s%$/)).toBeInTheDocument();
    expect(within(replies).getByText(/andelen kontaktade som har svarat/)).toBeInTheDocument();
    expect(within(replies).getByText('2 arbetsdagar')).toBeInTheDocument();
    expect(within(replies).getByText(/^1 av 7 · 14\s%$/)).toBeInTheDocument();
    expect(within(replies).getByText('1 av 4')).toBeInTheDocument();

    const sources = screen.getByRole('region', { name: 'Per källa' });
    const rows = within(sources).getAllByRole('row');
    expect(rows.map((row) => row.querySelector('th')?.textContent)).toEqual([
      'Källa',
      'Google-sökning',
      'Okänd',
      'Totalt',
    ]);

    fireEvent.click(steps[1]!);
    const sheet = await screen.findByRole('dialog', { name: 'Svarat (4)' });
    expect(await within(sheet).findByRole('link', { name: 'Bolag 1 AB' })).toHaveAttribute(
      'href',
      '/o/exempel/companies/c1',
    );
    expect(within(sheet).getByRole('link', { name: 'Åsa Öberg' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p9',
    );
    expect(within(sheet).getByText('Inkommande')).toBeInTheDocument();
    expect(calls(fetchMock, `${BASE}/funnel/units`)[0]).toBe(
      'owner=all&period=this_month&step=replied',
    );
    await expectNoA11yViolations(container);
    fireEvent.click(within(sheet).getByRole('button', { name: 'Stäng' }));

    // Räkna per Kontaktperson and inbound leads go to every funnel widget.
    fireEvent.click(within(funnel).getByRole('button', { name: 'Kontaktperson' }));
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/funnel`)).toContain(
        'owner=all&period=this_month&unit=contact',
      ),
    );
    fireEvent.click(within(funnel).getByRole('checkbox', { name: 'Inkludera inkommande leads' }));
    await waitFor(() =>
      expect(calls(fetchMock, `${BASE}/reply-rate`)).toContain(
        'owner=all&period=this_month&unit=contact&inbound=true',
      ),
    );
  });

  it('hides the rates below five contacted and shows the empty funnel', async () => {
    const few: Funnel = {
      ...FUNNEL,
      enough_data: false,
      reply_rate: null,
      steps: FUNNEL.steps.map((step, index) => ({
        ...step,
        count: [4, 2, 0, 0, 0][index]!,
        of_top: null,
        of_previous: null,
      })),
    };
    open('/o/exempel/oversikt', {
      [`GET ${BASE}/funnel`]: () => Response.json(few),
      [`GET ${BASE}/reply-rate`]: () =>
        Response.json({ ...REPLIES, contacted: 0, replied: 0, enough_data: false }),
    });
    const funnel = await screen.findByRole('region', { name: 'Tratt' });
    expect(
      await within(funnel).findByText('För lite data – minst 5 kontaktade behövs'),
    ).toBeInTheDocument();
    expect(within(funnel).queryByText(/från föregående/)).not.toBeInTheDocument();
    fireEvent.click(within(funnel).getByRole('checkbox', { name: 'Visa som tabell' }));
    const cells = within(funnel).getAllByRole('row')[2]!.querySelectorAll('td');
    expect([...cells].map((cell) => cell.textContent)).toEqual(['2', '–', '–']);
    const replies = screen.getByRole('region', { name: 'Svar' });
    expect(within(replies).getByText('Inga utskick under perioden')).toBeInTheDocument();
  });

  it('is in the sidebar', async () => {
    open('/o/exempel/oversikt');
    expect(await screen.findByRole('link', { name: 'Översikt' })).toHaveAttribute(
      'href',
      '/o/exempel/oversikt',
    );
  });
});

describe('Översikt → Mål (#99)', () => {
  it('shows one widget per goal below the funnel, whatever the filter bar says', async () => {
    const { fetchMock } = open('/o/exempel/oversikt?period=forra-manaden', {
      [`GET ${BASE}/goals`]: () =>
        Response.json({
          today: '2026-12-08',
          goals: [
            {
              id: 'g1',
              name: 'Sponsring säsong 2026/27',
              pipeline: { id: 'p2', name: 'Sponsring' },
              period_start: '2026-07-01',
              period_end: '2027-06-30',
              currency: 'SEK',
              target_minor: 60_000_000,
              include_in_kind: true,
              secured_minor: 41_200_000,
              segments: { money: 30_000_000, product: 11_200_000, service: 0, discount: 0 },
              in_pipeline_minor: 0,
              percent: 69,
              remaining_minor: 18_800_000,
              status: 'active',
              days_left: 205,
              latest: [],
              other_currency: [],
            },
          ],
        }),
    });
    const card = await screen.findByRole('region', { name: 'Sponsring säsong 2026/27' });
    expect(within(card).getByText(`412 000 kr av 600 000 kr säkrat (69 %)`)).toBeInTheDocument();
    expect(within(card).getByText(/Sponsring$/)).toBeInTheDocument();
    // The goals take no filters: their own pipeline and period decide.
    expect(calls(fetchMock, `${BASE}/goals`)).toEqual(['']);
  });
});
