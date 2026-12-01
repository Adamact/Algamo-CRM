import {
  Building2,
  ChevronDown,
  ChevronRight,
  Handshake,
  LayoutList,
  type LucideIcon,
  User,
} from 'lucide-react';
import { type DragEvent, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { NavLink } from 'react-router';

import { type Favorite, useFavoriteActions, useFavorites } from '@/api/favorites';
import { recordUrl } from '@/api/patchRecord';
import { orgPath, useOrg } from '@/org/useOrg';

const ICONS: Record<Favorite['target_type'], LucideIcon> = {
  company: Building2,
  person: User,
  deal: Handshake,
  saved_view: LayoutList,
};

const LIST_PATHS: Record<string, string> = {
  company: '/companies',
  person: '/people',
  deal: '/deals',
};

export function favoriteHref(slug: string, favorite: Favorite): string {
  if (favorite.target_type === 'saved_view') {
    const list = LIST_PATHS[favorite.object_type ?? 'company'] ?? '/companies';
    return orgPath(slug, `${list}?view=${encodeURIComponent(favorite.target_id)}`);
  }
  return recordUrl(slug, favorite.target_type, favorite.target_id);
}

function readFlag(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === 'true';
  } catch {
    return false;
  }
}

function writeFlag(key: string, value: boolean): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // Private mode: the flag just does not stick.
  }
}

/**
 * Favoriter in the sidebar (#43): the member's own starred records and views, reordered
 * by drag. Hidden when empty, apart from a one-time hint until the first star.
 */
export function FavoritesSection({ userId }: { userId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const favorites = useFavorites();
  const actions = useFavoriteActions();
  const collapsedKey = `crm.favorites.collapsed.${userId}`;
  const usedKey = `crm.favorites.used.${userId}`;
  const [collapsed, setCollapsed] = useState(() => readFlag(collapsedKey));
  const [usedBefore] = useState(() => readFlag(usedKey));
  const [dragging, setDragging] = useState<string | null>(null);
  const items = favorites.data ?? [];

  const used = usedBefore || items.length > 0;

  useEffect(() => {
    if (items.length > 0 && !usedBefore) writeFlag(usedKey, true);
  }, [items.length, usedBefore, usedKey]);

  if (favorites.isPending || favorites.isError) return null;
  if (items.length === 0) {
    if (used) return null;
    return (
      <>
        <h2 className="sidebar__heading sidebar__label">{t('nav.favorites')}</h2>
        <p className="sidebar__empty sidebar__label">{t('shell.noFavorites')}</p>
      </>
    );
  }

  function drop(event: DragEvent, target: Favorite) {
    event.preventDefault();
    const moving = dragging;
    setDragging(null);
    if (!moving || moving === target.id) return;
    const from = items.findIndex((f) => f.id === moving);
    const to = items.findIndex((f) => f.id === target.id);
    void actions.move(moving, from < to ? { after_id: target.id } : { before_id: target.id });
  }

  return (
    <>
      <h2 className="sidebar__heading sidebar__label">
        <button
          type="button"
          className="favorites__toggle"
          aria-expanded={!collapsed}
          onClick={() => {
            writeFlag(collapsedKey, !collapsed);
            setCollapsed(!collapsed);
          }}
        >
          {collapsed ? (
            <ChevronRight aria-hidden="true" size={14} />
          ) : (
            <ChevronDown aria-hidden="true" size={14} />
          )}
          {t('nav.favorites')}
        </button>
      </h2>
      {!collapsed && (
        <ul className="sidebar__list" aria-label={t('nav.favorites')}>
          {items.map((favorite) => {
            const Icon = ICONS[favorite.target_type];
            return (
              <li
                key={favorite.id}
                draggable
                className={dragging === favorite.id ? 'favorites__item--dragging' : undefined}
                onDragStart={(event) => {
                  event.dataTransfer.effectAllowed = 'move';
                  setDragging(favorite.id);
                }}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => drop(event, favorite)}
                onDragEnd={() => setDragging(null)}
              >
                <NavLink
                  to={favoriteHref(organization.slug, favorite)}
                  className="sidebar__row sidebar__link"
                  title={favorite.name}
                >
                  <Icon aria-hidden="true" size={18} className="sidebar__icon" />
                  <span className="sidebar__label truncate">{favorite.name}</span>
                </NavLink>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
