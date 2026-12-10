import type { ImportEntity, ImportShape, ImportTargetField, ImportTargets } from '@/api/imports';
import { escapeCsvCell } from '@/lib/normalize/csvEscape';

/**
 * The import templates (#57): headers the auto-mapper recognises exactly, so a filled-in
 * template maps 100 % with no manual change, two fictional example rows (RFC 2606
 * domains, PTS fiction numbers) and an "Instruktioner" sheet. Built in the browser;
 * nothing is stored on the server.
 */

export type TemplateId = 'kunder' | 'kontaktpersoner' | 'affarer';

export type TemplateFormat = 'xlsx' | 'csv';

export interface TemplateColumn {
  header: string;
  /** What the column fills: `entity.field`, or `note` for "Lägg i anteckning". */
  target: string;
  /** The help line in "Instruktioner". */
  help: string;
  /** The two example rows' values. */
  examples: [string, string];
}

export interface TemplateSpec {
  id: TemplateId;
  shape: ImportShape;
  fileName: string;
  columns: TemplateColumn[];
}

const COMPANY_COLUMNS: TemplateColumn[] = [
  {
    header: 'Namn',
    target: 'company.name',
    help: 'Obligatorisk. Företagets eller organisationens namn.',
    examples: ['Exempel Konsult AB', 'Testbygg i Norr AB'],
  },
  {
    header: 'Org.nr',
    target: 'company.org_number',
    help: 'Organisationsnummer, med eller utan bindestreck.',
    examples: ['432101-2348', '455502-4688'],
  },
  {
    header: 'Webbplats',
    target: 'company.website_url',
    help: 'Webbadress.',
    examples: ['https://www.example.com', 'https://example.org'],
  },
  {
    header: 'Telefon',
    target: 'company.phone',
    help: 'Växelnummer.',
    examples: ['031-390 06 23', '070-174 06 42'],
  },
  {
    header: 'Adress (gata)',
    target: 'company.address_line1',
    help: 'Gatuadress.',
    examples: ['Exempelgatan 1', 'Testvägen 12'],
  },
  {
    header: 'Postnummer',
    target: 'company.postal_code',
    help: 'Postnummer.',
    examples: ['411 01', '901 02'],
  },
  {
    header: 'Ort',
    target: 'company.city',
    help: 'Postort.',
    examples: ['Göteborg', 'Umeå'],
  },
  {
    header: 'Land',
    target: 'company.country',
    help: 'Lämna tomt för Sverige.',
    examples: ['Sverige', 'Sverige'],
  },
  {
    header: 'Bransch',
    target: 'company.industry',
    help: 'Ett av alternativen nedan.',
    examples: ['Bygg', 'IT'],
  },
  {
    header: 'Källa',
    target: 'company.lead_source',
    help: 'Hur kunden hittade er: ett av alternativen nedan.',
    examples: ['Tips från någon', 'Google-sökning'],
  },
  {
    header: 'Ansvarig',
    target: 'company.owner',
    help: 'En medlems namn eller e-postadress.',
    examples: ['Anna Exempel', 'Anna Exempel'],
  },
  {
    header: 'Anteckning',
    target: 'note',
    help: 'Allt annat. Sparas som en anteckning på posten.',
    examples: ['Kund sedan 2019.', 'Ringer helst på förmiddagen.'],
  },
];

const CONTACT_COLUMNS: TemplateColumn[] = [
  {
    header: 'Förnamn',
    target: 'contact.first_name',
    help: 'Förnamn, efternamn eller e-post är obligatoriskt.',
    examples: ['Eva', 'Per'],
  },
  {
    header: 'Efternamn',
    target: 'contact.last_name',
    help: 'Efternamn.',
    examples: ['Exempelsson', 'Testsson'],
  },
  {
    header: 'E-post',
    target: 'contact.email',
    help: 'E-postadress. Flera adresser kan skiljas med kommatecken.',
    examples: ['eva.exempelsson@example.com', 'per@example.org'],
  },
  {
    header: 'Telefon',
    target: 'contact.phone',
    help: 'Direktnummer.',
    examples: ['031-390 06 23', '031-390 06 24'],
  },
  {
    header: 'Mobil',
    target: 'contact.mobile_phone',
    help: 'Mobilnummer.',
    examples: ['070-174 06 05', '070-174 06 42'],
  },
  {
    header: 'Titel',
    target: 'contact.job_title',
    help: 'Befattning, till exempel Inköpschef.',
    examples: ['Inköpschef', 'VD'],
  },
  {
    header: 'LinkedIn',
    target: 'contact.linkedin_url',
    help: 'Länk till personens LinkedIn-profil.',
    examples: ['https://www.linkedin.com/in/exempel', 'https://www.linkedin.com/in/test'],
  },
  {
    header: 'Ansvarig',
    target: 'contact.owner',
    help: 'En medlems namn eller e-postadress.',
    examples: ['Anna Exempel', 'Anna Exempel'],
  },
  {
    header: 'Företag',
    target: 'company.name',
    help: 'Företaget personen arbetar på. Det skapas om det inte finns.',
    examples: ['Exempel Konsult AB', 'Testbygg i Norr AB'],
  },
  {
    header: 'Org.nr',
    target: 'company.org_number',
    help: 'Företagets organisationsnummer, om du har det.',
    examples: ['432101-2348', '455502-4688'],
  },
  {
    header: 'Anteckning',
    target: 'note',
    help: 'Allt annat. Sparas som en anteckning på personen.',
    examples: ['Föredrar mejl.', 'Träffades på mässan.'],
  },
];

