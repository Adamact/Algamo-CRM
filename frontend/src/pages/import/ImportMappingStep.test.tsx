import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ImportShape, ImportTargetField } from '@/api/imports';
import { expectNoA11yViolations } from '@/test/a11y';
import { csvFile, fixtureFile } from '@/test/importParser';
import { LEAD_SOURCE_OPTIONS, personnummer, targetsFor } from '@/test/importTargets';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

vi.mock('@/features/import/wizard/parseClientInstance', async () => {
  const { inThreadParseClient } = await import('@/test/importParser');
  const client = inThreadParseClient();
  return { getParseClient: () => client };
});

// Parsing and rendering a whole step in jsdom; slower under a loaded machine.
vi.setConfig({ testTimeout: 20_000 });

const API = '/api/o/exempel/imports';

/** A fake imports API (#54, #57): batch `b1`, sources `s1`, `s2`, …, targets for `shape`. */
function importsApi(shape: ImportShape) {
  let sourceNumber = 0;
  const batch: Record<string, unknown> = {
    id: 'b1',
    created_by_user_id: 'u1',
    name: '',
    status: 'draft',
    options: { personal_id_columns_acknowledged: [] },
    created_at: '2026-12-07T10:00:00Z',
    updated_at: '2026-12-07T10:00:00Z',
  };
  const json = (init: RequestInit | undefined) =>
    typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : {};
  const handlers: Record<string, (init: RequestInit | undefined) => Response> = {
    [`POST ${API}`]: (init) => {
      batch.name = String(json(init).name);
      return Response.json({ batch }, { status: 201 });
    },
    [`GET ${API}/b1`]: () => Response.json({ batch, sources: [] }),
    [`PATCH ${API}/b1`]: (init) => {
      const body = json(init);
      if (body.options)
        batch.options = { ...(batch.options as object), ...(body.options as object) };
      return Response.json({ batch });
    },
    [`GET ${API}/targets`]: () => Response.json(targetsFor(shape)),
    [`POST ${API}/b1/sources`]: (init) => {
      sourceNumber += 1;
      return Response.json(
        {
          source: { id: `s${sourceNumber}`, batch_id: 'b1', position: sourceNumber, ...json(init) },
        },
        { status: 201 },
      );
    },
  };
  for (let n = 1; n <= 4; n += 1) {
    const url = `${API}/b1/sources/s${n}`;
    handlers[`PATCH ${url}`] = (init) =>
      Response.json({ source: { id: `s${n}`, batch_id: 'b1', ...json(init) } });
    handlers[`PUT ${url}/rows`] = (init) =>
      Response.json({ staged: (json(init).rows as unknown[]).length, counts: {} });
  }
  return handlers;
}

const MEMBER_CONTEXT = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

type FetchMock = ReturnType<typeof signedInMember>;

/** Every request the wizard sent after the session and context: method, URL and body. */
function sent(fetchMock: FetchMock) {
  return fetchMock.mock.calls
    .map(([url, init]) => ({
      method: (init as RequestInit | undefined)?.method ?? 'GET',
      url: String(url),
      body: typeof (init as RequestInit | undefined)?.body === 'string' ? String(init?.body) : '',
    }))
    .filter((call) => call.url.startsWith(API));
}

