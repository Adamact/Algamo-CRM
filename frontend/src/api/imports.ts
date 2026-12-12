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
  options?: ImportBatchOptions;
  /** Only on `GET /imports/{id}` and the staging responses. */
  counts?: ImportCounts;
  /**
   * `{analyze: 'queued'}` while the worker plans the batch (#59); `{commit: {done, total,
   * failed}}` while it imports (#60).
   */
  progress?: ImportProgress;
  created_at: string;
  updated_at: string;
  /** The last finished chunk of the import (#60): "Pausad" after 2 minutes without one. */
  last_activity_at?: string;
  committed_at?: string | null;
  /** "Ångra import" is possible until then (#61). */
  undo_expires_at?: string | null;
  undone_at?: string | null;
  undone_by_user_id?: string | null;
  /** The staged values were purged 30 days after the import (#54): "Rensad efter 30 dagar". */
  data_purged_at?: string | null;
  /** Importhistorik (#61): who imported and undid it; `former` = "Tidigare medlem". */
  created_by?: ImportPerson | null;
  undone_by?: ImportPerson | null;
  /** The files (and sheets) of the batch, on the list and the detail. */
  files?: { file_name: string; sheet_name: string | null }[];
}

export interface ImportPerson {
  id: string;
  name: string | null;
  /** No longer an active member of the organization. */
  former: boolean;
}

export interface ImportProgress {
  analyze?: string;
  commit?: { done: number; total: number; failed: number };
  /** "Ångra import" (#61) while it runs. */
  undo?: { done: number; total: number; include_conflicts: boolean };
  [key: string]: unknown;
}

export interface PersonalIdAcknowledgement {
  source_id: string;
  column_key: string;
}

/** How an import changes an existing record (#59). */
export type UpdatePolicy = 'fill_empty' | 'overwrite';