const DEAL_COLUMNS: TemplateColumn[] = [
  {
    header: 'Affär',
    target: 'deal.name',
    help: 'Affärens namn. Obligatoriskt om inte både Företag och Steg är ifyllda.',
    examples: ['Årsavtal 2027', 'Konsultuppdrag'],
  },
  {
    header: 'Steg',
    target: 'deal.stage_id',
    help: 'Ett av stegen nedan.',
    examples: ['Ny', 'Offert skickad'],
  },
  {
    header: 'Belopp',
    target: 'deal.amount',
    help: 'Affärens värde, till exempel 12 500.',
    examples: ['12 500', '48 000'],
  },
  {
    header: 'Valuta',
    target: 'deal.currency',
    help: 'Lämna tomt för organisationens valuta.',
    examples: ['SEK', 'SEK'],
  },
  {
    header: 'Förväntat avslut',
    target: 'deal.expected_close_date',
    help: 'Datum, ÅÅÅÅ-MM-DD.',
    examples: ['2027-03-31', '2027-06-30'],
  },
  {
    header: 'Ansvarig',
    target: 'deal.owner',
    help: 'En medlems namn eller e-postadress.',
    examples: ['Anna Exempel', 'Anna Exempel'],
  },
  {
    header: 'Företag',
    target: 'company.name',
    help: 'Kunden. Den skapas om den inte finns.',
    examples: ['Exempel Konsult AB', 'Testbygg i Norr AB'],
  },
  {
    header: 'Org.nr',
    target: 'company.org_number',
    help: 'Kundens organisationsnummer, om du har det.',
    examples: ['432101-2348', '455502-4688'],
  },
  {
    header: 'Kontaktperson',
    target: 'contact.full_name',
    help: 'Kontaktpersonens för- och efternamn.',
    examples: ['Eva Exempelsson', 'Per Testsson'],
  },
  {
    header: 'E-post',
    target: 'contact.email',
    help: 'Kontaktpersonens e-postadress.',
    examples: ['eva.exempelsson@example.com', 'per@example.org'],
  },
  {
    header: 'Anteckning',
    target: 'note',
    help: 'Allt annat. Sparas som en anteckning på affären.',
    examples: ['Förnyas varje år.', 'Offert skickad i mars.'],
  },
];

export const TEMPLATES: Record<TemplateId, TemplateSpec> = {
  kunder: { id: 'kunder', shape: 'companies', fileName: 'mall_kunder', columns: COMPANY_COLUMNS },
  kontaktpersoner: {
    id: 'kontaktpersoner',
    shape: 'contacts_with_company',
    fileName: 'mall_kontaktpersoner',
    columns: CONTACT_COLUMNS,
  },
  affarer: {
    id: 'affarer',
    shape: 'deals_with_company_contact',
    fileName: 'mall_affarer',
    columns: DEAL_COLUMNS,
  },
};

export const TEMPLATE_IDS: readonly TemplateId[] = ['kunder', 'kontaktpersoner', 'affarer'];

const PRIMARY: Record<ImportShape, ImportEntity> = {
  companies: 'company',
  contacts: 'contact',
  contacts_with_company: 'contact',
  deals_with_company_contact: 'deal',
};

function optionLabels(targets: ImportTargets | null, target: string): string[] {
  const [entity, field] = target.split('.');
  return (
    targets?.entities
      .find((item) => item.entity === entity)
      ?.fields.find((item) => item.field === field)
      ?.options?.map((option) => option.label) ?? []
  );
}

