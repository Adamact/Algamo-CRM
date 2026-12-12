import { fireEvent, render, screen } from '@testing-library/react';
import { useRef, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { useFocusTrap } from './useFocusTrap';

function Dialog({
  name,
  onClose,
  children,
}: {
  name: string;
  onClose: () => void;
  children?: React.ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useFocusTrap(panel, true, onClose);
  return (
    <div ref={panel} role="dialog" aria-label={name}>
      <button type="button">{`${name} första`}</button>
      <button type="button">{`${name} sista`}</button>
      {children}
    </div>
  );
}

describe('useFocusTrap', () => {
  it('focuses the first control, keeps Tab inside and closes on Escape, returning focus', () => {
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Öppna
          </button>
          {open && <Dialog name="A" onClose={() => setOpen(false)} />}
        </>
      );
    }
    render(<Host />);
    const opener = screen.getByRole('button', { name: 'Öppna' });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('button', { name: 'A första' })).toHaveFocus();

    screen.getByRole('button', { name: 'A sista' }).focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'A första' })).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it('lets only the dialog opened last handle Escape (#286)', () => {
    const closeOuter = vi.fn();
    function Host() {
      const [inner, setInner] = useState(false);
      return (
        <Dialog name="Yttre" onClose={closeOuter}>
          <button type="button" onClick={() => setInner(true)}>
            Öppna inre
          </button>
          {inner && <Dialog name="Inre" onClose={() => setInner(false)} />}
        </Dialog>
      );
    }
    render(<Host />);
    fireEvent.click(screen.getByRole('button', { name: 'Öppna inre' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Inre' })).toBeNull();
    expect(closeOuter).not.toHaveBeenCalled();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(closeOuter).toHaveBeenCalledTimes(1);
  });
});
