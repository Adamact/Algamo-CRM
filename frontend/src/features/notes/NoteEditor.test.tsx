import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import '@/i18n';

import { EMPTY_BODY, NoteEditor } from './NoteEditor';

describe('NoteEditor', () => {
  it('adds no runtime <style> element, which the CSP would block (#194)', async () => {
    render(<NoteEditor value={EMPTY_BODY} label="Anteckning" />);

    expect(await screen.findByRole('textbox', { name: 'Anteckning' })).toBeInTheDocument();
    expect(document.querySelector('style[data-tiptap-style]')).toBeNull();
  });
});
