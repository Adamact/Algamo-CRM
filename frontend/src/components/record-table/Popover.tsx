import { type HTMLAttributes, useLayoutEffect, useRef, useState } from 'react';

/** Room kept between a popover and the window's right edge. */
const EDGE = 8;

/**
 * A toolbar popover, placed in a `.record-table__popover-anchor` and rendered only while
 * open. It opens under its button's left edge; when that would run past the window's
 * right edge (a wrapped toolbar puts Filter at the far right) it opens under the right
 * edge instead (#281). Measured once on open, before paint, so it never flickers.
 */
export function Popover({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  const ref = useRef<HTMLDivElement>(null);
  const [alignEnd, setAlignEnd] = useState(false);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const { right } = element.getBoundingClientRect();
    if (right > document.documentElement.clientWidth - EDGE) setAlignEnd(true);
  }, []);

  const classes = ['record-table__popover', alignEnd && 'record-table__popover--end', className];
  return <div ref={ref} className={classes.filter(Boolean).join(' ')} {...props} />;
}
