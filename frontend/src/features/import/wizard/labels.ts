import type { ImportShape } from '@/api/imports';
import type { CsvEncoding, Delimiter, FileKind } from '@/features/import/parse/types';
import { LOCALE } from '@/lib/format';
import { perLocale } from '@/i18n/locale';

export const SHAPE_LABELS = {
  companies: 'imports.upload.shapes.companies',
  contacts: 'imports.upload.shapes.contacts',
  contacts_with_company: 'imports.upload.shapes.contactsWithCompany',
  deals_with_company_contact: 'imports.upload.shapes.dealsWithCompanyContact',
} as const satisfies Record<ImportShape, string>;

export const SHAPE_HINTS = {
  companies: 'imports.upload.shapeHints.companies',
  contacts: 'imports.upload.shapeHints.contacts',
  contacts_with_company: 'imports.upload.shapeHints.contactsWithCompany',
  deals_with_company_contact: 'imports.upload.shapeHints.dealsWithCompanyContact',
} as const satisfies Record<ImportShape, string>;

export const KIND_LABELS = {
  csv: 'imports.upload.kinds.csv',
  xlsx: 'imports.upload.kinds.xlsx',
  xls: 'imports.upload.kinds.xls',
} as const satisfies Record<FileKind, string>;

export const ENCODING_LABELS = {
  'utf-8': 'imports.upload.encodings.utf8',
  'windows-1252': 'imports.upload.encodings.windows1252',
  'utf-16le': 'imports.upload.encodings.utf16',
} as const satisfies Record<CsvEncoding, string>;

export const ENCODING_CHOICES: readonly CsvEncoding[] = ['utf-8', 'windows-1252', 'utf-16le'];

export const DELIMITER_LABELS = {
  ';': 'imports.upload.delimiters.semicolon',
  ',': 'imports.upload.delimiters.comma',
  '\t': 'imports.upload.delimiters.tab',
  '|': 'imports.upload.delimiters.pipe',
} as const satisfies Record<Delimiter, string>;

/** "Lodstreck" only shows as the detected value. */
export const DELIMITER_CHOICES: readonly Delimiter[] = [';', ',', '\t'];

export const STEP_LABELS = [
  'imports.wizard.steps.upload',
  'imports.wizard.steps.map',
  'imports.wizard.steps.review',
  'imports.wizard.steps.commit',
] as const;

const KILOBYTES = perLocale(
  (l) => new Intl.NumberFormat(l, { style: 'unit', unit: 'kilobyte', maximumFractionDigits: 0 }),
);
const MEGABYTES = perLocale(
  (l) => new Intl.NumberFormat(l, { style: 'unit', unit: 'megabyte', maximumFractionDigits: 1 }),
);

/** "22 kB", "1,4 MB". */
export function formatFileSize(bytes: number): string {
  if (bytes < 1024 * 1024) return KILOBYTES().format(Math.max(1, Math.round(bytes / 1024)));
  return MEGABYTES().format(bytes / (1024 * 1024));
}

const BATCH_DATE: Record<string, Intl.DateTimeFormat> = {};

/** "2026-11-30 14:05" in the organization's time zone (the API's default name too, so it
 * stays Swedish/ISO in every UI language). */
export function batchDate(date: Date, timeZone: string): string {
  BATCH_DATE[timeZone] ??= new Intl.DateTimeFormat(LOCALE, {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
  return BATCH_DATE[timeZone].format(date);
}
