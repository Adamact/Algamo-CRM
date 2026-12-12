import { useQuery, useQueryClient } from '@tanstack/react-query';
import { MoreHorizontal } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router';

import {
  deactivateMember,
  fetchMembers,
  leaveOrganization,
  type Member,
  memberResetLink,
  type MemberStatus,
  reactivateMember,
  updateMember,
} from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { TableScroll } from '@/components/table/TableScroll';
import { Can } from '@/org/Can';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { type Role, roleLabel } from '@/org/roles';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { DeactivateDialog } from '@/pages/settings/members/DeactivateDialog';
import { InvitationsArea } from '@/pages/settings/members/PendingInvitationsSection';
import { EXPIRING_PARAM, handoverPath, newPeriodPath } from '@/pages/settings/members/paths';
import { ResetLinkDialog } from '@/pages/settings/members/ResetLinkDialog';
import { RoleChangeDialog } from '@/pages/settings/members/RoleChangeDialog';
import type { ResetLink } from '@/api/adminUsers';
import { intlLocale } from '@/i18n/locale';

import './members.css';

type Dialog =
  | { kind: 'role'; member: Member }
  | { kind: 'reactivate'; member: Member }
  | { kind: 'deactivate'; member: Member }
  | { kind: 'leave'; member: Member }
  | { kind: 'resetLink'; member: Member; link: ResetLink };

/** Row menu choices: the dialogs, the Överlämning page (#31) or a reset link. */
type MenuKind = Exclude<Dialog['kind'], 'resetLink'> | 'handover' | 'reset';

const TABS: {
  status: MemberStatus;
  key: 'members.tabs.active' | 'members.tabs.deactivated' | 'members.tabs.all';
}[] = [
  { status: 'active', key: 'members.tabs.active' },
  { status: 'deactivated', key: 'members.tabs.deactivated' },
  { status: 'all', key: 'members.tabs.all' },
];

const ERROR_KEYS = {
  last_owner: 'members.errors.lastOwner',
  own_role: 'members.errors.ownRole',
  use_leave: 'members.errors.useLeave',
  reset_other_organizations: 'members.errors.resetOtherOrganizations',
  reset_member_has_mailbox: 'members.errors.resetMemberHasMailbox',
  reset_self: 'members.errors.resetSelf',
  member_inactive: 'members.errors.memberInactive',
} as const;