export interface ImportBatchOptions {
  /** Columns an org admin chose to import although they look like personnummer (#57). */
  personal_id_columns_acknowledged?: PersonalIdAcknowledgement[];
  /** "Fyll bara i tomma fält" (default) or "Skriv över befintliga värden" (#59). */
  update_policy?: UpdatePolicy;
  /** "Skapa saknade kunder automatiskt" (default on, #59). */
  create_missing_companies?: boolean;
  /** "Återställ från papperskorgen" (default on, #59). */
  restore_deleted?: boolean;
  /** "Leadkälla för nya företag" (#274): a lead_source option for companies created
   * without one; null or "" for none. */
  new_company_lead_source?: string | null;
  [option: string]: unknown;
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
  /** The mapping step's choices (#57), versioned JSON; `{}` until mapped. */
  column_mapping?: unknown;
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
> & { column_mapping?: Record<string, unknown> };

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

/** "Importera ändå" (#57, org admins): the whole list, as the API replaces it. */
export async function acknowledgePersonalIdColumns(
  slug: string,
  batchId: string,
  acknowledged: PersonalIdAcknowledgement[],
): Promise<ImportBatch> {
  const { batch } = await api<{ batch: ImportBatch }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}`),
    { method: 'PATCH', json: { options: { personal_id_columns_acknowledged: acknowledged } } },
  );
  return batch;
}

export type StagedCellValue = string | number | boolean | null;

/** Staged rows of a batch by status and entity (#54). */
export interface ImportCounts {
  rows: number;
  source_rows: number;
  by_status: Partial<Record<StagedRowStatus, number>>;
  by_entity: Partial<Record<ImportEntity, number>>;
  by_source: Record<string, number>;
  /** The last "Analysera" (#59): while the batch is `planned`, and what was imported. */
  plan?: ImportPlanSummary;
  /** What the finished import did (#60). */
  result?: ImportResult;
  /** What "Ångra import" did (#61). */
  undo?: UndoResult;
}

/** The finished import (#60), counted per entity and action. */
export interface ImportResult {
  committed: Partial<Record<ImportEntity, Partial<Record<PlannedAction, number>>>>;
  failed: number;
  skipped: number;
  /** Rows left out in Granska; missing on imports committed before it was counted. */
  excluded?: number;
  /** Rows with errors. */
  not_imported: number;
  /** Contact rows skipped for an erased person's address (#112); missing before it. */
  suppressed?: number;
}

/** What the planner decided, by action (#59). */
export interface ImportPlanSummary {
  by_action: Partial<Record<PlannedAction, number>>;
  /** Per entity, stub companies not included ("Det här kommer att hända", #60). */
  by_entity?: Partial<Record<ImportEntity, Partial<Record<PlannedAction, number>>>>;
  /** Rows an error keeps out until the user fixes, excludes or overrides them. */
  blocked: number;
  /** Companies "Skapas automatiskt" for contacts with an unknown company. */
  stubs: number;
}

export interface StageRowsResult {
  staged: number;
  counts: ImportCounts;
}

/** Stage one chunk of mapped rows (#54); chunk 0 replaces the source's staged rows. */
export function stageImportRows(
  slug: string,
  batchId: string,
  sourceId: string,
  chunk: number,
  rows: { row: number; cells: Record<string, StagedCellValue> }[],
): Promise<StageRowsResult> {
  return api<StageRowsResult>(
    importsPath(
      slug,
      `/${encodeURIComponent(batchId)}/sources/${encodeURIComponent(sourceId)}/rows?chunk=${chunk}`,
    ),
    { method: 'PUT', json: { rows } },
  );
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

export type StagedRowStatus =
  'pending' | 'valid' | 'warning' | 'error' | 'excluded' | 'committed' | 'skipped' | 'failed';

/** A problem the server found in a staged value (#53, #54); `field` is `''` for the row. */
export interface StagedRowIssue {
  field: string;
  code: string;
  /** `info` only from the planner (#59): "Dubblett av rad 12". */
  severity: 'error' | 'warning' | 'info';
  params: Record<string, unknown>;
  /** The cell as typed, kept only for errors (the value itself is not stored). */
  input?: string;
}

/** One entity of one source row, normalized and validated by the server (#54). */
export interface StagedRow {
  id: string;
  batch_id: string;
  source_id: string;
  source_row_number: number;
  entity_type: ImportEntity;
  group_key: string;
  values: Record<string, StagedCellValue>;
  issues: StagedRowIssue[];
  status: StagedRowStatus;
  planned_action: PlannedAction | null;
  /** The user's "Åtgärd" choice, kept by every run of the planner (#59). */
  action_overridden?: boolean;
  /** The existing record (update) or, for `in_batch`, the primary row's id. */
  match_record_id?: string | null;
  /** `org_number`, `domain`, `email`, `linkedin`, `in_batch`, `deleted`, `user`, `stub`. */
  match_reason?: string | null;
  /** The existing record an update targets, in the caller's organization. */
  match_record?: { id: string; name: string; deleted: boolean } | null;
  /** The record the import wrote (#60). */
  result_record_id?: string | null;
  /** That record now (#61): "I papperskorgen" once deleted. */
  result_record?: { id: string; name: string; deleted: boolean } | null;
  /** Why the import failed the row, e.g. `changed_since_review` (#60). */
  error_code?: string | null;
  updated_at: string;
}

/** What the commit (#60) will do with a row (#59). */
export type PlannedAction = 'create' | 'update' | 'restore_and_update' | 'link_existing' | 'skip';

export interface StagedRowPage {
  rows: StagedRow[];
  /** Keyset cursor for the next page, or null on the last one. */
  next: string | null;
}

export interface StagedRowFilter {
  status?: StagedRowStatus;
  source_id?: string;
  entity_type?: ImportEntity;
  /** The plan's chips (#59): `update` includes restores. */
  action?: 'create' | 'update' | 'skip';
}

/** One keyset page of staged rows (`?after=` the previous page's `next`). */
export function fetchStagedRows(
  slug: string,
  batchId: string,
  filter: StagedRowFilter,
  after: string | null,
  limit: number,
): Promise<StagedRowPage> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(filter)) {
    if (value) query.set(key, value);
  }
  if (after) query.set('after', after);
  query.set('limit', String(limit));
  return api<StagedRowPage>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/rows?${query.toString()}`),
  );
}

export interface StagedRowPatch {
  /** Field to new text; `null` or `''` clears the field. Validated again by the server. */
  values?: Record<string, StagedCellValue>;
  excluded?: boolean;
}

export async function updateStagedRow(
  slug: string,
  batchId: string,
  rowId: string,
  patch: StagedRowPatch,
): Promise<StagedRow> {
  const { row } = await api<{ row: StagedRow }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/rows/${encodeURIComponent(rowId)}`),
    { method: 'PATCH', json: { ...patch } },
  );
  return row;
}

/** "Uteslut alla rader med fel" / "Rensa ogiltiga värden". */
export type StagedRowBulkAction = 'exclude_errors' | 'clear_invalid_optional';

export function bulkStagedRows(
  slug: string,
  batchId: string,
  action: StagedRowBulkAction,
): Promise<{ changed: number; counts: ImportCounts }> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/rows/bulk`), {
    method: 'POST',
    json: { action },
  });
}

// --- the plan (#59) ----------------------------------------------------------------------

export interface AnalyzeResult {
  /** True when the worker plans the batch (over 2 000 rows): poll the batch. */
  queued: boolean;
  plan?: ImportPlanSummary;
  counts?: ImportCounts;
}

