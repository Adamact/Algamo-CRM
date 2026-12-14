import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type ClaudeGrant,
  type ClaudeOverview,
  fetchClaudeOverview,
  revokeClaudeGrant,
  setClaudeEnabled,
  setClaudeWriteEnabled,
  WRITE_SCOPE,
} from '@/api/claudeConnector';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { TableScroll } from '@/components/table/TableScroll';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useSession } from '@/lib/session';
import { useOrg } from '@/org/useOrg';

import './claude.css';
import './security.css';

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiError ? errorMessage(error) : fallback;
}

/**
 * Inställningar → Claude (#391): the Claude connector. Admins switch it on or off, allow
 * or stop changes through it, and see every connection; members see the address, the
 * steps and their own connections, each with what it may do.
 */
export function ClaudeSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const session = useSession();
  const queryClient = useQueryClient();
  const queryKey = ['org', organization.slug, 'claude-connector'];
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmingOff, setConfirmingOff] = useState(false);
  const [confirming, setConfirming] = useState<string | null>(null);
  const switchId = useId();
  const switchHint = useId();
  const writeId = useId();
  const writeHint = useId();

  const overview = useQuery({ queryKey, queryFn: () => fetchClaudeOverview(organization.slug) });
  const dateTime = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  const store = (data: ClaudeOverview) => queryClient.setQueryData(queryKey, data);
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => setClaudeEnabled(organization.slug, enabled),
    onSuccess: (data) => {
      store(data);
      setConfirmingOff(false);
      setNotice(data.enabled ? t('claudeConnector.enabled') : t('claudeConnector.disabled'));
    },
    onError: (error) => setNotice(messageOf(error, t('errors.generic'))),
  });
  const toggleWrite = useMutation({
    mutationFn: (on: boolean) => setClaudeWriteEnabled(organization.slug, on),
    onSuccess: (data) => {
      store(data);
      setNotice(
        data.write_enabled ? t('claudeConnector.writeEnabled') : t('claudeConnector.writeDisabled'),
      );
    },
    onError: (error) => setNotice(messageOf(error, t('errors.generic'))),
  });
  const revoke = useMutation({
    mutationFn: (grant: ClaudeGrant) => revokeClaudeGrant(organization.slug, grant.id),
    onSuccess: (data) => {
      store(data);
      setConfirming(null);
      setNotice(t('claudeConnector.grants.revoked'));
    },
    onError: (error) => setNotice(messageOf(error, t('errors.generic'))),
  });

  if (overview.isPending) return <RouteSkeleton />;
  if (overview.isError) {
    return <p role="alert">{messageOf(overview.error, t('errors.generic'))}</p>;
  }
  const data = overview.data;
  const ownId = session.data?.user.id;

  function onSwitch(checked: boolean) {
    setNotice(null);
    if (!checked && data.grants.length > 0) {
      setConfirmingOff(true);
      return;
    }
    toggle.mutate(checked);
  }

  return (
    <>
      <PageHeader title={t('claudeConnector.title')} />
      <section className="claude-settings">
        <p className="security__hint">{t('claudeConnector.intro')}</p>
        <p className="security__hint">{t('claudeConnector.asMember')}</p>

        {data.can_manage ? (
          <div className="claude-settings__switch">
            <input
              id={switchId}
              type="checkbox"
              role="switch"
              checked={data.enabled || confirmingOff}
              disabled={toggle.isPending}
              aria-describedby={switchHint}
              onChange={(event) => onSwitch(event.target.checked)}
            />
            <div>
              <label htmlFor={switchId} className="claude-settings__label">
                {t('claudeConnector.switchLabel')}
              </label>
              <p id={switchHint} className="claude-settings__hint">
                {t('claudeConnector.processor')}
              </p>
            </div>
          </div>
        ) : (
          !data.enabled && (
            <p className="claude-settings__off" role="status">
              {t('claudeConnector.offForMember')}
            </p>
          )
        )}

        {data.enabled &&
          (data.can_manage ? (
            <div className="claude-settings__switch">
              <input
                id={writeId}
                type="checkbox"
                role="switch"
                checked={data.write_enabled}
                disabled={toggleWrite.isPending}
                aria-describedby={writeHint}
                onChange={(event) => {
                  setNotice(null);
                  toggleWrite.mutate(event.target.checked);
                }}
              />
              <div>
                <label htmlFor={writeId} className="claude-settings__label">
                  {t('claudeConnector.writeLabel')}
                </label>
                <p id={writeHint} className="claude-settings__hint">
                  {t('claudeConnector.writeHint')}
                </p>
              </div>
            </div>
          ) : (
            data.write_enabled && (
              <p className="security__hint">{t('claudeConnector.writeForMember')}</p>
            )
          ))}

        {confirmingOff && (
          <div
            className="claude-settings__confirm"
            role="alertdialog"
            aria-labelledby={`${switchId}-off`}
          >
            <p id={`${switchId}-off`}>
              <strong>{t('claudeConnector.disableTitle')}</strong>{' '}
              {t('claudeConnector.disableBody', { count: data.grants.length })}
            </p>
            <div className="settings-form__actions">
              <button
                type="button"
                className="button button--danger"
                disabled={toggle.isPending}
                onClick={() => toggle.mutate(false)}
              >
                {t('claudeConnector.disableConfirm')}
              </button>
              <button type="button" className="button" onClick={() => setConfirmingOff(false)}>
                {t('claudeConnector.consent.cancel')}
              </button>
            </div>
          </div>
        )}

        {notice && (
          <p className="security__notice" role="status">
            {notice}
          </p>
        )}

        {data.enabled && <HowTo url={data.url} />}

        <h2 className="security__title">
          {data.can_manage
            ? t('claudeConnector.grants.titleAll')
            : t('claudeConnector.grants.titleOwn')}
        </h2>
        {data.grants.length === 0 ? (
          <p className="claude-settings__empty">{t('claudeConnector.grants.empty')}</p>
        ) : (
          <TableScroll label={t('claudeConnector.grants.titleAll')}>
            <table className="security__table">
              <thead>
                <tr>
                  {data.can_manage && <th scope="col">{t('claudeConnector.grants.member')}</th>}
                  <th scope="col">{t('claudeConnector.grants.app')}</th>
                  <th scope="col">{t('claudeConnector.grants.access')}</th>
                  <th scope="col">{t('claudeConnector.grants.created')}</th>
                  <th scope="col">{t('claudeConnector.grants.lastUsed')}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t('claudeConnector.grants.revoke')}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.grants.map((grant) => {
                  const own = grant.user.id === ownId;
                  return (
                    <tr key={grant.id}>
                      {data.can_manage && <td>{grant.user.name}</td>}
                      <td>{grant.client_name}</td>
                      <td>
                        {grant.scopes.includes(WRITE_SCOPE)
                          ? t('claudeConnector.grants.readWrite')
                          : t('claudeConnector.grants.read')}
                      </td>
                      <td>
                        <time dateTime={grant.created_at}>
                          {dateTime.format(new Date(grant.created_at))}
                        </time>
                      </td>
                      <td>
                        {grant.last_used_at ? (
                          <time dateTime={grant.last_used_at}>
                            {dateTime.format(new Date(grant.last_used_at))}
                          </time>
                        ) : (
                          t('claudeConnector.grants.never')
                        )}
                      </td>
                      <td>
                        {confirming === grant.id ? (
                          <span className="claude-settings__row-confirm">
                            <span>
                              <strong>
                                {t('claudeConnector.grants.revokeTitle', {
                                  app: grant.client_name,
                                })}
                              </strong>{' '}
                              {own
                                ? t('claudeConnector.grants.revokeOwnBody')
                                : t('claudeConnector.grants.revokeBody', {
                                    name: grant.user.name ?? '',
                                  })}
                            </span>
                            <button
                              type="button"
                              className="button button--danger"
                              disabled={revoke.isPending}
                              onClick={() => revoke.mutate(grant)}
                            >
                              {t('claudeConnector.grants.revoke')}
                            </button>
                            <button
                              type="button"
                              className="button"
                              onClick={() => setConfirming(null)}
                            >
                              {t('claudeConnector.consent.cancel')}
                            </button>
                          </span>
                        ) : (
                          <button
                            type="button"
                            className="button"
                            onClick={() => {
                              setNotice(null);
                              setConfirming(grant.id);
                            }}
                          >
                            {t('claudeConnector.grants.revoke')}
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </TableScroll>
        )}
      </section>
    </>
  );
}

/** The connector's address and the three steps in Claude. */
function HowTo({ url }: { url: string }) {
  const { t } = useTranslation();
  const urlId = useId();
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(url);
    setCopied(true);
  }

  return (
    <div className="claude-settings__howto">
      <h2 className="security__title">{t('claudeConnector.howTo.title')}</h2>
      <ol>
        <li>{t('claudeConnector.howTo.step1')}</li>
        <li>{t('claudeConnector.howTo.step2')}</li>
        <li>{t('claudeConnector.howTo.step3')}</li>
      </ol>
      <label htmlFor={urlId}>{t('claudeConnector.url')}</label>
      <div className="claude-settings__url">
        <input
          id={urlId}
          type="text"
          readOnly
          value={url}
          onFocus={(event) => event.currentTarget.select()}
        />
        <button type="button" className="button" onClick={() => void copy()}>
          {t('claudeConnector.copy')}
        </button>
      </div>
      {copied && (
        <span className="settings-form__status" role="status">
          {t('claudeConnector.copied')}
        </span>
      )}
    </div>
  );
}
