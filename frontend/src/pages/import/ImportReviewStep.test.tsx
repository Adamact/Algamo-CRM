import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  ImportBatchOptions,
  ImportCounts,
  ImportShape,
  RowDiff,
  StagedRow,
  StagedRowIssue,
} from '@/api/imports';
import { expectNoA11yViolations } from '@/test/a11y';
import { targetsFor } from '@/test/importTargets';
import { renderApp, signedInMember } from '@/test/renderApp';

const API = '/api/o/exempel/imports';
const REVIEW = '/o/exempel/importera?batch=b1&steg=granska';

const EMAIL = /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i;

function contact(
  number: number,
  values: Record<string, string>,
  issues: StagedRowIssue[] = [],
): StagedRow {
  return {
    id: `r${number}`,
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: number,
    entity_type: 'contact',
    group_key: `g${number}`,
    values,
    issues,
    status: issues.some((i) => i.severity === 'error')
      ? 'error'
      : issues.length
        ? 'warning'
        : 'valid',
    planned_action: null,
    updated_at: '2026-12-08T10:00:00Z',
  };
}

interface PlannerFake {
  /** The plan of a committable row; default `create`. */
  plan?: (row: StagedRow) => Partial<StagedRow>;
  /** `POST /analyze` answers 202 `queued` this many times first. */
  queuedRuns?: number;
  diff?: RowDiff;
  /** The source's shape; default `contacts`. */
  shape?: ImportShape;
}

/**
 * A fake staging API (#54) for one contacts source, like `trasig.csv` mapped by the
 * mapping step: it filters rows like the server, validates an edited email again and
 * keeps the counts in step. Its planner (#59) plans every committable row, keeps the
 * user's overrides and, like the server, makes the batch a draft again on any change.
 */
