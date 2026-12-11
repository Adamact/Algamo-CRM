import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ImportBatch, StagedRow, UndoPreview } from '@/api/imports';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember } from '@/test/renderApp';

const API = '/api/o/exempel/imports';
const DAY = 24 * 60 * 60 * 1_000;

function batch(overrides: Partial<ImportBatch> = {}): ImportBatch {
  return {
    id: 'b1',
    created_by_user_id: 'u1',
    name: 'Kunder 2024',
    status: 'committed',
    options: { update_policy: 'fill_empty' },
    progress: {},
    counts: {
      rows: 0,
      source_rows: 0,
      by_status: {},
      by_entity: {},
      by_source: {},
      result: {
        committed: { company: { create: 120, update: 30 }, contact: { restore_and_update: 4 } },
        failed: 3,
        skipped: 2,
        not_imported: 5,
      },
    },
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    committed_at: '2026-12-01T09:05:00Z',
    undo_expires_at: new Date(Date.now() + 20 * DAY).toISOString(),
    last_activity_at: '2026-12-01T09:05:00Z',
    created_by: { id: 'u1', name: 'Anna Berg', former: false },
    files: [{ file_name: 'kunder_2024.xlsx', sheet_name: 'Blad1' }],
    ...overrides,
  };
}

const SOURCE = {
  id: 's1',
  batch_id: 'b1',
  position: 0,
  file_name: 'kunder_2024.xlsx',
  sheet_name: 'Blad1',
  file_size_bytes: 400,
  file_sha256: 'a'.repeat(64),
  row_count: 2,
  header_row_index: 0,
  encoding: null,
  delimiter: null,
  shape: 'companies',
};

function row(overrides: Partial<StagedRow> = {}): StagedRow {
  return {
    id: 'r1',
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: 2,
    entity_type: 'company',
    group_key: 'g',
    values: { name: 'Exempel Grossisten AB', city: 'Umeå' },
    issues: [],
    status: 'committed',
    planned_action: 'create',
    result_record_id: 'c1',
    result_record: { id: 'c1', name: 'Exempel Grossisten AB', deleted: false },
    updated_at: '2026-12-01T09:05:00Z',
    ...overrides,
  };
}

