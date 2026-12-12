import type { ReactNode } from 'react';

import './table-scroll.css';

/**
 * A table that is wider than the screen scrolls inside this box, not the page (#290).
 * A focusable, labelled region, so the sideways scroll also works from the keyboard.
 */
export function TableScroll({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
      {children}
    </div>
  );
}
