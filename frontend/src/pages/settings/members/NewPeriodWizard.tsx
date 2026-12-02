import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { type BulkInvitationResult, createInvitationsBulk } from '@/api/invitations';
import { fetchMembers, type Member, updateMember } from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { isOwnerRole, type Role, roleLabel, ROLES } from '@/org/roles';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';
import { handoverPath } from '@/pages/settings/members/paths';

import './members.css';

type Step = 'leavers' | 'invite' | 'result';

const SKIP_KEYS = {
  invalid: 'members.newPeriod.skipped.invalid',
  duplicate: 'members.newPeriod.skipped.duplicate',
  already_member: 'members.newPeriod.skipped.alreadyMember',
  pending_invitation: 'members.newPeriod.skipped.pendingInvitation',
  too_many_invitations: 'members.newPeriod.skipped.tooMany',
} as const;

const STEP_KEYS = {
  leavers: 'members.newPeriod.steps.leavers',
  invite: 'members.newPeriod.steps.invite',
  result: 'members.newPeriod.steps.result',
} as const;

/** The server accepts this many addresses in one batch. */
const BULK_MAX = 100;

/** Pasted addresses: one per line, or separated by commas or semicolons. */
export function parseEmails(text: string): string[] {
  return text
    .split(/[\n,;]+/)
    .map((entry) => entry.trim())
    .filter(Boolean);
}

/**
 * "Ny period" (#32), for a team whose members change every season: (1) pick who leaves
 * and until when they keep access, (2) paste the newcomers' addresses and choose one role,
 * (3) copy the invitation links. The CRM sends nothing (R1); handing over a leaver's
 * records stays a decision made in the Överlämning.
 */
