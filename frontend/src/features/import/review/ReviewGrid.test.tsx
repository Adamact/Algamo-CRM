import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { StagedRow } from '@/api/imports';

import { type LabeledColumn, ReviewGrid, ROW_HEIGHT } from './ReviewGrid';

const COLUMNS: LabeledColumn[] = [
  { field: 'name', label: 'Namn', target: { field: 'name', type: 'text', custom: false } },
];

function rows(count: number): StagedRow[] {
  return Array.from({ length: count }, (_, i) => ({
    id: `r${i}`,
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: i + 2,
    entity_type: 'company',
    group_key: `g${i}`,
    values: { name: `Företag ${i + 2}` },
    issues: [],
    status: 'valid',
    planned_action: null,
    updated_at: '2026-12-08T10:00:00Z',
  }));
}

function renderGrid(count: number, fetchNextPage = vi.fn(), hasNextPage = false) {
  render(
    <ReviewGrid
      caption="Rader att granska: Företag"
      rows={rows(count)}
      columns={COLUMNS}
      members={[]}
      sourceLabel={null}
      readOnly={false}
      hasNextPage={hasNextPage}
      isFetchingNextPage={false}
      fetchNextPage={fetchNextPage}
      onSave={vi.fn()}
      onToggleExcluded={vi.fn()}
    />,
  );
  return fetchNextPage;
}

function bodyRows(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>('tbody tr[aria-rowindex]')];
}

describe('ReviewGrid (#58)', () => {
  it('renders only the rows in view of 10 000, and the window follows the scroll', () => {
    renderGrid(10_000);
    const first = bodyRows();
    expect(first.length).toBeLessThan(40);
    expect(first[0]?.textContent).toContain('Företag 2');

    const scroller = screen.getByRole('region', { name: 'Rader att granska: Företag' });
    scroller.scrollTop = 5_000 * ROW_HEIGHT;
    fireEvent.scroll(scroller);
    const later = bodyRows();
    expect(later.length).toBeLessThan(40);
    expect(later.map((row) => row.textContent).join()).toContain('Företag 5002');
    expect(later.map((row) => row.textContent).join()).not.toContain('Företag 2,');
    // The spacers keep the scroll height of all rows.
    const spacers = [...document.querySelectorAll<HTMLElement>('.import-review__spacer')];
    const spacerHeight = spacers.reduce((sum, row) => sum + parseInt(row.style.height, 10), 0);
    expect(spacerHeight + later.length * ROW_HEIGHT).toBe(10_000 * ROW_HEIGHT);
  });

  it('asks for the next page only near the end of the loaded rows', () => {
    const fetchNextPage = renderGrid(200, vi.fn(), true);
    expect(fetchNextPage).not.toHaveBeenCalled();

    const scroller = screen.getByRole('region', { name: 'Rader att granska: Företag' });
    scroller.scrollTop = 150 * ROW_HEIGHT;
    fireEvent.scroll(scroller);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });
});
