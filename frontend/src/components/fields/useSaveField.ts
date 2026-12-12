import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  type FieldChange,
  patchRecord,
  type InlineEntity,
  recordKey,
  useRefreshRecord,
} from '@/api/patchRecord';
import type { RecordPage, RecordRow } from '@/api/records';
import { useToast } from '@/components/toast/Toast';
import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

export type SaveResult =
  | { ok: true; row?: RecordRow }
  /** A validation error: shown inline, the editor stays open. */
  | { ok: false; inline: string; needsConfirmation?: boolean }
  /** Conflict or another failure: a toast was shown and the value rolled back. */
  | { ok: false; inline?: undefined };

/** An `invalid_field` on these fields says what a valid value looks like. */
const FIELD_HINTS = {
  linkedin_url: 'companies.errors.linkedin',
  country: 'companies.errors.country',
  website_url: 'companies.errors.url',
  phone: 'companies.errors.phone',
  mobile_phone: 'companies.errors.phone',
  domain: 'companies.errors.domain',
  postal_code: 'companies.errors.postalCode',
} as const;

/** The inline message for a validation error, or null when it is not one. */
export function inlineMessage(error: ApiError): string | null {
  const field = error.details.field;
  const reason = error.details.reason;
  switch (error.code) {
    case 'invalid_field':
      if (field === 'org_number' && reason === 'checksum') {
        return i18n.t('companies.orgNumber.checksum');
      }
      if (field === 'org_number') return i18n.t('companies.orgNumber.format');
      if (field === 'email') return i18n.t('people.invalidEmail');
      if (field === 'amount' || field === 'amount_minor') return i18n.t('deals.invalidAmount');
      if (reason === 'required') return i18n.t('companies.errors.required');
      // What the field takes, not just "Kontrollera värdet." (crm.domain.contact_fields).
      if (typeof field === 'string' && Object.hasOwn(FIELD_HINTS, field)) {
        return i18n.t(FIELD_HINTS[field as keyof typeof FIELD_HINTS]);
      }
      return i18n.t('companies.errors.invalid');
    case 'invalid_option':
      return i18n.t('companies.errors.option');
    case 'owner_not_assignable':
      return i18n.t('companies.errors.owner');
    case 'org_number_taken':
      return i18n.t('companies.errors.orgNumberTaken');
    case 'org_number_deleted':
      return i18n.t('companies.errors.orgNumberDeleted');
    case 'personal_number_needs_confirmation':
      return i18n.t('companies.orgNumber.personal');
    case 'email_taken':
      return i18n.t('people.emailTaken');
    case 'email_taken_deleted':
      return i18n.t('people.emailTakenDeleted');
    case 'email_suppressed':
      return i18n.t('people.emailSuppressed');
    case 'person_needs_name_or_email':
      return i18n.t('people.needsNameOrEmail');
    default:
      return error.status === 422 ? errorMessage(error) : null;
  }
}

function patchRow(row: RecordRow, changes: FieldChange[]): RecordRow {
  const next: RecordRow = { ...row };
  for (const change of changes) next[change.field] = change.value;
  return next;
}

/**
 * Save field changes on one record with an optimistic update: the page and every table
 * show the new value at once and roll back if the server says no. A 409 conflict reloads
 * the value with "{fält} har ändrats av {namn}"; other failures say "Kunde inte spara".
 */
export function useSaveField(entity: InlineEntity) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const refresh = useRefreshRecord(entity);

  return async (
    row: RecordRow,
    changes: FieldChange[],
    fieldLabel: string,
    extra: Record<string, unknown> = {},
    optimistic = true,
  ): Promise<SaveResult> => {
    const pageKey = recordKey(organization.slug, entity, row.id);
    const listKey = ['org', organization.slug, 'records', entity];
    await queryClient.cancelQueries({ queryKey: pageKey });
    const pageBefore = queryClient.getQueryData<RecordRow>(pageKey);
    const listsBefore = queryClient.getQueriesData({ queryKey: listKey });
    if (optimistic) {
      if (pageBefore) queryClient.setQueryData(pageKey, patchRow(pageBefore, changes));
      queryClient.setQueriesData<{ pages: RecordPage[] }>({ queryKey: listKey }, (data) =>
        data
          ? {
              ...data,
              pages: data.pages.map((page) => ({
                ...page,
                rows: page.rows.map((r) => (r.id === row.id ? patchRow(r, changes) : r)),
              })),
            }
          : data,
      );
    }
    function rollback() {
      if (pageBefore) queryClient.setQueryData(pageKey, pageBefore);
      for (const [key, data] of listsBefore) queryClient.setQueryData(key, data);
    }
    try {
      const saved = await patchRecord(organization.slug, entity, row.id, changes, extra);
      queryClient.setQueryData(pageKey, saved);
      await refresh(row.id);
      return { ok: true, row: saved };
    } catch (error) {
      rollback();
      if (error instanceof ApiError && error.code === 'record_conflict') {
        const name = typeof error.details.changed_by === 'string' ? error.details.changed_by : '';
        toast({ message: t('recordPage.conflict', { field: fieldLabel, name }) });
        await refresh(row.id);
        return { ok: false };
      }
      if (error instanceof ApiError) {
        const inline = inlineMessage(error);
        if (inline) {
          return {
            ok: false,
            inline,
            needsConfirmation: error.code === 'personal_number_needs_confirmation',
          };
        }
      }
      toast({
        message: t('recordPage.saveFailed', {
          error: error instanceof ApiError ? errorMessage(error) : t('errors.generic'),
        }),
      });
      return { ok: false };
    }
  };
}
