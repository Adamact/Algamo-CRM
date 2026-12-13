import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { useToast } from '@/components/toast/Toast';
import {
  type CalendarShare,
  type CalendarSyncStatus,
  fetchMailAccount,
  mailAccountKey,
} from '@/features/mail/api';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { intlLocale } from '@/i18n/locale';
import { useOrg } from '@/org/useOrg';

import { calendarConnectUrl, disconnectCalendar, setCalendarShare } from './api';

const SHARE_KEYS = {
  subject: 'meetings.settings.shareSubject',
  time_only: 'meetings.settings.shareTimeOnly',
} as const satisfies Record<CalendarShare, string>;
const SHARES = Object.keys(SHARE_KEYS) as CalendarShare[];

const STATUS_KEYS = {
  pending: 'meetings.settings.status.pending',
  synced: 'meetings.settings.status.synced',
  partial: 'meetings.settings.status.partial',
  failing: 'meetings.settings.status.failing',
  needs_consent: 'meetings.settings.status.needs_consent',
} as const satisfies Record<CalendarSyncStatus, string>;

function go(url: string) {
  window.location.assign(url);
}

/**
 * "Kalender" (#127) in Inställningar → E-post: connect the Outlook calendar (read-only),
 * choose what this organization sees, disconnect with or without the synced meetings.
 */
export function CalendarSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [search, setSearch] = useSearchParams();
  const key = mailAccountKey(organization.slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchMailAccount(organization.slug) });
  const [confirming, setConfirming] = useState(false);
  const [keepMeetings, setKeepMeetings] = useState(true);
  const closeDialog = useCallback(() => setConfirming(false), []);
  const share = useMutation({
    mutationFn: (value: CalendarShare) => setCalendarShare(organization.slug, value),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      void queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'meetings'] });
      toast({ message: t('meetings.settings.saved') });
    },
  });
  const disconnect = useMutation({
    mutationFn: (keep: boolean) => disconnectCalendar(organization.slug, keep),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      void queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'meetings'] });
      setConfirming(false);
      toast({ message: t('meetings.settings.disconnectedToast') });
    },
  });

  const connected = search.get('calendar') === 'connected';
  useEffect(() => {
    if (!connected) return;
    toast({ message: t('meetings.settings.connectedToast') });
    const next = new URLSearchParams(search);
    next.delete('calendar');
    setSearch(next, { replace: true });
  }, [connected, search, setSearch, t, toast]);

  if (!card.data) return null;
  const data = card.data;
  const calendar = data.calendar;
  const title = t('meetings.settings.title');
  const mailboxReady = data.linked_here && data.state === 'connected';
  const enabled = Boolean(calendar?.enabled);
  const current = share.isPending ? share.variables : (calendar?.share ?? 'subject');
  const status = calendar?.status;

  return (
    <section className="mail-settings__card" aria-labelledby="calendar-settings-title">
      <h2 id="calendar-settings-title">{title}</h2>
      <p>{t('meetings.settings.intro')}</p>

      {search.get('calendar_error') === 'scope_missing' && (
        <p role="alert">{t('meetings.settings.scopeMissing')}</p>
      )}
      {status === 'needs_consent' && <p role="alert">{t('meetings.settings.needsConsent')}</p>}

      {!mailboxReady && (
        <p className="mail-settings__hint">{t('meetings.settings.needsMailbox')}</p>
      )}

      {mailboxReady && !enabled && (
        <button
          type="button"
          className="button button--primary"
          onClick={() => go(calendarConnectUrl(organization.slug))}
        >
          {t('meetings.settings.connect')}
        </button>
      )}

      {mailboxReady && enabled && (
        <>
          {status && status !== 'needs_consent' && (
            <p className="mail-settings__hint">
              {t(STATUS_KEYS[status], {
                time: calendar?.last_synced_at
                  ? new Intl.DateTimeFormat(intlLocale(), {
                      dateStyle: 'short',
                      timeStyle: 'short',
                      timeZone: organization.time_zone,
                    }).format(new Date(calendar.last_synced_at))
                  : '',
              })}
            </p>
          )}
          <fieldset className="mail-settings__visibility">
            <legend>{t('meetings.settings.shareTitle')}</legend>
            {SHARES.map((value) => (
              <label key={value} className="mail-settings__toggle">
                <input
                  type="radio"
                  name="calendar-share"
                  value={value}
                  checked={current === value}
                  disabled={share.isPending}
                  onChange={() => share.mutate(value)}
                />
                {t(SHARE_KEYS[value])}
              </label>
            ))}
            <p className="mail-settings__hint">{t('meetings.settings.shareHint')}</p>
          </fieldset>
          <div className="mail-settings__actions">
            <button
              type="button"
              className="button"
              onClick={() => {
                setKeepMeetings(true);
                setConfirming(true);
              }}
            >
              {t('meetings.settings.disconnect')}
            </button>
          </div>
        </>
      )}

      {confirming && (
        <ConfirmMailDialog
          title={t('meetings.settings.disconnectTitle')}
          text={t('meetings.settings.disconnectText', { org: organization.name })}
          confirmLabel={t('meetings.settings.disconnect')}
          busy={disconnect.isPending}
          onConfirm={() => disconnect.mutate(keepMeetings)}
          onCancel={closeDialog}
        >
          <fieldset className="mail-settings__visibility">
            <label className="mail-settings__toggle">
              <input
                type="radio"
                name="calendar-keep"
                checked={keepMeetings}
                onChange={() => setKeepMeetings(true)}
              />
              {t('meetings.settings.keep')}
            </label>
            <label className="mail-settings__toggle">
              <input
                type="radio"
                name="calendar-keep"
                checked={!keepMeetings}
                onChange={() => setKeepMeetings(false)}
              />
              {t('meetings.settings.remove')}
            </label>
          </fieldset>
        </ConfirmMailDialog>
      )}
    </section>
  );
}
