import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  settingsApi,
  type TagSettings,
  useRefreshKunderSettings,
  useTagSettings,
} from '@/api/settingsKunder';
import { MergeTagDialog } from '@/features/settings/fields/MergeTagDialog';
import { SettingsDialog } from '@/features/settings/SettingsDialog';
import { ColorSelect, useSettingsAction } from '@/features/settings/shared';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { TableScroll } from '@/components/table/TableScroll';

/**
 * Taggar: name, color and usage. Admins create, rename (shown everywhere, records are not
 * touched), recolor, delete (to the Papperskorg, links kept) and merge.
 */
export function TagManager() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canEdit = usePermission('org.settings.update');
  const tags = useTagSettings();
  const refresh = useRefreshKunderSettings();
  const { busy, run } = useSettingsAction(refresh);
  const [newName, setNewName] = useState('');
  const [deleting, setDeleting] = useState<TagSettings | null>(null);
  const [merging, setMerging] = useState<TagSettings | null>(null);
  const slug = organization.slug;
  const all = tags.data ?? [];

  return (
    <section className="kunder-settings__card" aria-label={t('kunderSettings.tags.title')}>
      {tags.isPending && <p>{t('common.loading')}</p>}
      {tags.isError && <p role="alert">{t('errors.generic')}</p>}
      {tags.isSuccess && all.length === 0 && (
        <p className="kunder-settings__muted">{t('kunderSettings.tags.empty')}</p>
      )}
      {all.length > 0 && (
        <TableScroll label={t('kunderSettings.tags.list')}>
          <table className="kunder-settings__table">
            <thead>
              <tr>
                <th scope="col">{t('kunderSettings.tags.columns.name')}</th>
                <th scope="col">{t('kunderSettings.tags.columns.color')}</th>
                <th scope="col">{t('kunderSettings.tags.columns.usage')}</th>
                {canEdit && (
                  <th scope="col">
                    <span className="visually-hidden">{t('kunderSettings.columns.actions')}</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {all.map((tag) => (
                <tr key={tag.id}>
                  <td>
                    {canEdit ? (
                      <TagName
                        key={tag.name}
                        tag={tag}
                        busy={busy}
                        onRename={(name) =>
                          void run(() => settingsApi.updateTag(slug, tag.id, { name }))
                        }
                      />
                    ) : (
                      tag.name
                    )}
                  </td>
                  <td>
                    {canEdit ? (
                      <ColorSelect
                        label={t('kunderSettings.tags.color', { name: tag.name })}
                        value={tag.color}
                        disabled={busy}
                        onChange={(color) =>
                          void run(() => settingsApi.updateTag(slug, tag.id, { color }))
                        }
                      />
                    ) : tag.color ? (
                      t(`settings.colors.${tag.color}` as never)
                    ) : (
                      ''
                    )}
                  </td>
                  <td>{tag.usage}</td>
                  {canEdit && (
                    <td>
                      <span className="kunder-settings__actions">
                        <button
                          type="button"
                          className="button button--small"
                          disabled={busy || all.length < 2}
                          aria-label={t('kunderSettings.tags.mergeNamed', { name: tag.name })}
                          onClick={() => setMerging(tag)}
                        >
                          {t('kunderSettings.tags.mergeButton')}
                        </button>
                        <button
                          type="button"
                          className="button button--small"
                          disabled={busy}
                          aria-label={t('kunderSettings.tags.deleteNamed', { name: tag.name })}
                          onClick={() => setDeleting(tag)}
                        >
                          {t('kunderSettings.tags.delete')}
                        </button>
                      </span>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}
      {canEdit && (
        <form
          className="kunder-settings__inline-form"
          onSubmit={(event) => {
            event.preventDefault();
            const name = newName.trim();
            if (!name) return;
            setNewName('');
            void run(() => settingsApi.createTag(slug, name));
          }}
        >
          <input
            aria-label={t('kunderSettings.tags.newName')}
            placeholder={t('kunderSettings.tags.newPlaceholder')}
            value={newName}
            maxLength={60}
            onChange={(event) => setNewName(event.target.value)}
          />
          <button type="submit" className="button" disabled={busy || !newName.trim()}>
            {t('kunderSettings.tags.create')}
          </button>
        </form>
      )}

      {deleting && (
        <SettingsDialog
          title={t('kunderSettings.tags.deleteTitle', { name: deleting.name })}
          confirmLabel={t('kunderSettings.tags.delete')}
          busy={busy}
          danger
          onCancel={() => setDeleting(null)}
          onConfirm={() => {
            const tag = deleting;
            setDeleting(null);
            void run(
              () => settingsApi.deleteTag(slug, tag.id),
              t('kunderSettings.tags.deleted', { name: tag.name }),
            );
          }}
        >
          <p>{t('kunderSettings.tags.deleteText', { count: deleting.usage })}</p>
        </SettingsDialog>
      )}

      {merging && (
        <MergeTagDialog
          tag={merging}
          tags={all}
          busy={busy}
          onCancel={() => setMerging(null)}
          onMerge={(into) => {
            const tag = merging;
            setMerging(null);
            void run(
              () => settingsApi.mergeTag(slug, tag.id, into),
              t('kunderSettings.tags.merged', { name: tag.name }),
            );
          }}
        />
      )}
    </section>
  );
}

function TagName({
  tag,
  busy,
  onRename,
}: {
  tag: TagSettings;
  busy: boolean;
  onRename: (name: string) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(tag.name);
  return (
    <input
      aria-label={t('kunderSettings.tags.rename', { name: tag.name })}
      value={name}
      maxLength={60}
      disabled={busy}
      onChange={(event) => setName(event.target.value)}
      onBlur={() => {
        const next = name.trim();
        if (next && next !== tag.name) onRename(next);
        else setName(tag.name);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
      }}
    />
  );
}