async function toMapping(
  file: File,
  shape: ImportShape,
  extra: Record<string, (init: RequestInit | undefined) => Response> = {},
) {
  const fetchMock = signedInMember('production', { ...importsApi(shape), ...extra });
  renderApp(`/o/exempel/importera?shape=${shape}`);
  const input = await screen.findByLabelText<HTMLInputElement>(
    'Dra och släpp en CSV- eller Excel-fil här, eller klicka för att välja',
  );
  fireEvent.change(input, { target: { files: [file] } });
  const card = await screen.findByRole('article', { name: file.name }, { timeout: 5000 });
  await waitFor(() => expect(within(card).queryByText('Läser filen…')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Nästa: Mappa kolumner' }));
  await screen.findByRole('heading', { name: 'Mappa kolumner' });
  await screen.findByRole('table', { name: `Kolumner i ${file.name}` }, { timeout: 5000 });
  return fetchMock;
}

function target(header: string): HTMLSelectElement {
  return screen.getByLabelText<HTMLSelectElement>(`Vart ska ”${header}” importeras?`);
}

function selected(select: HTMLSelectElement): string {
  return select.options[select.selectedIndex]?.textContent ?? '';
}

function row(header: string): HTMLElement {
  return screen.getByRole('rowheader', { name: header }).closest('tr') as HTMLElement;
}

function stagedBodies(fetchMock: FetchMock) {
  return sent(fetchMock).filter((call) => call.method === 'PUT');
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('import wizard: step 2 "Mappa kolumner"', () => {
  it('maps the Outlook export automatically and stages only the mapped columns', async () => {
    const fetchMock = await toMapping(
      fixtureFile('outlook_kontakter_export.csv'),
      'contacts_with_company',
    );
    expect(selected(target('Förnamn'))).toBe('Förnamn');
    expect(selected(target('Efternamn'))).toBe('Efternamn');
    expect(selected(target('E-postadress'))).toBe('E-post');
    expect(selected(target('Mobiltelefon'))).toBe('Mobil');
    expect(selected(target('Befattning'))).toBe('Titel');
    expect(selected(target('Företag'))).toBe('Namn');
    expect(within(row('Förnamn')).getByText('Automatiskt mappad')).toBeInTheDocument();
    expect(within(row('E-posttyp')).getByText('Ignoreras')).toBeInTheDocument();
    await expectNoA11yViolations(document.body);

    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));
    await screen.findByRole('heading', { name: 'Granska' });

    const calls = sent(fetchMock);
    const patch = calls.find((call) => call.method === 'PATCH' && call.url.endsWith('/sources/s1'));
    const mapping = JSON.parse(patch?.body ?? '{}') as { column_mapping: Record<string, unknown> };
    expect(mapping.column_mapping).toMatchObject({
      version: 1,
      columns: { c1: { entity: 'contact', field: 'first_name' } },
    });
    const puts = stagedBodies(fetchMock);
    expect(puts.map((call) => call.url)).toEqual([`${API}/b1/sources/s1/rows?chunk=0`]);
    const rows = (JSON.parse(puts[0]?.body ?? '{}') as { rows: { cells: object }[] }).rows;
    expect(rows.length).toBeGreaterThan(0);
    // "E-posttyp" (SMTP) and "Visningsnamn för e-post" are ignored: never sent.
    expect(puts[0]?.body).not.toContain('SMTP');
    expect(Object.keys(rows[0]?.cells ?? {})).not.toContain('c0');
  });

  it('re-stages from chunk 0 after going back and changing the mapping', async () => {
    const fetchMock = await toMapping(fixtureFile('kontakter_utf8_bom.csv'), 'contacts');
    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));
    await screen.findByRole('heading', { name: 'Granska' });
    fireEvent.click(screen.getByRole('button', { name: 'Tillbaka' }));
    await screen.findByRole('heading', { name: 'Mappa kolumner' });
    const first = screen.getAllByRole('combobox')[0] as HTMLSelectElement;
    fireEvent.change(first, { target: { value: 'note' } });
    expect(screen.getAllByText('Manuellt mappad')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));
    await screen.findByRole('heading', { name: 'Granska' });
    expect(stagedBodies(fetchMock).map((call) => call.url.split('?')[1])).toEqual([
      'chunk=0',
      'chunk=0',
    ]);
    expect(stagedBodies(fetchMock)[1]?.body).toContain('"note"');
  });

  it('blocks "Nästa: Granska" on a duplicated target or a missing required field', async () => {
    await toMapping(fixtureFile('outlook_kontakter_export.csv'), 'contacts_with_company');
    fireEvent.change(target('Efternamn'), { target: { value: 'contact.first_name' } });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Förnamn (Kontaktperson) är vald för flera kolumner (Förnamn, Efternamn)',
    );
    expect(screen.getByRole('button', { name: 'Nästa: Granska' })).toBeDisabled();

    for (const header of ['Förnamn', 'Efternamn', 'E-postadress']) {
      fireEvent.change(target(header), { target: { value: 'ignore' } });
    }
    expect(screen.getByRole('alert')).toHaveTextContent(
      'mappa en kolumn till Förnamn, Efternamn, Fullständigt namn eller E-post',
    );
    expect(screen.getByRole('button', { name: 'Nästa: Granska' })).toBeDisabled();
  });

  it('maps stage values and owners, and notes a former owner', async () => {
    const file = csvFile(
      'affarer.csv',
      'Affär;Steg;Ansvarig\nÅrsavtal;offert skickat;Anna\nLicens;Okänt;Lena\nTillägg;Ny;Anna\n',
    );
    const fetchMock = await toMapping(file, 'deals_with_company_contact');
    expect(selected(target('Steg'))).toBe('Steg');
    const stage = (value: string) =>
      screen.getByLabelText<HTMLSelectElement>(`Vad blir ”${value}”?`);
    expect(selected(stage('offert skickat'))).toBe('Offert skickad');
    expect(selected(stage('Ny'))).toBe('Ny');
    expect(selected(stage('Okänt'))).toBe('Lämna tomt');
    const owner = (value: string) =>
      screen.getByLabelText<HTMLSelectElement>(`Vem blir ”${value}”?`);
    expect(selected(owner('Anna'))).toBe('Anna Berg');
    expect(selected(owner('Lena'))).toBe('Lägg i anteckning (Tidigare ansvarig)');
    expect([...owner('Lena').options].map((option) => option.textContent)).toEqual([
      'Anna Berg',
      'Erik Lund',
      'Ingen ansvarig',
      'Lägg i anteckning (Tidigare ansvarig)',
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));
    await screen.findByRole('heading', { name: 'Granska' });
    const body = JSON.parse(stagedBodies(fetchMock)[0]?.body ?? '{}') as {
      rows: { row: number; cells: Record<string, unknown> }[];
    };
    expect(body.rows).toEqual([
      { row: 2, cells: { c1: 'Årsavtal', c2: 'stage-offert', c3: 'u1' } },
      { row: 3, cells: { c1: 'Licens', note: 'Tidigare ansvarig: Lena' } },
      { row: 4, cells: { c1: 'Tillägg', c2: 'stage-ny', c3: 'u1' } },
    ]);
  });
});

