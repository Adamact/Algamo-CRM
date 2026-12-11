import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { inspectBytes, readSheetBytes } from '@/features/import/parse/parse';
import { MAX_FILE_BYTES } from '@/features/import/parse/types';
import { expectNoA11yViolations } from '@/test/a11y';
import { csvFile, fixtureBytes, fixtureFile } from '@/test/importParser';
import { metaField } from '@/test/metaFields';
import { mockMatchMedia, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

vi.mock('@/features/import/wizard/parseClientInstance', async () => {
  const { inThreadParseClient } = await import('@/test/importParser');
  const client = inThreadParseClient();
  return { getParseClient: () => client };
});

const API = '/api/o/exempel/imports';

interface Call {
  method: string;
  url: string;
  body: string;
}

/** A fake imports API (#54): one batch `b1`, sources `s1`, `s2`, … in order. */
function importsApi(existing?: { batch: object; sources: object[] }) {
  const calls: Call[] = [];
  let sourceNumber = existing?.sources.length ?? 0;
  const batch = {
    id: 'b1',
    created_by_user_id: 'u1',
    name: '',
    status: 'draft',
    created_at: '2026-12-07T10:00:00Z',
    updated_at: '2026-12-07T10:00:00Z',
    ...existing?.batch,
  };
  const record =
    (method: string, url: string, answer: (body: Record<string, unknown>) => Response) =>
    (init: RequestInit | undefined) => {
      const body = typeof init?.body === 'string' ? init.body : '';
      calls.push({ method, url, body });
      return answer(body ? (JSON.parse(body) as Record<string, unknown>) : {});
    };
  const handlers: Record<string, (init: RequestInit | undefined) => Response> = {
    [`POST ${API}`]: record('POST', API, (body) => {
      batch.name = String(body.name);
      return Response.json({ batch }, { status: 201 });
    }),
    [`GET ${API}/b1`]: record('GET', `${API}/b1`, () =>
      Response.json({ batch, sources: existing?.sources ?? [] }),
    ),
    [`PATCH ${API}/b1`]: record('PATCH', `${API}/b1`, (body) =>
      Response.json({ batch: { ...batch, ...body } }),
    ),
    [`POST ${API}/b1/cancel`]: record('POST', `${API}/b1/cancel`, () =>
      Response.json({ batch: { ...batch, status: 'cancelled' } }),
    ),
    [`POST ${API}/b1/sources`]: record('POST', `${API}/b1/sources`, (body) => {
      sourceNumber += 1;
      return Response.json(
        { source: { id: `s${sourceNumber}`, batch_id: 'b1', position: sourceNumber, ...body } },
        { status: 201 },
      );
    }),
  };
  for (let n = 1; n <= 6; n += 1) {
    const url = `${API}/b1/sources/s${n}`;
    handlers[`PATCH ${url}`] = record('PATCH', url, (body) =>
      Response.json({ source: { id: `s${n}`, batch_id: 'b1', ...body } }),
    );
    handlers[`DELETE ${url}`] = record('DELETE', url, () => new Response(null, { status: 204 }));
  }
  return { calls, handlers };
}

async function upload(file: File) {
  const input = await screen.findByLabelText<HTMLInputElement>(
    'Dra och släpp en CSV- eller Excel-fil här, eller klicka för att välja',
  );
  fireEvent.change(input, { target: { files: [file] } });
}

async function card(title: string) {
  return (await screen.findByRole('article', { name: title }, { timeout: 5000 })) as HTMLElement;
}

async function loaded(title: string) {
  const element = await card(title);
  await waitFor(() => expect(within(element).queryByText('Läser filen…')).toBeNull());
  return element;
}

function selectedText(select: HTMLElement): string {
  const element = select as HTMLSelectElement;
  return element.options[element.selectedIndex]?.textContent ?? '';
}

function nextButton() {
  return screen.getByRole('button', { name: 'Nästa: Mappa kolumner' });
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('import wizard: step 1 "Ladda upp"', () => {
  it.each([
    [
      'kunder_semikolon_win1252.csv',
      'Automatisk (Windows-1252)',
      'Automatisk (Semikolon)',
      'Åsa Öberg',
    ],
    ['kontakter_utf8_bom.csv', 'Automatisk (UTF-8)', 'Automatisk (Komma)', 'Björn'],
    ['outlook_kontakter_export.csv', 'Automatisk (Windows-1252)', 'Automatisk (Komma)', 'Sören'],
    ['google_contacts_export.csv', 'Automatisk (UTF-8)', 'Automatisk (Komma)', 'Märta'],
    ['dubbletter.csv', 'Automatisk (UTF-8)', 'Automatisk (Semikolon)', 'Exempel Grossisten AB'],
  ])(
    'shows %s with its encoding, delimiter and raw preview',
    async (name, encoding, delimiter, cell) => {
      signedInMember();
      renderApp('/o/exempel/importera');
      await upload(fixtureFile(name));
      const element = await loaded(name);
      expect(selectedText(within(element).getByLabelText('Teckenkodning'))).toBe(encoding);
      expect(selectedText(within(element).getByLabelText('Avgränsare'))).toBe(delimiter);
      const preview = within(element).getByRole('region', { name: `De första raderna i ${name}` });
      expect(within(preview).getAllByText(cell).length).toBeGreaterThan(0);
      const header = within(preview).getAllByRole('row')[0] as HTMLElement;
      expect(header).toHaveAttribute('aria-current', 'true');
      expect(within(element).getByLabelText('Rubriker finns på rad')).toHaveValue(1);
      expect(nextButton()).toBeEnabled();
    },
  );

  it('lists the workbook sheets, the hidden one marked, and finds the header under the title', async () => {
    signedInMember();
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('sponsorer_partnerorg.xlsx'));
    const element = await loaded('sponsorer_partnerorg.xlsx · Sponsorer 2025');
    const sheets = within(element).getByLabelText('Välj blad') as HTMLSelectElement;
    expect(Array.from(sheets.options).map((option) => option.textContent)).toEqual([
      'Sponsorer 2025',
      'Kontakter',
      'Nivåer (dolt)',
    ]);
    expect(within(element).getByLabelText('Rubriker finns på rad')).toHaveValue(4);
    const rows = within(within(element).getByRole('region')).getAllByRole('row');
    expect(rows[3]).toHaveAttribute('aria-current', 'true');
    expect(within(rows[3] as HTMLElement).getByText('Org.nr (12 siffror)')).toBeInTheDocument();
    expect(within(element).getByText(/1,64E\+11/)).toBeInTheDocument();
    expect(within(element).getByText(/4 rader$/)).toBeInTheDocument();
  });

  it('reads 1904 dates and warns about ragged rows', async () => {
    signedInMember();
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('mac_1904.xlsx'));
    const mac = await loaded('mac_1904.xlsx · Kunder');
    expect(within(mac).getByText('2019-05-20')).toBeInTheDocument();

    await upload(fixtureFile('trasig.csv'));
    const broken = await loaded('trasig.csv');
    expect(
      within(broken).getByText('3 rader har fler eller färre kolumner än rubrikerna.'),
    ).toBeInTheDocument();
  });

  it('updates the preview and headers when the encoding, delimiter or header row changes', async () => {
    signedInMember();
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('kunder_semikolon_win1252.csv'));
    const element = await loaded('kunder_semikolon_win1252.csv');
    const region = () => within(element).getByRole('region');

    fireEvent.change(within(element).getByLabelText('Teckenkodning'), {
      target: { value: 'utf-8' },
    });
    await waitFor(() => expect(within(region()).getByText('F�retag')).toBeInTheDocument());

    fireEvent.change(within(element).getByLabelText('Teckenkodning'), {
      target: { value: 'auto' },
    });
    fireEvent.change(within(element).getByLabelText('Avgränsare'), { target: { value: ',' } });
    await waitFor(() =>
      expect(
        within(region()).getByText(
          'Företag;Organisationsnummer;Gatuadress;Postnummer;Ort;Omsättning;Kundansvarig;Webbplats',
        ),
      ).toBeInTheDocument(),
    );

    fireEvent.change(within(element).getByLabelText('Avgränsare'), { target: { value: 'auto' } });
    fireEvent.change(within(element).getByLabelText('Rubriker finns på rad'), {
      target: { value: '2' },
    });
    await waitFor(() =>
      expect(within(region()).getAllByRole('row')[1]).toHaveAttribute('aria-current', 'true'),
    );
    expect(within(element).getByText(/4 rader$/)).toBeInTheDocument();
  });

  it('refuses the same file and sheet twice; two files make two sources in one batch', async () => {
    const api = importsApi();
    signedInMember('production', api.handlers);
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('kontakter_utf8_bom.csv'));
    await loaded('kontakter_utf8_bom.csv');
    await upload(fixtureFile('kontakter_utf8_bom.csv', 'kontakter kopia.csv'));
    expect(
      await screen.findByText('Den här filen och bladet finns redan i importen.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('article', { name: 'kontakter kopia.csv' })).toBeNull();

    await upload(fixtureFile('dubbletter.csv'));
    await loaded('dubbletter.csv');
    expect(screen.getByLabelText('Namn på importen')).toHaveValue('Sammanslagning: 2 filer');
    fireEvent.click(nextButton());

    expect(await screen.findByRole('heading', { name: 'Mappa kolumner' })).toBeInTheDocument();
    expect(api.calls.filter((call) => call.method === 'POST' && call.url === API)).toHaveLength(1);
    const sources = api.calls.filter((call) => call.url === `${API}/b1/sources`);
    expect(sources.map((call) => JSON.parse(call.body).file_name)).toEqual([
      'kontakter_utf8_bom.csv',
      'dubbletter.csv',
    ]);
  });

  it('shows the Swedish message for an unsupported or too large file and creates no batch', async () => {
    const fetchMock = signedInMember('production', importsApi().handlers);
    renderApp('/o/exempel/importera');
    await upload(csvFile('kontakter.vcf', 'BEGIN:VCARD'));
    expect(
      await screen.findByText('Filtypen stöds inte. Använd CSV eller Excel (.xlsx).'),
    ).toBeInTheDocument();

    const large = csvFile('stor.csv', 'Namn\nÅsa\n');
    Object.defineProperty(large, 'size', { value: MAX_FILE_BYTES + 1 });
    await upload(large);
    expect(await screen.findByText('Filen är för stor (max 15 MB).')).toBeInTheDocument();
    expect(screen.queryByRole('article')).toBeNull();
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith(API))).toBe(false);
  });

  it('blocks "Nästa" for a sheet without data rows', async () => {
    signedInMember();
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('tom.csv'));
    const element = await loaded('tom.csv');
    expect(
      within(element).getByText('Bladet innehåller inga rader att importera.'),
    ).toBeInTheDocument();
    expect(nextButton()).toBeDisabled();
  });

  it('happy path: the Kontakter sheet as contacts with company reaches step 2 with metadata only', async () => {
    const api = importsApi();
    signedInMember('production', api.handlers);
    renderApp('/o/exempel/importera');
    await upload(fixtureFile('sponsorer_partnerorg.xlsx'));
    const first = await loaded('sponsorer_partnerorg.xlsx · Sponsorer 2025');
    fireEvent.change(within(first).getByLabelText('Välj blad'), {
      target: { value: 'Kontakter' },
    });
    const element = await loaded('sponsorer_partnerorg.xlsx · Kontakter');
    fireEvent.click(within(element).getByRole('radio', { name: /Kontaktpersoner med företag/ }));
    fireEvent.click(nextButton());

    expect(await screen.findByRole('heading', { name: 'Mappa kolumner' })).toBeInTheDocument();
    const batches = api.calls.filter((call) => call.method === 'POST' && call.url === API);
    const sources = api.calls.filter((call) => call.url === `${API}/b1/sources`);
    expect(batches).toHaveLength(1);
    expect(JSON.parse(batches[0]?.body ?? '{}').name).toMatch(
      /^Import \d{4}-\d{2}-\d{2} \d{2}:\d{2}$/,
    );
    expect(sources).toHaveLength(1);
    const body = JSON.parse(sources[0]?.body ?? '{}') as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual([
      'delimiter',
      'encoding',
      'file_name',
      'file_sha256',
      'file_size_bytes',
      'header_row_index',
      'row_count',
      'shape',
      'sheet_name',
    ]);
    expect(body).toMatchObject({
      file_name: 'sponsorer_partnerorg.xlsx',
      sheet_name: 'Kontakter',
      header_row_index: 0,
      row_count: 3,
      shape: 'contacts_with_company',
      encoding: null,
      delimiter: null,
    });

    // No request carries a cell of the file: only batch and source metadata.
    const bytes = fixtureBytes('sponsorer_partnerorg.xlsx');
    const sheets = ['Sponsorer 2025', 'Kontakter', 'Nivåer'].map((sheetName) =>
      readSheetBytes('sponsorer_partnerorg.xlsx', bytes, { sheetName }),
    );
    const cells = sheets
      .flatMap((sheet) => [...sheet.headers, ...sheet.rows.flat().map((cell) => cell.text)])
      .filter((text) => text.length >= 4 && !['Kontakter', 'Företag'].includes(text));
    expect(cells.length).toBeGreaterThan(20);
    for (const call of api.calls) {
      for (const text of cells) expect(call.body).not.toContain(text);
    }
  });

  it('cancels a saved batch after a confirmation and goes back to the list', async () => {
    const api = importsApi();
    signedInMember('production', {
      ...api.handlers,
      'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    });
    const { router } = renderApp('/o/exempel/importera');
    await upload(fixtureFile('kontakter_utf8_bom.csv'));
    await loaded('kontakter_utf8_bom.csv');
    fireEvent.click(nextButton());
    await screen.findByRole('heading', { name: 'Mappa kolumner' });
    expect(router.state.location.search).toBe('?batch=b1');

    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));
    const dialog = screen.getByRole('alertdialog');
    expect(dialog).toHaveTextContent('Avbryta importen? Inget har sparats i CRM:et.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Avbryt importen' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/companies'));
    expect(api.calls.some((call) => call.url === `${API}/b1/cancel`)).toBe(true);
  });

  it('starts a new wizard when /importera is opened again after a save', async () => {
    const api = importsApi();
    signedInMember('production', api.handlers);
    const { router } = renderApp('/o/exempel/importera?shape=deals_with_company_contact');
    await upload(fixtureFile('kontakter_utf8_bom.csv'));
    await loaded('kontakter_utf8_bom.csv');
    fireEvent.click(nextButton());
    await screen.findByRole('heading', { name: 'Mappa kolumner' });
    expect(router.state.location.search).toBe('?batch=b1&shape=deals_with_company_contact');
    // Step 2 settles (this fake API has no targets) before the user opens /importera again.
    await screen.findByText('Fälten kunde inte läsas in.');

    await router.navigate('/o/exempel/importera');
    expect(
      await screen.findByRole('button', {
        name: 'Dra och släpp en CSV- eller Excel-fil här, eller klicka för att välja',
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('article')).toBeNull();
  });

  it('cancels before anything was saved without calling the API', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/meta/person': () =>
        Response.json({ ...COMPANY_META, entity_type: 'person' }),
      'GET /api/o/exempel/records/person': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    });
    const { router } = renderApp('/o/exempel/importera?shape=contacts');
    await upload(fixtureFile('kontakter_utf8_bom.csv'));
    const element = await loaded('kontakter_utf8_bom.csv');
    expect(element.querySelector('input[type="radio"][value="contacts"]')).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));
    fireEvent.click(screen.getByRole('button', { name: 'Avbryt importen' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/people'));
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith(API))).toBe(false);
  });

  it('has no accessibility violations with a workbook loaded', async () => {
    signedInMember();
    const { container } = renderApp('/o/exempel/importera');
    await upload(fixtureFile('sponsorer_partnerorg.xlsx'));
    await loaded('sponsorer_partnerorg.xlsx · Sponsorer 2025');
    await expectNoA11yViolations(container);
  });

  it('notes that import works best on a computer below 768 px', async () => {
    mockMatchMedia(true);
    signedInMember();
    renderApp('/o/exempel/importera');
    expect(await screen.findByText('Import fungerar bäst på en dator.')).toBeInTheDocument();
  });
});

