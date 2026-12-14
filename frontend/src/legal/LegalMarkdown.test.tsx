import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { DPA, parseLegalDocument, SUBPROCESSORS } from '@/legal/documents';
import { LegalMarkdown, repositoryUrl } from '@/legal/LegalMarkdown';

function show(body: string) {
  const router = createMemoryRouter([{ path: '/', element: <LegalMarkdown body={body} /> }]);
  return render(<RouterProvider router={router} />);
}

describe('parseLegalDocument', () => {
  it('reads the front matter of the documents in docs/legal/', () => {
    expect(DPA.version).toBe('1.1');
    expect(DPA.body.startsWith('\n# Personuppgiftsbiträdesavtal')).toBe(true);
    // The note for readers of the repository is not part of the text in the app.
    expect(DPA.body).not.toContain('Mall, inte juridisk rådgivning');
    expect(DPA.body).not.toContain('repo-only');
    expect(DPA.body).toContain('Text inom [hakparenteser] fylls i av Organisationen.');
    expect(SUBPROCESSORS.changedAt).toBe('2026-12-14');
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
        ' [skript](javascript:alert(1)), [ankare](#punkt)',
    );
    expect(screen.getByRole('link', { name: 'listan' })).toHaveAttribute('href', '/underbitraden');
    const imy = screen.getByRole('link', { name: 'IMY' });
    expect(imy).toHaveAttribute('href', 'https://www.imy.se');
    expect(imy).toHaveAttribute('rel', 'noopener noreferrer');
    // Another repository file opens in the public repository.
    expect(screen.getByRole('link', { name: 'fil' })).toHaveAttribute(
      'href',
      'https://github.com/Adamact/Algamo-CRM/blob/main/docs/legal/README.md',
    );
    expect(screen.queryByRole('link', { name: 'skript' })).toBeNull();
    expect(screen.getByText(/skript/)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'ankare' })).toBeNull();
  });

  it('resolves repository links from docs/legal/, never off GitHub', () => {
    expect(repositoryUrl('../security/gdpr.md#who-and-how')).toBe(
      'https://github.com/Adamact/Algamo-CRM/blob/main/docs/security/gdpr.md#who-and-how',
    );
    expect(repositoryUrl('../../src/crm/gdpr/export.py')).toBe(
      'https://github.com/Adamact/Algamo-CRM/blob/main/src/crm/gdpr/export.py',
    );
    expect(repositoryUrl('../../../../etc/passwd')).toBe(
      'https://github.com/Adamact/Algamo-CRM/blob/main/etc/passwd',
    );
    for (const href of ['//evil.example/x', 'javascript:alert(1)', 'data:text/html,x', '#a']) {
      expect(repositoryUrl(href)).toBeNull();
    }
  });

  it('marks text in [brackets] as a placeholder to fill in', () => {
    const { container } = show('**Namn:** [Organisationens juridiska namn], org.nr [Nummer].');
    const marks = [...container.querySelectorAll('mark.legal-placeholder')].map(
      (m) => m.textContent,
    );
    expect(marks).toEqual(['[Organisationens juridiska namn]', '[Nummer]']);
  });
});
