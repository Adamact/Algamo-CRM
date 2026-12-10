import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ImportCounts, StagedRow, StagedRowIssue } from '@/api/imports';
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

/**
 * A fake staging API (#54) for one contacts source, like `trasig.csv` mapped by the
 * mapping step: it filters rows like the server, validates an edited email again and
 * keeps the counts in step.
 */
function stagingApi(initial: StagedRow[]) {
  const rows = initial.map((row) => ({ ...row }));
  const counts = (): ImportCounts => {
    const byStatus: Record<string, number> = {};
    for (const row of rows) byStatus[row.status] = (byStatus[row.status] ?? 0) + 1;
    return {
      rows: rows.length,
      source_rows: rows.length,
      by_status: byStatus,
      by_entity: { contact: rows.length },
      by_source: { s1: rows.length },
    };
  };
  const batch = () => ({
    id: 'b1',
    created_by_user_id: 'u1',
    name: 'Import 8 dec',
    status: 'draft',
    options: {},
    counts: counts(),
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:00Z',
  });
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
    shape: 'contacts',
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
      return Response.json(targetsFor('contacts'));
    }
    if (method === 'GET' && pathname === `${API}/b1/rows`) {
      const status = searchParams.get('status');
      return Response.json({
        rows: rows.filter((row) => !status || row.status === status),
        next: null,
      });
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
      return Response.json({ changed, counts: counts() });
    }
    return null;
  }
  return { rows, handle };
}

function serve(initial: StagedRow[]) {
  const api = stagingApi(initial);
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
    expect(screen.getByRole('button', { name: 'Nästa: Importera' })).toHaveProperty(
      'disabled',
      false,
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