export function NewPeriodWizard() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const canManage = usePermission('members.manage');
  const canInvite = usePermission('members.invite');
  const canManageOwners = usePermission('members.manage_owners');
  const [step, setStep] = useState<Step>('leavers');
  const [dates, setDates] = useState<Record<string, string>>({});
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [sharedDate, setSharedDate] = useState('');
  const [emails, setEmails] = useState('');
  const [role, setRole] = useState<Role>('member');
  const [result, setResult] = useState<BulkInvitationResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const sharedId = useId();
  const emailsId = useId();
  const roleId = useId();

  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'active'],
    queryFn: () => fetchMembers(organization.slug, 'active'),
    enabled: canManage,
  });
  const today = useMemo(
    () => new Intl.DateTimeFormat('sv-SE', { timeZone: organization.time_zone }).format(new Date()),
    [organization.time_zone],
  );
  // An owner's end date is for owners to set; nobody picks themself as a leaver here.
  const candidates = (members.data?.members ?? []).filter(
    (member) => !member.is_self && (canManageOwners || !isOwnerRole(member.role)),
  );
  const leavers = candidates.filter((member) => chosen[member.id]);
  const dateOf = (member: Member) => dates[member.id] ?? member.access_until ?? '';
  const parsed = parseEmails(emails);
  const roles = ROLES.filter((option) => canManageOwners || !isOwnerRole(option));

  function fail(caught: unknown) {
    setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
  }

  async function saveLeavers(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      for (const member of leavers) {
        const value = dateOf(member) || null;
        if (value !== member.access_until) {
          await updateMember(organization.slug, member.id, { access_until: value });
        }
      }
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'members'] });
      setStep('invite');
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  }

  async function invite(event: FormEvent) {
    event.preventDefault();
    if (parsed.length === 0) {
      setResult({ created: [], skipped: [] });
      setStep('result');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setResult(await createInvitationsBulk(organization.slug, { emails: parsed, role }));
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'invitations'] });
      setStep('result');
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  }

  async function copyAll() {
    const lines = (result?.created ?? []).map((entry) => `${entry.invitation.email}: ${entry.url}`);
    await navigator.clipboard.writeText(lines.join('\n'));
    setCopied(true);
  }

  if (!canManage || !canInvite) {
    return (
      <>
        <PageHeader title={t('members.newPeriod.title')} />
        <p role="alert">{t('tenancy.forbidden')}</p>
      </>
    );
  }

  return (
    <>
      <PageHeader title={t('members.newPeriod.title')} />
      <ol className="new-period__steps">
        {(Object.keys(STEP_KEYS) as Step[]).map((value) => (
          <li key={value} aria-current={step === value ? 'step' : undefined}>
            {t(STEP_KEYS[value])}
          </li>
        ))}
      </ol>
      {error && (
        <p className="members__error" role="alert">
          {error}
        </p>
      )}

      {step === 'leavers' &&
        (members.isPending ? (
          <RouteSkeleton />
        ) : (
          <form className="new-period" onSubmit={(event) => void saveLeavers(event)}>
            <p className="members__hint">{t('members.newPeriod.leaversHint')}</p>
            <div className="new-period__shared">
              <label htmlFor={sharedId}>{t('members.newPeriod.sharedDate')}</label>
              <input
                id={sharedId}
                type="date"
                min={today}
                value={sharedDate}
                onChange={(event) => setSharedDate(event.target.value)}
              />
              <button
                type="button"
                className="button"
                disabled={!sharedDate || leavers.length === 0}
                onClick={() =>
                  setDates({
                    ...dates,
                    ...Object.fromEntries(leavers.map((member) => [member.id, sharedDate])),
                  })
                }
              >
                {t('members.newPeriod.applyShared')}
              </button>
            </div>
            {candidates.length === 0 ? (
              <p className="members__empty">{t('members.newPeriod.nobody')}</p>
            ) : (
              <table className="members__table">
                <thead>
                  <tr>
                    <th scope="col">{t('members.newPeriod.leaves')}</th>
                    <th scope="col">{t('members.columns.name')}</th>
                    <th scope="col">{t('members.columns.role')}</th>
                    <th scope="col">{t('members.columns.accessUntil')}</th>
                  </tr>
                </thead>
                <tbody>
                  {candidates.map((member) => (
                    <tr key={member.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={t('members.newPeriod.leavesFor', { name: member.name })}
                          checked={chosen[member.id] ?? false}
                          onChange={(event) =>
                            setChosen({ ...chosen, [member.id]: event.target.checked })
                          }
                        />
                      </td>
                      <td>{member.name}</td>
                      <td>{roleLabel(member.role)}</td>
                      <td>
                        <input
                          type="date"
                          min={today}
                          aria-label={t('members.accessUntilFor', { name: member.name })}
                          disabled={!chosen[member.id]}
                          value={dateOf(member)}
                          onChange={(event) =>
                            setDates({ ...dates, [member.id]: event.target.value })
                          }
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="dialog__actions">
              <Link className="button" to={orgPath(organization.slug, '/settings/members')}>
                {t('members.newPeriod.cancel')}
              </Link>
              <button type="submit" className="button button--primary" disabled={busy}>
                {t('members.newPeriod.next')}
              </button>
            </div>
          </form>
        ))}

      {step === 'invite' && (
        <form className="new-period" onSubmit={(event) => void invite(event)}>
          <label htmlFor={emailsId}>{t('members.newPeriod.emails')}</label>
          <p className="members__hint">{t('members.newPeriod.emailsHint')}</p>
          <textarea
            id={emailsId}
            rows={8}
            value={emails}
            onChange={(event) => setEmails(event.target.value)}
          />
          <p className="members__hint" role="status">
            {parsed.length > BULK_MAX
              ? t('members.newPeriod.tooMany', { max: BULK_MAX })
              : t('members.newPeriod.count', { count: parsed.length })}
          </p>
          <label htmlFor={roleId}>{t('members.newPeriod.role')}</label>
          <select
            id={roleId}
            value={role}
            onChange={(event) => setRole(event.target.value as Role)}
          >
            {roles.map((option) => (
              <option key={option} value={option}>
                {roleLabel(option)}
              </option>
            ))}
          </select>
          <p className="members__hint">{t('members.newPeriod.nothingSent')}</p>
          <div className="dialog__actions">
            <button type="button" className="button" onClick={() => setStep('leavers')}>
              {t('members.newPeriod.back')}
            </button>
            <button
              type="submit"
              className="button button--primary"
              disabled={busy || parsed.length > BULK_MAX}
            >
              {parsed.length === 0
                ? t('members.newPeriod.skipInvites')
                : t('members.newPeriod.createLinks')}
            </button>
          </div>
        </form>
      )}

      {step === 'result' && result && (
        <div className="new-period">
          {result.created.length > 0 ? (
            <>
              <p className="members__hint">{t('members.newPeriod.linksOnce')}</p>
              <table className="members__table">
                <thead>
                  <tr>
                    <th scope="col">{t('invitations.columns.email')}</th>
                    <th scope="col">{t('invitations.linkLabel')}</th>
                  </tr>
                </thead>
                <tbody>
                  {result.created.map((entry) => (
                    <tr key={entry.invitation.id}>
                      <td>{entry.invitation.email}</td>
                      <td>
                        <input
                          type="text"
                          readOnly
                          className="invitation-link__url"
                          aria-label={t('members.newPeriod.linkFor', {
                            email: entry.invitation.email,
                          })}
                          value={entry.url}
                          onFocus={(event) => event.currentTarget.select()}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="dialog__actions">
                <button
                  type="button"
                  className="button button--primary"
                  onClick={() => void copyAll()}
                >
                  {t('members.newPeriod.copyAll')}
                </button>
              </div>
              {copied && (
                <p className="members__hint" role="status">
                  {t('invitations.copied')}
                </p>
              )}
            </>
          ) : (
            <p className="members__empty">{t('members.newPeriod.noLinks')}</p>
          )}
          {result.skipped.length > 0 && (
            <section aria-label={t('members.newPeriod.skippedTitle')}>
              <h2 className="invitations__title">{t('members.newPeriod.skippedTitle')}</h2>
              <ul>
                {result.skipped.map((entry, index) => (
                  <li key={`${entry.email}-${index}`}>
                    {entry.email}: {t(SKIP_KEYS[entry.reason])}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {leavers.some((member) => member.owned_records > 0) && (
            <section aria-label={t('members.newPeriod.handoverTitle')}>
              <h2 className="invitations__title">{t('members.newPeriod.handoverTitle')}</h2>
              <ul>
                {leavers
                  .filter((member) => member.owned_records > 0)
                  .map((member) => (
                    <li key={member.id}>
                      <Link to={handoverPath(organization.slug, member.user_id)}>
                        {t('members.newPeriod.handoverFor', {
                          name: member.name,
                          count: member.owned_records,
                        })}
                      </Link>
                    </li>
                  ))}
              </ul>
            </section>
          )}
          <div className="dialog__actions">
            <Link className="button" to={orgPath(organization.slug, '/settings/members')}>
              {t('members.newPeriod.done')}
            </Link>
          </div>
        </div>
      )}
    </>
  );
}
