import { ChevronDown, MoreHorizontal } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useFavoriteActions, useFavorites } from '@/api/favorites';
import {
  createView,
  deleteView,
  duplicateView,
  type SavedView,
  updateView,
  useRefreshViews,
  type ViewVisibility,
} from '@/api/views';
import { BatchDraftsButton } from '@/features/batch-outreach/BatchDraftsButton';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { SaveViewDialog } from './SaveViewDialog';
import type { ViewConfig } from './viewConfig';
import { ViewHistoryDialog } from './ViewHistoryDialog';
import './views.css';

interface ViewSwitcherProps {
  objectType: string;
  views: SavedView[];
  current: SavedView;
  dirty: boolean;
  /** The current table state as a config (for Spara som ny vy / Uppdatera vy). */
  currentConfig: () => ViewConfig;
  onSelect: (view: SavedView) => void;
  /** Återställ vy: drop the URL overrides. */
  onReset: () => void;
  /** On a phone (#132): a native select of the views; **+ Ny vy** moves to the view menu. */
  compact?: boolean;
}

type Dialog = 'new' | 'saveAs' | 'rename' | 'history' | null;

/**
 * The view dropdown at the top left of a list (#43): `Delade vyer` / `Mina vyer`,
 * `+ Ny vy`, the dirty badge with `Uppdatera vy`, `Spara som ny vy` and `Återställ vy`,
 * and the view menu.
 */
