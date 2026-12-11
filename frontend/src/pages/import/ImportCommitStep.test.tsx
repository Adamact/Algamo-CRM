import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ImportBatch, ImportCounts, StagedRow } from '@/api/imports';
import { expectNoA11yViolations } from '@/test/a11y';
import { targetsFor } from '@/test/importTargets';
import { renderApp, signedInMember } from '@/test/renderApp';

const API = '/api/o/exempel/imports';
const STEP = '/o/exempel/importera?batch=b1&steg=importera';

const PLAN = {
  by_action: { create: 4, update: 1 },
  by_entity: { company: { create: 1 }, contact: { create: 2, update: 1 } },
  blocked: 0,
  stubs: 1,
};

const SOURCE = {
  id: 's1',
  batch_id: 'b1',
  position: 0,
  file_name: 'kunder_2024.xlsx',
  sheet_name: null,
  file_size_bytes: 400,
  file_sha256: 'a'.repeat(64),
  row_count: 6,
  header_row_index: 0,
  encoding: 'utf-8',
  delimiter: null,
  shape: 'contacts_with_company',
  column_mapping: { version: 1, columns: {} },
};

interface FakeState {
  status: string;
  progress: ImportBatch['progress'];
  lastActivity: string;
  result?: ImportCounts['result'];
  /** What the next GETs of the batch answer, in order, after "Starta import". */
  after: Array<Partial<FakeState>>;
}

function failedRow(): StagedRow {
  return {
    id: 'r3',
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: 3,
    entity_type: 'contact',
    group_key: 'g3',
    values: {},
    issues: [],
    status: 'failed',
    planned_action: 'create',
    error_code: 'changed_since_review',
    updated_at: '2026-12-08T10:00:00Z',
  };
}

function serve(initial: Partial<FakeState> = {}) {
  const state: FakeState = {
    status: 'planned',
    progress: {},
    lastActivity: new Date().toISOString(),
    after: [],
    ...initial,
  };
  const base = signedInMember();
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    const { pathname, searchParams } = new URL(url, 'http://test');
    if (method === 'GET' && pathname === `${API}/b1`) {
      const counts: ImportCounts = {
        rows: 8,
        source_rows: 6,
        by_status: { valid: 6, error: 2 },
        by_entity: { company: 2, contact: 6 },
        by_source: { s1: 8 },
        plan: PLAN,
        ...(state.result ? { result: state.result } : {}),
      };
      const answer = Response.json({
        batch: {
          id: 'b1',
          created_by_user_id: 'u1',
          name: 'Import 8 dec',
          status: state.status,
          options: {},
          progress: state.progress,
          counts,
          created_at: '2026-12-08T10:00:00Z',
          updated_at: '2026-12-08T10:00:00Z',
          last_activity_at: state.lastActivity,
        },
        sources: [SOURCE],
      });
      const next = state.after.shift();
      if (next) Object.assign(state, next);
      return answer;
    }
    if (method === 'POST' && pathname === `${API}/b1/commit`) {
      state.status = 'committing';
      state.progress = { commit: { done: 0, total: 6, failed: 0 } };
      return Response.json({ batch: {}, enqueued: true }, { status: 202 });
    }
    if (method === 'GET' && pathname === `${API}/b1/rows`) {
      const rows = searchParams.get('status') === 'failed' ? [failedRow()] : [];
      return Response.json({ rows, next: null });
    }
    if (method === 'GET' && pathname === `${API}/targets`) {
      return Response.json(targetsFor('contacts_with_company'));
    }
    return base(url, init);
  });
  vi.stubGlobal('fetch', fetchMock);
  return { fetchMock, state };
}

