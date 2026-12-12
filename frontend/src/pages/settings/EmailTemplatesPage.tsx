import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import {
  deleteTemplate,
  duplicateTemplate,
  type EmailTemplate,
  restoreTemplate,
  useMemberNames,
  useRefreshTemplates,
  useTemplates,
} from '@/features/mail/templates/api';
import { TemplateEditor } from '@/features/mail/templates/TemplateEditor';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { TableScroll } from '@/components/table/TableScroll';
import { intlLocale } from '@/i18n/locale';

import '@/features/mail/templates/templates.css';

const NEW = 'ny';
const CHANGED: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' };

/**
 * Inställningar → E-postmallar (#73) on top of the template API (#72). `?mall=<id>` opens
 * a template in the editor, `?mall=ny` a new one. Read-only members see and preview the
 * templates without save, delete or restore actions.
 */
export function EmailTemplatesPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const canEdit = usePermission('records.write');
  const canDelete = usePermission('records.delete');
  const canRestore = usePermission('records.restore_own');
  const [search, setSearch] = useSearchParams();
  const [showTrash, setShowTrash] = useState(false);
  const [deleting, setDeleting] = useState<EmailTemplate | null>(null);
  const [busy, setBusy] = useState(false);
  const templates = useTemplates(showTrash);
  const names = useMemberNames();
  const refresh = useRefreshTemplates();

  const selectedId = search.get('mall');
  const all = templates.data ?? [];
  const live = all.filter((template) => !template.deleted_at);
  const deleted = all.filter((template) => template.deleted_at);
  const selected = selectedId && selectedId !== NEW ? live.find((x) => x.id === selectedId) : null;

  function open(id: string | null) {
    const next = new URLSearchParams(search);
    if (id) next.set('mall', id);
    else next.delete('mall');
    setSearch(next);
  }

  async function run(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    try {
      await action();
      await refresh();
      toast({ message });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  function changed(template: EmailTemplate): string {
    return new Intl.DateTimeFormat(intlLocale(), {
      ...CHANGED,
      timeZone: organization.time_zone,
    }).format(new Date(template.updated_at));
  }

  const editing = selectedId === NEW || selected;

  return (
    <>
      <PageHeader title={t('mail.templates.title')} />
      <div className="templates-page">
        {editing ? (
          <TemplateEditor
            key={selected ? selected.id : NEW}
            template={selected ?? null}
            templates={live}
            canEdit={canEdit}
            onSaved={(template) => {
              void refresh();
              open(template.id);
            }}
            onClose={() => open(null)}
          />
        ) : (
          <>
            <div className="templates-page__toolbar">
              {canEdit && (
                <button type="button" className="button button--primary" onClick={() => open(NEW)}>
                  {t('mail.templates.new')}
                </button>
              )}
              <label className="templates-page__trash-toggle">
                <input
                  type="checkbox"
                  checked={showTrash}
                  onChange={(event) => setShowTrash(event.target.checked)}
                />
                {t('mail.templates.trash')}
              </label>
            </div>

            {templates.isPending && <p>{t('common.loading')}</p>}
            {templates.isError && <p role="alert">{t('errors.generic')}</p>}

            {templates.isSuccess && live.length === 0 && (
              <div className="templates-page__empty">
                <p>{t('mail.templates.empty')}</p>
                {canEdit && (
                  <button
                    type="button"
                    className="button button--primary"
                    onClick={() => open(NEW)}
                  >
                    {t('mail.templates.new')}
                  </button>
                )}
              </div>
            )}

            {live.length > 0 && (
              <TableScroll label={t('mail.templates.title')}>
                <table className="templates-page__table">
                  <thead>
                    <tr>
                      <th scope="col">{t('mail.templates.columns.name')}</th>
                      <th scope="col">{t('mail.templates.columns.purpose')}</th>
                      <th scope="col">{t('mail.templates.columns.language')}</th>
                      <th scope="col">{t('mail.templates.columns.default')}</th>
                      <th scope="col">{t('mail.templates.columns.changed')}</th>
                      <th scope="col">{t('mail.templates.columns.changedBy')}</th>
                      <th scope="col">
                        <span className="visually-hidden">
                          {t('mail.templates.columns.actions')}
                        </span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {live.map((template) => (
                      <tr key={template.id}>
                        <td>
                          <button
                            type="button"
                            className="link-button"
                            onClick={() => open(template.id)}
                          >
                            {template.name}
                          </button>
                        </td>
                        <td>{t(`fields.email_template.purpose.${template.purpose}`)}</td>
                        <td>{t(`fields.email_template.language.${template.language}`)}</td>
                        <td>{template.is_default ? t('mail.templates.isDefault') : ''}</td>
                        <td>{changed(template)}</td>
                        <td>
                          {(template.updated_by_user_id &&
                            names.data?.get(template.updated_by_user_id)) ||
                            t('mail.templates.unknownMember')}
                        </td>
                        <td className="templates-page__row-actions">
                          {canEdit && (
                            <button
                              type="button"
                              className="button"
                              disabled={busy}
                              aria-label={t('mail.templates.duplicateNamed', {
                                name: template.name,
                              })}
                              onClick={() =>
                                run(
                                  () => duplicateTemplate(organization.slug, template.id),
                                  t('mail.templates.duplicated'),
                                )
                              }
                            >
                              {t('mail.templates.duplicate')}
                            </button>
                          )}
                          {canDelete && (
                            <button
                              type="button"
                              className="button"
                              disabled={busy}
                              aria-label={t('mail.templates.deleteNamed', { name: template.name })}
                              onClick={() => setDeleting(template)}
                            >
                              {t('mail.templates.delete')}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableScroll>
            )}

            {showTrash && (
              <section className="templates-page__trash" aria-labelledby="templates-trash-title">
                <h2 id="templates-trash-title">{t('mail.templates.trash')}</h2>
                {deleted.length === 0 ? (
                  <p>{t('mail.templates.trashEmpty')}</p>
                ) : (
                  <ul>
                    {deleted.map((template) => (
                      <li key={template.id}>
                        <span>{template.name}</span>
                        {canRestore && (
                          <button
                            type="button"
                            className="button"
                            disabled={busy}
                            aria-label={t('mail.templates.restoreNamed', { name: template.name })}
                            onClick={() =>
                              run(
                                () => restoreTemplate(organization.slug, template.id),
                                t('mail.templates.restored'),
                              )
                            }
                          >
                            {t('mail.templates.restore')}
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}
          </>
        )}
      </div>

      {deleting && (
        <ConfirmMailDialog
          title={t('mail.templates.deleteTitle', { name: deleting.name })}
          text={t('mail.templates.deleteText')}
          confirmLabel={t('mail.templates.delete')}
          busy={busy}
          onConfirm={() => {
            const target = deleting;
            setDeleting(null);
            void run(
              () => deleteTemplate(organization.slug, target.id),
              t('mail.templates.deleted'),
            );
          }}
          onCancel={() => setDeleting(null)}
        />
      )}
    </>
  );
}