function stagingApi(initial: StagedRow[], planner: PlannerFake = {}) {
  const rows = initial.map((row) => ({ ...row }));
  let status = 'draft';
  let options: ImportBatchOptions = {};
  let queuedRuns = planner.queuedRuns ?? 0;
  let progress: Record<string, unknown> = {};
  const plans: string[] = [];
  const counts = (): ImportCounts => {
    const byStatus: Record<string, number> = {};
    for (const row of rows) byStatus[row.status] = (byStatus[row.status] ?? 0) + 1;
    const byAction: Record<string, number> = {};
    for (const row of rows) {
      if (row.planned_action)
        byAction[row.planned_action] = (byAction[row.planned_action] ?? 0) + 1;
    }
    return {
      rows: rows.length,
      source_rows: rows.length,
      by_status: byStatus,
      by_entity: { contact: rows.length },
      by_source: { s1: rows.length },
      ...(status === 'planned' ? { plan: { by_action: byAction, blocked: 0, stubs: 0 } } : {}),
    };
  };
  const batch = () => ({
    id: 'b1',
    created_by_user_id: 'u1',
    name: 'Import 8 dec',
    status,
    options,
    progress,
    counts: counts(),
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:00Z',
  });
  function runPlanner() {
    for (const row of rows) {
      if (row.action_overridden) continue;
      if (row.status === 'error' || row.status === 'excluded') {
        row.planned_action = null;
        continue;
      }
      Object.assign(row, { planned_action: 'create', ...planner.plan?.(row) });
    }
    status = 'planned';
    progress = {};
    plans.push('run');
  }
  const source = {
    id: 's1',
    batch_id: 'b1',
    position: 0,
    file_name: 'trasig.csv',
    sheet_name: null,
    file_size_bytes: 400,
    file_sha256: 'a'.repeat(64),
    row_count: rows.length,
    header_row_index: 0,
    encoding: 'utf-8',
    delimiter: ';',
    shape: planner.shape ?? 'contacts',
    column_mapping: {
      version: 1,
      columns: {
        c0: { entity: 'contact', field: 'first_name', header: 'Förnamn' },
        c1: { entity: 'contact', field: 'last_name', header: 'Efternamn' },
        c2: { entity: 'contact', field: 'email', header: 'E-post' },
        c3: { entity: 'contact', field: 'phone', header: 'Telefon' },
        note: { entity: 'contact', field: 'import_note' },
      },
    },
  };
  const json = (init: RequestInit | undefined) =>
    typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : {};

  async function handle(url: string, init: RequestInit | undefined): Promise<Response | null> {
    const method = init?.method ?? 'GET';
    const { pathname, searchParams } = new URL(url, 'http://test');
    if (method === 'GET' && pathname === `${API}/b1`) {
      return Response.json({ batch: batch(), sources: [source] });
    }
    if (method === 'GET' && pathname === `${API}/targets`) {
      return Response.json(targetsFor(source.shape));
    }
    if (method === 'GET' && pathname === `${API}/b1/rows`) {
      const wanted = searchParams.get('status');
      const action = searchParams.get('action');
      const actions = action === 'update' ? ['update', 'restore_and_update'] : [action];
      return Response.json({
        rows: rows.filter(
          (row) =>
            (!wanted || row.status === wanted) && (!action || actions.includes(row.planned_action)),
        ),
        next: null,
      });
    }
    if (method === 'POST' && pathname === `${API}/b1/analyze`) {
      if (queuedRuns > 0) {
        queuedRuns -= 1;
        progress = { analyze: 'queued' };
        // The worker plans the batch a moment later.
        setTimeout(runPlanner, 50);
        return Response.json({ queued: true }, { status: 202 });
      }
      runPlanner();
      return Response.json({ queued: false, plan: counts().plan, counts: counts() });
    }
    if (method === 'PATCH' && pathname === `${API}/b1`) {
      const body = json(init) as { options?: ImportBatchOptions };
      options = { ...options, ...body.options };
      status = 'draft';
      return Response.json({ batch: batch() });
    }
    if (method === 'GET' && pathname === '/api/o/exempel/search') {
      return Response.json({
        groups: {
          company: [],
          person: [
            { entity_type: 'person', id: 'p9', name: 'Per Ström', company: null, job_title: null },
          ],
          deal: [],
        },
      });
    }
    const actionMatch = /^\/api\/o\/exempel\/imports\/b1\/rows\/(r\d+)\/(action|diff)$/.exec(
      pathname,
    );
    if (actionMatch) {
      const row = rows.find((item) => item.id === actionMatch[1]);
      if (!row) return Response.json({ error: { code: 'not_found' } }, { status: 404 });
      if (actionMatch[2] === 'diff') {
        return Response.json(
          planner.diff ?? { policy: 'fill_empty', record_id: null, changes: [] },
        );
      }
      const body = json(init) as { action: string; record_id?: string };
      row.action_overridden = body.action !== 'auto';
      row.planned_action =
        body.action === 'auto' ? null : (body.action as StagedRow['planned_action']);
      row.match_reason = body.action === 'auto' ? null : 'user';
      row.match_record_id = body.record_id ?? null;
      row.match_record = body.record_id
        ? { id: body.record_id, name: 'Per Ström', deleted: false }
        : null;
      status = 'draft';
      return Response.json({ row: { ...row } });
    }
    const rowMatch = /^\/api\/o\/exempel\/imports\/b1\/rows\/(r\d+)$/.exec(pathname);
    if (method === 'PATCH' && rowMatch) {
      const row = rows.find((item) => item.id === rowMatch[1]);
      if (!row) return Response.json({ error: { code: 'not_found' } }, { status: 404 });
      const body = json(init) as { values?: Record<string, string>; excluded?: boolean };
      if (body.values) {
        row.issues = row.issues.filter((issue) => !(issue.field in body.values!));
        for (const [field, value] of Object.entries(body.values)) {
          if (field === 'email' && !EMAIL.test(value)) {
            delete row.values.email;
            row.issues.push({
              field,
              code: 'invalid_email',
              severity: 'error',
              params: {},
              input: value,
            });
          } else {
            row.values[field] = value;
          }
        }
      }
      const valid = row.issues.some((i) => i.severity === 'error')
        ? 'error'
        : row.issues.length
          ? 'warning'
          : 'valid';
      row.status =
        body.excluded || (body.excluded === undefined && row.status === 'excluded')
          ? 'excluded'
          : valid;
      status = 'draft';
      return Response.json({ row: { ...row } });
    }
    if (method === 'POST' && pathname === `${API}/b1/rows/bulk`) {
      const { action } = json(init) as { action: string };
      let changed = 0;
      for (const row of rows) {
        if (row.status !== 'error') continue;
        if (action === 'exclude_errors') {
          row.status = 'excluded';
          changed += 1;
        }
      }
      status = 'draft';
      return Response.json({ changed, counts: counts() });
    }
    return null;
  }
  return { rows, handle, plans };
}

function serve(initial: StagedRow[], planner?: PlannerFake) {
  const api = stagingApi(initial, planner);
  const base = signedInMember();
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    return (await api.handle(url, init)) ?? base(url, init);
  });
  vi.stubGlobal('fetch', fetchMock);
  return { fetchMock, api };
}

function requests(fetchMock: ReturnType<typeof serve>['fetchMock']) {
  return fetchMock.mock.calls
    .map(([url, init]) => ({
      method: init?.method ?? 'GET',
      url: String(url),
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    }))
    .filter((call) => call.url.startsWith(API));
}

