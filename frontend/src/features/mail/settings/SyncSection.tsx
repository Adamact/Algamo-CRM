import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import {
  fetchMailAccount,
  fetchMailOrgSettings,
  mailAccountKey,
  mailOrgSettingsKey,
  saveMailOrgSettings,
  setLinkSync,
  syncNow,
} from '@/features/mail/api';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { intlLocale } from '@/i18n/locale';

/** "Hämta historik för de senaste {n} dagarna": admins of the organization (#76). */
function BackfillSetting() {
  const { organization } = useOrg();
  const settings = useQuery({
    queryKey: mailOrgSettingsKey(organization.slug),
    queryFn: () => fetchMailOrgSettings(organization.slug),
  });
  if (!settings.data) return null;
  return (
    <>
      <BackfillForm initialDays={settings.data.backfill_days} />
      <DirectSendsToggle enabled={settings.data.count_direct_outlook_sends ?? true} />
      <AnyReplyToggle enabled={settings.data.count_any_message_as_reply ?? true} />
    </>
  );
}

/** "Räkna alla senare mejl från kontakten som svar" (#82, #126); on by default. */
function AnyReplyToggle({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (value: boolean) =>
      saveMailOrgSettings(organization.slug, { count_any_message_as_reply: value }),
    onSuccess: (data) => queryClient.setQueryData(mailOrgSettingsKey(organization.slug), data),
  });
  return (
    <label className="mail-settings__toggle">
      <input
        type="checkbox"
        checked={save.isPending ? save.variables : enabled}
        disabled={save.isPending}
        onChange={(event) => save.mutate(event.target.checked)}
      />
      {t('mail.detectSent.countAnyReply')}
    </label>
  );
}

/** "Räkna även e-post som skickats direkt från Outlook (utan CRM-utkast)" (#81). */
function DirectSendsToggle({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (value: boolean) =>
      saveMailOrgSettings(organization.slug, { count_direct_outlook_sends: value }),
    onSuccess: (data) => queryClient.setQueryData(mailOrgSettingsKey(organization.slug), data),
  });
  return (
    <label className="mail-settings__toggle">
      <input
        type="checkbox"
        checked={save.isPending ? save.variables : enabled}
        disabled={save.isPending}
        onChange={(event) => save.mutate(event.target.checked)}
      />
      {t('mail.detectSent.countDirect')}
    </label>
  );
}

function BackfillForm({ initialDays }: { initialDays: number }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const inputId = useId();
  const [days, setDays] = useState(String(initialDays));
  const save = useMutation({
    mutationFn: (value: number) => saveMailOrgSettings(organization.slug, { backfill_days: value }),
    onSuccess: (data) => {
      queryClient.setQueryData(mailOrgSettingsKey(organization.slug), data);
      toast({ message: t('mail.sync.backfillSaved') });
    },
  });
  const value = Number(days);
  const valid = Number.isInteger(value) && value >= 1 && value <= 365;

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (valid) save.mutate(value);
  }

  return (
    <form className="mail-settings__backfill" onSubmit={onSubmit}>
      <label htmlFor={inputId}>{t('mail.sync.backfillLabel')}</label>
      <input
        id={inputId}
        type="number"
        min={1}
        max={365}
        value={days}
        onChange={(event) => setDays(event.target.value)}
      />
      <p className="mail-settings__hint">
        {valid ? t('mail.sync.backfillHint', { count: value }) : t('mail.sync.backfillInvalid')}
      </p>
      <button type="submit" className="button" disabled={!valid || save.isPending}>
        {t('mail.sync.backfillSave')}
      </button>
    </form>
  );
}

/**
 * Synkning (#76): when the mailbox last synced, **Synka nu** (once a minute), whether
 * this organization receives mail from it, and admins' history window.
 */
export function SyncSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const canConfigure = usePermission('org.settings.update');
  const key = mailAccountKey(organization.slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchMailAccount(organization.slug) });
  const now = useMutation({
    mutationFn: () => syncNow(organization.slug),
    onSuccess: () => toast({ message: t('mail.sync.requested') }),
    onError: (error) =>
      toast({
        message:
          error instanceof ApiError && error.code === 'sync_rate_limited'
            ? t('mail.sync.rateLimited')
            : t('mail.sync.failedToRequest'),
      }),
  });
  const toggle = useMutation({
    mutationFn: (enabled: boolean) =>
      setLinkSync(organization.slug, card.data?.link_id ?? '', enabled),
    onSuccess: (data) => queryClient.setQueryData(key, data),
  });

  const data = card.data;
  const connected = data?.account && data.linked_here && data.state !== 'disconnected';

  return (
    <section className="mail-settings__card" aria-labelledby="mail-sync-title">
      <h2 id="mail-sync-title">{t('mail.sync.title')}</h2>
      {connected && data.account ? (
        <>
          <p>
            {data.account.last_synced_at
              ? t('mail.sync.lastSynced', {
                  time: new Intl.DateTimeFormat(intlLocale(), {
                    dateStyle: 'short',
                    timeStyle: 'short',
                    timeZone: organization.time_zone,
                  }).format(new Date(data.account.last_synced_at)),
                })
              : t('mail.sync.notYet')}
          </p>
          {data.sync_failing && (
            <p className="mail-settings__error" role="alert">
              {t('mail.sync.failing')}
            </p>
          )}
          <button
            type="button"
            className="button"
            disabled={now.isPending || data.state !== 'connected'}
            onClick={() => now.mutate()}
          >
            {t('mail.sync.now')}
          </button>
          <label className="mail-settings__toggle">
            <input
              type="checkbox"
              checked={data.sync_enabled}
              disabled={toggle.isPending}
              onChange={(event) => toggle.mutate(event.target.checked)}
            />
            {t('mail.sync.enabledIn', { org: organization.name })}
          </label>
        </>
      ) : (
        <p>{t('mail.sync.notConnected')}</p>
      )}
      {canConfigure && <BackfillSetting />}
    </section>
  );
}