function calls(fetchMock: ReturnType<typeof serve>['fetchMock'], path: string) {
  return fetchMock.mock.calls
    .filter(([url]) => new URL(String(url), 'http://test').pathname === path)
    .map(([url, init]) => ({
      method: init?.method ?? 'GET',
      url: String(url),
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('import wizard: step 4 "Importera" (#60)', () => {
  it('shows what will happen and starts the import after the confirmation', async () => {
    const { fetchMock, state } = serve();
    const { container } = renderApp(STEP);

    const summary = await screen.findByRole('list', { name: 'Det här kommer att hända' });
    const lines = within(summary)
      .getAllByRole('listitem')
      .map((item) => item.textContent);
    expect(lines).toEqual([
      '1 kund skapas',
      '1 kund skapas automatiskt från kontaktlistan',
      '2 kontaktpersoner skapas',
      '1 kontaktperson uppdateras',
      '2 rader med fel importeras inte',
    ]);
    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('button', { name: 'Starta import' }));
    const dialog = await screen.findByRole('dialog', { name: 'Starta importen?' });
    const start = within(dialog).getByRole('button', { name: 'Starta import' });
    // Existing records change: "Jag förstår…" first.
    expect((start as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Jag förstår att befintliga poster uppdateras',
      }),
    );
    state.after = [
      { progress: { commit: { done: 3, total: 6, failed: 0 } } },
      {
        status: 'committed',
        progress: { commit: { done: 6, total: 6, failed: 0 } },
        result: {
          committed: { company: { create: 2 }, contact: { create: 2, update: 1 } },
          failed: 0,
          skipped: 0,
          suppressed: 1,
          excluded: 1,
          not_imported: 2,
        },
      },
    ];
    fireEvent.click(start);

    await screen.findByText(/Importerar… \d av 6 rader/);
    expect(
      screen.getByText('Du kan stänga fliken. Importen fortsätter i bakgrunden.'),
    ).toBeTruthy();
    expect(calls(fetchMock, `${API}/b1/commit`)).toEqual([
      { method: 'POST', url: `${API}/b1/commit`, body: { confirm_updates: true } },
    ]);

    // Polled every 2 s until done.
    const done = await screen.findByRole('list', { name: 'Importen är klar' }, { timeout: 6_000 });
    expect(
      within(done)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      '2 kunder skapades',
      '2 kontaktpersoner skapades',
      '1 kontaktperson uppdaterades',
      '1 rad hoppades över: adressen är spärrad efter en radering',
      '1 rad uteslöts',
      '2 rader med fel importerades inte',
    ]);
    expect(screen.getByRole('link', { name: 'Visa importerade kunder' }).getAttribute('href')).toBe(
      '/o/exempel/companies?import=b1',
    );
    expect(
      screen.getByRole('link', { name: 'Visa importerade kontaktpersoner' }).getAttribute('href'),
    ).toBe('/o/exempel/people?import=b1');
    expect(screen.queryByRole('link', { name: 'Visa importerade affärer' })).toBeNull();
  }, 10_000);

  it('opens "Granska" on the rows of a summary line', async () => {
    const { fetchMock } = serve();
    renderApp(STEP);
    fireEvent.click(await screen.findByRole('button', { name: '1 kontaktperson uppdateras' }));

    await waitFor(() =>
      expect(
        calls(fetchMock, `${API}/b1/rows`).some((call) => {
          const params = new URL(call.url, 'http://test').searchParams;
          return params.get('action') === 'update' && params.get('entity_type') === 'contact';
        }),
      ).toBe(true),
    );
  });

  it('offers "Fortsätt import" when the import has paused', async () => {
    const { fetchMock } = serve({
      status: 'committing',
      progress: { commit: { done: 250, total: 2400, failed: 0 } },
      lastActivity: new Date(Date.now() - 5 * 60 * 1_000).toISOString(),
    });
    renderApp('/o/exempel/importera?batch=b1');

    expect(await screen.findByText(/Importerar… 250 av 2\s400 rader/)).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toBe(
      'Pausad: importen har inte kommit framåt på två minuter.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Fortsätt import' }));
    await waitFor(() =>
      expect(calls(fetchMock, `${API}/b1/commit`)).toEqual([
        { method: 'POST', url: `${API}/b1/commit`, body: { confirm_updates: true } },
      ]),
    );
  });

  it('lists the rows that failed', async () => {
    serve({
      status: 'partially_committed',
      result: {
        committed: { contact: { create: 4 } },
        failed: 1,
        skipped: 0,
        not_imported: 0,
      },
    });
    const { container } = renderApp('/o/exempel/importera?batch=b1');

    await screen.findByRole('heading', {
      name: 'Importen är klar, men några rader kunde inte importeras',
    });
    expect(screen.getByText('1 rad misslyckades.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Visa misslyckade rader' }));
    const table = await screen.findByRole('table');
    expect(within(table).getByText('kunder_2024.xlsx, rad 3')).toBeTruthy();
    expect(within(table).getByText('Ändrad sedan granskningen')).toBeTruthy();
    await expectNoA11yViolations(container);
  });
});