describe('import wizard: resuming a draft', () => {
  async function savedSource(name: string) {
    const bytes = fixtureBytes(name);
    const info = await inspectBytes(name, bytes);
    return {
      id: 's1',
      batch_id: 'b1',
      position: 0,
      file_name: name,
      sheet_name: null,
      file_size_bytes: bytes.byteLength,
      file_sha256: info.sha256,
      row_count: 5,
      header_row_index: 0,
      encoding: 'utf-8',
      delimiter: ',',
      shape: 'contacts_with_company',
    };
  }

  it('asks for the same file again and refuses another one', async () => {
    const api = importsApi({
      batch: { name: 'Import 2026-12-07 10:00' },
      sources: [await savedSource('kontakter_utf8_bom.csv')],
    });
    signedInMember('production', api.handlers);
    renderApp('/o/exempel/importera?batch=b1');
    const element = await card('kontakter_utf8_bom.csv');
    expect(within(element).getByText('Välj samma fil igen för att fortsätta')).toBeInTheDocument();
    expect(nextButton()).toBeDisabled();

    const input = within(element).getByLabelText('Välj filen');
    fireEvent.change(input, {
      target: { files: [fixtureFile('dubbletter.csv', 'kontakter_utf8_bom.csv')] },
    });
    expect(
      await within(element).findByText('Det här är inte samma fil som tidigare.'),
    ).toBeInTheDocument();

    fireEvent.change(within(element).getByLabelText('Välj filen'), {
      target: { files: [fixtureFile('kontakter_utf8_bom.csv')] },
    });
    const ready = await loaded('kontakter_utf8_bom.csv');
    expect(selectedText(within(ready).getByLabelText('Teckenkodning'))).toBe('Automatisk (UTF-8)');
    expect(screen.getByLabelText('Namn på importen')).toHaveValue('Import 2026-12-07 10:00');
    fireEvent.click(nextButton());
    await screen.findByRole('heading', { name: 'Mappa kolumner' });
    // The same file, sheet and options: nothing to change.
    expect(
      api.calls.filter((call) => call.method !== 'GET').map((call) => `${call.method} ${call.url}`),
    ).toEqual([]);
  });

  it('shows "Importen hittades inte." for a batch the organization does not have', async () => {
    signedInMember();
    renderApp('/o/exempel/importera?batch=annan-org-batch');
    expect(await screen.findByText('Importen hittades inte.')).toBeInTheDocument();
  });

  it("shows another member's draft read-only", async () => {
    const api = importsApi({
      batch: { created_by_user_id: 'u2', name: 'Någon annans import' },
      sources: [await savedSource('kontakter_utf8_bom.csv')],
    });
    signedInMember('production', {
      ...api.handlers,
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
        }),
    });
    renderApp('/o/exempel/importera?batch=b1');
    expect(
      await screen.findByText(
        'Bara den som startade importen eller en administratör kan fortsätta den.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nästa: Mappa kolumner' })).toBeNull();
    expect(screen.queryByText('Välj samma fil igen för att fortsätta')).toBeNull();
  });
});

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('company', 'name', 'text')],
};

