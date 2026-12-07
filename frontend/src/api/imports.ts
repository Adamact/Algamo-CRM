import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** What the rows of a source represent (#54). */
export type ImportShape =
  'companies' | 'contacts' | 'contacts_with_company' | 'deals_with_company_contact';

export const IMPORT_SHAPES: readonly ImportShape[] = [
  'companies',
  'contacts',
  'contacts_with_company',
  'deals_with_company_contact',
];

export interface ImportBatch {
  id: string;
  created_by_user_id: string;
  name: string;
  /** `draft`, `planned`, `committing`, `committed`, `cancelled`, `expired`, `undone`, … */
  status: string;
  created_at: string;
  updated_at: string;
}

/** One file (and sheet) of a batch: metadata only, never its rows. */
export interface ImportSource {
  id: string;
  batch_id: string;
  position: number;
  file_name: string;
  sheet_name: string | null;
  file_size_bytes: number;
  file_sha256: string;
  row_count: number | null;
  header_row_index: number;
  encoding: string | null;
  delimiter: string | null;
  shape: ImportShape;
}

export interface ImportBatchDetail {
  batch: ImportBatch;
  sources: ImportSource[];
}

export interface NewImportSource {
  file_name: string;
  sheet_name: string | null;
  file_size_bytes: number;
  file_sha256: string;
  row_count: number;
  header_row_index: number;
  encoding: string | null;
  delimiter: string | null;
  shape: ImportShape;
}

export type ImportSourcePatch = Partial<
  Pick<ImportSource, 'header_row_index' | 'shape' | 'row_count'>
>;

function importsPath(slug: string, path = ''): string {
  return orgPath(slug, `/imports${path}`);
}

export async function createImportBatch(slug: string, name: string): Promise<ImportBatch> {
  const { batch } = await api<{ batch: ImportBatch }>(importsPath(slug), {
    method: 'POST',
    json: { name },
  });
  return batch;
}

export function fetchImportBatch(slug: string, batchId: string): Promise<ImportBatchDetail> {
  return api<ImportBatchDetail>(importsPath(slug, `/${encodeURIComponent(batchId)}`));
}

export async function renameImportBatch(
  slug: string,
  batchId: string,
  name: string,
): Promise<ImportBatch> {
  const { batch } = await api<{ batch: ImportBatch }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}`),
    { method: 'PATCH', json: { name } },
  );
  return batch;
}

export function cancelImportBatch(slug: string, batchId: string): Promise<unknown> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/cancel`), { method: 'POST' });
}

export async function addImportSource(
  slug: string,
  batchId: string,
  source: NewImportSource,
): Promise<ImportSource> {
  const { source: created } = await api<{ source: ImportSource }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/sources`),
    { method: 'POST', json: { ...source } },
  );
  return created;
}

export async function updateImportSource(
  slug: string,
  batchId: string,
  sourceId: string,
  patch: ImportSourcePatch,
): Promise<ImportSource> {
  const { source } = await api<{ source: ImportSource }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/sources/${encodeURIComponent(sourceId)}`),
    { method: 'PATCH', json: { ...patch } },
  );
  return source;
}

export function deleteImportSource(slug: string, batchId: string, sourceId: string) {
  return api<void>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/sources/${encodeURIComponent(sourceId)}`),
    { method: 'DELETE' },
  );
}

/** A staged entity of a shape (#54): a source row of `contacts_with_company` holds both. */
export type ImportEntity = 'company' | 'contact' | 'deal';

export type ImportTargetType =
  | 'text'
  | 'longtext'
  | 'email'
  | 'phone'
  | 'url'
  | 'org_number'
  | 'amount'
  | 'date'
  | 'select'
  | 'owner';

export interface ImportTargetOption {
  value: string;
  label: string;
  /** Steg: the pipeline's name. */
  group?: string;
}

/** A field a column can be mapped to; custom fields (`cf_…`) carry their own label. */
export interface ImportTargetField {
  field: string;
  type: ImportTargetType;
  custom: boolean;
  label?: string;
  options?: ImportTargetOption[];
}

export interface ImportTargetMember {
  user_id: string;
  name: string;
  email: string;
}

/** `GET /imports/targets?shape=` (#57): the caller's organization only. */
export interface ImportTargets {
  shape: ImportShape;
  entities: { entity: ImportEntity; fields: ImportTargetField[] }[];
  members: ImportTargetMember[];
}

export function fetchImportTargets(slug: string, shape: ImportShape): Promise<ImportTargets> {
  return api<ImportTargets>(importsPath(slug, `/targets?shape=${encodeURIComponent(shape)}`));
}