describe('import wizard: the personnummer guard', () => {
  function withPersonalIds() {
    const ids = [personnummer('811218-987?'), personnummer('850709-980?')];
    return {
      ids,
      file: csvFile(
        'medlemmar.csv',
        `Förnamn;E-post;Övrigt\nAnna;anna@example.com;${ids[0]}\nBo;bo@example.com;${ids[1]}\nCia;cia@example.com;styrelsen\n`,
      ),
    };
  }

  it('lets a member only skip the column, and never sends its values', async () => {
    const { ids, file } = withPersonalIds();
    const fetchMock = await toMapping(file, 'contacts', {
      'GET /api/o/exempel/context': MEMBER_CONTEXT,
    });
    expect(selected(target('Övrigt'))).toBe('Lägg i anteckning');
    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));

    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent(
      'Kolumnen ”Övrigt” ser ut att innehålla personnummer. Personnummer behövs sällan i ett CRM. Vill du hoppa över kolumnen?',
    );
    expect(dialog).toHaveTextContent(
      'Be en administratör om du verkligen behöver importera kolumnen.',
    );
    expect(within(dialog).queryByRole('button', { name: 'Importera ändå' })).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Hoppa över kolumnen' })).toHaveFocus();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Hoppa över kolumnen' }));
    await screen.findByRole('heading', { name: 'Granska' });

    const bodies = sent(fetchMock).map((call) => call.body);
    for (const id of ids) {
      for (const body of bodies) expect(body).not.toContain(id);
    }
    expect(bodies.join()).not.toContain('styrelsen');
    expect(
      sent(fetchMock).some((call) => call.method === 'PATCH' && call.url === `${API}/b1`),
    ).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Tillbaka' }));
    await screen.findByRole('heading', { name: 'Mappa kolumner' });
    expect(selected(target('Övrigt'))).toBe('Ignorera');
  });

  it("stores an admin's choice to import the column anyway", async () => {
    const { ids, file } = withPersonalIds();
    const fetchMock = await toMapping(file, 'contacts');
    fireEvent.click(screen.getByRole('button', { name: 'Nästa: Granska' }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Importera ändå' }));
    await screen.findByRole('heading', { name: 'Granska' });

    const patch = sent(fetchMock).find(
      (call) => call.method === 'PATCH' && call.url === `${API}/b1`,
    );
    expect(JSON.parse(patch?.body ?? '{}')).toEqual({
      options: { personal_id_columns_acknowledged: [{ source_id: 's1', column_key: 'c3' }] },
    });
    expect(stagedBodies(fetchMock)[0]?.body).toContain(`Övrigt: ${ids[0]}`);
  });
});

