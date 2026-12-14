import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { useToast } from '@/components/toast/Toast';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';

import {
  disconnectGmail,
  fetchGmailCard,
  GMAIL_ERROR_KEYS,
  gmailCardKey,
  gmailConnectUrl,
  isGmailErrorCode,
  linkGmail,
  syncGmailNow,
} from './api';

const SYNC_TIME: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' };

function formatTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(intlLocale(), { ...SYNC_TIME, timeZone }).format(new Date(iso));
}

function go(url: string) {
  window.location.assign(url);
}

/**
 * "Gmail" (#125), on Inställningar → E-post: a Gmail or Google Workspace mailbox,
 * connected read-only with the `gmail.metadata` scope. The CRM reads sender, recipients,
 * subject and date to see sends and replies; it can never send or read the content (R1).
 * Drafts still open as a Gmail compose window (#124). Hidden until the server offers it.
 */
export function GmailCard() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const queryClient = useQueryClient();
  const [search, setSearch] = useSearchParams();
  const key = gmailCardKey(slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchGmailCard(slug) });
  const titleId = useId();
  const [confirming, setConfirming] = useState(false);
  const closeDialog = useCallback(() => setConfirming(false), []);

  const store = (data: Awaited<ReturnType<typeof fetchGmailCard>>) => {
    queryClient.setQueryData(key, data);
    // The compose dialog waits for a Gmail send once the mailbox syncs here.
    void queryClient.invalidateQueries({ queryKey: ['org', slug, 'mail', 'compose'] });
  };
  const link = useMutation({ mutationFn: () => linkGmail(slug), onSuccess: store });
  const disconnect = useMutation({
    mutationFn: () => disconnectGmail(slug),
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ['org'] });
      queryClient.setQueryData(key, data);
      setConfirming(false);
    },
  });
  const sync = useMutation({
    mutationFn: () => syncGmailNow(slug),
    onSuccess: () => toast({ message: t('mail.gmail.syncQueued') }),
    onError: (caught) =>
      toast({
        message:
          caught instanceof ApiError && caught.code === 'sync_rate_limited'
            ? t('mail.gmail.syncRateLimited')
            : t('mail.gmail.errors.failed'),
      }),
  });

  const connected = search.get('gmail') === 'connected';
  const errorCode = search.get('gmail_error');
  const address = card.data?.account?.email_address;

  // "Gmail är anslutet: {adress}" once, after the redirect back from Google.
  useEffect(() => {
    if (!connected || !address) return;
    toast({ message: t('mail.gmail.connectedToast', { address }) });
    const next = new URLSearchParams(search);
    next.delete('gmail');
    setSearch(next, { replace: true });
  }, [connected, address, search, setSearch, t, toast]);

  if (card.isPending || card.isError) return null;
  const data = card.data;
  const account = data.account;
  // Not offered on this server, and nothing connected: no card at all.
  if (!data.available && !account) return null;
  const state = data.sync;

  return (
    <section className="mail-settings__card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('mail.gmail.title')}</h2>

      {errorCode && (
        <p className="mail-settings__error" role="alert">
          {isGmailErrorCode(errorCode)
            ? t(GMAIL_ERROR_KEYS[errorCode])
            : t('mail.gmail.errors.failed')}
        </p>
      )}

      {data.state === 'not_connected' && (
        <>
          <p>{t('mail.gmail.intro')}</p>
          <ul className="mail-settings__hints">
            <li>{t('mail.gmail.readOnly')}</li>
            <li>{t('mail.gmail.draftsHint')}</li>
            <li>{t('mail.gmail.privacyHint')}</li>
          </ul>
          <div className="mail-settings__actions">
            <button
              type="button"
              className="button button--primary"
              onClick={() => go(gmailConnectUrl(slug))}
            >
              {t('mail.gmail.connect')}
            </button>
          </div>
        </>
      )}

      {data.state === 'connected_elsewhere' && account && (
        <>
          <p>
            {t('mail.connect.useHereQuestion', {
              address: account.email_address,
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

      {account && (data.state === 'connected' || data.state === 'needs_reauth') && (
        <>
          <dl className="mail-settings__facts">
            <div>
              <dt>{t('mail.connect.status')}</dt>
              <dd>{data.needs_reauth ? t('mail.gmail.expired') : t('mail.connect.connected')}</dd>
            </div>
            <div>
              <dt>{t('mail.connect.address')}</dt>
              <dd>{account.email_address}</dd>
            </div>
            <div>
              <dt>{t('mail.connect.lastSynced')}</dt>
              <dd>
                {account.last_synced_at
                  ? formatTime(account.last_synced_at, organization.time_zone)
                  : t('mail.gmail.notSyncedYet')}
              </dd>
            </div>
          </dl>
          <p className="mail-settings__hint">{t('mail.gmail.readOnly')}</p>
          {state?.status === 'resyncing' && !data.needs_reauth && (
            <p role="status">{t('mail.gmail.resyncing')}</p>
          )}
          {state?.failing && !data.needs_reauth && (
            <p className="mail-settings__error" role="status">
              {state.retry_after
                ? t('mail.gmail.syncFailing', {
                    time: formatTime(state.retry_after, organization.time_zone),
                  })
                : t('mail.gmail.syncFailingSoon')}
            </p>
          )}
          {data.needs_reauth && (
            <div className="mail-settings__form">
              <p role="alert">{t('mail.gmail.reauthBanner')}</p>
              <div className="mail-settings__actions">
                <button
                  type="button"
                  className="button button--primary"
                  onClick={() => go(gmailConnectUrl(slug))}
                >
                  {t('mail.gmail.reconnect')}
                </button>
              </div>
            </div>
          )}
          <div className="mail-settings__actions">
            {!data.needs_reauth && data.linked_here && data.available && (
              <button
                type="button"
                className="button"
                disabled={sync.isPending}
                onClick={() => sync.mutate()}
              >
                {t('mail.gmail.syncNow')}
              </button>
            )}
            <button type="button" className="button" onClick={() => setConfirming(true)}>
              {t('mail.gmail.disconnect')}
            </button>
          </div>
        </>
      )}

      {disconnect.isError && (
        <p className="mail-settings__error" role="alert">
          {t('mail.lifecycle.failed')}
        </p>
      )}

      {confirming && (
        <ConfirmMailDialog
          title={t('mail.gmail.disconnectTitle')}
          text={t('mail.gmail.disconnectText')}
          confirmLabel={t('mail.gmail.disconnect')}
          busy={disconnect.isPending}
          onConfirm={() => disconnect.mutate()}
          onCancel={closeDialog}
        />
      )}
    </section>
  );
}
