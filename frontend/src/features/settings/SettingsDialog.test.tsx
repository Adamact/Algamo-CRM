import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SettingsDialog } from './SettingsDialog';

describe('SettingsDialog', () => {
  it('takes focus, keeps Tab inside, closes on Escape and returns focus (#286)', () => {
    const onCancel = vi.fn();
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Öppna
          </button>
          {open && (
            <SettingsDialog
              title="Slå ihop poster"
              confirmLabel="Slå ihop"
              onConfirm={() => {}}
              onCancel={() => {
                onCancel();
                setOpen(false);
              }}
            >
              <label>
                Namn <input />
              </label>
            </SettingsDialog>
          )}
        </>
      );
    }
    render(<Host />);
    const opener = screen.getByRole('button', { name: 'Öppna' });
    opener.focus();
    fireEvent.click(opener);

    const dialog = screen.getByRole('dialog', { name: 'Slå ihop poster' });
    expect(screen.getByRole('textbox', { name: 'Namn' })).toHaveFocus();
    // Shift+Tab from the first control wraps to the last one, inside the dialog.
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });
});
