import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useCallback, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';

import {
  connectImap,
  disconnectImap,
  fetchImapCard,
  type ImapCard as ImapCardData,
  imapCardKey,
  IMAP_ERROR_KEYS,
  isImapErrorCode,
  linkImap,
  syncImapNow,
  updateImapPassword,
} from './api';

const DEFAULT_PORT = 993;
const SYNC_TIME: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' };

function formatTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(intlLocale(), { ...SYNC_TIME, timeZone }).format(new Date(iso));
}

/** The Swedish message for a failed connect, password update or sync (R5: codes only). */
function useErrorText() {
  const { t } = useTranslation();
  return (caught: unknown, port: number): string => {
    if (!(caught instanceof ApiError)) return t('mail.imap.errors.failed');
    if (caught.code === 'imap_unreachable') {
      const shown = typeof caught.details.port === 'number' ? caught.details.port : port;
      return t('mail.imap.errors.unreachable', { port: shown });
    }
    if (caught.code === 'sync_rate_limited') return t('mail.imap.errors.syncRateLimited');
    if (isImapErrorCode(caught.code)) return t(IMAP_ERROR_KEYS[caught.code]);
    return t('mail.imap.errors.failed');
  };
}

interface FormValues {
  email_address: string;
  host: string;
  port: string;
  username: string;
  password: string;
}

const EMPTY: FormValues = {
  email_address: '',
  host: '',
  port: String(DEFAULT_PORT),
  username: '',
  password: '',
};

/**
 * "Anslut via IMAP" (#126), on Inställningar → E-post: for members whose email is
 * neither Microsoft nor Google. The CRM puts drafts in the mailbox's Drafts folder and
 * reads headers to see sends and replies; it never sends (no SMTP, R1).
 */