const PREVIEW: UndoPreview = {
  created: { company: 120, contact: 210 },
  updated: { company: 34 },
  restored: { company: 5 },
  conflicts: [{ entity_type: 'company', record_id: 'c9', name: 'Ändrat AB', reason: 'related' }],
  conflict_count: 1,
  fields_kept: [
    { entity_type: 'company', record_id: 'c2', name: 'Exempel Grossisten AB', field: 'phone' },
  ],
  fields_kept_count: 1,
  undo_expires_at: '2026-12-31T09:05:00Z',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Importhistorik (#61)', () => {
  it('lists every import with who, what and a derived status', async () => {
    signedInMember('production', {
      [`GET ${API}`]: () =>
        Response.json({
          batches: [
            batch(),
            batch({
              id: 'b2',
              name: 'Pausad import',
              status: 'committing',
              last_activity_at: new Date(Date.now() - 10 * 60 * 1_000).toISOString(),
              counts: undefined,
            }),
            batch({
              id: 'b3',
              name: 'Gammal import',
              undo_expires_at: new Date(Date.now() - DAY).toISOString(),
              created_by: { id: 'u9', name: 'Bo Ek', former: true },
            }),
            batch({ id: 'b4', name: 'Ångrad import', status: 'undone' }),
          ],
          next: null,
        }),
    });
    const { container } = renderApp('/o/exempel/importera/historik');

    const table = await screen.findByRole('table');
    const rows = within(table).getAllByRole('row').slice(1);
    const cells = (index: number) =>
      within(rows[index]!)
        .getAllByRole('cell')
        .map((cell) => cell.textContent);
    expect(cells(0)).toEqual([
      'Kunder 2024',
      'kunder_2024.xlsx › Blad1',
      'Anna Berg',
      expect.stringMatching(/^2026-12-01/),
      '120 nya · 34 uppdaterade · 8 fel',
      'Klar',
    ]);
    expect(cells(1)[5]).toBe('Pausad');
    expect(cells(2)[2]).toBe('Bo Ek (Tidigare medlem)');
    expect(cells(2)[5]).toBe('Kan inte längre ångras');
    expect(cells(3)[5]).toBe('Ångrad');
    expect(within(rows[0]!).getByRole('link', { name: 'Kunder 2024' }).getAttribute('href')).toBe(
      '/o/exempel/importera/historik/b1',
    );
    await expectNoA11yViolations(container);
  });

  it('says so when there are no imports yet', async () => {
    signedInMember('production', {
      [`GET ${API}`]: () => Response.json({ batches: [], next: null }),
    });
    renderApp('/o/exempel/importera/historik');

    expect(await screen.findByText('Inga importer ännu.')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Importera poster' }).getAttribute('href')).toBe(
      '/o/exempel/importera',
    );
  });

  it('undoes an import after the preview', async () => {
    let status = 'committed';
    const fetchMock = signedInMember('production', {
      [`GET ${API}/b1`]: () =>
        Response.json({
          batch: batch({
            status,
            progress:
              status === 'undoing' ? { undo: { done: 3, total: 9, include_conflicts: true } } : {},
          }),
          sources: [SOURCE],
        }),
      [`GET ${API}/b1/rows`]: () => Response.json({ rows: [row()], next: null }),
      [`GET ${API}/b1/undo-preview`]: () => Response.json(PREVIEW),
      [`POST ${API}/b1/undo`]: () => {
        status = 'undoing';
        return Response.json({ batch: {}, enqueued: true }, { status: 202 });
      },
    });
    const { container } = renderApp('/o/exempel/importera/historik/b1');

    expect(await screen.findByText(/^Kan ångras till/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Ångra import' }));
    const dialog = await screen.findByRole('dialog', { name: 'Ångra import?' });
    await within(dialog).findByText(
      '120 kunder och 210 kontaktpersoner som skapades flyttas till papperskorgen',
    );
    expect(within(dialog).getByText('34 kunder återställs till sina tidigare värden')).toBeTruthy();
    expect(
      within(dialog).getByText('5 kunder som återställdes från papperskorgen tas bort igen'),
    ).toBeTruthy();
    expect(within(dialog).getByText('1 post har ändrats efter importen')).toBeTruthy();
    expect(
      within(dialog).getByText(
        'Telefon på Exempel Grossisten AB ändrades efter importen och lämnas orört',
      ),
    ).toBeTruthy();
    await expectNoA11yViolations(container);

    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Ta bort även poster som ändrats efter importen',
      }),
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ångra import' }));

    expect(await screen.findByText('Ångrar… 3 av 9 rader')).toBeTruthy();
    const posts = fetchMock.mock.calls.filter(([url, init]) => {
      return url === `${API}/b1/undo` && init?.method === 'POST';
    });
    expect(posts.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { include_conflicts: true },
    ]);
    expect(screen.queryByRole('button', { name: 'Ångra import' })).toBeNull();
  });

  it('keeps the button disabled after 30 days and shows purged rows', async () => {
    signedInMember('production', {
      [`GET ${API}/b1`]: () =>
        Response.json({
          batch: batch({
            undo_expires_at: new Date(Date.now() - DAY).toISOString(),
            data_purged_at: new Date().toISOString(),
          }),
          sources: [SOURCE],
        }),
      [`GET ${API}/b1/rows`]: () =>
        Response.json({
          rows: [
            row({
              values: {},
              result_record: { id: 'c1', name: 'Exempel Grossisten AB', deleted: true },
            }),
          ],
          next: null,
        }),
    });
    renderApp('/o/exempel/importera/historik/b1');

    const button = await screen.findByRole('button', { name: 'Ångra import' });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(button.getAttribute('title')).toBe('Importer kan ångras i 30 dagar');
    const table = await screen.findByRole('table');
    expect(within(table).getByText('Rensad efter 30 dagar')).toBeTruthy();
    expect(within(table).getByRole('link', { name: 'Exempel Grossisten AB' })).toBeTruthy();
    expect(within(table).getByText('(I papperskorgen)')).toBeTruthy();
  });

  it("says why a row with an erased person's address was skipped (#112)", async () => {
    signedInMember('production', {
      [`GET ${API}/b1`]: () => Response.json({ batch: batch(), sources: [SOURCE] }),
      [`GET ${API}/b1/rows`]: () =>
        Response.json({
          rows: [
            row({
              id: 'r1',
              entity_type: 'contact',
              values: { first_name: 'Åsa' },
              status: 'skipped',
              error_code: 'email_suppressed',
              result_record_id: null,
              result_record: null,
            }),
            row({
              id: 'r2',
              source_row_number: 3,
              status: 'skipped',
              planned_action: 'skip',
              result_record_id: null,
              result_record: null,
            }),
          ],
          next: null,
        }),
    });
    renderApp('/o/exempel/importera/historik/b1');

    const table = await screen.findByRole('table');
    const [, suppressed, onPurpose] = within(table).getAllByRole('row');
    expect(suppressed?.textContent).toContain(
      'Raden hoppades över: adressen är spärrad efter en radering',
    );
    expect(onPurpose?.textContent).not.toContain('spärrad');
  });

  it('offers "Fortsätt import" on a paused import', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${API}/b1`]: () =>
        Response.json({
          batch: batch({
            status: 'committing',
            last_activity_at: new Date(Date.now() - 10 * 60 * 1_000).toISOString(),
          }),
          sources: [SOURCE],
        }),
      [`GET ${API}/b1/rows`]: () => Response.json({ rows: [], next: null }),
      [`POST ${API}/b1/commit`]: () =>
        Response.json({ batch: {}, enqueued: true }, { status: 202 }),
    });
    renderApp('/o/exempel/importera/historik/b1');

    fireEvent.click(await screen.findByRole('button', { name: 'Fortsätt import' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => url === `${API}/b1/commit` && init?.method === 'POST',
        ),
      ).toBe(true),
    );
  });
});
