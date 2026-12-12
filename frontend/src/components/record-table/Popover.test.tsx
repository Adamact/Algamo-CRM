import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Popover } from './Popover';

function placeAt(right: number) {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    right,
  } as DOMRect);
  vi.spyOn(document.documentElement, 'clientWidth', 'get').mockReturnValue(1000);
}

describe('Popover', () => {
  afterEach(() => vi.restoreAllMocks());

  it('opens under the left edge when it fits', () => {
    placeAt(900);
    render(<Popover role="dialog" aria-label="Lägg till filter" />);
    const popover = screen.getByRole('dialog', { name: 'Lägg till filter' });
    expect(popover).toHaveClass('record-table__popover');
    expect(popover).not.toHaveClass('record-table__popover--end');
  });

  it('opens under the right edge when it would leave the window (#281)', () => {
    placeAt(1100);
    render(<Popover role="dialog" aria-label="Lägg till filter" className="extra" />);
    const popover = screen.getByRole('dialog', { name: 'Lägg till filter' });
    expect(popover).toHaveClass('record-table__popover', 'record-table__popover--end', 'extra');
  });
});