export function ImapCard() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const queryClient = useQueryClient();
  const errorText = useErrorText();
  const key = imapCardKey(slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchImapCard(slug) });
  const ids = {
    title: useId(),
    email: useId(),
    host: useId(),
    port: useId(),
    username: useId(),
    password: useId(),
    folder: useId(),
    newPassword: useId(),
  };
  const [values, setValues] = useState<FormValues>(EMPTY);
  // No Drafts folder found: the member chooses one of these (decoded names).
  const [folders, setFolders] = useState<string[] | null>(null);
  const [folder, setFolder] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [newPassword, setNewPassword] = useState('');
  const [confirming, setConfirming] = useState(false);
  const closeDialog = useCallback(() => setConfirming(false), []);
  const port = Number.parseInt(values.port, 10) || DEFAULT_PORT;

  const store = (data: ImapCardData) => {
    queryClient.setQueryData(key, data);
    // The compose dialog and the drafts follow the new mailbox.
    void queryClient.invalidateQueries({ queryKey: ['org', slug, 'mail', 'compose'] });
  };

  const connect = useMutation({
    mutationFn: () =>
      connectImap(slug, {
        email_address: values.email_address.trim(),
        host: values.host.trim(),
        port,
        username: values.username.trim(),
        password: values.password,
        drafts_folder: folders ? folder || null : null,
      }),
    onSuccess: (data) => {
      store(data);
      setValues(EMPTY);
      setFolders(null);
      setFormError(null);
      toast({ message: t('mail.imap.connectedToast', { address: data.account?.email_address }) });
    },
    onError: (caught) => {
      if (caught instanceof ApiError && caught.code === 'imap_drafts_folder_required') {
        const found = Array.isArray(caught.details.folders)
          ? caught.details.folders.map(String)
          : [];
        setFolders(found);
        // Nothing chosen for the member: the first folder is often the inbox.
        setFolder('');
        setFormError(null);
        return;
      }
      setFormError(errorText(caught, port));
    },
  });
  const password = useMutation({
    mutationFn: () => updateImapPassword(slug, newPassword),
    onSuccess: (data) => {
      store(data);
      setNewPassword('');
      setFormError(null);
      toast({ message: t('mail.imap.passwordUpdated') });
    },
    onError: (caught) => setFormError(errorText(caught, card.data?.account?.port ?? DEFAULT_PORT)),
  });
  const link = useMutation({ mutationFn: () => linkImap(slug), onSuccess: store });
  const disconnect = useMutation({
    mutationFn: () => disconnectImap(slug),
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ['org'] });
      queryClient.setQueryData(key, data);
      setConfirming(false);
    },
  });
  const sync = useMutation({
    mutationFn: () => syncImapNow(slug),
    onSuccess: () => toast({ message: t('mail.imap.syncQueued') }),
    onError: (caught) => toast({ message: errorText(caught, DEFAULT_PORT) }),
  });

  if (card.isPending || card.isError) return null;
  const data = card.data;
  const account = data.account;

  function set(field: keyof FormValues, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    connect.mutate();
  }

  function submitPassword(event: FormEvent) {
    event.preventDefault();
    password.mutate();
  }

  return (
    <section className="mail-settings__card" aria-labelledby={ids.title}>
      <h2 id={ids.title}>{t('mail.imap.title')}</h2>

      {(data.state === 'not_connected' || data.state === 'disconnected') && (
        <form className="mail-settings__form" onSubmit={submit}>
          <p>{t('mail.imap.intro')}</p>
          <label htmlFor={ids.email}>{t('mail.imap.email')}</label>
          <input
            id={ids.email}
            type="email"
            required
            autoComplete="email"
            maxLength={320}
            value={values.email_address}
            onChange={(event) => set('email_address', event.target.value)}
          />
          <label htmlFor={ids.host}>{t('mail.imap.host')}</label>
          <input
            id={ids.host}
            required
            placeholder={t('mail.imap.hostExample')}
            maxLength={253}
            value={values.host}
            onChange={(event) => set('host', event.target.value)}
          />
          <label htmlFor={ids.port}>{t('mail.imap.port')}</label>
          <input
            id={ids.port}
            type="number"
            inputMode="numeric"
            min={1}
            max={65535}
            required
            value={values.port}
            onChange={(event) => set('port', event.target.value)}
          />
          <label htmlFor={ids.username}>{t('mail.imap.username')}</label>
          <input
            id={ids.username}
            required
            autoComplete="username"
            maxLength={320}
            value={values.username}
            onChange={(event) => set('username', event.target.value)}
          />
          <label htmlFor={ids.password}>{t('mail.imap.password')}</label>
          <input
            id={ids.password}
            type="password"
            required
            autoComplete="current-password"
            maxLength={1000}
            value={values.password}
            onChange={(event) => set('password', event.target.value)}
          />
          {folders !== null && folders.length === 0 && (
            <p role="status">{t('mail.imap.noFolderToChoose')}</p>
          )}
          {folders !== null && folders.length > 0 && (
            <>
              <p role="status">{t('mail.imap.chooseFolder')}</p>
              <label htmlFor={ids.folder}>{t('mail.imap.draftsFolder')}</label>
              <select
                id={ids.folder}
                required
                value={folder}
                onChange={(event) => setFolder(event.target.value)}
              >
                <option value="" disabled>
                  {t('mail.imap.chooseFolderPlaceholder')}
                </option>
                {folders.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </>
          )}
          <ul className="mail-settings__hints">
            <li>{t('mail.imap.neverSmtp')}</li>
            <li>{t('mail.imap.appPassword')}</li>
            <li>{t('mail.imap.refreshHint')}</li>
            <li>{t('mail.imap.privacyHint')}</li>
          </ul>
          {formError && (
            <p className="mail-settings__error" role="alert">
              {formError}
            </p>
          )}
          <div className="mail-settings__actions">
            <button type="submit" className="button button--primary" disabled={connect.isPending}>
              {connect.isPending ? t('mail.imap.testing') : t('mail.imap.connect')}
            </button>
          </div>
        </form>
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
              <dd>{data.needs_reauth ? t('mail.imap.authFailed') : t('mail.connect.connected')}</dd>
            </div>
            <div>
              <dt>{t('mail.connect.address')}</dt>
              <dd>{account.email_address}</dd>
            </div>
            <div>
              <dt>{t('mail.imap.server')}</dt>
              <dd>
                {account.host}:{account.port}
              </dd>
            </div>
            <div>
              <dt>{t('mail.imap.draftsFolder')}</dt>
              <dd>{account.drafts_folder ?? '–'}</dd>
            </div>
            <div>
              <dt>{t('mail.connect.lastSynced')}</dt>
              <dd>
                {account.last_synced_at
                  ? t('mail.imap.lastSynced', {
                      time: formatTime(account.last_synced_at, organization.time_zone),
                    })
                  : t('mail.imap.notSyncedYet')}
              </dd>
            </div>
          </dl>
          {data.sync?.status === 'failing' && !data.needs_reauth && (
            <p className="mail-settings__error" role="status">
              {t('mail.imap.syncFailing')}
            </p>
          )}
          {data.needs_reauth && (
            <form className="mail-settings__form" onSubmit={submitPassword}>
              <p role="alert">{t('mail.imap.reauthBanner')}</p>
              <label htmlFor={ids.newPassword}>{t('mail.imap.password')}</label>
              <input
                id={ids.newPassword}
                type="password"
                required
                autoComplete="current-password"
                maxLength={1000}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
              />
              {formError && (
                <p className="mail-settings__error" role="alert">
                  {formError}
                </p>
              )}
              <div className="mail-settings__actions">
                <button
                  type="submit"
                  className="button button--primary"
                  disabled={password.isPending}
                >
                  {t('mail.imap.updatePassword')}
                </button>
              </div>
            </form>
          )}
          <div className="mail-settings__actions">
            {!data.needs_reauth && data.linked_here && (
              <button
                type="button"
                className="button"
                disabled={sync.isPending}
                onClick={() => sync.mutate()}
              >
                {t('mail.imap.syncNow')}
              </button>
            )}
            <button type="button" className="button" onClick={() => setConfirming(true)}>
              {t('mail.imap.disconnect')}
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
          title={t('mail.imap.disconnectTitle')}
          text={t('mail.imap.disconnectText')}
          confirmLabel={t('mail.imap.disconnect')}
          busy={disconnect.isPending}
          onConfirm={() => disconnect.mutate()}
          onCancel={closeDialog}
        />
      )}
    </section>
  );
}