const CUSTOM_EXAMPLES: Record<ImportTargetField['type'], [string, string]> = {
  text: ['Exempel', 'Test'],
  longtext: ['En längre text.', 'En till.'],
  email: ['info@example.com', 'kontakt@example.org'],
  phone: ['031-390 06 23', '070-174 06 42'],
  url: ['https://www.example.com', 'https://example.org'],
  org_number: ['432101-2348', '455502-4688'],
  amount: ['1 000', '2 500'],
  date: ['2027-01-31', '2027-02-28'],
  select: ['Alternativ 1', 'Alternativ 2'],
  owner: ['Anna Exempel', 'Anna Exempel'],
};

/**
 * The template's columns for this organization: the standard ones, then the primary
 * entity's active custom fields (by label). Select columns show the org's own options
 * (first two as examples), owner columns its first member: every column has example
 * values, so a re-uploaded template maps all of them.
 */
export function templateColumns(spec: TemplateSpec, targets: ImportTargets | null) {
  const member = targets?.members[0]?.name;
  const examplesFor = (
    column: { target: string; examples: [string, string] },
    options: string[],
  ): [string, string] => {
    if (options.length > 0) return [options[0] ?? '', options[1] ?? options[0] ?? ''];
    if (column.target.endsWith('.owner') && member) return [member, member];
    return column.examples;
  };
  const standard = spec.columns.map((column) => {
    const options = optionLabels(targets, column.target);
    return { ...column, examples: examplesFor(column, options), options };
  });
  const taken = new Set(standard.map((column) => column.header.toLowerCase()));
  const primary = PRIMARY[spec.shape];
  const custom = (targets?.entities.find((item) => item.entity === primary)?.fields ?? [])
    .filter((field) => field.custom && field.label && !taken.has(field.label.toLowerCase()))
    .map((field) => {
      const options = field.options?.map((option) => option.label) ?? [];
      const column = {
        header: field.label ?? field.field,
        target: `${primary}.${field.field}`,
        help: 'Ett eget fält i er organisation.',
        examples: CUSTOM_EXAMPLES[field.type],
      };
      return { ...column, examples: examplesFor(column, options), options };
    });
  return [...standard, ...custom];
}

export type BuiltColumn = ReturnType<typeof templateColumns>[number];

/** The sheet's rows: the header row and the two example rows. */
export function templateRows(columns: readonly BuiltColumn[]): string[][] {
  return [
    columns.map((column) => column.header),
    columns.map((column) => column.examples[0]),
    columns.map((column) => column.examples[1]),
  ];
}

/** "Instruktioner": one row per column, with its allowed values. */
export function instructionRows(columns: readonly BuiltColumn[]): string[][] {
  return [
    ['Kolumn', 'Beskrivning', 'Tillåtna värden'],
    ...columns.map((column) => [column.header, column.help, column.options.join(', ')]),
    [],
    ['Ta bort exempelraderna innan du importerar. Kolumner du inte behöver kan tas bort.'],
  ];
}

/** Semicolon-separated, UTF-8 with BOM, CRLF: what Swedish Excel opens directly. */
export function templateCsv(columns: readonly BuiltColumn[]): string {
  const cell = (value: string) => {
    const text = escapeCsvCell(value);
    return /[;"\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  const lines = templateRows(columns).map((row) => row.map(cell).join(';'));
  return `\uFEFF${lines.join('\r\n')}\r\n`;
}

/** The workbook: the template sheet "Mall" and "Instruktioner". SheetJS loads on demand. */
export async function templateXlsx(columns: readonly BuiltColumn[]): Promise<ArrayBuffer> {
  const XLSX = await import('xlsx');
  const book = XLSX.utils.book_new();
  const sheet = XLSX.utils.aoa_to_sheet(templateRows(columns));
  sheet['!cols'] = columns.map((column) => ({ wch: Math.max(12, column.header.length + 2) }));
  XLSX.utils.book_append_sheet(book, sheet, 'Mall');
  XLSX.utils.book_append_sheet(
    book,
    XLSX.utils.aoa_to_sheet(instructionRows(columns)),
    'Instruktioner',
  );
  return XLSX.write(book, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
}

/** The file to download: its name and bytes. */
export async function buildTemplate(
  id: TemplateId,
  format: TemplateFormat,
  targets: ImportTargets | null,
): Promise<{ fileName: string; blob: Blob }> {
  const spec = TEMPLATES[id];
  const columns = templateColumns(spec, targets);
  if (format === 'csv') {
    return {
      fileName: `${spec.fileName}.csv`,
      blob: new Blob([templateCsv(columns)], { type: 'text/csv;charset=utf-8' }),
    };
  }
  return {
    fileName: `${spec.fileName}.xlsx`,
    blob: new Blob([await templateXlsx(columns)], {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }),
  };
}
