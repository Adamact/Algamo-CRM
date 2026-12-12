// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { strToU8, zipSync } from 'fflate';
import * as XLSX from 'xlsx';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { detectEncoding, sniffDelimiter } from './csv';
import { detectHeaderRow, uniqueHeaders } from './headerDetection';
import { acceptFile, inspectBytes, readSheetBytes } from './parse';
import { MAX_DATA_ROWS, MAX_FILE_BYTES, ParseError, type SheetData } from './types';
import { serialToIso } from './xlsx';
import { checkZipSizes } from './zipGuard';

const FIXTURES = fileURLToPath(new URL('../../../../../tests/fixtures/import/', import.meta.url));

function fixture(name: string): Uint8Array {
  return new Uint8Array(readFileSync(FIXTURES + name));
}

function texts(data: SheetData, row: number): string[] {
  return (data.rows[row] ?? []).map((cell) => cell.text);
}

function column(data: SheetData, header: string): string[] {
  const index = data.headers.indexOf(header);
  return data.rows.map((row) => row[index]?.text ?? '');
}

function utf8(text: string): Uint8Array {
  return new TextEncoder().encode(text);
}

function codeOf(work: () => unknown): string | null {
  try {
    work();
    return null;
  } catch (error) {
    return error instanceof ParseError ? error.code : 'other';
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe('CSV fixtures', () => {
  it('reads the Swedish Excel save: Windows-1252, sep=; and non-breaking spaces', async () => {
    const bytes = fixture('kunder_semikolon_win1252.csv');
    const info = await inspectBytes('kunder_semikolon_win1252.csv', bytes);
    expect(info).toMatchObject({
      kind: 'csv',
      sizeBytes: bytes.byteLength,
      detectedEncoding: 'windows-1252',
      detectedDelimiter: ';',
      sheets: [{ name: 'kunder_semikolon_win1252', hidden: false, rowCountEstimate: 6 }],
    });
    expect(info.sha256).toMatch(/^[0-9a-f]{64}$/);

    const data = readSheetBytes('kunder_semikolon_win1252.csv', bytes);
    expect(data.headers[0]).toBe('Företag');
    expect(data.headers).toContain('Omsättning');
    expect(column(data, 'Kundansvarig')[0]).toBe('Åsa Öberg');
    expect(column(data, 'Ort')).toContain('Luleå');
    expect(column(data, 'Omsättning')[0]).toBe(`12${String.fromCharCode(0xa0)}500:-`);
    expect(data.rows).toHaveLength(5);
    expect(data.warnings).toEqual([]);
  });

  it('drops the BOM and turns the decomposed name into NFC', () => {
    const data = readSheetBytes('kontakter_utf8_bom.csv', fixture('kontakter_utf8_bom.csv'));
    expect(data.headers).toEqual(['Förnamn', 'Efternamn', 'E-post', 'Telefon', 'Företag', 'Titel']);
    const names = data.rows.map((row) => `${row[0]?.text} ${row[1]?.text}`);
    expect(names).toContain('Björn Nyström');
    expect(names.every((name) => name.normalize('NFC') === name)).toBe(true);
  });

  it('gives the Outlook and Google exports their headers', () => {
    const outlook = readSheetBytes(
      'outlook_kontakter_export.csv',
      fixture('outlook_kontakter_export.csv'),
    );
    expect(outlook.headers).toEqual(
      expect.arrayContaining([
        'Förnamn',
        'Efternamn',
        'E-postadress',
        'Företag',
        'Befattning',
        'Telefon (arbete)',
        'Mobiltelefon',
      ]),
    );
    expect(column(outlook, 'Efternamn')).toEqual(['Öberg', 'Åkesson', 'Holm']);

    const google = readSheetBytes(
      'google_contacts_export.csv',
      fixture('google_contacts_export.csv'),
    );
    expect(google.headers).toEqual(
      expect.arrayContaining(['First Name', 'Last Name', 'E-mail 1 - Value', 'Organization Name']),
    );
    expect(column(google, 'Organization Name')).toContain('Exempel Café Ängelholm HB');
  });

  it('warns about ragged rows with their row numbers and keeps the width', () => {
    const data = readSheetBytes('trasig.csv', fixture('trasig.csv'));
    expect(data.warnings).toEqual([
      { code: 'ragged_row', row: 5 },
      { code: 'ragged_row', row: 6 },
      { code: 'ragged_row', row: 8 },
    ]);
    expect(data.rows.every((row) => row.length === data.headers.length)).toBe(true);
    // Row numbers as the file shows them: the header is row 1, the empty row 7 is skipped.
    expect(data.rowNumbers).toEqual([2, 3, 4, 5, 6, 8]);
    expect(texts(data, 3)).toEqual([
      'Demo Åkeri & Co AB',
      'ABC123-4567',
      'lena ek@example.com',
      '2025-13-01',
      '',
    ]);
  });

  it('flags a quote that does not close its field, with its row (#288)', () => {
    const csv = 'Företagsnamn;Ort\r\n"Kullen" Bygg AB;Lund\r\nAlfa AB;Umeå\r\nBeta AB;Malmö\r\n';
    const data = readSheetBytes('citat.csv', strToU8(csv));
    // Papa reads the rest of the file into one cell: the file has to be fixed, not imported.
    expect(data.warnings[0]).toEqual({ code: 'unclosed_quote', row: 2 });
    expect(data.rows).toHaveLength(1);
  });

  it('accepts valid quoting, quotes inside a field and quoted line breaks', () => {
    const csv =
      'Företagsnamn;Ort\r\n"Bo ""Kullen"" AB";Lund\r\nBygg "Kullen" AB;Umeå\r\n"Två\r\nrader AB";Malmö\r\n';
    const data = readSheetBytes('citat.csv', strToU8(csv));
    expect(data.warnings).toEqual([]);
    expect(column(data, 'Företagsnamn')).toEqual([
      'Bo "Kullen" AB',
      'Bygg "Kullen" AB',
      'Två\r\nrader AB',
    ]);
  });

  it('returns no rows and no error for a file with headers only', () => {
    const data = readSheetBytes('tom.csv', fixture('tom.csv'));
    expect(data).toEqual({
      headers: ['Företag', 'Organisationsnummer', 'E-post'],
      rows: [],
      warnings: [],
      headerRowIndex: 0,
      rowNumbers: [],
    });
  });

  it('renames empty and repeated headers', () => {
    const data = readSheetBytes(
      'dubbel.csv',
      utf8('Namn,E-post,,E-post\nÅsa,a@example.com,x,b@example.com\n'),
    );
    expect(data.headers).toEqual(['Namn', 'E-post', 'Kolumn 3', 'E-post (2)']);
  });

  it('reads UTF-16 with a BOM, quoted line breaks and escaped quotes', () => {
    const text = 'Namn\tAnteckning\r\nÅsa\t"Rad ett\r\nrad ""två"""\r\n';
    const bytes = new Uint8Array([0xff, 0xfe, ...new Uint8Array(Buffer.from(text, 'utf16le'))]);
    expect(detectEncoding(bytes)).toBe('utf-16le');
    const data = readSheetBytes('unicode.txt', bytes);
    expect(data.headers).toEqual(['Namn', 'Anteckning']);
    expect(texts(data, 0)).toEqual(['Åsa', 'Rad ett\r\nrad "två"']);
  });

  it('sniffs the delimiter by the most consistent column count', () => {
    expect(sniffDelimiter('a|b|c\n1|2|3\n4|5|6')).toBe('|');
    expect(sniffDelimiter('a\tb\n1\t2')).toBe('\t');
    expect(sniffDelimiter('namn;belopp\nÅsa;"1,5"\nErik;"2,25"')).toBe(';');
    expect(sniffDelimiter('bara en kolumn\nrad')).toBe(',');
  });
});

describe('readSheet options', () => {
  it('uses the given header row', () => {
    const bytes = fixture('kontakter_utf8_bom.csv');
    const data = readSheetBytes('kontakter_utf8_bom.csv', bytes, { headerRowIndex: 1 });
    expect(data.headerRowIndex).toBe(1);
    expect(data.headers[0]).toBe('Åsa');
    expect(data.rows).toHaveLength(4);
  });

  it('decodes with the given encoding', () => {
    const bytes = fixture('kunder_semikolon_win1252.csv');
    const wrong = readSheetBytes('kunder.csv', bytes, { encoding: 'utf-8' });
    expect(wrong.headers[0]).toBe('F�retag');
    const right = readSheetBytes('kunder.csv', bytes, { encoding: 'windows-1252' });
    expect(right.headers[0]).toBe('Företag');
  });

  it('splits with the given delimiter', () => {
    const bytes = fixture('dubbletter.csv');
    expect(readSheetBytes('dubbletter.csv', bytes).headers).toHaveLength(7);
    const commas = readSheetBytes('dubbletter.csv', bytes, { delimiter: ',' });
    expect(commas.headers).toEqual([
      'Företag;Organisationsnummer;Förnamn;Efternamn;E-post;Telefon;Titel',
    ]);
  });

  it('stops at maxRows', () => {
    const data = readSheetBytes('dubbletter.csv', fixture('dubbletter.csv'), { maxRows: 2 });
    expect(data.rows).toHaveLength(2);
    expect(data.warnings).toEqual([]);
  });
});

describe('Excel fixtures', () => {
  it('lists the sponsor workbook sheets with the hidden one', async () => {
    const info = await inspectBytes(
      'sponsorer_partnerorg.xlsx',
      fixture('sponsorer_partnerorg.xlsx'),
    );
    expect(info.kind).toBe('xlsx');
    expect(info.sheets.map(({ name, hidden }) => ({ name, hidden }))).toEqual([
      { name: 'Sponsorer 2025', hidden: false },
      { name: 'Kontakter', hidden: false },
      { name: 'Nivåer', hidden: true },
    ]);
  });

  it('finds the header under the merged title, with dates, cached formulas and warnings', () => {
    const data = readSheetBytes('sponsorer_partnerorg.xlsx', fixture('sponsorer_partnerorg.xlsx'));
    // Row 1 is empty, row 2 a merged title and row 3 merged group headers.
    expect(data.headerRowIndex).toBe(3);
    expect(data.headers).toEqual([
      'Företag',
      'Org.nr (12 siffror)',
      'Postnummer',
      'Ort',
      'Nivå',
      'Per månad',
      'Per år',
      'Avtal från',
      'Namn',
      'Telefon',
      'E-post',
    ]);
    const first = data.rows[0] ?? [];
    expect(first[7]).toEqual({
      text: '2025-03-14',
      raw: '2025-03-14',
      type: 'd',
      numberFormat: 'yyyy-mm-dd',
    });
    // The cached value of =F5*12, never evaluated.
    expect(first[6]).toMatchObject({ raw: 30000, type: 'n' });
    // Numbers that lost their space or leading zero keep text and raw.
    expect(first[2]).toEqual({ text: '70210', raw: 70210, type: 'n' });
    expect(first[9]).toMatchObject({ raw: 701740605, type: 'n' });
    // The 12-digit organisation number shown as 1.64E+11.
    expect(first[1]).toMatchObject({
      text: '1.64E+11',
      raw: 164321012348,
      numberFormat: '0.00E+00',
    });
    expect(data.warnings).toContainEqual({ code: 'number_precision_risk', row: 5, column: 2 });
    expect(data.warnings.every((warning) => warning.code === 'number_precision_risk')).toBe(true);
    // The NFD name comes out NFC.
    expect(column(data, 'Namn')).toContain('Björn Nyström');
    expect(column(data, 'Namn').every((name) => name.normalize('NFC') === name)).toBe(true);
  });

  it('repeats a merged header value across its range', () => {
    const data = readSheetBytes('sponsorer_partnerorg.xlsx', fixture('sponsorer_partnerorg.xlsx'), {
      headerRowIndex: 2,
    });
    expect(data.headers.slice(0, 5)).toEqual([
      'Företag',
      'Företag (2)',
      'Företag (3)',
      'Företag (4)',
      'Avtal',
    ]);
  });

  it('reads another sheet, a hidden one included', () => {
    const bytes = fixture('sponsorer_partnerorg.xlsx');
    const contacts = readSheetBytes('s.xlsx', bytes, { sheetName: 'Kontakter' });
    expect(contacts.headers).toEqual(['Förnamn', 'Efternamn', 'Företag', 'E-post', 'Mobil']);
    expect(contacts.rows).toHaveLength(3);
    const levels = readSheetBytes('s.xlsx', bytes, { sheetName: 'Nivåer' });
    expect(column(levels, 'Nivå')).toEqual(['Guld', 'Silver', 'Brons']);
  });

  it('reads 1904-system dates', () => {
    const data = readSheetBytes('mac_1904.xlsx', fixture('mac_1904.xlsx'));
    expect(column(data, 'Kund sedan')).toEqual(['2019-05-20', '2021-09-01']);
    expect(data.rows.map((row) => row[2]?.raw)).toEqual(['2025-03-14', '2024-12-30']);
  });

  it('gives the same dates in UTC and in Stockholm', () => {
    const read = () =>
      JSON.stringify(
        ['sponsorer_partnerorg.xlsx', 'mac_1904.xlsx'].map((name) =>
          readSheetBytes(name, fixture(name)),
        ),
      );
    vi.stubEnv('TZ', 'UTC');
    const utc = read();
    vi.stubEnv('TZ', 'Europe/Stockholm');
    expect(read()).toBe(utc);
    vi.stubEnv('TZ', 'Pacific/Kiritimati');
    expect(read()).toBe(utc);
  });

  it('converts serials without local time', () => {
    expect(serialToIso(45730, false)).toBe('2025-03-14');
    expect(serialToIso(45730 - 1462, true)).toBe('2025-03-14');
    expect(serialToIso(45730.5, false)).toBe('2025-03-14T12:00:00');
    expect(serialToIso(61, false)).toBe('1900-03-01');
    expect(serialToIso(1, false)).toBe('1900-01-01');
  });
});

describe('limits and safety', () => {
  it('refuses unsupported types and files over 15 MB before parsing', () => {
    expect(codeOf(() => acceptFile('kontakter.vcf', 10))).toBe('unsupported_type');
    expect(codeOf(() => acceptFile('utan-filandelse', 10))).toBe('unsupported_type');
    expect(codeOf(() => acceptFile('stor.xlsx', MAX_FILE_BYTES + 1))).toBe('too_large');
    expect(acceptFile('Kunder.XLSM', MAX_FILE_BYTES)).toBe('xlsx');
    expect(acceptFile('gammal.xls', 1)).toBe('xls');
    expect(acceptFile('lista.tsv', 1)).toBe('csv');
    expect(codeOf(() => readSheetBytes('stor.csv', new Uint8Array(MAX_FILE_BYTES + 1)))).toBe(
      'too_large',
    );
  });

  it('refuses a workbook that claims to unzip to more than 200 MB', () => {
    const zip = zipSync({ 'xl/workbook.xml': strToU8('<workbook/>') }, { level: 0 });
    const view = new DataView(zip.buffer, zip.byteOffset, zip.byteLength);
    // Declare 300 MB in the central directory entry (signature 0x02014b50).
    for (let offset = 0; offset < zip.byteLength - 4; offset += 1) {
      if (view.getUint32(offset, true) === 0x02014b50)
        view.setUint32(offset + 24, 300 * 1024 * 1024, true);
    }
    expect(codeOf(() => checkZipSizes(zip))).toBe('unreadable');
    expect(codeOf(() => readSheetBytes('bomb.xlsx', zip))).toBe('unreadable');
    expect(codeOf(() => checkZipSizes(fixture('sponsorer_partnerorg.xlsx')))).toBeNull();
  });

  it('refuses a file that is not a workbook', () => {
    expect(codeOf(() => readSheetBytes('fake.xlsx', utf8('inte en arbetsbok')))).toBe('unreadable');
  });

  it('stops at 10 000 rows and parses 10 000 × 20 cells in under 10 seconds', () => {
    const rows = [Array.from({ length: 20 }, (_, i) => `Kolumn ${i + 1}`)];
    for (let r = 0; r < MAX_DATA_ROWS + 5; r += 1) {
      rows.push(Array.from({ length: 20 }, (_, c) => (c % 2 ? `Text ${r}-${c}` : String(r * c))));
    }
    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, XLSX.utils.aoa_to_sheet(rows), 'Data');
    const bytes = new Uint8Array(
      XLSX.write(book, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer,
    );

    const started = performance.now();
    const data = readSheetBytes('stor.xlsx', bytes);
    const seconds = (performance.now() - started) / 1000;
    expect(data.rows).toHaveLength(MAX_DATA_ROWS);
    expect(data.warnings).toEqual([{ code: 'row_limit_reached', row: MAX_DATA_ROWS + 2 }]);
    expect(seconds).toBeLessThan(10);
    // Building the 200 000-cell workbook takes a few seconds itself; the parse is timed above.
  }, 30_000);

  it('never touches the network or browser storage', async () => {
    const forbidden = () => {
      throw new Error('forbidden');
    };
    vi.stubGlobal('fetch', forbidden);
    vi.stubGlobal('XMLHttpRequest', forbidden);
    vi.stubGlobal('indexedDB', { open: forbidden });
    vi.stubGlobal('localStorage', { setItem: forbidden, getItem: forbidden });
    for (const name of [
      'kunder_semikolon_win1252.csv',
      'kontakter_utf8_bom.csv',
      'trasig.csv',
      'sponsorer_partnerorg.xlsx',
      'mac_1904.xlsx',
    ]) {
      await inspectBytes(name, fixture(name));
      readSheetBytes(name, fixture(name));
    }
  });

  it('uses the pinned SheetJS tarball, not npm xlsx 0.18.5', () => {
    const lock = JSON.parse(
      readFileSync(
        fileURLToPath(new URL('../../../../package-lock.json', import.meta.url)),
        'utf8',
      ),
    ) as { packages: Record<string, { version?: string; resolved?: string }> };
    expect(lock.packages['node_modules/xlsx']).toMatchObject({
      version: '0.20.3',
      resolved: 'https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz',
    });
  });
});

describe('header detection', () => {
  it('skips empty, numeric and repeated rows', () => {
    expect(
      detectHeaderRow([[], ['Rapport', 'Rapport', 'Rapport'], ['1', '2'], ['Namn', 'E-post']]),
    ).toBe(3);
    expect(
      detectHeaderRow([
        ['Namn', 'E-post'],
        ['Åsa', 'a@example.com'],
      ]),
    ).toBe(0);
    expect(detectHeaderRow([['bara en'], []])).toBe(0);
  });

  it('names columns uniquely', () => {
    expect(uniqueHeaders(['', 'Namn', 'Namn', ' ', 'Namn (2)'])).toEqual([
      'Kolumn 1',
      'Namn',
      'Namn (2)',
      'Kolumn 4',
      'Namn (2) (2)',
    ]);
  });
});
