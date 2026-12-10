import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  deleteMappingTemplate,
  fetchMappingTemplates,
  importMappingsKey,
  type MappingTemplate,
  renameMappingTemplate,
  restoreMappingTemplate,
} from '@/api/importMappings';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useOrg } from '@/org/useOrg';

import './settings.css';

const SHAPE_LABELS = {
  companies: 'fields.import_mapping.shape.companies',
  contacts: 'fields.import_mapping.shape.contacts',
  contacts_with_company: 'fields.import_mapping.shape.contacts_with_company',
  deals_with_company_contact: 'fields.import_mapping.shape.deals_with_company_contact',
} as const;

/**
 * Inställningar → Sparade mappningar (#66): the organization's saved column mappings,
 * to rename, delete and restore. Saving happens in the import wizard's mapping step.
 */
export function SavedMappingsSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const titleId = useId();
  const [showDeleted, setShowDeleted] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const key = [...importMappingsKey(slug), 'list', showDeleted];
  const templates = useQuery({
    queryKey: key,
    queryFn: () => fetchMappingTemplates(slug, showDeleted),
  });
  const act = useMutation({
    mutationFn: async (run: () => Promise<unknown>) => run(),
    onSuccess: () => {
      setEditing(null);
      void queryClient.invalidateQueries({ queryKey: importMappingsKey(slug) });
    },
    onError: (caught) => {
      setError(
        caught instanceof ApiError && caught.code === 'restore_conflict'
          ? t('imports.map.templates.nameTaken')
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    },
  });

  function run(action: () => Promise<unknown>) {
    setError(null);
    act.mutate(action);
  }

  function rename(event: FormEvent<HTMLFormElement>, template: MappingTemplate) {
    event.preventDefault();
    if (name.trim()) run(() => renameMappingTemplate(slug, template.id, name.trim()));
  }

  const list = templates.data ?? [];
  return (
    <>
      <PageHeader title={t('settings.sections.savedMappings')} />
      <section className="settings-form" aria-labelledby={titleId}>
        <h2 id={titleId}>{t('settings.savedMappings.title')}</h2>
        <p className="settings-form__hint">{t('settings.savedMappings.help')}</p>
        <label>
          <input
            type="checkbox"
            checked={showDeleted}
            onChange={(event) => setShowDeleted(event.target.checked)}
          />{' '}
          {t('settings.savedMappings.showDeleted')}
        </label>
        {error && <p role="alert">{error}</p>}
        {templates.isPending ? (
          <RouteSkeleton />
        ) : templates.isError ? (
          <p role="alert">{t('errors.generic')}</p>
        ) : list.length === 0 ? (
          <p>{t('settings.savedMappings.empty')}</p>
        ) : (
          <table className="saved-mappings__table">
            <thead>
              <tr>
                <th scope="col">{t('fields.import_mapping.name.label')}</th>
                <th scope="col">{t('fields.import_mapping.shape.label')}</th>
                <th scope="col">{t('settings.savedMappings.columns')}</th>
                <th scope="col">{t('settings.savedMappings.createdBy')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('settings.savedMappings.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((template) => (
                <tr key={template.id}>
                  <td>
                    {editing === template.id ? (
                      <form onSubmit={(event) => rename(event, template)}>
                        <input
                          type="text"
                          maxLength={100}
                          value={name}
                          aria-label={t('settings.savedMappings.newName')}
                          onChange={(event) => setName(event.target.value)}
                        />{' '}
                        <button
                          type="submit"
                          className="button button--small"
                          disabled={act.isPending || !name.trim()}
                        >
                          {t('settings.savedMappings.saveName')}
                        </button>{' '}
                        <button
                          type="button"
                          className="button button--small"
                          onClick={() => setEditing(null)}
                        >
                          {t('imports.map.templates.cancel')}
                        </button>
                      </form>
                    ) : (
                      <>
                        {template.name}
                        {template.deleted_at && <> {t('settings.savedMappings.deleted')}</>}
                      </>
                    )}
                  </td>
                  <td>{t(SHAPE_LABELS[template.shape])}</td>
                  <td>{template.headers.length}</td>
                  <td>
                    {t('settings.savedMappings.createdByOn', {
                      name: template.created_by_name ?? t('settings.savedMappings.unknownCreator'),
                      date: formatDate(template.created_at),
                    })}
                  </td>
                  <td>
                    {template.deleted_at ? (
                      <button
                        type="button"
                        className="button button--small"
                        disabled={act.isPending}
                        aria-label={t('settings.savedMappings.restoreNamed', {
                          name: template.name,
                        })}
                        onClick={() => run(() => restoreMappingTemplate(slug, template.id))}
                      >
                        {t('settings.savedMappings.restore')}
                      </button>
                    ) : (
                      editing !== template.id && (
                        <>
                          <button
                            type="button"
                            className="button button--small"
                            aria-label={t('settings.savedMappings.renameNamed', {
                              name: template.name,
                            })}
                            onClick={() => {
                              setError(null);
                              setName(template.name);
                              setEditing(template.id);
                            }}
                          >
                            {t('settings.savedMappings.rename')}
                          </button>{' '}
                          <button
                            type="button"
                            className="button button--small"
                            disabled={act.isPending}
                            aria-label={t('settings.savedMappings.deleteNamed', {
                              name: template.name,
                            })}
                            onClick={() => run(() => deleteMappingTemplate(slug, template.id))}
                          >
                            {t('settings.savedMappings.delete')}
                          </button>
                        </>
                      )
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
