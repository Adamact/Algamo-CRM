import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { adminConsentPath } from '@/features/mail/adminConsent';
import {
  connectUrl,
  disconnectMailbox,
  fetchMailAccount,
  linkMailbox,
  mailAccountKey,
  MICROSOFT_CONSENT_PAGES,
  type MailAccountCard,
  unlinkMailbox,
} from '@/features/mail/api';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

const ERROR_KEYS = {
  cancelled: 'mail.connect.errors.cancelled',
  send_scope: 'mail.connect.errors.sendScope',
  missing_scope: 'mail.connect.errors.failed',
  no_mailbox: 'mail.connect.errors.noMailbox',
  mailbox_connected_elsewhere: 'mail.connect.errors.connectedElsewhere',
  consent_required: 'mail.connect.errors.consentRequired',
  not_configured: 'mail.connect.errors.notConfigured',
  not_member: 'mail.connect.errors.failed',
  failed: 'mail.connect.errors.failed',
} as const;

type ErrorCode = keyof typeof ERROR_KEYS;

const SYNC_TIME: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' };

function formatSyncTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(intlLocale(), { ...SYNC_TIME, timeZone }).format(new Date(iso));
}

function go(url: string) {
  window.location.assign(url);
}

/** "Outlook / Microsoft 365": connect, see the connected address, reconnect (#69). */
export function ConnectionCard() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [search, setSearch] = useSearchParams();
  const key = mailAccountKey(organization.slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchMailAccount(organization.slug) });
  const link = useMutation({
    mutationFn: () => linkMailbox(organization.slug),
    onSuccess: (data) => queryClient.setQueryData(key, data),
  });
  const [confirming, setConfirming] = useState<'unlink' | 'disconnect' | null>(null);
  const [disconnected, setDisconnected] = useState(false);
  const closeDialog = useCallback(() => setConfirming(null), []);
  const unlink = useMutation({
    mutationFn: (linkId: string) => unlinkMailbox(organization.slug, linkId),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      setConfirming(null);
      toast({ message: t('mail.lifecycle.unlinkedToast', { org: organization.name }) });
    },
  });
  const disconnect = useMutation({
    mutationFn: () => disconnectMailbox(organization.slug),
    onSuccess: (data) => {
      // Every organization's card changed: the mailbox is gone everywhere.
      void queryClient.invalidateQueries({ queryKey: ['org'] });
      queryClient.setQueryData(key, data);
      setConfirming(null);
      setDisconnected(true);
    },
  });

  const connected = search.get('mail') === 'connected';
  const errorCode = search.get('mail_error');
  const address = card.data?.account?.email_address;

  // "Outlook är anslutet: {adress}" once, after the redirect back from Microsoft.
  useEffect(() => {
    if (!connected || !address) return;
    toast({ message: t('mail.connect.connectedToast', { address }) });
    const next = new URLSearchParams(search);
    next.delete('mail');
    setSearch(next, { replace: true });
  }, [connected, address, search, setSearch, t, toast]);

  if (card.isPending) return null;
  if (card.isError) {
    return (
      <p role="alert">
        {card.error instanceof ApiError ? errorMessage(card.error) : t('errors.generic')}
      </p>
    );
  }
  const data: MailAccountCard = card.data;

  return (
    <section className="mail-settings__card" aria-labelledby="mail-connection-title">
      <h2 id="mail-connection-title">{t('mail.connect.title')}</h2>

      {errorCode === 'replace_required' && data.account ? (
        <div className="mail-settings__notice" role="alert">
          <p>{t('mail.connect.replaceQuestion', { address: data.account.email_address })}</p>
          <button
            type="button"
            className="button button--primary"
            onClick={() => go(connectUrl(organization.slug, true))}
          >
            {t('mail.connect.replace')}
          </button>
        </div>
      ) : (
        errorCode && (
          <p className="mail-settings__error" role="alert">
            {t(ERROR_KEYS[errorCode as ErrorCode] ?? ERROR_KEYS.failed)}
            {errorCode === 'consent_required' && (
              <>
                {' '}
                <Link to={adminConsentPath(organization.slug)}>
                  {t('mail.adminConsent.guideLink')}
                </Link>
              </>
            )}
          </p>
        )
      )}

      {disconnected && (
        <div className="mail-settings__notice" role="status">
          <p>{t('mail.lifecycle.revokeQuestion')}</p>
          <ul>
            <li>
              <a href={MICROSOFT_CONSENT_PAGES.work} target="_blank" rel="noreferrer">
                {t('mail.lifecycle.revokeWork')}
              </a>
            </li>
            <li>
              <a href={MICROSOFT_CONSENT_PAGES.personal} target="_blank" rel="noreferrer">
                {t('mail.lifecycle.revokePersonal')}
              </a>
            </li>
          </ul>
        </div>
      )}

      {(unlink.isError || disconnect.isError) && (
        <p className="mail-settings__error" role="alert">
          {t('mail.lifecycle.failed')}
        </p>
      )}

      {data.state === 'not_connected' && (
        <>
          <p>{t('mail.connect.notConnected')}</p>
          <button
            type="button"
            className="button button--primary"
            onClick={() => go(connectUrl(organization.slug))}
          >
            {t('mail.connect.connect')}
          </button>
        </>
      )}

      {data.state === 'connected' && data.account && (
        <dl className="mail-settings__facts">
          <div>
            <dt>{t('mail.connect.status')}</dt>
            <dd>{t('mail.connect.connected')}</dd>
          </div>
          <div>
            <dt>{t('mail.connect.address')}</dt>
            <dd>{data.account.email_address}</dd>
          </div>
          <div>
            <dt>{t('mail.connect.lastSynced')}</dt>
            <dd>
              {data.account.last_synced_at
                ? formatSyncTime(data.account.last_synced_at, organization.time_zone)
                : t('mail.connect.notYet')}
            </dd>
          </div>
        </dl>
      )}

      {data.account && data.state !== 'disconnected' && (
        <div className="mail-settings__actions">
          {data.link_id && (
            <button type="button" className="button" onClick={() => setConfirming('unlink')}>
              {t('mail.lifecycle.unlink', { org: organization.name })}
            </button>
          )}
          <button type="button" className="button" onClick={() => setConfirming('disconnect')}>
            {t('mail.lifecycle.disconnect')}
          </button>
        </div>
      )}

      {confirming === 'unlink' && data.link_id && (
        <ConfirmMailDialog
          title={t('mail.lifecycle.unlinkTitle', { org: organization.name })}
          text={t('mail.lifecycle.unlinkText', { org: organization.name })}
          confirmLabel={t('mail.lifecycle.unlink', { org: organization.name })}
          busy={unlink.isPending}
          onConfirm={() => data.link_id && unlink.mutate(data.link_id)}
          onCancel={closeDialog}
        />
      )}

      {confirming === 'disconnect' && (
        <ConfirmMailDialog
          title={t('mail.lifecycle.disconnectTitle')}
          text={t('mail.lifecycle.disconnectText')}
          confirmLabel={t('mail.lifecycle.disconnect')}
          busy={disconnect.isPending}
          onConfirm={() => disconnect.mutate()}
          onCancel={closeDialog}
        />
      )}

      {data.state === 'connected_elsewhere' && data.account && (
        <>
          <p>
            {t('mail.connect.useHereQuestion', {
              address: data.account.email_address,
              org: organization.name,
            })}
          </p>
          <button
            type="button"
            className="button button--primary"
            disabled={link.isPending}
            onClick={() => link.mutate()}
          >
            {t('mail.connect.useHere', { org: organization.name })}
          </button>
        </>
      )}

      {(data.state === 'needs_reauth' || data.state === 'disconnected') && (
        <>
          <p>{t('mail.connect.needsReauth')}</p>
          <button
            type="button"
            className="button button--primary"
            onClick={() => go(connectUrl(organization.slug))}
          >
            {t('mail.connect.reconnect')}
          </button>
        </>
      )}

      {data.state === 'consent_required' && (
        <>
          <p>{t('mail.connect.consentRequired')}</p>
          <Link to={adminConsentPath(organization.slug)}>{t('mail.adminConsent.guideLink')}</Link>
        </>
      )}
    </section>
  );
}
