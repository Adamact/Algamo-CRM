import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { DPA, parseLegalDocument, SUBPROCESSORS } from '@/legal/documents';
import { LegalMarkdown } from '@/legal/LegalMarkdown';

function show(body: string) {
  const router = createMemoryRouter([{ path: '/', element: <LegalMarkdown body={body} /> }]);
  return render(<RouterProvider router={router} />);
}

describe('parseLegalDocument', () => {
  it('reads the front matter of the documents in docs/legal/', () => {
    expect(DPA.version).toBe('1.0');
    expect(DPA.body.startsWith('\n# Personuppgiftsbiträdesavtal')).toBe(true);
    expect(SUBPROCESSORS.changedAt).toBe('2026-12-10');
  });

  it('refuses a document without front matter or version', () => {
    expect(() => parseLegalDocument('# Rubrik\n')).toThrow();
    expect(() => parseLegalDocument('---\nchanged_at: 2026-12-10\n---\n')).toThrow();
  });
});

describe('LegalMarkdown', () => {
  it('drops raw HTML instead of injecting it', () => {
    const { container } = show(
      'Text <img src="x" onerror="alert(1)"> och <script>alert(1)</script>\n\n<b>fet</b>',
    );
    expect(container.querySelector('img, script, b, [onerror]')).toBeNull();
    // What is left is text: the tags are gone, nothing between them runs.
    expect(container.innerHTML).not.toMatch(/<script|onerror/);
  });

  it('maps the sub-processor file to its page and keeps only safe external links', () => {
    show(
      '[listan](underbitraden.md), [IMY](https://www.imy.se), [fil](README.md),' +
        ' [skript](javascript:alert(1))',
    );
    expect(screen.getByRole('link', { name: 'listan' })).toHaveAttribute('href', '/underbitraden');
    const imy = screen.getByRole('link', { name: 'IMY' });
    expect(imy).toHaveAttribute('href', 'https://www.imy.se');
    expect(imy).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.queryByRole('link', { name: 'fil' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'skript' })).toBeNull();
    expect(screen.getByText(/skript/)).toBeInTheDocument();
  });
});
