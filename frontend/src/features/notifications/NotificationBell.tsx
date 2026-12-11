import { Bell } from 'lucide-react';
import { type FocusEvent, useCallback, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useNotificationSummary } from '@/api/notifications';
import { NotificationPanel } from '@/features/notifications/NotificationPanel';

import './notifications.css';

/** More than this reads "99+" in the badge; the accessible text keeps the exact count. */
const BADGE_MAX = 99;

/**
 * "Notiser" in the sidebar, under Sök (#96): the unread count and the panel. Inside the
 * mobile drawer too; the panel is a button-opened popover, so the drawer stays open.
 */
export function NotificationBell() {
  const { t } = useTranslation();
  const summary = useNotificationSummary();
  const unread = summary.data?.unread ?? 0;
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const countId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const close = useCallback((returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) triggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    // Capture phase: Esc closes only the panel, not the mobile drawer around it.
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      event.stopPropagation();
      close(true);
    }
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown, true);
    };
  }, [open, close]);

  // Tabbing out of the panel closes it, like the other popovers.
  function onBlur(event: FocusEvent<HTMLDivElement>) {
    const next = event.relatedTarget as Node | null;
    if (open && next && !rootRef.current?.contains(next)) setOpen(false);
  }

  return (
    <div className="notification-bell" ref={rootRef} onBlur={onBlur}>
      <button
        type="button"
        ref={triggerRef}
        className="sidebar__row notification-bell__trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-describedby={unread > 0 ? countId : undefined}
        title={t('notifications.title')}
        onClick={() => setOpen((value) => !value)}
      >
        <Bell aria-hidden="true" size={18} className="sidebar__icon" />
        <span className="sidebar__label">{t('notifications.title')}</span>
        {unread > 0 && (
          <span className="sidebar__badge" aria-hidden="true">
            {unread > BADGE_MAX ? `${BADGE_MAX}+` : unread}
          </span>
        )}
      </button>
      {unread > 0 && (
        <span id={countId} hidden>
          {t('notifications.unreadCount', { count: unread })}
        </span>
      )}
      {open && (
        <NotificationPanel id={panelId} anchorRef={triggerRef} unread={unread} onClose={close} />
      )}
    </div>
  );
}
