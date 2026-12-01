import { ArrowRightLeft, LogOut } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { Avatar } from '@/components/shell/Avatar';
import { type SessionUser, useLogout } from '@/lib/session';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { handoverPath } from '@/pages/settings/members/paths';

/** The signed-in user at the bottom of the sidebar, with "Överlämna mina poster" (#31)
 * and "Logga ut". */
export function UserMenu({ user, collapsed }: { user: SessionUser; collapsed: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canHandover = usePermission('handover.own');
  const handover = canHandover ? handoverPath(organization.slug, user.id) : null;
  const logout = useLogout();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') setOpen(false);
    }
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  return (
    <div className="user-menu" ref={rootRef}>
      {open && (
        <div className="user-menu__panel" id={panelId}>
          <p className="user-menu__email truncate" title={user.email}>
            {user.email}
          </p>
          {handover && (
            <Link className="user-menu__item" to={handover} onClick={() => setOpen(false)}>
              <ArrowRightLeft aria-hidden="true" size={16} />
              {t('handover.mine')}
            </Link>
          )}
          <button type="button" className="user-menu__item" onClick={() => void logout()}>
            <LogOut aria-hidden="true" size={16} />
            {t('auth.signOut')}
          </button>
        </div>
      )}
      <button
        type="button"
        className="sidebar__row user-menu__trigger"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={collapsed ? t('shell.userMenu', { name: user.display_name }) : undefined}
        title={user.display_name}
        onClick={() => setOpen((value) => !value)}
      >
        <Avatar name={user.display_name} />
        <span className="sidebar__label user-menu__who">
          <span className="truncate">{user.display_name}</span>
          <span className="truncate user-menu__sub">{user.email}</span>
        </span>
      </button>
    </div>
  );
}
