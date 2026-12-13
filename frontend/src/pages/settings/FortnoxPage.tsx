import { useMutation } from '@tanstack/react-query';
import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  disconnectFortnox,
  type FortnoxConnection,
  fortnoxConnectUrl,
  useFortnoxConnection,
  useSetFortnoxConnection,
} from '@/api/fortnox';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import './settings.css';
import './inbound-forms.css';

/** `?fortnox_error=<code>` after the redirect back from Fortnox. */
const ERROR_KEYS = {
  cancelled: 'fortnox.errors.cancelled',
  not_configured: 'fortnox.errors.notConfigured',
  license_missing: 'fortnox.errors.licenseMissing',
  invalid_grant: 'fortnox.errors.expired',
  state_invalid: 'fortnox.errors.expired',
  forbidden: 'fortnox.errors.forbidden',
  not_enabled: 'fortnox.errors.forbidden',
  not_member: 'fortnox.errors.forbidden',
  failed: 'fortnox.errors.failed',
} as const;

type ErrorCode = keyof typeof ERROR_KEYS;

const STATUS_KEYS = {
  not_connected: 'fortnox.status.not_connected',
  active: 'fortnox.status.active',
  auth_failed: 'fortnox.status.auth_failed',
  disconnected: 'fortnox.status.disconnected',
} as const;

function go(url: string) {
  window.location.assign(url);
}

function useTime() {
  const { organization } = useOrg();
  const format = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'short',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  });
  return (iso: string) => format.format(new Date(iso));
}

/**
 * Inställningar → Fortnox (#129), admins only and only when the platform admin has turned
 * Fortnox on for the organization: connect Älgamo's own Fortnox read only, see which
 * company is connected and when the tokens were last refreshed, and disconnect. #130 and
 * #131 add their sections below the connection card.
 */
export function FortnoxPage() {
  const { t } = useTranslation();
  const connection = useFortnoxConnection();
  return (
    <>
      <PageHeader title={t('fortnox.title')} />
      <p className="settings-form__hint">{t('fortnox.intro')}</p>
      {connection.isPending && <p>{t('common.loading')}</p>}
      {connection.isError && (
        <p role="alert">
          {connection.error instanceof ApiError
            ? errorMessage(connection.error)
            : t('errors.generic')}
        </p>
      )}
      {connection.data && <ConnectionCard value={connection.data} />}
    </>
  );
}

function ConnectionCard({ value }: { value: FortnoxConnection }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const time = useTime();
  const setConnection = useSetFortnoxConnection();
  const [search, setSearch] = useSearchParams();
  const [confirming, setConfirming] = useState(false);
  const titleId = useId();
  const disconnect = useMutation({
    mutationFn: () => disconnectFortnox(organization.slug),
    onSuccess: (data) => {
      setConnection(data);
      setConfirming(false);
      toast({ message: t('fortnox.disconnectedToast') });
    },
    onError: (caught) =>
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') }),
  });

  const connected = search.get('fortnox') === 'connected';
  const errorCode = search.get('fortnox_error');
  const company = value.company_name;

  // "Fortnox är anslutet" once, after the redirect back from Fortnox.
  useEffect(() => {
    if (!connected || value.status !== 'active') return;
    toast({ message: t('fortnox.connectedToast', { company: company ?? '' }) });
    const next = new URLSearchParams(search);
    next.delete('fortnox');
    setSearch(next, { replace: true });
  }, [connected, value.status, company, search, setSearch, t, toast]);

  const active = value.status === 'active';
  const failed = value.status === 'auth_failed';
  const canConnect = value.configured && !active;

  return (
    <section className="settings-form" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('fortnox.connection.title')}</h2>

      {errorCode && (
        <p className="settings-form__warning" role="alert">
          {t(ERROR_KEYS[errorCode as ErrorCode] ?? ERROR_KEYS.failed)}
        </p>
      )}
      {failed && (
        <p className="settings-form__warning" role="alert">
          {t('fortnox.connection.expired')}
        </p>
      )}
      {active && value.refresh_stale && (
        <p className="settings-form__warning" role="status">
          {t('fortnox.connection.stale')}
        </p>
      )}
      {!value.configured && <p className="settings-form__hint">{t('fortnox.notConfigured')}</p>}

      <dl className="inbound-endpoint__facts">
        <dt>{t('fortnox.connection.status')}</dt>
        <dd>{t(STATUS_KEYS[value.status])}</dd>
        {(active || failed) && company && (
          <>
            <dt>{t('fortnox.connection.company')}</dt>
            <dd>
              {value.organization_number
                ? t('fortnox.connection.connectedTo', {
                    company,
                    number: value.organization_number,
                  })
                : company}
            </dd>
          </>
        )}
        {(active || failed) && value.connected_at && (
          <>
            <dt>{t('fortnox.connection.connectedAt')}</dt>
            <dd>{time(value.connected_at)}</dd>
          </>
        )}
        {(active || failed) && value.last_refreshed_at && (
          <>
            <dt>{t('fortnox.connection.lastRefreshed')}</dt>
            <dd>{time(value.last_refreshed_at)}</dd>
          </>
        )}
      </dl>
      <p className="settings-form__hint">{t('fortnox.readOnly')}</p>

      <div className="settings-form__actions">
        {canConnect && (
          <button
            type="button"
            className="button button--primary"
            onClick={() => go(fortnoxConnectUrl(organization.slug))}
          >
            {failed ? t('fortnox.reconnect') : t('fortnox.connect')}
          </button>
        )}
        {(active || failed) && !confirming && (
          <button type="button" className="button" onClick={() => setConfirming(true)}>
            {t('fortnox.disconnect')}
          </button>
        )}
      </div>

      {confirming && (
        <div className="settings-form__section" role="group" aria-label={t('fortnox.disconnect')}>
          <p>{t('fortnox.disconnectQuestion')}</p>
          <div className="settings-form__actions">
            <button
              type="button"
              className="button button--primary"
              disabled={disconnect.isPending}
              onClick={() => disconnect.mutate()}
            >
              {t('fortnox.disconnectConfirm')}
            </button>
            <button type="button" className="button" onClick={() => setConfirming(false)}>
              {t('fortnox.cancel')}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
