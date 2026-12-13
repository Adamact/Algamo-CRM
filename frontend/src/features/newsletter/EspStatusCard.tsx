import { useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type EspConnection, syncEsp, useRefreshEsp } from '@/api/newsletterEsp';
import { useToast } from '@/components/toast/Toast';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

/** Short failure codes of the sync (#141), in words; any other is shown as recorded. */
const FAILURES = {
  auth_failed: 'newsletterEsp.failures.auth_failed',
  rate_limited: 'newsletterEsp.failures.rate_limited',
  unavailable: 'newsletterEsp.failures.unavailable',
  list_not_found: 'newsletterEsp.failures.list_not_found',
  key_unreadable: 'newsletterEsp.failures.key_unreadable',
  suppression_key_missing: 'newsletterEsp.failures.suppression_key_missing',
  internal_error: 'newsletterEsp.failures.internal_error',
} as const;

export function failureText(
  code: string,
  t: (key: (typeof FAILURES)[keyof typeof FAILURES]) => string,
) {
  return code in FAILURES ? t(FAILURES[code as keyof typeof FAILURES]) : code;
}

export function useFormatTime() {
  const { organization } = useOrg();
  const format = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'short',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  });
  return (iso: string) => format.format(new Date(iso));
}

/**
 * "Senaste synk" (#146): what the last sync did, its failure if it failed, and "Synka nu".
 * While a requested sync waits for the worker, the overview query polls every 2 seconds
 * (`useEspOverview`), so the new counts appear without a reload.
 */
export function EspStatusCard({ connection }: { connection: EspConnection }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshEsp();
  const formatTime = useFormatTime();
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  // A second click before the first answer sends nothing (state updates are not instant).
  const inFlight = useRef(false);
  const result = connection.last_sync_result ?? {};
  const failure =
    connection.status === 'error'
      ? (connection.last_error ?? result.error ?? 'internal_error')
      : null;

  async function syncNow() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    try {
      await syncEsp(organization.slug);
      toast({ message: t('newsletterEsp.status.syncRequested') });
      await refresh();
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="settings-form esp-card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('newsletterEsp.status.title')}</h2>
      {connection.last_sync_at ? (
        <p role="status">
          {t('newsletterEsp.status.last', {
            time: formatTime(connection.last_sync_at),
            added: result.upserted ?? 0,
            removed: result.removed ?? 0,
            deleted: result.deleted ?? 0,
            problems: result.problems?.length ?? 0,
          })}
        </p>
      ) : (
        <p role="status">{t('newsletterEsp.status.never')}</p>
      )}
      {connection.last_sync_at && result.audience !== undefined && (
        <p className="settings-form__hint">
          {t('newsletterEsp.status.audience', { count: result.audience })}
        </p>
      )}
      {failure && (
        <p className="settings-form__warning" role="alert">
          {t('newsletterEsp.status.failed', { reason: failureText(failure, t) })}
        </p>
      )}
      {result.problems?.includes('view_unavailable') && (
        <p className="settings-form__warning">{t('newsletterEsp.status.viewUnavailable')}</p>
      )}
      {result.problems?.includes('segment_too_large') && (
        <p className="settings-form__warning">{t('newsletterEsp.status.segmentTooLarge')}</p>
      )}
      <div className="settings-form__actions">
        <button
          type="button"
          className="button"
          disabled={busy || connection.sync_requested}
          onClick={() => void syncNow()}
        >
          {connection.sync_requested
            ? t('newsletterEsp.status.syncing')
            : t('newsletterEsp.status.syncNow')}
        </button>
      </div>
    </section>
  );
}