/** Medlemmar: everyone may look, admins and owners manage. */
export function MembersPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canManage = usePermission('members.manage');
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [status, setStatus] = useState<MemberStatus>('active');
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const canHandoverAny = usePermission('handover.any');
  const canHandoverOwn = usePermission('handover.own');
  const canInvite = usePermission('members.invite');
  // ?upphor=1 (from the banner, #32): only the memberships that have an end date.
  const [searchParams, setSearchParams] = useSearchParams();
  const expiringOnly = searchParams.get(EXPIRING_PARAM) === '1';

  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', status],
    queryFn: () => fetchMembers(organization.slug, status),
  });
  const date = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'medium',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  async function run(action: () => Promise<unknown>) {
    setDialog(null);
    setMenuFor(null);
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'members'] });
    } catch (caught) {
      if (caught instanceof ApiError && Object.hasOwn(ERROR_KEYS, caught.code)) {
        setError(t(ERROR_KEYS[caught.code as keyof typeof ERROR_KEYS]));
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    }
  }

  async function resetLink(member: Member) {
    setError(null);
    try {
      const link = await memberResetLink(organization.slug, member.id);
      setDialog({ kind: 'resetLink', member, link });
    } catch (caught) {
      if (caught instanceof ApiError && Object.hasOwn(ERROR_KEYS, caught.code)) {
        setError(t(ERROR_KEYS[caught.code as keyof typeof ERROR_KEYS]));
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    }
  }

  async function leave() {
    setDialog(null);
    try {
      await leaveOrganization(organization.slug);
      await queryClient.invalidateQueries({ queryKey: ['me', 'organizations'] });
      await navigate('/', { replace: true });
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'last_owner'
          ? t('members.errors.lastOwner')
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    }
  }

  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: organization.time_zone }).format(
    new Date(),
  );
  const rows = (members.data?.members ?? []).filter(
    (member) => !expiringOnly || (member.status === 'active' && Boolean(member.access_until)),
  );

  return (
    <>
      <PageHeader title={t('members.title')} />
      <Can permission="members.invite">
        <InvitationsArea />
      </Can>
      {canManage && canInvite && (
        <p className="members__new-period">
          <Link className="button" to={newPeriodPath(organization.slug)}>
            {t('members.newPeriod.title')}
          </Link>{' '}
          <span className="members__hint">{t('members.newPeriod.intro')}</span>
        </p>
      )}
      {expiringOnly && (
        <p className="members__filter" role="status">
          {t('members.expiry.filtered')}{' '}
          <button type="button" className="button" onClick={() => setSearchParams({})}>
            {t('members.expiry.showAll')}
          </button>
        </p>
      )}

      <div className="members__tabs" role="tablist" aria-label={t('members.title')}>
        {TABS.map((tab) => (
          <button
            key={tab.status}
            type="button"
            role="tab"
            aria-selected={status === tab.status}
            className="members__tab"
            onClick={() => setStatus(tab.status)}
          >
            {t(tab.key)}
          </button>
        ))}
      </div>

      {error && (
        <p className="members__error" role="alert">
          {error}
        </p>
      )}

      {members.isPending ? (
        <RouteSkeleton />
      ) : members.isError ? (
        <p role="alert">
          {members.error instanceof ApiError ? errorMessage(members.error) : t('errors.generic')}
        </p>
      ) : rows.length === 0 ? (
        <p className="members__empty">
          {status === 'deactivated' ? t('members.emptyDeactivated') : t('members.empty')}
        </p>
      ) : (
        <TableScroll label={t('members.title')}>
          <table className="members__table">
            <thead>
              <tr>
                <th scope="col">{t('members.columns.name')}</th>
                <th scope="col">{t('members.columns.email')}</th>
                <th scope="col">{t('members.columns.title')}</th>
                <th scope="col">{t('members.columns.role')}</th>
                <th scope="col">{t('members.columns.status')}</th>
                <th scope="col">{t('members.columns.joined')}</th>
                <th scope="col">{t('members.columns.lastSeen')}</th>
                <th scope="col">{t('members.columns.accessUntil')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('members.columns.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((member) => (
                <tr key={member.id}>
                  <td>
                    {member.name}
                    {member.last_handover && (
                      <span className="members__handover">
                        {t('handover.latest', {
                          date: date.format(new Date(member.last_handover.at)),
                          count: member.last_handover.record_count,
                        })}
                        {member.last_handover.note && <q>{member.last_handover.note}</q>}
                      </span>
                    )}
                  </td>
                  <td>{member.email}</td>
                  <td>
                    {canManage ? (
                      <TitleInput
                        member={member}
                        onSave={(title) =>
                          void run(() => updateMember(organization.slug, member.id, { title }))
                        }
                      />
                    ) : (
                      member.title
                    )}
                  </td>
                  <td>{roleLabel(member.role)}</td>
                  <td>
                    {member.status === 'active'
                      ? t('members.status.active')
                      : t('members.status.deactivated')}
                  </td>
                  <td>{date.format(new Date(member.joined_at))}</td>
                  <td>{member.last_seen_at ? date.format(new Date(member.last_seen_at)) : '–'}</td>
                  <td>
                    {canManage && member.status === 'active' ? (
                      <input
                        type="date"
                        className="members__date-input"
                        aria-label={t('members.accessUntilFor', { name: member.name })}
                        min={today}
                        value={member.access_until ?? ''}
                        onChange={(event) =>
                          void run(() =>
                            updateMember(organization.slug, member.id, {
                              access_until: event.target.value || null,
                            }),
                          )
                        }
                      />
                    ) : (
                      (member.access_until ?? '–')
                    )}
                  </td>
                  <td>
                    {(canManage || member.is_self) && (
                      <RowMenu
                        member={member}
                        canManage={canManage}
                        canHandover={canHandoverAny || (member.is_self && canHandoverOwn)}
                        open={menuFor === member.id}
                        onToggle={() => setMenuFor(menuFor === member.id ? null : member.id)}
                        onChoose={(kind) => {
                          setMenuFor(null);
                          if (kind === 'handover') {
                            void navigate(handoverPath(organization.slug, member.user_id));
                          } else if (kind === 'reset') {
                            void resetLink(member);
                          } else {
                            setDialog({ kind, member });
                          }
                        }}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}

      {dialog?.kind === 'role' && (
        <RoleChangeDialog
          member={dialog.member}
          confirmLabel={t('members.save')}
          onCancel={() => setDialog(null)}
          onConfirm={(role: Role) =>
            void run(() => updateMember(organization.slug, dialog.member.id, { role }))
          }
        />
      )}
      {dialog?.kind === 'reactivate' && (
        <RoleChangeDialog
          member={dialog.member}
          initialRole={dialog.member.previous_role ?? 'member'}
          confirmLabel={t('members.reactivate')}
          onCancel={() => setDialog(null)}
          onConfirm={(role: Role) =>
            void run(() => reactivateMember(organization.slug, dialog.member.id, role))
          }
        />
      )}
      {dialog?.kind === 'deactivate' && (
        <DeactivateDialog
          member={dialog.member}
          onCancel={() => setDialog(null)}
          onConfirm={() => void run(() => deactivateMember(organization.slug, dialog.member.id))}
        />
      )}
      {dialog?.kind === 'resetLink' && (
        <ResetLinkDialog
          name={dialog.member.name}
          email={dialog.member.email}
          link={dialog.link}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'leave' && (
        <DeactivateDialog
          member={dialog.member}
          leaving
          onCancel={() => setDialog(null)}
          onConfirm={() => void leave()}
        />
      )}
    </>
  );
}

function TitleInput({
  member,
  onSave,
}: {
  member: Member;
  onSave: (title: string | null) => void;
}) {
  const { t } = useTranslation();
  const [value, setValue] = useState(member.title ?? '');
  return (
    <input
      type="text"
      className="members__title-input"
      aria-label={t('members.titleFor', { name: member.name })}
      maxLength={100}
      value={value}
      onChange={(event) => setValue(event.target.value)}
      onBlur={() => {
        if (value.trim() !== (member.title ?? '')) onSave(value.trim() || null);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
      }}
    />
  );
}

interface RowMenuProps {
  member: Member;
  canManage: boolean;
  open: boolean;
  onToggle: () => void;
  canHandover: boolean;
  onChoose: (kind: MenuKind) => void;
}

function RowMenu({ member, canManage, canHandover, open, onToggle, onChoose }: RowMenuProps) {
  const { t } = useTranslation();
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
  }, [open]);

  const items: { kind: MenuKind; label: string }[] = [];
  if (canHandover && member.owned_records > 0) {
    items.push({ kind: 'handover', label: t('handover.menu') });
  }
  if (canManage && !member.is_self && member.status === 'active') {
    items.push({ kind: 'role', label: t('members.changeRole') });
    if (member.can_reset_password) {
      items.push({ kind: 'reset', label: t('members.resetLink') });
    }
    items.push({ kind: 'deactivate', label: t('members.deactivate') });
  }
  if (canManage && member.status === 'deactivated') {
    items.push({ kind: 'reactivate', label: t('members.reactivate') });
  }
  if (member.is_self && member.status === 'active') {
    items.push({ kind: 'leave', label: t('members.leave') });
  }
  if (items.length === 0) return null;

  return (
    <div className="members__menu">
      <button
        type="button"
        className="icon-button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('members.actionsFor', { name: member.name })}
        onClick={onToggle}
      >
        <MoreHorizontal aria-hidden="true" size={16} />
      </button>
      {open && (
        <div
          ref={menuRef}
          className="members__menu-list"
          role="menu"
          onKeyDown={(event) => {
            if (event.key === 'Escape') onToggle();
          }}
        >
          {items.map((item) => (
            <button
              key={item.kind}
              type="button"
              role="menuitem"
              className="members__menu-item"
              onClick={() => onChoose(item.kind)}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
