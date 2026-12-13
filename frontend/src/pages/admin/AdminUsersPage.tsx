import { useQuery, useQueryClient } from '@tanstack/react-query';
import { MoreHorizontal } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type AdminUser,
  adminResetLink,
  adminSetUserActive,
  fetchAdminUsers,
  type ResetLink,
} from '@/api/adminUsers';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useSession } from '@/lib/session';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { roleLabel } from '@/org/roles';
import { AdminInviteDialog } from '@/pages/admin/AdminInviteDialog';
import { AdminNav } from '@/pages/admin/AdminNav';
import { ResetLinkDialog } from '@/pages/settings/members/ResetLinkDialog';
import { intlLocale } from '@/i18n/locale';

import '@/components/records/records.css';
import '@/pages/settings/settings.css';
import '@/pages/settings/members/members.css';
import './admin.css';

type Dialog =
  | { kind: 'invite'; user?: AdminUser }
  | { kind: 'reset'; user: AdminUser; link: ResetLink }
  | { kind: 'deactivate'; user: AdminUser };

const ERROR_KEYS = {
  cannot_deactivate_self: 'adminUsers.errors.cannotDeactivateSelf',
  user_inactive: 'adminUsers.errors.userInactive',
} as const;

/** The platform admin's users: every account, its organizations, and "Ny användare". */
export function AdminUsersPage() {
  const { t } = useTranslation();
  const session = useSession();
  const queryClient = useQueryClient();
  const isAdmin = session.data?.is_platform_admin === true;
  const selfId = session.data?.user.id;
  const [query, setQuery] = useState('');
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Its effect runs after the 404's: name the tab after what is shown.
  useDocumentTitle(isAdmin ? t('adminUsers.title') : t('errors.notFound'));

  const list = useQuery({
    queryKey: ['admin', 'users'],
    queryFn: fetchAdminUsers,
    enabled: isAdmin,
  });
  const date = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), { dateStyle: 'short', timeZone: 'Europe/Stockholm' }),
    [],
  );

  const users = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const all = list.data?.users ?? [];
    if (!needle) return all;
    return all.filter(
      (user) =>
        user.name.toLowerCase().includes(needle) ||
        user.email.includes(needle) ||
        user.memberships.some((m) => m.organization_name.toLowerCase().includes(needle)),
    );
  }, [list.data, query]);

  if (!isAdmin) {
    return (
      <main className="placeholder">
        <NotFoundPage />
      </main>
    );
  }

  function failed(caught: unknown) {
    if (caught instanceof ApiError && Object.hasOwn(ERROR_KEYS, caught.code)) {
      setError(t(ERROR_KEYS[caught.code as keyof typeof ERROR_KEYS]));
    } else {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    }
  }

  async function refresh() {
    await queryClient.invalidateQueries({ queryKey: ['admin'] });
  }

  async function reset(user: AdminUser) {
    setMenuFor(null);
    setError(null);
    try {
      setDialog({ kind: 'reset', user, link: await adminResetLink(user.id) });
    } catch (caught) {
      failed(caught);
    }
  }

  async function setActive(user: AdminUser, active: boolean) {
    setMenuFor(null);
    setDialog(null);
    setError(null);
    try {
      await adminSetUserActive(user.id, active);
      await refresh();
    } catch (caught) {
      failed(caught);
    }
  }

  function signIn(user: AdminUser): string {
    const methods = [
      user.has_password && t('adminUsers.signIn.password'),
      user.has_microsoft && t('adminUsers.signIn.microsoft'),
      user.has_google && t('adminUsers.signIn.google'),
    ].filter(Boolean);
    return methods.length ? methods.join(', ') : t('adminUsers.signIn.none');
  }

  return (
    <main className="admin">
      <AdminNav />
      <header className="admin__header admin__header--row">
        <div>
          <h1>{t('adminUsers.title')}</h1>
          <p className="admin__hint">{t('adminUsers.hint')}</p>
        </div>
        <button
          type="button"
          className="button button--primary"
          onClick={() => setDialog({ kind: 'invite' })}
        >
          {t('adminUsers.new')}
        </button>
      </header>

      <input
        type="search"
        className="admin__search"
        aria-label={t('adminUsers.search')}
        placeholder={t('adminUsers.search')}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />

      {error && (
        <p className="members__error" role="alert">
          {error}
        </p>
      )}

      {list.isPending ? (
        <RouteSkeleton />
      ) : list.isError ? (
        <p role="alert">
          {list.error instanceof ApiError ? errorMessage(list.error) : t('errors.generic')}
        </p>
      ) : users.length === 0 ? (
        <p className="admin__hint">{query ? t('adminUsers.noMatch') : t('adminUsers.empty')}</p>
      ) : (
        <table className="admin__table">
          <thead>
            <tr>
              <th scope="col">{t('adminUsers.columns.name')}</th>
              <th scope="col">{t('adminUsers.columns.organizations')}</th>
              <th scope="col">{t('adminUsers.columns.signIn')}</th>
              <th scope="col">{t('adminUsers.columns.lastLogin')}</th>
              <th scope="col">{t('adminUsers.columns.status')}</th>
              <th scope="col">
                <span className="visually-hidden">{t('adminUsers.columns.actions')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <tr key={user.id} className={user.active ? undefined : 'admin__row--inactive'}>
                <td>
                  <span className="admin__user-name">
                    {user.name}
                    {user.id === selfId && ` ${t('adminUsers.you')}`}
                  </span>
                  <span className="admin__user-email">{user.email}</span>
                </td>
                <td>
                  {user.memberships.length === 0 ? (
                    <span className="admin__hint">{t('adminUsers.noOrganizations')}</span>
                  ) : (
                    <ul className="admin__memberships">
                      {user.memberships.map((m) => (
                        <li key={m.organization_id}>
                          {m.organization_name} · {roleLabel(m.role)}
                          {m.status !== 'active' && (
                            <span className="admin__archived">
                              {' '}
                              ({t('adminUsers.membershipInactive')})
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </td>
                <td>{signIn(user)}</td>
                <td>{user.last_login_at ? date.format(new Date(user.last_login_at)) : '–'}</td>
                <td>
                  {user.active ? t('adminUsers.status.active') : t('adminUsers.status.inactive')}
                </td>
                <td>
                  <UserMenu
                    user={user}
                    isSelf={user.id === selfId}
                    open={menuFor === user.id}
                    onToggle={() => setMenuFor(menuFor === user.id ? null : user.id)}
                    onInvite={() => {
                      setMenuFor(null);
                      setDialog({ kind: 'invite', user });
                    }}
                    onReset={() => void reset(user)}
                    onDeactivate={() => {
                      setMenuFor(null);
                      setDialog({ kind: 'deactivate', user });
                    }}
                    onReactivate={() => void setActive(user, true)}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {dialog?.kind === 'invite' && (
        <AdminInviteDialog
          email={dialog.user?.email}
          name={dialog.user?.name}
          onClose={() => setDialog(null)}
          onCreated={() => void refresh()}
        />
      )}
      {dialog?.kind === 'reset' && (
        <ResetLinkDialog
          name={dialog.user.name}
          email={dialog.user.email}
          link={dialog.link}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'deactivate' && (
        <div className="dialog-backdrop">
          <div
            className="dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="deactivate-user"
          >
            <h2 id="deactivate-user" className="members__dialog-title">
              {t('adminUsers.actions.deactivate')}
            </h2>
            <p>{t('adminUsers.deactivateConfirm', { name: dialog.user.name })}</p>
            <div className="dialog__actions">
              <button type="button" className="button" onClick={() => setDialog(null)}>
                {t('invitations.cancel')}
              </button>
              <button
                type="button"
                className="button button--primary"
                onClick={() => void setActive(dialog.user, false)}
              >
                {t('adminUsers.actions.deactivate')}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}

interface UserMenuProps {
  user: AdminUser;
  isSelf: boolean;
  open: boolean;
  onToggle: () => void;
  onInvite: () => void;
  onReset: () => void;
  onDeactivate: () => void;
  onReactivate: () => void;
}

function UserMenu({
  user,
  isSelf,
  open,
  onToggle,
  onInvite,
  onReset,
  onDeactivate,
  onReactivate,
}: UserMenuProps) {
  const { t } = useTranslation();
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
  }, [open]);

  const items: { key: string; label: string; onClick: () => void }[] = [];
  if (user.active) {
    items.push({ key: 'invite', label: t('adminUsers.actions.addToOrg'), onClick: onInvite });
    items.push({ key: 'reset', label: t('adminUsers.actions.resetLink'), onClick: onReset });
    if (!isSelf) {
      items.push({
        key: 'deactivate',
        label: t('adminUsers.actions.deactivate'),
        onClick: onDeactivate,
      });
    }
  } else {
    items.push({
      key: 'reactivate',
      label: t('adminUsers.actions.reactivate'),
      onClick: onReactivate,
    });
  }

  return (
    <div className="members__menu">
      <button
        type="button"
        className="icon-button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('adminUsers.actionsFor', { name: user.name })}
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
              key={item.key}
              type="button"
              role="menuitem"
              className="members__menu-item"
              onClick={item.onClick}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
