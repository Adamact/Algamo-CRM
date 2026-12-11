import { Check, ChevronsUpDown } from 'lucide-react';
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';

import { SUPPORT_LEVEL_KEYS } from '@/api/supportAccess';
import { initials } from '@/components/shell/Avatar';
import { useSession } from '@/lib/session';
import { accentHex } from '@/org/accent';
import { roleLabel, type Role } from '@/org/roles';
import { usePermission } from '@/org/usePermission';
import { orgPath, useMyOrganizations, useOrg } from '@/org/useOrg';

import './org-switcher.css';

const collator = new Intl.Collator('sv');

/** `/o/a/companies/123` -> `companies`: switching keeps the section, never the record. */
function currentSection(pathname: string): string {
  return pathname.split('/')[3] || 'follow-ups';
}

/**
 * The sidebar header: the current organization (initials in its accent colour and its
 * name) and a menu to switch to the user's other active organizations (ARIA menu button).
 */
export function OrgSwitcher({ collapsed = false }: { collapsed?: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const location = useLocation();
  const session = useSession();
  const mine = useMyOrganizations();
  const canEditSettings = usePermission('org.settings.update');
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const organizations = useMemo(
    () =>
      (mine.data?.organizations ?? [])
        .filter((org) => org.status === 'active')
        .sort((a, b) => collator.compare(a.name, b.name)),
    [mine.data],
  );
  // Organizations the platform admin has support access to (#33).
  const supportOrgs = useMemo(
    () => [...(mine.data?.support ?? [])].sort((a, b) => collator.compare(a.name, b.name)),
    [mine.data],
  );
  const section = currentSection(location.pathname);

  function items(): HTMLElement[] {
    return [...(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];
  }

  function close(focusTrigger = true) {
    setOpen(false);
    if (focusTrigger) triggerRef.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    items()[0]?.focus();
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !triggerRef.current?.contains(target)) {
        setOpen(false);
      }
    }
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  function onMenuKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const list = items();
    const index = list.indexOf(document.activeElement as HTMLElement);
    const focus = (i: number) => list[(i + list.length) % list.length]?.focus();
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        focus(index + 1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focus(index - 1);
        break;
      case 'Home':
        event.preventDefault();
        focus(0);
        break;
      case 'End':
        event.preventDefault();
        focus(list.length - 1);
        break;
      case 'Escape':
        event.preventDefault();
        close();
        break;
      case 'Tab':
        close(false);
        break;
    }
  }

  function onTriggerKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setOpen(true);
    }
  }

  return (
    <div className="org-switcher">
      <button
        ref={triggerRef}
        type="button"
        className="org-switcher__trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        title={organization.name}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={onTriggerKeyDown}
      >
        <span
          className="org-switcher__avatar"
          style={{ background: accentHex(organization.accent_color) }}
          aria-hidden="true"
        >
          {initials(organization.name)}
        </span>
        {/* The name comes from the content, not aria-label, so it contains what is shown
            (WCAG 2.5.3): "Byt organisation: Demo AB" for screen readers and voice control. */}
        <span className="visually-hidden">{t('switcher.trigger', { org: organization.name })}</span>
        {!collapsed && (
          <>
            <span className="org-switcher__name truncate" aria-hidden="true">
              {organization.name}
            </span>
            <ChevronsUpDown aria-hidden="true" size={14} className="org-switcher__chevron" />
          </>
        )}
      </button>

      {open && (
        <div
          ref={menuRef}
          id={menuId}
          className="org-switcher__menu"
          role="menu"
          aria-label={t('switcher.menu')}
          onKeyDown={onMenuKeyDown}
        >
          {organizations.length > 1 &&
            organizations.map((org) => {
              const current = org.slug === organization.slug;
              return (
                <Link
                  key={org.id}
                  role="menuitem"
                  tabIndex={-1}
                  className="org-switcher__item"
                  to={orgPath(org.slug, `/${section}`)}
                  aria-current={current ? 'true' : undefined}
                  onClick={() => close(false)}
                >
                  <span className="org-switcher__check" aria-hidden="true">
                    {current && <Check size={14} />}
                  </span>
                  <span className="org-switcher__item-text">
                    <span className="truncate">{org.name}</span>
                    <span className="org-switcher__role">{roleLabel(org.role as Role)}</span>
                  </span>
                </Link>
              );
            })}
          {organizations.length > 1 && <div className="org-switcher__separator" role="separator" />}
          {supportOrgs.length > 0 && (
            <div role="group" aria-label={t('switcher.support')}>
              <span className="org-switcher__group" aria-hidden="true">
                {t('switcher.support')}
              </span>
              {supportOrgs.map((org) => (
                <Link
                  key={org.id}
                  role="menuitem"
                  tabIndex={-1}
                  className="org-switcher__item"
                  to={orgPath(org.slug, `/${section}`)}
                  aria-current={org.slug === organization.slug ? 'true' : undefined}
                  onClick={() => close(false)}
                >
                  <span className="org-switcher__check" aria-hidden="true">
                    {org.slug === organization.slug && <Check size={14} />}
                  </span>
                  <span className="org-switcher__item-text">
                    <span className="truncate">{org.name}</span>
                    <span className="org-switcher__role">{t(SUPPORT_LEVEL_KEYS[org.level])}</span>
                  </span>
                </Link>
              ))}
              <div className="org-switcher__separator" role="separator" />
            </div>
          )}
          {canEditSettings && (
            <Link
              role="menuitem"
              tabIndex={-1}
              className="org-switcher__item"
              to={orgPath(organization.slug, '/settings')}
              onClick={() => close(false)}
            >
              {t('switcher.settings')}
            </Link>
          )}
          {session.data?.is_platform_admin && (
            <Link
              role="menuitem"
              tabIndex={-1}
              className="org-switcher__item"
              to="/admin/users"
              onClick={() => close(false)}
            >
              {t('switcher.admin')}
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
