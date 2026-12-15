import { Menu, Search } from 'lucide-react';
import {
  type CSSProperties,
  type MouseEvent,
  type RefObject,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Outlet, useMatch } from 'react-router';

import { useNotificationSummary } from '@/api/notifications';
import { CommandMenu } from '@/components/command-menu/CommandMenu';
import { KomIgangCard } from '@/components/onboarding/KomIgangCard';
import { AdminConsentBanner } from '@/features/mail/AdminConsentBanner';
import { ReauthBanner } from '@/features/mail/ReauthBanner';
import { EnvBanner } from '@/components/shell/EnvBanner';
import { OrgOffboardingBanner } from '@/components/layout/OrgOffboardingBanner';
import { SupportBanner } from '@/components/layout/SupportBanner';
import { MembershipExpiryBanner } from '@/pages/settings/members/MembershipExpiryBanner';
import { SubprocessorChangeBanner } from '@/components/SubprocessorChangeBanner';
import { MobileDrawer } from '@/components/shell/MobileDrawer';
import { useForgetOtherOrgQuotes } from '@/api/quotes';
import { Sidebar } from '@/components/shell/Sidebar';
import '@/features/command-menu/register';
import { ComposeDialogHost } from '@/features/mail/compose';
import { CreateDialogHost } from '@/features/command-menu/createDialogs';
import '@/features/sponsorship/register';
import '@/features/tasks/register';
import '@/features/follow-ups/register';
import '@/features/mail/compose/register';
import { TaskDialogHost } from '@/features/tasks/TaskDialog';
import { ToastProvider } from '@/components/toast/Toast';
import { UpdateToast } from '@/features/pwa/UpdateToast';
import { isCommandMenuShortcut, openCommandMenu } from '@/lib/commandBus';
import { useSession } from '@/lib/session';
import { accentHex } from '@/org/accent';
import { useOrg } from '@/org/useOrg';
import { readStorage, writeStorage } from '@/lib/storage';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';

import './Shell.css';

export const SIDEBAR_COLLAPSED_KEY = 'crm.sidebar.collapsed';

/** ⌘K / Ctrl+K anywhere opens the command menu (#10). Registered once, here. */
function useCommandMenuShortcut() {
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isCommandMenuShortcut(event)) return;
      event.preventDefault();
      openCommandMenu();
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}

/** On phones the sidebar (and its "Notiser" row) is inside the drawer: the Meny button
 * shows the unread count (#96), so new notifications are noticed with the drawer closed.
 * The count is part of the button's name ("Öppna meny, 3 olästa notiser"), so what is
 * seen on the button ("Meny 3") is also what speech input and screen readers get
 * (WCAG 2.5.3, label in name). */
function useMenuUnread() {
  const { t } = useTranslation();
  const unread = useNotificationSummary().data?.unread ?? 0;
  const shown = unread > 99 ? '99+' : String(unread);
  return {
    label:
      unread > 0 ? t('shell.openMenuWithUnread', { count: unread, shown }) : t('shell.openMenu'),
    badge:
      unread > 0 ? (
        <>
          {' '}
          <span className="sidebar__badge topbar__badge" aria-hidden="true">
            {shown}
          </span>
        </>
      ) : null,
  };
}

function MobileMenuButton({
  buttonRef,
  expanded,
  onOpen,
}: {
  buttonRef: RefObject<HTMLButtonElement | null>;
  expanded: boolean;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const unread = useMenuUnread();
  return (
    <button
      type="button"
      ref={buttonRef}
      className="icon-button topbar__menu"
      onClick={onOpen}
      aria-label={unread.label}
      aria-expanded={expanded}
    >
      <Menu aria-hidden="true" size={20} />
      <span>{t('shell.menu')}</span>
      {unread.badge}
    </button>
  );
}

/** The signed-in app: sidebar (or drawer on phones), environment banner and the page. */
export function AppLayout() {
  const { t } = useTranslation();
  const session = useSession();
  const { organization } = useOrg();
  const isStartPage = useMatch('/o/:orgSlug/follow-ups') !== null;
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const [collapsed, setCollapsed] = useState(() => readStorage(SIDEBAR_COLLAPSED_KEY) === 'true');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const closeDrawer = useCallback(() => setDrawerOpen(false), []);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  useCommandMenuShortcut();
  useForgetOtherOrgQuotes();

  // RequireSession renders this only with a session.
  const user = session.data?.user;
  if (!user) return null;

  function toggleCollapsed() {
    setCollapsed((value) => {
      writeStorage(SIDEBAR_COLLAPSED_KEY, String(!value));
      return !value;
    });
  }

  // Choosing a page in the drawer closes it.
  function onDrawerClick(event: MouseEvent<HTMLDivElement>) {
    if ((event.target as Element).closest('a[href]')) closeDrawer();
  }

  return (
    <ToastProvider>
      <div
        className={`shell${isMobile ? ' shell--mobile' : ''}`}
        // The organization's accent colour as a thin top border: always visible which org this is.
        style={{ '--org-accent': accentHex(organization.accent_color) } as CSSProperties}
      >
        <a className="skip-link" href="#main">
          {t('shell.skipToContent')}
        </a>
        <EnvBanner appEnv={session.data?.app_env ?? ''} />
        {isMobile ? (
          <>
            <div className="topbar">
              <MobileMenuButton
                buttonRef={menuButtonRef}
                expanded={drawerOpen}
                onOpen={() => setDrawerOpen(true)}
              />
              <span className="topbar__title">{t('common.appName')}</span>
              {/* ⌘K has no key on a phone: "Sök" opens the command menu full screen (#132). */}
              <button
                type="button"
                className="icon-button topbar__search"
                onClick={openCommandMenu}
                aria-label={t('nav.search')}
              >
                <Search aria-hidden="true" size={20} />
              </button>
            </div>
            <MobileDrawer open={drawerOpen} onClose={closeDrawer} returnFocusTo={menuButtonRef}>
              <div className="drawer__body" onClick={onDrawerClick}>
                <Sidebar user={user} collapsed={false} />
              </div>
            </MobileDrawer>
          </>
        ) : (
          <aside className={`shell__sidebar${collapsed ? ' shell__sidebar--collapsed' : ''}`}>
            <Sidebar user={user} collapsed={collapsed} onToggleCollapsed={toggleCollapsed} />
          </aside>
        )}
        <main id="main" className="shell__main" tabIndex={-1}>
          <OrgOffboardingBanner />
          <SupportBanner />
          <ReauthBanner />
          <AdminConsentBanner />
          <MembershipExpiryBanner />
          <SubprocessorChangeBanner />
          {/* Kom igång (#29) above the start page's content. */}
          {isStartPage && <KomIgangCard />}
          <Outlet />
        </main>
        <CommandMenu userId={user.id} />
        <TaskDialogHost />
        <CreateDialogHost />
        <ComposeDialogHost />
        <UpdateToast />
      </div>
    </ToastProvider>
  );
}
