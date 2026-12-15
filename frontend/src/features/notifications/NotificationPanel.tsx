import { type RefObject, useEffect, useId, useLayoutEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  type AppNotification,
  useMarkAllNotificationsRead,
  useMarkNotificationRead,
  useNotifications,
} from '@/api/notifications';
import { useToast } from '@/components/toast/Toast';
import { notificationText, notificationTime } from '@/features/notifications/notificationText';
import { formatDateTime } from '@/lib/format';
import { orgPath, useOrg } from '@/org/useOrg';

/** Space between the panel and the window edges, in px. */
const GAP = 8;

/** `link_path` is a path inside the organization; anything else goes to its start page. */
function insideOrg(path: string): string {
  return path.startsWith('/') && !path.startsWith('//') ? path : '/';
}

/**
 * Fixed to the window, so the sidebar's scrolling does not clip it: right of the sidebar on
 * a desktop, under the bell across the screen in the mobile drawer.
 */
function placePanel(panel: HTMLElement, anchor: HTMLElement) {
  const rect = anchor.getBoundingClientRect();
  const style = panel.style;
  if (anchor.closest('.drawer__panel')) {
    const top = Math.max(rect.bottom + GAP / 2, GAP);
    style.top = `${top}px`;
    style.left = `${GAP}px`;
    style.right = `${GAP}px`;
    style.maxHeight = `${Math.max(window.innerHeight - top - GAP, 160)}px`;
    return;
  }
  const sidebar = anchor.closest('.sidebar') ?? anchor;
  const top = Math.max(rect.top, GAP);
  style.top = `${top}px`;
  style.left = `${sidebar.getBoundingClientRect().right + GAP}px`;
  style.maxHeight = `${Math.max(window.innerHeight - top - GAP * 2, 160)}px`;
}

interface NotificationPanelProps {
  id: string;
  anchorRef: RefObject<HTMLElement | null>;
  /** From the summary: whether "Markera alla som lästa" has anything to do. */
  unread: number;
  /** `true`: give focus back to the bell (Esc). */
  onClose: (returnFocus: boolean) => void;
}

/** The list of the caller's notifications, newest first (#96). */
export function NotificationPanel({ id, anchorRef, unread, onClose }: NotificationPanelProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const list = useNotifications(true);
  const markAll = useMarkAllNotificationsRead();
  const items = list.data?.pages.flatMap((page) => page.notifications) ?? [];
  const anyUnread = unread > 0 || items.some((item) => item.read_at === null);

  useLayoutEffect(() => {
    const panel = panelRef.current;
    const anchor = anchorRef.current;
    if (!panel || !anchor) return;
    const place = () => placePanel(panel, anchor);
    place();
    window.addEventListener('resize', place);
    // The sidebar scrolls (#399): the panel follows the bell instead of staying behind.
    // Scroll events do not bubble, so listen in the capture phase.
    document.addEventListener('scroll', place, { capture: true, passive: true });
    return () => {
      window.removeEventListener('resize', place);
      document.removeEventListener('scroll', place, { capture: true });
    };
  }, [anchorRef]);

  // Focus moves into the panel, so the keyboard continues from here.
  useEffect(() => {
    panelRef.current?.focus();
  }, []);

  return (
    <div
      ref={panelRef}
      id={id}
      className="notification-panel"
      role="dialog"
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <div className="notification-panel__header">
        <h2 id={titleId} className="notification-panel__title">
          {t('notifications.title')}
        </h2>
        <button
          type="button"
          className="notification-panel__mark-all"
          disabled={!anyUnread || markAll.isPending}
          onClick={() => markAll.mutate()}
        >
          {t('notifications.markAllRead')}
        </button>
      </div>

      <div className="notification-panel__body">
        {list.isPending ? (
          <p className="notification-panel__state">{t('common.loading')}</p>
        ) : list.isError && items.length === 0 ? (
          <div className="notification-panel__state">
            <p>{t('notifications.loadFailed')}</p>
            <button type="button" className="button" onClick={() => void list.refetch()}>
              {t('common.retry')}
            </button>
          </div>
        ) : items.length === 0 ? (
          <p className="notification-panel__state">{t('notifications.empty')}</p>
        ) : (
          <ul className="notification-panel__list">
            {items.map((item) => (
              <NotificationItem
                key={item.id}
                notification={item}
                onNavigate={() => onClose(false)}
              />
            ))}
          </ul>
        )}
        {list.hasNextPage && (
          <button
            type="button"
            className="notification-panel__more"
            disabled={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          >
            {t('notifications.showMore')}
          </button>
        )}
      </div>

      <div className="notification-panel__footer">
        <Link
          to={orgPath(organization.slug, '/settings/notifications')}
          onClick={() => onClose(false)}
        >
          {t('notifications.settingsLink')}
        </Link>
      </div>
    </div>
  );
}

function NotificationItem({
  notification,
  onNavigate,
}: {
  notification: AppNotification;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const markRead = useMarkNotificationRead();
  const unread = notification.read_at === null;

  function read() {
    if (unread) markRead.mutate(notification.id);
  }

  const content = (
    <>
      <span className="notification-item__dot" aria-hidden="true" />
      <span className="notification-item__text">{notificationText(t, notification)}</span>
      <time
        className="notification-item__time"
        dateTime={notification.created_at}
        title={formatDateTime(notification.created_at)}
      >
        {notificationTime(t, notification.created_at, new Date(), organization.time_zone)}
      </time>
      {unread && <span className="visually-hidden">{t('notifications.unread')}</span>}
    </>
  );

  return (
    <li className={`notification-item${unread ? ' notification-item--unread' : ''}`}>
      {notification.entity_deleted ? (
        // The record is in Papperskorg: say so instead of opening a page that is gone.
        <button
          type="button"
          className="notification-item__body"
          onClick={() => {
            read();
            toast({ message: t('notifications.entityDeleted') });
          }}
        >
          {content}
        </button>
      ) : (
        // A link: the mobile drawer closes on it like on the other pages.
        <Link
          className="notification-item__body"
          to={orgPath(organization.slug, insideOrg(notification.link_path))}
          onClick={() => {
            read();
            onNavigate();
          }}
        >
          {content}
        </Link>
      )}
    </li>
  );
}
