import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';

/** API error codes the backend returns, mapped to Swedish catalog messages. */
const ERROR_KEYS = {
  internal_error: 'errors.internal_error',
  unauthorized: 'errors.unauthorized',
  forbidden: 'errors.forbidden',
  support_session_not_allowed: 'errors.supportSessionNotAllowed',
  support_grant_not_active: 'errors.supportGrantNotActive',
  not_found: 'errors.not_found',
  // A stage suggestion someone else already decided (#128).
  not_pending: 'meetings.suggestions.notPending',
  conflict: 'errors.conflict',
  validation_error: 'errors.validation',
  rate_limited: 'errors.rate_limited',
  export_too_many_rows: 'errors.export_too_many_rows',
  invalid_export_column: 'errors.invalid_export_column',
  do_not_contact: 'errors.do_not_contact',
  email_suppressed: 'people.emailSuppressed',
  no_email: 'followUps.draft.noEmail',
  no_contact: 'followUps.draft.noContact',
  attachment_invalid: 'quotes.pdf.invalid',
  attachment_failed: 'quotes.pdf.attachFailed',
  attachment_missing: 'quotes.pdf.missing',
  batch_incomplete: 'batchOutreach.errors.incomplete',
  batch_empty: 'batchOutreach.errors.empty',
  batch_not_editable: 'batchOutreach.errors.notEditable',
  batch_not_running: 'batchOutreach.errors.notRunning',
  batch_not_retryable: 'batchOutreach.errors.notRetryable',
  batch_not_deletable: 'batchOutreach.errors.notDeletable',
  item_skipped: 'batchOutreach.errors.itemSkipped',
  mailbox_not_linked: 'batchOutreach.errors.noMailbox',
  reauth: 'batchOutreach.errors.reauth',
  stale_write: 'tenancy.staleWrite',
  invalid_option: 'kunder.invalidOption',
  invalid_tag_name: 'kunder.invalidTagName',
  quick_add_linkedin: 'quickAdd.invalidLinkedIn',
  quick_add_too_large: 'quickAdd.tooLarge',
  objection_note_required: 'privacy.clearReason',
  dpa_authority_required: 'privacy.dpa.errors.authorityRequired',
  dpa_not_applicable: 'privacy.dpa.errors.notApplicable',
  dpa_version_mismatch: 'privacy.dpa.errors.versionMismatch',
  bulk_too_many: 'bulk.tooManyError',
  import_too_many_sources: 'imports.errors.tooManySources',
  import_source_too_many_rows: 'imports.errors.sourceTooManyRows',
  import_batch_too_many_rows: 'imports.errors.batchTooManyRows',
  import_chunk_too_large: 'imports.errors.chunkTooLarge',
  import_source_duplicate: 'imports.errors.sourceDuplicate',
  import_not_editable: 'imports.errors.notEditable',
  import_not_committable: 'imports.errors.notCommittable',
  import_not_undoable: 'imports.errors.notUndoable',
  import_undo_expired: 'imports.errors.undoExpired',
  confirm_updates_required: 'imports.errors.confirmUpdates',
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
  company_not_customer: 'newsletter.errors.company_not_customer',
  opt_out_not_offered: 'newsletter.errors.opt_out_not_offered',
  newsletter_suppressed: 'newsletter.errors.newsletter_suppressed',
  newsletter_consent_active: 'newsletter.errors.newsletter_consent_active',
  newsletter_not_configured: 'newsletter.errors.newsletter_not_configured',
  too_many_api_keys: 'apiKeys.errors.tooMany',
  // The Claude connector's consent page (#391).
  claude_request_not_found: 'claudeConnector.consent.gone',
  claude_connector_disabled: 'claudeConnector.consent.disabled',
  claude_write_disabled: 'claudeConnector.consent.writeDisabled',
  claude_write_not_requested: 'claudeConnector.consent.writeNotRequested',
  mapping_name_taken: 'imports.map.templates.nameTaken',
  tier_in_use: 'quotes.errors.tierInUse',
  tier_name_taken: 'quotes.errors.tierNameTaken',
  deal_without_company: 'quotes.errors.dealWithoutCompany',
  deal_lost: 'quotes.errors.dealLost',
  illegal_transition: 'quotes.errors.illegalTransition',
  choose_recipient: 'followUps.draft.chooseRecipient',
  contact_deleted: 'followUps.draft.contactDeleted',
  submission_not_failed: 'inbound.errors.notFailed',
  submission_purged: 'inbound.errors.purged',
} as const;