/** "Analysera": match, dedupe and link the staged rows. */
export function analyzeImportBatch(slug: string, batchId: string): Promise<AnalyzeResult> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/analyze`), { method: 'POST' });
}

export interface CommitStarted {
  batch: ImportBatch;
  /** False when the import already runs (another tab, a double click). */
  enqueued: boolean;
}

/**
 * "Starta import" (#60): the worker imports the batch in the background; poll the batch.
 * `confirmUpdates` is "Jag förstår att befintliga poster uppdateras". Again on a paused
 * import: "Fortsätt import".
 */
export function startImportCommit(
  slug: string,
  batchId: string,
  confirmUpdates: boolean,
): Promise<CommitStarted> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/commit`), {
    method: 'POST',
    json: { confirm_updates: confirmUpdates },
  });
}

/** The "Åtgärd" override: "Skapa ny", "Uppdatera befintlig…", "Hoppa över" or back. */
export type RowActionChoice =
  { action: 'create' | 'skip' | 'auto' } | { action: 'update'; record_id: string };

export async function setStagedRowAction(
  slug: string,
  batchId: string,
  rowId: string,
  choice: RowActionChoice,
): Promise<StagedRow> {
  const { row } = await api<{ row: StagedRow }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}/rows/${encodeURIComponent(rowId)}/action`),
    { method: 'PATCH', json: { ...choice } },
  );
  return row;
}

export interface RowDiffChange {
  /** A staged field, `emails` (addresses added) or `import_note` (a new note). */
  field: string;
  current: unknown;
  new: unknown;
}

export interface RowDiff {
  policy: UpdatePolicy;
  record_id: string | null;
  changes: RowDiffChange[];
}

/** What an update row changes on its record, after the update policy. */
export function fetchRowDiff(slug: string, batchId: string, rowId: string): Promise<RowDiff> {
  return api(
    importsPath(slug, `/${encodeURIComponent(batchId)}/rows/${encodeURIComponent(rowId)}/diff`),
  );
}

export async function updateImportOptions(
  slug: string,
  batchId: string,
  options: Pick<
    ImportBatchOptions,
    'update_policy' | 'create_missing_companies' | 'restore_deleted' | 'new_company_lead_source'
  >,
): Promise<ImportBatch> {
  const { batch } = await api<{ batch: ImportBatch }>(
    importsPath(slug, `/${encodeURIComponent(batchId)}`),
    { method: 'PATCH', json: { options } },
  );
  return batch;
}

// --- the history and the undo (#61) -------------------------------------------------------

export interface ImportBatchPage {
  batches: ImportBatch[];
  /** Keyset cursor for the next (older) page, or null on the last one. */
  next: string | null;
}

/** "Importhistorik": the organization's batches, newest first. */
export function fetchImportBatches(
  slug: string,
  before: string | null,
  limit = 25,
): Promise<ImportBatchPage> {
  const query = new URLSearchParams({ limit: String(limit) });
  if (before) query.set('before', before);
  return api<ImportBatchPage>(importsPath(slug, `?${query.toString()}`));
}

/** A record the undo leaves alone, or a field it does not revert. */
export interface UndoKept {
  entity_type: ImportEntity;
  record_id: string;
  name: string | null;
  /** Records: `changed` (edited since), `related` (new note, task, …), `merged`. */
  reason?: 'changed' | 'related' | 'merged' | string;
  /** Fields: the field the import set, changed since. */
  field?: string;
}

export type EntityCounts = Partial<Record<ImportEntity, number>>;

/** "Ångra import?": what the undo would do. */
export interface UndoPreview {
  /** Created records that go to the Papperskorg. */
  created: EntityCounts;
  /** Updated records whose fields go back to their earlier values. */
  updated: EntityCounts;
  /** Records the import took out of the Papperskorg: they go back in. */
  restored: EntityCounts;
  conflicts: UndoKept[];
  conflict_count: number;
  fields_kept: UndoKept[];
  fields_kept_count: number;
  undo_expires_at: string;
}

/** What the undo did (`counts.undo`). */
export interface UndoResult {
  deleted: EntityCounts;
  reverted: EntityCounts;
  kept: UndoKept[];
  kept_count: number;
  fields_kept: UndoKept[];
  fields_kept_count: number;
}

export function fetchUndoPreview(slug: string, batchId: string): Promise<UndoPreview> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/undo-preview`));
}

/**
 * "Ångra import": the worker undoes the batch in the background; poll the batch.
 * `includeConflicts` is "Ta bort även poster som ändrats efter importen".
 */
export function startImportUndo(
  slug: string,
  batchId: string,
  includeConflicts: boolean,
): Promise<CommitStarted> {
  return api(importsPath(slug, `/${encodeURIComponent(batchId)}/undo`), {
    method: 'POST',
    json: { include_conflicts: includeConflicts },
  });
}