/** `trasig.csv` after staging: an invalid email, a missing name and a phone warning. */
const TRASIG = () => [
  contact(2, { first_name: 'Åsa', last_name: 'Öberg', email: 'asa.oberg@example.com' }),
  contact(3, { first_name: 'Kalle', last_name: 'Ek' }, [
    { field: 'email', code: 'invalid_email', severity: 'error', params: {}, input: 'kalle@ek' },
  ]),
  contact(4, { phone: '+46701740606' }, [
    {
      field: '',
      code: 'required_missing',
      severity: 'error',
      params: { fields: ['first_name', 'last_name', 'full_name', 'email'] },
    },
  ]),
  contact(5, { first_name: 'Lisa', last_name: 'Holm', phone: '+46701740605' }, [
    { field: 'phone', code: 'phone_leading_zero_restored', severity: 'warning', params: {} },
  ]),
];

function gridRow(number: number): HTMLElement {
  const grid = screen.getByRole('table', { name: 'Rader att granska: Kontaktpersoner' });
  const cell = within(grid)
    .getAllByRole('cell')
    .find((td) => td.textContent === String(number));
  return cell?.closest('tr') as HTMLElement;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('import wizard: step 3 "Granska" (#58)', () => {
  it('shows each problem on the right row and cell, with the counters', async () => {
    serve(TRASIG());
    const { container } = renderApp(REVIEW);
    await screen.findByRole('table', { name: 'Rader att granska: Kontaktpersoner' });

    expect(screen.getByText('4 rader · 1 OK · 1 varning · 2 fel')).toBeTruthy();
    const emailCell = screen
      .getByRole('button', { name: 'Ändra E-post på rad 3: kalle@ek' })
      .closest('td') as HTMLElement;
    expect(emailCell.className).toContain('import-review__cell--error');
    expect(emailCell.title).toBe('Ogiltig e-postadress.');
    const phoneCell = within(gridRow(5)).getByRole('button', {
      name: 'Ändra Telefon på rad 5: +46701740605',
    });
    expect(phoneCell.closest('td')?.className).toContain('import-review__cell--warning');
    expect(within(gridRow(4)).getByText('Fel: Ett obligatoriskt värde saknas.')).toBeTruthy();
    expect(within(gridRow(2)).getByText('OK')).toBeTruthy();
    // The import note is mapped by every source but has no column here.
    expect(screen.queryByRole('columnheader', { name: /anteckning/i })).toBeNull();
    await expectNoA11yViolations(container);
  });

  it('fixes an invalid email inline; the server copy decides the row', async () => {
    const { fetchMock, api } = serve(TRASIG());
    renderApp(REVIEW);
    fireEvent.click(await screen.findByRole('button', { name: 'Ändra E-post på rad 3: kalle@ek' }));
    const input = await screen.findByRole('textbox', { name: 'E-post på rad 3' });
    fireEvent.change(input, { target: { value: 'kalle.ek@example.com' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(within(gridRow(3)).getByText('OK')).toBeTruthy());
    const patch = requests(fetchMock).filter((call) => call.method === 'PATCH');
    expect(patch).toEqual([
      {
        method: 'PATCH',
        url: `${API}/b1/rows/r3`,
        body: { values: { email: 'kalle.ek@example.com' } },
      },
    ]);
    expect(api.rows[1]?.values.email).toBe('kalle.ek@example.com');
    await screen.findByText('4 rader · 2 OK · 1 varning · 1 fel');
  });

  it('keeps a value the server rejects as an error', async () => {
    serve(TRASIG());
    renderApp(REVIEW);
    fireEvent.click(await screen.findByRole('button', { name: 'Ändra E-post på rad 3: kalle@ek' }));
    const input = await screen.findByRole('textbox', { name: 'E-post på rad 3' });
    fireEvent.change(input, { target: { value: 'fortfarande fel' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    const cell = await screen.findByRole('button', {
      name: 'Ändra E-post på rad 3: fortfarande fel',
    });
    expect(cell.closest('td')?.className).toContain('import-review__cell--error');
    expect(within(gridRow(3)).getByText('Fel')).toBeTruthy();
  });

  it('excludes and includes a row, filters by chip and runs the bulk actions', async () => {
    const { fetchMock } = serve(TRASIG());
    renderApp(REVIEW);
    fireEvent.click(await screen.findByRole('button', { name: 'Uteslut rad 4' }));
    await screen.findByRole('button', { name: 'Ta med rad 4 igen' });
    await screen.findByText('4 rader · 1 OK · 1 varning · 1 fel · 1 uteslutna');

    fireEvent.click(screen.getByRole('button', { name: 'Ta med rad 4 igen' }));
    await screen.findByText('4 rader · 1 OK · 1 varning · 2 fel');

    fireEvent.click(screen.getByRole('button', { name: 'Fel', pressed: false }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Uteslut rad 2' })).toBeNull());
    expect(
      requests(fetchMock).some(
        (call) =>
          call.method === 'GET' && call.url.includes('/rows?') && call.url.includes('status=error'),
      ),
    ).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: 'Uteslut alla rader med fel' }));
    await screen.findByText('4 rader · 1 OK · 1 varning · 0 fel · 2 uteslutna');
    expect(
      requests(fetchMock).filter((call) => call.method === 'POST' && call.url.endsWith('/bulk')),
    ).toEqual([{ method: 'POST', url: `${API}/b1/rows/bulk`, body: { action: 'exclude_errors' } }]);
    // A change makes the plan stale (#59): "Analysera igen" before going on.
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      true,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Analysera igen' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
        'disabled',
        false,
      ),
    );
  });

  it('cannot continue without a row to import', async () => {
    serve([
      contact(2, {}, [{ field: '', code: 'required_missing', severity: 'error', params: {} }]),
    ]);
    renderApp(REVIEW);
    await screen.findByRole('table', { name: 'Rader att granska: Kontaktpersoner' });
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      true,
    );
  });

  it('says so when there is nothing to review', async () => {
    serve([]);
    renderApp(REVIEW);
    expect(await screen.findByText('Det finns inga rader att granska.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      true,
    );
  });

  it("shows another organization's batch as not found", async () => {
    // The API answers 404 for a batch id of another organization (#54, #20).
    signedInMember();
    renderApp('/o/exempel/importera?batch=b-annan&steg=granska');
    expect(await screen.findByText('Importen hittades inte.')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
  });
});

/** Row 2 updates Åsa, row 5 duplicates row 2; row 3 and 4 have errors. */
const PLANNED: PlannerFake = {
  plan: (row) => {
    if (row.id === 'r2') {
      return {
        planned_action: 'update',
        match_reason: 'email',
        match_record_id: 'p1',
        match_record: { id: 'p1', name: 'Åsa Öberg', deleted: false },
      };
    }
    if (row.id === 'r5') {
      return {
        planned_action: 'skip',
        match_reason: 'in_batch',
        match_record_id: 'r2',
        issues: [
          ...row.issues.filter((issue) => issue.code !== 'in_batch_duplicate'),
          {
            field: '',
            code: 'in_batch_duplicate',
            severity: 'info',
            params: { row: 2, file: 'trasig.csv', sheet: null },
          },
        ],
      };
    }
    return {};
  },
  diff: {
    policy: 'fill_empty',
    record_id: 'p1',
    changes: [
      { field: 'phone', current: null, new: '+46701740605' },
      {
        field: 'emails',
        current: ['asa.oberg@example.com'],
        new: ['asa.oberg@example.com', 'asa@example.org'],
      },
    ],
  },
};

function planCell(number: number): HTMLElement {
  return gridRow(number).querySelector('.import-review__plan') as HTMLElement;
}

describe('import wizard: the plan in "Granska" (#59)', () => {
  it('analyses on open and shows what happens to every row', async () => {
    const { fetchMock, api } = serve(TRASIG(), PLANNED);
    const { container } = renderApp(REVIEW);

    const link = await screen.findByRole('link', {
      name: 'Uppdaterar: Åsa Öberg (öppnas i ny flik)',
    });
    expect(link.getAttribute('href')).toBe('/o/exempel/people/p1');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(within(planCell(5)).getByText('Hoppas över (dubblett av rad 2)')).toBeTruthy();
    expect(within(planCell(3)).getByText('Inte analyserad')).toBeTruthy();
    expect(screen.getByText('0 nya, 1 uppdateras, 0 återställs, 1 hoppas över')).toBeTruthy();
    expect(
      requests(fetchMock).filter((call) => call.method === 'POST' && call.url.endsWith('/analyze')),
    ).toHaveLength(1);
    expect(api.plans).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      false,
    );
    await expectNoA11yViolations(container);
  });

  it('shows the changes an update makes', async () => {
    serve(TRASIG(), PLANNED);
    renderApp(REVIEW);
    const toggle = await screen.findByRole('button', { name: 'Visa ändringar' });
    fireEvent.click(toggle);
    const diff = await screen.findByRole('table', { name: 'Ändringar på Åsa Öberg' });
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const rows = within(diff)
      .getAllByRole('row')
      .map((row) => Array.from(row.querySelectorAll('th, td'), (cell) => cell.textContent));
    expect(rows).toEqual([
      ['Fält', 'Nu', 'Efter import'],
      ['Telefon', 'tomt', '+46701740605'],
      ['E-postadresser', 'asa.oberg@example.com', 'asa.oberg@example.com, asa@example.org'],
    ]);
  });

  it('keeps an override and plans the batch again', async () => {
    const { fetchMock, api } = serve(TRASIG(), PLANNED);
    renderApp(REVIEW);
    const choice = await screen.findByRole('combobox', { name: 'Åtgärd för rad 2' });
    fireEvent.change(choice, { target: { value: 'skip' } });

    await waitFor(() => expect(api.plans).toHaveLength(2));
    expect(requests(fetchMock).filter((call) => call.url.endsWith('/action'))).toEqual([
      { method: 'PATCH', url: `${API}/b1/rows/r2/action`, body: { action: 'skip' } },
    ]);
    await waitFor(() => expect(within(planCell(2)).getByText('Hoppas över')).toBeTruthy());
    expect(within(planCell(2)).getByText('Ditt val')).toBeTruthy();
  });

  it('updates an existing record picked in the search', async () => {
    const { fetchMock } = serve(TRASIG(), PLANNED);
    renderApp(REVIEW);
    const choice = await screen.findByRole('combobox', { name: 'Åtgärd för rad 5' });
    fireEvent.change(choice, { target: { value: 'update' } });

    const dialog = await screen.findByRole('dialog', { name: 'Välj post att uppdatera' });
    fireEvent.change(within(dialog).getByRole('searchbox', { name: 'Sök' }), {
      target: { value: 'Per' },
    });
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Välj Per Ström' }));

    await waitFor(() =>
      expect(requests(fetchMock).filter((call) => call.url.endsWith('/action'))).toEqual([
        {
          method: 'PATCH',
          url: `${API}/b1/rows/r5/action`,
          body: { action: 'update', record_id: 'p9' },
        },
      ]),
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(
      await screen.findByRole('link', { name: 'Uppdaterar: Per Ström (öppnas i ny flik)' }),
    ).toBeTruthy();
  });

  it('changes the update policy and plans again', async () => {
    const { fetchMock, api } = serve(TRASIG(), PLANNED);
    renderApp(REVIEW);
    fireEvent.click(await screen.findByRole('radio', { name: 'Skriv över befintliga värden' }));

    await waitFor(() => expect(api.plans).toHaveLength(2));
    expect(requests(fetchMock).filter((call) => call.method === 'PATCH')).toEqual([
      { method: 'PATCH', url: `${API}/b1`, body: { options: { update_policy: 'overwrite' } } },
    ]);
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'Skriv över befintliga värden' })).toHaveProperty(
        'checked',
        true,
      ),
    );
  });

  it('sets the lead source for new companies and plans again (#274)', async () => {
    const { fetchMock, api } = serve(TRASIG(), { ...PLANNED, shape: 'contacts_with_company' });
    renderApp(REVIEW);
    const select = await screen.findByRole('combobox', { name: 'Leadkälla för nya företag' });
    expect(select).toHaveProperty('value', '');
    expect(select).toHaveAccessibleDescription(/till exempel OpenOutreach/);
    fireEvent.change(select, { target: { value: 'tips' } });

    await waitFor(() => expect(api.plans).toHaveLength(2));
    expect(requests(fetchMock).filter((call) => call.method === 'PATCH')).toEqual([
      { method: 'PATCH', url: `${API}/b1`, body: { options: { new_company_lead_source: 'tips' } } },
    ]);
    await waitFor(() => expect(select).toHaveProperty('value', 'tips'));
  });

  it('offers no lead source when the import creates no companies', async () => {
    serve(TRASIG(), PLANNED);
    renderApp(REVIEW);
    await screen.findByRole('radio', { name: 'Skriv över befintliga värden' });
    expect(screen.queryByRole('combobox', { name: 'Leadkälla för nya företag' })).toBeNull();
  });

  it('waits for the worker on a large batch', async () => {
    serve(TRASIG(), { ...PLANNED, queuedRuns: 1 });
    renderApp(REVIEW);
    expect(
      await screen.findByText('Analysen körs i bakgrunden. Raderna uppdateras när den är klar.'),
    ).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      true,
    );
    expect(
      await screen.findByRole(
        'link',
        { name: 'Uppdaterar: Åsa Öberg (öppnas i ny flik)' },
        { timeout: 4000 },
      ),
    ).toBeTruthy();
  });
});