export function ViewSwitcher({
  objectType,
  views,
  current,
  dirty,
  currentConfig,
  onSelect,
  onReset,
  compact = false,
}: ViewSwitcherProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshViews();
  const canShare = usePermission('records.write');
  const favorites = useFavorites();
  const favoriteActions = useFavoriteActions();
  const [open, setOpen] = useState(false);
  const [menu, setMenu] = useState(false);
  const [dialog, setDialog] = useState<Dialog>(null);
  const shared = views.filter((v) => v.visibility === 'organization');
  const mine = views.filter((v) => v.visibility === 'private');
  const favorite = favorites.data?.find(
    (f) => f.target_type === 'saved_view' && f.target_id === current.id,
  );

  async function create(name: string, visibility: ViewVisibility, config: ViewConfig) {
    const { view } = await createView(organization.slug, {
      object_type: objectType,
      name,
      visibility,
      config,
    });
    await refresh();
    onSelect(view);
  }

  async function update() {
    await updateView(organization.slug, current.id, { config: currentConfig() });
    await refresh();
    onReset();
  }

  async function act(action: () => Promise<unknown>) {
    setMenu(false);
    await action();
    await refresh();
  }

  function group(label: string, items: SavedView[]) {
    if (items.length === 0) return null;
    return (
      <div role="group" aria-label={label}>
        <p className="views__group">{label}</p>
        {items.map((view) => (
          <button
            key={view.id}
            type="button"
            role="menuitemradio"
            aria-checked={view.id === current.id}
            className="views__item"
            onClick={() => {
              setOpen(false);
              onSelect(view);
            }}
          >
            {view.name}
          </button>
        ))}
      </div>
    );
  }

  function options(items: SavedView[]) {
    return items.map((view) => (
      <option key={view.id} value={view.id}>
        {view.name}
      </option>
    ));
  }

  return (
    <div className={compact ? 'views views--compact' : 'views'}>
      {compact ? (
        <select
          className="views__select"
          aria-label={t('mobile.view')}
          value={current.id}
          onChange={(event) => {
            const view = views.find((v) => v.id === event.target.value);
            if (view) onSelect(view);
          }}
        >
          {shared.length > 0 && <optgroup label={t('views.shared')}>{options(shared)}</optgroup>}
          {mine.length > 0 && <optgroup label={t('views.mine')}>{options(mine)}</optgroup>}
        </select>
      ) : (
        <div className="record-table__popover-anchor">
          <button
            type="button"
            className="views__current"
            aria-haspopup="menu"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            <span className="views__name">{current.name}</span>
            {dirty && <span className="views__dot" role="img" aria-label={t('views.unsaved')} />}
            <ChevronDown aria-hidden="true" size={18} />
          </button>
          {open && (
            <div className="record-table__popover views__menu" role="menu">
              {group(t('views.shared'), shared)}
              {group(t('views.mine'), mine)}
              <button
                type="button"
                role="menuitem"
                className="views__item views__new"
                onClick={() => {
                  setOpen(false);
                  setDialog('new');
                }}
              >
                {t('views.new')}
              </button>
            </div>
          )}
        </div>
      )}

      <div className="record-table__popover-anchor">
        <button
          type="button"
          className="icon-button"
          aria-label={t('views.menu')}
          aria-expanded={menu}
          onClick={() => setMenu((v) => !v)}
        >
          <MoreHorizontal aria-hidden="true" size={18} />
        </button>
        {menu && (
          <div className="record-table__popover views__menu" role="menu">
            {compact && (
              <button
                type="button"
                role="menuitem"
                className="views__item views__new"
                onClick={() => {
                  setMenu(false);
                  setDialog('new');
                }}
              >
                {t('views.new')}
              </button>
            )}
            {!current.is_system && current.can_edit && (
              <button
                type="button"
                role="menuitem"
                className="views__item"
                onClick={() => {
                  setMenu(false);
                  setDialog('rename');
                }}
              >
                {t('views.rename')}
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              className="views__item"
              onClick={() =>
                void act(async () => {
                  const { view } = await duplicateView(organization.slug, current.id);
                  onSelect(view);
                })
              }
            >
              {t('views.duplicate')}
            </button>
            {!current.is_system &&
              current.can_edit &&
              (current.visibility === 'private' ? canShare : true) && (
                <button
                  type="button"
                  role="menuitem"
                  className="views__item"
                  onClick={() =>
                    void act(() =>
                      updateView(organization.slug, current.id, {
                        visibility: current.visibility === 'private' ? 'organization' : 'private',
                      }),
                    )
                  }
                >
                  {current.visibility === 'private'
                    ? t('views.makeShared')
                    : t('views.makePrivate')}
                </button>
              )}
            <button
              type="button"
              role="menuitem"
              className="views__item"
              onClick={() => {
                setMenu(false);
                setDialog('history');
              }}
            >
              {t('views.history')}
            </button>
            <button
              type="button"
              role="menuitem"
              className="views__item"
              onClick={() => {
                setMenu(false);
                void (favorite
                  ? favoriteActions.remove(favorite.id)
                  : favoriteActions.add('saved_view', current.id));
              }}
            >
              {favorite ? t('favorites.remove') : t('favorites.add')}
            </button>
            {(objectType === 'person' || objectType === 'company') && (
              // Utskick (#145): the view as it is shown; unsaved changes go as a filter.
              <BatchDraftsButton
                role="menuitem"
                className="views__item"
                label={t('batchOutreach.entry.view')}
                onDone={() => setMenu(false)}
                source={
                  dirty
                    ? {
                        entity: objectType,
                        selection: {
                          filter_snapshot: {
                            search: currentConfig().search ?? '',
                            filters: currentConfig().filters ?? [],
                          },
                        },
                      }
                    : { savedViewId: current.id, viewName: current.name }
                }
              />
            )}
            {!current.is_system && current.can_edit && (
              <button
                type="button"
                role="menuitem"
                className="views__item views__danger"
                onClick={() =>
                  void act(async () => {
                    await deleteView(organization.slug, current.id);
                    const fallback = views.find((v) => v.is_system) ?? views[0];
                    if (fallback && fallback.id !== current.id) onSelect(fallback);
                  })
                }
              >
                {t('views.delete')}
              </button>
            )}
          </div>
        )}
      </div>

      {dirty && (
        <div className="views__dirty">
          {current.can_edit && (
            <button type="button" className="button" onClick={() => void update()}>
              {t('views.update')}
            </button>
          )}
          <button type="button" className="button" onClick={() => setDialog('saveAs')}>
            {t('views.saveAsNew')}
          </button>
          <button type="button" className="button button--link" onClick={onReset}>
            {t('views.reset')}
          </button>
        </div>
      )}

      {(dialog === 'new' || dialog === 'saveAs') && (
        <SaveViewDialog
          title={dialog === 'new' ? t('views.newTitle') : t('views.saveAsNew')}
          onSave={(name, visibility) =>
            create(name, visibility, dialog === 'new' ? { version: 1 } : currentConfig())
          }
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'rename' && (
        <SaveViewDialog
          title={t('views.renameTitle')}
          initialName={current.name}
          askVisibility={false}
          onSave={async (name) => {
            await updateView(organization.slug, current.id, { name });
            await refresh();
          }}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'history' && <ViewHistoryDialog view={current} onClose={() => setDialog(null)} />}
    </div>
  );
}
