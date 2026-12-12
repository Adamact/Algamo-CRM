import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { GoalProgress } from '@/api/goals';
import { expectNoA11yViolations } from '@/test/a11y';

import { GoalWidgets } from './GoalWidget';

const KR = 100;
// Testing Library compares text with its whitespace (no-break spaces too) collapsed.
const money = (kr: number) => `${kr.toLocaleString('sv-SE').replace(/\s/g, ' ')} kr`;

function goal(extra: Partial<GoalProgress> = {}): GoalProgress {
  return {
    id: 'g1',
    name: 'Sponsring säsong 2026/27',
    pipeline: null,
    period_start: '2026-07-01',
    period_end: '2027-06-30',
    currency: 'SEK',
    target_minor: 600_000 * KR,
    include_in_kind: true,
    secured_minor: 412_000 * KR,
    segments: { money: 300_000 * KR, product: 112_000 * KR, service: 0, discount: 0 },
    in_pipeline_minor: 50_000 * KR,
    percent: 69,
    remaining_minor: 188_000 * KR,
    status: 'active',
    days_left: 143,
    latest: [
      {
        deal_id: 'd1',
        name: 'Ängsbacka AB: Guld',
        company_name: 'Ängsbacka AB',
        value_minor: 212_000 * KR,
        closed_on: '2026-11-15',
      },
    ],
    other_currency: [{ currency: 'EUR', count: 2 }],
    ...extra,
  };
}

function open(goals: GoalProgress[]) {
  return render(<GoalWidgets goals={goals} />);
}

describe('Mål on Översikt (#99)', () => {
  it('shows secured against the goal, the parts, what is left and the latest deals', async () => {
    const { container } = open([goal()]);
    const card = screen.getByRole('region', { name: 'Sponsring säsong 2026/27' });
    const summary = `${money(412_000)} av ${money(600_000)} säkrat (69 %)`;
    expect(within(card).getByText(summary)).toBeInTheDocument();
    expect(within(card).getByRole('img').getAttribute('aria-label')?.replace(/\s/g, ' ')).toBe(
      summary,
    );
    const legend = (card.querySelector('.goal-widget__legend')?.textContent ?? '').replace(
      /\s/g,
      ' ',
    );
    expect(legend).toContain(`Pengar ${money(300_000)}`);
    expect(legend).toContain(`Produkter ${money(112_000)}`);
    expect(legend).toContain(`I pipeline (viktat) ${money(50_000)}`);
    expect(within(card).getByText(`Kvar: ${money(188_000)} · 143 dagar kvar`)).toBeInTheDocument();
    expect(within(card).getByText('Ej inräknat: 2 affärer i EUR')).toBeInTheDocument();
    expect(within(card).getByText('2026-07-01 – 2027-06-30 · Alla pipelines')).toBeInTheDocument();
    expect(within(card).getByText('Ängsbacka AB')).toBeInTheDocument();
    expect(within(card).getByText(money(212_000))).toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it('says when the goal is reached, the period ended, or only money counts', async () => {
    open([
      goal({
        id: 'g2',
        name: 'Vunnet Q1 2027',
        secured_minor: 672_000 * KR,
        segments: { money: 672_000 * KR, product: 0, service: 0, discount: 0 },
        percent: 112,
        remaining_minor: 0,
      }),
      goal({
        id: 'g3',
        name: 'Förra säsongen',
        status: 'ended',
        days_left: null,
        include_in_kind: false,
        secured_minor: 300_000 * KR,
        percent: 50,
        remaining_minor: 300_000 * KR,
        in_pipeline_minor: 0,
        other_currency: [],
        latest: [],
      }),
    ]);
    const reached = screen.getByRole('region', { name: 'Vunnet Q1 2027' });
    expect(within(reached).getByText(`Målet är nått (112 %)`)).toBeInTheDocument();
    expect(within(reached).queryByText(/^Kvar:/)).not.toBeInTheDocument();
    // Above 100 % the bar is full: the money segment takes the whole width.
    const bar = within(reached).getByRole('img');
    expect((bar.firstElementChild as HTMLElement).style.width).toBe('100%');

    const ended = screen.getByRole('region', { name: /Förra säsongen/ });
    expect(within(ended).getByText('Endast pengar')).toBeInTheDocument();
    expect(
      within(ended).getByText(`Kvar: ${money(300_000)} · Perioden är slut`),
    ).toBeInTheDocument();
    expect(within(ended).queryByText(/Produkter/)).not.toBeInTheDocument();
    expect(within(ended).queryByText(/I pipeline/)).not.toBeInTheDocument();
    expect(within(ended).getByText('Inget säkrat än under perioden.')).toBeInTheDocument();
  });

  it('shows nothing without goals', () => {
    const { container } = open([]);
    expect(container).toBeEmptyDOMElement();
  });
});