/** `invalid_field` errors with a message of their own, by `field.reason` (#119). */
const FIELD_ERROR_KEYS = {
  // Nyhetsbrev → E-posttjänst (#146).
  'api_key.rejected': 'newsletterEsp.errors.keyRejected',
  'api_key.required': 'newsletterEsp.errors.keyRequired',
  'api_key.invalid': 'newsletterEsp.errors.keyInvalid',
  'audience_list_id.invalid': 'newsletterEsp.errors.listIdInvalid',
  'audience_list_id.required': 'newsletterEsp.errors.listRequired',
  'saved_view_id.private': 'newsletterEsp.errors.viewPrivate',
  'saved_view_id.not_people': 'newsletterEsp.errors.viewNotPeople',
  'saved_view_id.not_found': 'newsletterEsp.errors.viewNotFound',
  'name.taken': 'newsletterEsp.errors.nameTaken',
  // Nyhetsbrev → Anmälningsformulär (#147).
  'redirect_url.https_required': 'newsletterSignup.errors.redirect',
  'doi_template_ref.not_a_template_id': 'newsletterSignup.errors.template',
  'consent_text.required': 'newsletterSignup.errors.consentText',
  'amount_minor.negative': 'quotes.errors.amountNegative',
  'invoice_volume_per_month.negative': 'quotes.errors.invoiceVolumeNegative',
  'binding_months.negative': 'quotes.errors.bindingNegative',
  'title.required': 'quotes.errors.titleRequired',
  'tier_id.inactive': 'quotes.errors.tierInactive',
  'tier_id.with_package': 'quotes.errors.tierWithPackage',
  'sponsorship_package_id.not_sponsorship': 'quotes.errors.packageNotSponsorship',
  'status.read_only': 'quotes.errors.statusReadOnly',
  'sent_stage_id.closed_stage': 'quotes.errors.sentStageClosed',
  'stage_id.closed_stage': 'meetings.booked.stageClosed',
  'valid_until.required': 'quotes.errors.validUntilRequired',
  'valid_until.not_in_future': 'quotes.errors.validUntilNotInFuture',
  'valid_until.in_the_past': 'quotes.errors.validUntilInThePast',
  'reason.required': 'quotes.errors.reasonRequired',
  'reason.too_long': 'quotes.errors.reasonTooLong',
  'ui_font.invalid': 'appearance.errors.invalidFont',
} as const;

type KnownErrorCode = keyof typeof ERROR_KEYS;

function isKnownErrorCode(code: string): code is KnownErrorCode {
  return Object.hasOwn(ERROR_KEYS, code);
}

/** Swedish message for an API error code; unknown codes give "Något gick fel". */
/** "8 januari 2027" for the offboarding message and banner. */
export function offboardingDate(iso: string): string {
  return new Intl.DateTimeFormat(intlLocale(), {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'Europe/Stockholm',
  }).format(new Date(iso));
}

export function errorMessage(error: { code: string; details?: Record<string, unknown> }): string {
  if (error.code === 'record_conflict') {
    // A per-field edit conflict (#35): name who saved the field last.
    const name = error.details?.changed_by;
    return typeof name === 'string' && name
      ? i18n.t('kunder.conflict', { name })
      : i18n.t('kunder.conflictUnknown');
  }
  if (error.code === 'org_offboarding') {
    // Offboarding (#118): read-only until the organization is deleted.
    const at = error.details?.scheduled_at;
    return typeof at === 'string'
      ? i18n.t('tenancy.offboarding', { date: offboardingDate(at) })
      : i18n.t('tenancy.offboardingNoDate');
  }
  if (error.code === 'esp_failed') {
    // The ESP refused or failed (#141): its short code in words, never its message.
    const code = String(error.details?.code ?? 'internal_error');
    return i18n.t('newsletterEsp.errors.espFailed', {
      reason: i18n.t(`newsletterEsp.failures.${code}`, { defaultValue: code }),
    });
  }
  if (error.code === 'batch_too_large') {
    // Utskick (#144): "Max {n} mottagare per utskick – minska urvalet."
    return i18n.t('batchOutreach.errors.tooLarge', { count: Number(error.details?.max ?? 0) });
  }
  if (error.code === 'batch_daily_cap') {
    return i18n.t('batchOutreach.errors.dailyCap', { count: Number(error.details?.cap ?? 0) });
  }
  if (error.code === 'invalid_field') {
    const field = `${String(error.details?.field)}.${String(error.details?.reason)}`;
    if (Object.hasOwn(FIELD_ERROR_KEYS, field)) {
      return i18n.t(FIELD_ERROR_KEYS[field as keyof typeof FIELD_ERROR_KEYS]);
    }
  }
  if (isKnownErrorCode(error.code)) {
    return i18n.t(ERROR_KEYS[error.code]);
  }
  return i18n.t('errors.generic');
}