describe('import permission and entry points', () => {
  function withoutImport() {
    return signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          permissions: TEST_ORG.permissions.filter((p) => p !== 'import'),
        }),
      'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    });
  }

  it('shows the Swedish message without the import permission', async () => {
    withoutImport();
    renderApp('/o/exempel/importera');
    expect(await screen.findByText('Du har inte behörighet att importera.')).toBeInTheDocument();
    expect(screen.queryByText(/Dra och släpp/)).toBeNull();
  });

  it('hides the entry points without the permission', async () => {
    withoutImport();
    renderApp('/o/exempel/companies');
    expect(await screen.findByText('Inga företag ännu.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Importera' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Har du kunder i Excel? Importera dem' })).toBeNull();
  });

  it('offers "Importera" and the guide on an empty Företag list', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    });
    const { router } = renderApp('/o/exempel/companies');
    expect(await screen.findByText('Inga företag ännu.')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Importera' })[0]).toHaveAttribute(
      'href',
      '/o/exempel/importera?shape=companies',
    );
    expect(
      screen.getByRole('link', { name: 'Har du kunder i Excel? Importera dem' }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: 'Så samlar du ihop dina kunduppgifter' }));
    expect(
      await screen.findByRole('heading', { name: 'Så samlar du ihop dina kunduppgifter' }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/o/exempel/importera/guide');
  });

  it('links the guide from step 1, and the guide back to the import', async () => {
    signedInMember();
    const { router } = renderApp('/o/exempel/importera');
    fireEvent.click(await screen.findByRole('link', { name: 'Läs guiden' }));
    expect(
      await screen.findByRole('heading', { name: 'Så samlar du ihop dina kunduppgifter' }),
    ).toBeInTheDocument();
    for (const heading of [
      '1. Var finns dina uppgifter?',
      '2. Exportera',
      '3. Städa innan import',
      '4. Importera',
      '5. Efter importen',
      'Sponsor- och partnerlistor från förra året',
    ]) {
      expect(screen.getByRole('heading', { name: heading })).toBeInTheDocument();
    }
    expect(screen.getByRole('heading', { name: 'Ladda ner mall' })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Ladda ner mallen för Affärer som CSV' }),
    ).toBeInTheDocument();
    await expectNoA11yViolations(document.body);
    fireEvent.click(screen.getByRole('link', { name: 'Till importen' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/importera'));
  });
});