describe('import templates', () => {
  it("downloads a template with the org's own options from step 1", async () => {
    const createObjectURL = vi.fn<(blob: Blob) => string>(() => 'blob:mall');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const downloads: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloads.push(this.download);
    });
    signedInMember('production', importsApi('companies'));
    renderApp('/o/exempel/importera?shape=companies');
    fireEvent.click(
      await screen.findByRole('button', { name: 'Ladda ner mallen för Kunder som CSV' }),
    );
    await waitFor(() => expect(downloads).toEqual(['mall_kunder.csv']));
    const blob = createObjectURL.mock.calls[0]?.[0] as Blob;
    // UTF-8 with a BOM (Blob.text() drops the BOM when it decodes).
    expect([...new Uint8Array(await blob.arrayBuffer()).slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
    const text = await blob.text();
    expect(text.startsWith('Namn;Org.nr;Webbplats;')).toBe(true);
    // Källa's examples are the org's own options.
    expect(text).toContain('Google-sökning');

    fireEvent.click(screen.getByRole('button', { name: 'Ladda ner mallen för Affärer som Excel' }));
    await waitFor(() => expect(downloads).toEqual(['mall_kunder.csv', 'mall_affarer.xlsx']));
    click.mockRestore();
  });
});

describe('creating fields and options from step 2', () => {
  function companiesFile() {
    return csvFile(
      'kunder.csv',
      'Namn;Nivå;Källa\nExempel AB;Guld;Mässa\nTest AB;Silver;Google\nProv AB;Guld;Mässa\n',
    );
  }

  /** Targets that grow when the fake API creates a field or an option. */
  function growingTargets() {
    const custom: ImportTargetField[] = [];
    const sources = [...LEAD_SOURCE_OPTIONS];
    const calls: { url: string; body: unknown }[] = [];
    const body = (init: RequestInit | undefined) =>
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : {};
    const handlers: Record<string, (init: RequestInit | undefined) => Response> = {
      [`GET ${API}/targets`]: () => {
        const targets = targetsFor('companies', custom);
        const company = targets.entities[0];
        const leadSource = company?.fields.find((field) => field.field === 'lead_source');
        if (leadSource) leadSource.options = sources;
        return Response.json(targets);
      },
      'POST /api/o/exempel/custom-fields': (init) => {
        const field = body(init) as { label: string; type: string; options?: string[] };
        calls.push({ url: 'custom-fields', body: field });
        custom.push({
          field: 'cf_niva',
          type: 'select',
          custom: true,
          label: field.label,
          options: (field.options ?? []).map((label) => ({ value: label.toLowerCase(), label })),
        });
        return Response.json(
          { field: { id: 'f1', key: 'niva', label: field.label } },
          { status: 201 },
        );
      },
      'POST /api/o/exempel/field-options': (init) => {
        const option = body(init) as { label: string };
        calls.push({ url: 'field-options', body: option });
        sources.push({ value: 'massa', label: option.label });
        return Response.json({ option: { value: 'massa', label: option.label } }, { status: 201 });
      },
    };
    return { calls, handlers };
  }

  it('lets an admin create a select field prefilled from the column, and maps it', async () => {
    const api = growingTargets();
    await toMapping(companiesFile(), 'companies', api.handlers);
    expect(selected(target('Nivå'))).toBe('Ignorera');
    fireEvent.change(target('Nivå'), { target: { value: 'create' } });

    const dialog = await screen.findByRole('dialog', { name: 'Skapa nytt fält' });
    expect(within(dialog).getByLabelText('Namn på fältet')).toHaveValue('Nivå');
    expect(selected(within(dialog).getByLabelText<HTMLSelectElement>('Typ'))).toBe('Val');
    expect(within(dialog).getByLabelText('Alternativ (ett per rad)')).toHaveValue('Guld\nSilver');
    await expectNoA11yViolations(document.body);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa fält' }));

    await waitFor(() => expect(selected(target('Nivå'))).toBe('Nivå'));
    expect(api.calls).toEqual([
      {
        url: 'custom-fields',
        body: {
          object_type: 'company',
          label: 'Nivå',
          type: 'select',
          options: ['Guld', 'Silver'],
        },
      },
    ]);
    expect(within(row('Nivå')).getByText('Manuellt mappad')).toBeInTheDocument();
    expect(selected(screen.getByLabelText<HTMLSelectElement>('Vad blir ”Guld”?'))).toBe('Guld');
  });

  it('lets an admin add a missing option to Källa', async () => {
    const api = growingTargets();
    await toMapping(companiesFile(), 'companies', api.handlers);
    const choice = () => screen.getByLabelText<HTMLSelectElement>('Vad blir ”Mässa”?');
    expect(selected(choice())).toBe('Annat');
    fireEvent.change(choice(), { target: { value: 'create' } });
    await waitFor(() => expect(selected(choice())).toBe('Mässa'));
    expect(api.calls).toEqual([
      {
        url: 'field-options',
        body: { object_type: 'company', field_key: 'lead_source', label: 'Mässa' },
      },
    ]);
  });

  it('offers a member neither a new field nor a new option', async () => {
    const api = growingTargets();
    await toMapping(companiesFile(), 'companies', {
      ...api.handlers,
      'GET /api/o/exempel/context': MEMBER_CONTEXT,
    });
    expect([...target('Nivå').options].map((option) => option.value)).not.toContain('create');
    const choice = screen.getByLabelText<HTMLSelectElement>('Vad blir ”Mässa”?');
    expect([...choice.options].map((option) => option.value)).not.toContain('create');
  });

  describe('saved mappings (#66)', () => {
    const CSV = 'Namn;Ort;Källa;Extra\nExempel Grossisten AB;Umeå;Google;x\n';
    const MAPPINGS = '/api/o/exempel/import-mappings';

    it('suggests a saved mapping and applies it', async () => {
      const suggest = vi.fn(() =>
        Response.json({
          template: {
            id: 't1',
            name: 'Mässlista',
            shape: 'companies',
            headers: ['Namn', 'Ort', 'Källa', 'Telefon'],
            exact: false,
            coverage: 0.75,
            mapping: {
              version: 1,
              columns: [
                { header: 'Namn', target: { kind: 'field', entity: 'company', field: 'name' } },
                { header: 'Ort', target: { kind: 'note' } },
                {
                  header: 'Kalla',
                  target: { kind: 'field', entity: 'company', field: 'lead_source' },
                },
                { header: 'Telefon', target: { kind: 'field', entity: 'company', field: 'phone' } },
              ],
              values: { Kalla: { Google: { kind: 'note' } } },
              owners: {},
            },
          },
        }),
      );
      await toMapping(csvFile('massa.csv', CSV), 'companies', {
        [`GET ${MAPPINGS}/suggest`]: suggest,
      });

      const banner = await screen.findByRole('region', { name: 'Sparad mappning' });
      expect(banner).toHaveTextContent('Den här filen liknar ”Mässlista”. Använd sparad mappning?');
      fireEvent.click(within(banner).getByRole('button', { name: 'Använd' }));

      expect(selected(target('Ort'))).toBe('Lägg i anteckning');
      expect(selected(target('Källa'))).toBe('Källa');
      expect(selected(target('Extra'))).toBe('Ignorera');
      expect(screen.getByText('Mappningen ”Mässlista” används.')).toBeInTheDocument();
      expect(screen.getByText(/1 kolumn i mallen saknas i filen/)).toHaveTextContent('(Telefon)');
      expect(screen.queryByRole('region', { name: 'Sparad mappning' })).toBeNull();
      expect(suggest).toHaveBeenCalledTimes(1);
    });

    it('saves the mapping under a name', async () => {
      let saved: Record<string, unknown> = {};
      await toMapping(csvFile('massa.csv', CSV), 'companies', {
        [`GET ${MAPPINGS}/suggest`]: () => Response.json({ template: null }),
        [`POST ${MAPPINGS}`]: (init) => {
          saved = JSON.parse(String(init?.body)) as Record<string, unknown>;
          return Response.json({ template: { id: 't2', name: saved.name } }, { status: 201 });
        },
      });

      fireEvent.click(screen.getByRole('button', { name: 'Spara mappning…' }));
      const dialog = await screen.findByRole('dialog', { name: 'Spara mappning' });
      fireEvent.change(within(dialog).getByLabelText('Namn på mappningen'), {
        target: { value: 'Mässlista' },
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

      expect(await screen.findByText('Mappningen ”Mässlista” sparades.')).toBeInTheDocument();
      expect(saved).toMatchObject({
        name: 'Mässlista',
        shape: 'companies',
        headers: ['Namn', 'Ort', 'Källa', 'Extra'],
        mapping: {
          version: 1,
          columns: [
            { header: 'Namn', target: { kind: 'field', entity: 'company', field: 'name' } },
            expect.objectContaining({ header: 'Ort' }),
            expect.objectContaining({ header: 'Källa' }),
            expect.objectContaining({ header: 'Extra' }),
          ],
        },
      });
    });
  });
});
