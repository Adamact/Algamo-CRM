import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  fetchMySessions,
  revokeOtherSessions,
  revokeSession,
  type UserSession,
} from '@/api/meSessions';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { TableScroll } from '@/components/table/TableScroll';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import './security.css';

// Product names, checked in this order (Edge and Opera also say "Chrome").
const BROWSERS: readonly [RegExp, string][] = [
  [/Edg\//, 'Edge'],
  [/OPR\//, 'Opera'],
  [/Firefox\//, 'Firefox'],
  [/Chrome\//, 'Chrome'],
  [/Safari\//, 'Safari'],
];
const SYSTEMS: readonly [RegExp, string][] = [
  [/iPhone|iPad/, 'iOS'],
  [/Android/, 'Android'],
  [/Windows/, 'Windows'],
  [/Mac OS X|Macintosh/, 'macOS'],
  [/Linux/, 'Linux'],
];
const SEPARATOR = ' · ';

/** "Firefox · Windows" from a user agent; null when nothing is recognized. */
export function describeUserAgent(agent: string | null): string | null {
  if (!agent) return null;
  const browser = BROWSERS.find(([pattern]) => pattern.test(agent))?.[1];
  const system = SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1];
  if (!browser && !system) return agent.slice(0, 60);
  return [browser, system].filter(Boolean).join(SEPARATOR);
}

const METHOD_KEYS = {
  password: 'security.method.password',
  microsoft: 'security.method.microsoft',
  google: 'security.method.google',
  test: 'security.method.test',
} as const;

/** Inställningar → Säkerhet: the user's active sessions (#107). */
export function SecuritySettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const queryKey = ['me', 'sessions'];

  const sessions = useQuery({ queryKey, queryFn: fetchMySessions });
  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  const refresh = () => queryClient.invalidateQueries({ queryKey });
  const revokeOne = useMutation({
    mutationFn: (session: UserSession) => revokeSession(session.id),
    onSuccess: async (_, session) => {
      if (session.current) {
        window.location.assign('/login');
        return;
      }
      setNotice(t('security.signedOut'));
      await refresh();
    },
    onError: (error) =>
      setNotice(error instanceof ApiError ? errorMessage(error) : t('errors.generic')),
  });
  const revokeOthers = useMutation({
    mutationFn: revokeOtherSessions,
    onSuccess: async ({ revoked }) => {
      setNotice(
        revoked > 0 ? t('security.signedOutOthers', { count: revoked }) : t('security.noOthers'),
      );
      await refresh();
    },
    onError: (error) =>
      setNotice(error instanceof ApiError ? errorMessage(error) : t('errors.generic')),
  });

  const list = sessions.data?.sessions ?? [];
  const others = list.filter((session) => !session.current).length;

  return (
    <>
      <PageHeader
        title={t('security.title')}
        actions={
          others > 0 && (
            <button
              type="button"
              className="button"
              disabled={revokeOthers.isPending}
              onClick={() => revokeOthers.mutate()}
            >
              {t('security.signOutOthers')}
            </button>
          )
        }
      />
      <section className="security">
        <h2 className="security__title">{t('security.sessionsTitle')}</h2>
        <p className="security__hint">{t('security.sessionsHint')}</p>
        {notice && (
          <p className="security__notice" role="status">
            {notice}
          </p>
        )}
        {sessions.isPending ? (
          <RouteSkeleton />
        ) : sessions.isError ? (
          <p role="alert">
            {sessions.error instanceof ApiError
              ? errorMessage(sessions.error)
              : t('errors.generic')}
          </p>
        ) : (
          <TableScroll label={t('security.sessionsTitle')}>
            <table className="security__table">
              <thead>
                <tr>
                  <th scope="col">{t('security.columns.device')}</th>
                  <th scope="col">{t('security.columns.signedIn')}</th>
                  <th scope="col">{t('security.columns.lastActive')}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t('security.signOut')}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.map((session) => {
                  const device =
                    describeUserAgent(session.user_agent) ?? t('security.unknownDevice');
                  return (
                    <tr key={session.id}>
                      <td>
                        {device}
                        <span className="security__method">
                          {t(METHOD_KEYS[session.auth_method])}
                        </span>
                        {session.current && (
                          <span className="security__badge">{t('security.thisDevice')}</span>
                        )}
                      </td>
                      <td>
                        <time dateTime={session.created_at}>
                          {formatter.format(new Date(session.created_at))}
                        </time>
                      </td>
                      <td>
                        <time dateTime={session.last_seen_at}>
                          {formatter.format(new Date(session.last_seen_at))}
                        </time>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="button"
                          aria-label={t('security.signOutRow', { device })}
                          disabled={revokeOne.isPending}
                          onClick={() => revokeOne.mutate(session)}
                        >
                          {t('security.signOut')}
                        </button>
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
