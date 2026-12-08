import i18n from '@/i18n';

/** API error codes the backend returns, mapped to Swedish catalog messages. */
const ERROR_KEYS = {
  internal_error: 'errors.internal_error',
  unauthorized: 'errors.unauthorized',
  forbidden: 'errors.forbidden',
  not_found: 'errors.not_found',
  conflict: 'errors.conflict',
  validation_error: 'errors.validation',
  rate_limited: 'errors.rate_limited',
  do_not_contact: 'errors.do_not_contact',
  no_email: 'followUps.draft.noEmail',
  no_contact: 'followUps.draft.noContact',
  stale_write: 'tenancy.staleWrite',
  invalid_option: 'kunder.invalidOption',
  invalid_tag_name: 'kunder.invalidTagName',
  quick_add_linkedin: 'quickAdd.invalidLinkedIn',
  quick_add_too_large: 'quickAdd.tooLarge',
  objection_note_required: 'privacy.clearReason',
  bulk_too_many: 'bulk.tooManyError',
  import_too_many_sources: 'imports.errors.tooManySources',
  import_source_too_many_rows: 'imports.errors.sourceTooManyRows',
  import_batch_too_many_rows: 'imports.errors.batchTooManyRows',
  import_chunk_too_large: 'imports.errors.chunkTooLarge',
  import_source_duplicate: 'imports.errors.sourceDuplicate',
  import_not_editable: 'imports.errors.notEditable',
  personal_id_column: 'imports.errors.personalIdColumn',
  pipeline_stage_categories: 'kunderSettings.errors.stageCategories',
  last_pipeline: 'kunderSettings.errors.lastPipeline',
  move_target_required: 'kunderSettings.errors.moveTargetRequired',
  immutable_field: 'kunderSettings.errors.immutableField',
  option_system: 'kunderSettings.errors.optionSystem',
  option_default_inactive: 'kunderSettings.errors.optionDefaultInactive',
  tag_name_taken: 'kunderSettings.errors.tagNameTaken',
  same_record: 'dedupe.errors.same_record',
  different_org_numbers: 'dedupe.errors.different_org_numbers',
  merge_already_undone: 'dedupe.errors.merge_already_undone',
  merge_snapshots_scrubbed: 'dedupe.errors.merge_snapshots_scrubbed',
  merge_undo_expired: 'dedupe.errors.merge_undo_expired',
  survivor_merged_later: 'dedupe.errors.survivor_merged_later',
  survivor_deleted: 'dedupe.errors.survivor_deleted',
  merge_changed: 'dedupe.errors.merge_changed',
  dismissal_already_revoked: 'dedupe.errors.dismissal_already_revoked',
} as const;

type KnownErrorCode = keyof typeof ERROR_KEYS;

function isKnownErrorCode(code: string): code is KnownErrorCode {
  return Object.hasOwn(ERROR_KEYS, code);
}

/** Swedish message for an API error code; unknown codes give "Något gick fel". */
export function errorMessage(error: { code: string; details?: Record<string, unknown> }): string {
  if (error.code === 'record_conflict') {
    // A per-field edit conflict (#35): name who saved the field last.
    const name = error.details?.changed_by;
    return typeof name === 'string' && name
      ? i18n.t('kunder.conflict', { name })
      : i18n.t('kunder.conflictUnknown');
  }
  if (isKnownErrorCode(error.code)) {
    return i18n.t(ERROR_KEYS[error.code]);
  }
  return i18n.t('errors.generic');
}
