import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MappingTemplate } from '@/api/importMappings';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember } from '@/test/renderApp';

const API = '/api/o/exempel/import-mappings';

function template(overrides: Partial<MappingTemplate> = {}): MappingTemplate {
  return {
    id: 't1',
    name: 'Mässlista',
    shape: 'contacts',
    headers: ['Förnamn', 'Efternamn', 'E-post'],
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    deleted_at: null,
    created_by_name: 'Anna Berg',
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Sparade mappningar (#66)', () => {
  it('lists, renames, deletes and restores saved mappings', async () => {
    let live = [template()];
    let deleted: MappingTemplate[] = [];
    const fetchMock = signedInMember('production', {
      [`GET ${API}`]: () => Response.json({ templates: live }),
      [`GET ${API}?include_deleted=true`]: () =>
        Response.json({ templates: [...live, ...deleted] }),
      [`PATCH ${API}/t1`]: (init) => {
        const { name } = JSON.parse(String(init?.body)) as { name: string };
        live = [template({ name })];
        return Response.json({ template: live[0] });
      },
      [`DELETE ${API}/t1`]: () => {
        deleted = live.map((item) => ({ ...item, deleted_at: '2026-12-08T10:00:00Z' }));
        live = [];
        return new Response(null, { status: 204 });
      },
      [`POST ${API}/t1/restore`]: () => {
        live = deleted.map((item) => ({ ...item, deleted_at: null }));
        deleted = [];
        return Response.json({ template: live[0] });
      },
    });
    const { container } = renderApp('/o/exempel/settings/saved-mappings');

    const table = await screen.findByRole('table');
    const cells = within(within(table).getAllByRole('row')[1]!).getAllByRole('cell');
    expect(cells.map((cell) => cell.textContent)).toEqual([
      'Mässlista',
      'Kontaktpersoner',
      '3',
      'Anna Berg, 2026-12-01',
      expect.any(String),
    ]);
    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('button', { name: 'Byt namn på Mässlista' }));
    const input = screen.getByLabelText('Nytt namn');
    fireEvent.change(input, { target: { value: 'Sponsorlista' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    expect(await screen.findByText('Sponsorlista')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Ta bort Sponsorlista' }));
    expect(
      await screen.findByText(
        'Inga sparade mappningar ännu. Spara en i importens steg ”Mappa kolumner”.',
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Visa borttagna' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Återställ Sponsorlista' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => url === `${API}/t1/restore` && init?.method === 'POST',
        ),
      ).toBe(true),
    );
    expect(await screen.findByRole('button', { name: 'Ta bort Sponsorlista' })).toBeInTheDocument();
  });
});
