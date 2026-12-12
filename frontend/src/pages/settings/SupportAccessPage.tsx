import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  fetchSupportAccess,
  grantSupportAccess,
  revokeSupportAccess,
  SUPPORT_LEVEL_KEYS,
  SUPPORT_STATUS_KEYS,
  type SupportAccessPage as Page,
  type SupportGrant,
  type SupportLevel,
  supportAccessKey,
} from '@/api/supportAccess';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import './support-access.css';

const LEVELS: SupportLevel[] = ['read_only', 'read_write'];

function problem(error: unknown, fallback: string): string {
  return error instanceof ApiError ? errorMessage(error) : fallback;
}

/** "Ge supportåtkomst": level, duration, reason (and who, when there are several). */
function GrantForm({ page, onDone }: { page: Page; onDone: (notice: string) => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const formId = useId();
  const admins = page.platform_admins;
  const [grantedTo, setGrantedTo] = useState(admins.length === 1 ? (admins[0]?.id ?? '') : '');
  const [level, setLevel] = useState<SupportLevel>('read_only');
  const [hours, setHours] = useState(page.default_hours);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  const grant = useMutation({
    mutationFn: () =>
      grantSupportAccess(organization.slug, {
        granted_to_user_id: grantedTo || null,
        level,
        hours,
        reason: reason.trim(),
      }),
    onSuccess: async () => {
      setReason('');
      setError(null);
      await queryClient.invalidateQueries({ queryKey: supportAccessKey(organization.slug) });
      onDone(t('support.granted'));
    },
    onError: (err) => setError(problem(err, t('errors.generic'))),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!reason.trim()) {
      setError(t('support.form.reasonRequired'));
      return;
    }
    grant.mutate();
  }

  if (admins.length === 0) {
    return <p className="support-access__hint">{t('support.noPlatformAdmin')}</p>;
  }

  return (
    <form className="support-access__form" aria-labelledby={`${formId}-title`} onSubmit={submit}>
      <h2 id={`${formId}-title`} className="support-access__title">
        {t('support.form.title')}
      </h2>
      {admins.length > 1 && (
        <label className="field">
          <span>{t('support.form.grantedTo')}</span>
          <select required value={grantedTo} onChange={(e) => setGrantedTo(e.target.value)}>
            <option value="">{t('support.form.choose')}</option>
            {admins.map((admin) => (
              <option key={admin.id} value={admin.id}>
                {admin.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <fieldset className="support-access__levels">
        <legend>{t('support.form.level')}</legend>
        {LEVELS.map((value) => (
          <label key={value}>
            <input
              type="radio"
              name={`${formId}-level`}
              value={value}
              checked={level === value}
              onChange={() => setLevel(value)}
            />{' '}
            {t(SUPPORT_LEVEL_KEYS[value])}
          </label>
        ))}
      </fieldset>
      <label className="field">
        <span>{t('support.form.duration')}</span>
        <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {page.durations.map((value) => (
            <option key={value} value={value}>
              {t('support.form.hours', { count: value })}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>{t('support.form.reason')}</span>
        <textarea
          value={reason}
          maxLength={500}
          rows={3}
          placeholder={t('support.form.reasonPlaceholder')}
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      {error && (
        <p className="support-access__error" role="alert">
          {error}
        </p>
      )}
      <div>
        <button type="submit" className="button button--primary" disabled={grant.isPending}>
          {t('support.form.submit')}
        </button>
      </div>
    </form>
  );
}

function GrantRow({
  grant,
  format,
  onRevoke,
  revoking,
  canRevoke,
}: {
  grant: SupportGrant;
  format: (iso: string) => string;
  onRevoke: (grant: SupportGrant) => void;
  revoking: boolean;
  canRevoke: boolean;
}) {
  const { t } = useTranslation();
  return (
    <tr>
      <td>
        {grant.granted_to.name}
        <span className="support-access__sub">
          {t('support.grantedBy', { name: grant.granted_by.name ?? '' })}
        </span>
      </td>
      <td>{t(SUPPORT_LEVEL_KEYS[grant.level])}</td>
      <td>{grant.reason}</td>
      <td>
        <time dateTime={grant.starts_at}>{format(grant.starts_at)}</time>
        {' – '}
        <time dateTime={grant.revoked_at ?? grant.expires_at}>
          {format(grant.revoked_at ?? grant.expires_at)}
        </time>
        {grant.session_started_at && (
          <span className="support-access__sub">
            {t('support.used', { time: format(grant.session_started_at) })}
          </span>
        )}
      </td>
      <td>
        <span className={`support-access__status support-access__status--${grant.status}`}>
          {t(SUPPORT_STATUS_KEYS[grant.status])}
        </span>
      </td>
      <td>
        {canRevoke && grant.status === 'active' && (
          <button
            type="button"
            className="button button--danger"
            disabled={revoking}
            onClick={() => onRevoke(grant)}
            aria-label={t('support.revokeFor', { name: grant.granted_to.name ?? '' })}
          >
            {t('support.revoke')}
          </button>
        )}
      </td>
    </tr>
  );
}

/** Inställningar → Support (#33): owners grant and revoke the platform admin's access. */
export function SupportAccessPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const key = supportAccessKey(organization.slug);
  const page = useQuery({ queryKey: key, queryFn: () => fetchSupportAccess(organization.slug) });
  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );
  const format = (iso: string) => formatter.format(new Date(iso));

  const revoke = useMutation({
    mutationFn: (grant: SupportGrant) => revokeSupportAccess(organization.slug, grant.id),
    onSuccess: async () => {
      setNotice(t('support.revoked'));
      await queryClient.invalidateQueries({ queryKey: key });
    },
    onError: (error) => setNotice(problem(error, t('errors.generic'))),
  });

  return (
    <>
      <PageHeader title={t('support.title')} />
      <section className="support-access">
        <p className="support-access__hint">{t('support.intro')}</p>
        {notice && (
          <p className="support-access__notice" role="status">
            {notice}
          </p>
        )}
        {page.isPending ? (
          <RouteSkeleton />
        ) : page.isError ? (
          <p role="alert">{problem(page.error, t('errors.generic'))}</p>
        ) : (
          <>
            {page.data.can_grant ? (
              <GrantForm page={page.data} onDone={setNotice} />
            ) : (
              <p className="support-access__hint">{t('support.ownersOnly')}</p>
            )}
            <h2 className="support-access__title">{t('support.listTitle')}</h2>
            {page.data.grants.length === 0 ? (
              <p className="support-access__hint">{t('support.empty')}</p>
            ) : (
              <table className="support-access__table">
                <thead>
                  <tr>
                    <th scope="col">{t('support.columns.grantedTo')}</th>
                    <th scope="col">{t('support.columns.level')}</th>
                    <th scope="col">{t('support.columns.reason')}</th>
                    <th scope="col">{t('support.columns.period')}</th>
                    <th scope="col">{t('support.columns.status')}</th>
                    <th scope="col">
                      <span className="visually-hidden">{t('support.revoke')}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {page.data.grants.map((grant) => (
                    <GrantRow
                      key={grant.id}
                      grant={grant}
                      format={format}
                      onRevoke={(g) => revoke.mutate(g)}
                      revoking={revoke.isPending}
                      canRevoke={page.data.can_grant}
                    />
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </section>
    </>
  );
}
