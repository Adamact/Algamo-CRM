import {
  HandHeart,
  LayoutDashboard,
  BellRing,
  Building2,
  FileText,
  Handshake,
  ListTodo,
  type LucideIcon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Trash2,
  Users,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { NavLink } from 'react-router';

import { usePipelines } from '@/api/deals';
import { OrgSwitcher } from '@/components/layout/OrgSwitcher';
import { UserMenu } from '@/components/shell/UserMenu';
import { FavoritesSection } from '@/features/favorites/FavoritesSection';
import { isMacPlatform, openCommandMenu } from '@/lib/commandBus';
import type { SessionUser } from '@/lib/session';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';

interface NavItemProps {
  to: string;
  icon: LucideIcon;
  label: string;
  badge?: number;
  badgeLabel?: string;
}

function NavItem({ to, icon: Icon, label, badge = 0, badgeLabel }: NavItemProps) {
  return (
    <li>
      {/* NavLink sets aria-current="page" on the active route. */}
      <NavLink to={to} className="sidebar__row sidebar__link" title={label}>
        <Icon aria-hidden="true" size={18} className="sidebar__icon" />
        <span className="sidebar__label truncate">{label}</span>
        {badge > 0 && (
          <span className="sidebar__badge" aria-label={badgeLabel}>
            {badge}
          </span>
        )}
      </NavLink>
    </li>
  );
}

interface SidebarProps {
  user: SessionUser;
  collapsed: boolean;
  /** Omitted in the mobile drawer, which has no rail. */
  onToggleCollapsed?: () => void;
}

export function Sidebar({ user, collapsed, onToggleCollapsed }: SidebarProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  // Läsare have no Papperskorg.
  const canSeeTrash = usePermission('trash.read_own');
  const to = (path: string) => orgPath(organization.slug, path);
  // Filled by the follow-up epic; the badge is hidden at 0.
  const followUpCount = 0;
  // Motprestationer (#50): only organizations with a sponsorship pipeline.
  const pipelines = usePipelines();
  const hasSponsorship = (pipelines.data ?? []).some((p) => p.kind === 'sponsorship');

  return (
    <div className={`sidebar${collapsed ? ' sidebar--collapsed' : ''}`}>
      <div className="sidebar__org">
        <OrgSwitcher collapsed={collapsed} />
        {onToggleCollapsed && (
          <button
            type="button"
            className="icon-button sidebar__collapse"
            onClick={onToggleCollapsed}
            aria-label={collapsed ? t('shell.expandSidebar') : t('shell.collapseSidebar')}
            title={collapsed ? t('shell.expandSidebar') : t('shell.collapseSidebar')}
          >
            {collapsed ? (
              <PanelLeftOpen aria-hidden="true" size={18} />
            ) : (
              <PanelLeftClose aria-hidden="true" size={18} />
            )}
          </button>
        )}
      </div>

      <button
        type="button"
        className="sidebar__row sidebar__search"
        onClick={openCommandMenu}
        title={t('nav.search')}
      >
        <Search aria-hidden="true" size={18} className="sidebar__icon" />
        <span className="sidebar__label">{t('nav.search')}</span>
        <kbd className="sidebar__label sidebar__kbd">
          {isMacPlatform() ? t('shell.shortcutMac') : t('shell.shortcutOther')}
        </kbd>
      </button>

      <nav className="sidebar__nav" aria-label={t('shell.mainNavigation')}>
        <FavoritesSection userId={user.id} />

        <h2 className="sidebar__heading sidebar__label">{t('nav.workspace')}</h2>
        <ul className="sidebar__list">
          <NavItem to={to('/oversikt')} icon={LayoutDashboard} label={t('nav.dashboard')} />
          <NavItem to={to('/companies')} icon={Building2} label={t('nav.companies')} />
          <NavItem to={to('/people')} icon={Users} label={t('nav.people')} />
          <NavItem to={to('/deals')} icon={Handshake} label={t('nav.deals')} />
          <NavItem to={to('/quotes')} icon={FileText} label={t('nav.quotes')} />
          <NavItem to={to('/uppgifter')} icon={ListTodo} label={t('nav.tasks')} />
          {hasSponsorship && (
            <NavItem to={to('/motprestationer')} icon={HandHeart} label={t('nav.obligations')} />
          )}
          <NavItem
            to={to('/follow-ups')}
            icon={BellRing}
            label={t('nav.followUps')}
            badge={followUpCount}
            badgeLabel={t('shell.followUpCount', { count: followUpCount })}
          />
        </ul>

        <ul className="sidebar__list sidebar__bottom">
          {canSeeTrash && <NavItem to={to('/trash')} icon={Trash2} label={t('nav.trash')} />}
          <NavItem to={to('/settings')} icon={Settings} label={t('nav.settings')} />
        </ul>
      </nav>

      <UserMenu user={user} collapsed={collapsed} />

      {/* Collapsed rail: only the moose; the text stays as its accessible name. */}
      <a
        className="sidebar__powered"
        href="https://algamo.se"
        target="_blank"
        rel="noopener noreferrer"
        title={`${t('shell.poweredBy')} ${t('shell.poweredByCompany')}`}
      >
        <img src="/favicon.png" alt="" width={20} height={20} className="sidebar__powered-logo" />
        <span className="sidebar__label">
          {t('shell.poweredBy')} <strong>{t('shell.poweredByCompany')}</strong>
        </span>
      </a>
    </div>
  );
}
