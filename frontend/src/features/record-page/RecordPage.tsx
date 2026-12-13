import { ChevronDown } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';

import { restoreRecords } from '@/api/trash';
import {
  CUSTOM_FIELDS_GROUP,
  type EntityField,
  fieldLabelText,
  isFieldVisible,
  useEntityFields,
} from '@/api/meta';
import { ENTITY_PATHS, type RecordEntity, useRecord, useRefreshRecord } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { EditableField } from '@/components/fields/EditableField';
import { OwnerCell } from '@/components/members/OwnerCell';
import { rowName } from '@/components/record-table/cells';
import { DeletedRecordBanner } from '@/components/records/DeletedRecordBanner';
import { MergedBanner } from '@/features/dedupe/MergedBanner';
import { useDeleteWithUndo } from '@/components/records/UndoToast';
import { Avatar } from '@/components/shell/Avatar';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { FilteredTimeline } from '@/components/timeline/TimelineFilters';
import '@/features/dedupe/register';
import '@/features/favorites/register';
import '@/features/gdpr/register';
import '@/features/mail/backfill/register';
import '@/features/mail/compose/register';
import '@/features/mail/timeline/register';
import '@/features/meetings/register';
import '@/features/notes/register';
import '@/components/quotes/register';
import { useSession } from '@/lib/session';
import { useToast } from '@/components/toast/Toast';
import { StageSuggestionBanner } from '@/features/meetings/StageSuggestionBanner';
import { ApiError } from '@/lib/api';
import { formatDate } from '@/lib/format';
import { readStorage, writeStorage } from '@/lib/storage';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';

import { PrivacySection } from '@/components/contacts/PrivacySection';
import { openQuickAdd } from '@/features/command-menu/createDialogs';
import { NextFollowUpSection } from '@/features/follow-ups/NextFollowUpSection';
import { UpcomingMeetings } from '@/features/meetings/UpcomingMeetings';
import { NewsletterSection } from '@/features/newsletter/NewsletterSection';
import { headerActionsFor, registerRecordTab, tabsFor } from './recordTabs';
import { ACTION_TABS, useRecordActionListener } from '@/features/record-page/recordActions';
import { RecordChip, RelatedList } from './RelatedList';
import { StageStepper } from './StageStepper';
import './record-page.css';
import '@/components/fields/fields.css';
import { useSaveField } from '@/components/fields/useSaveField';
import { TierSuggestionChip } from '@/features/attestro/TierSuggestionChip';

type Translate = (key: string, options?: Record<string, unknown>) => string;

// Historik is always the first tab (#22); other features register theirs (#40, #41, MAIL).
registerRecordTab({
  id: 'history',
  entityTypes: ['company', 'person', 'deal'],
  labelKey: 'recordPage.tab.history',
  order: 0,
  component: function History({ entity, record }) {
    const session = useSession();
    return (
      <FilteredTimeline
        entityType={entity}
        entityId={record.id}
        userId={session.data?.user.id ?? 'anon'}
      />
    );
  },
});

const LIST_LABELS = {
  company: 'nav.companies',
  person: 'nav.people',
  deal: 'nav.deals',
} as const;

/** Whether a phone shows the record's fields (#132): open unless the member closed them. */
export const FIELDS_OPEN_KEY = 'crm.recordPage.fieldsOpen';

/** Fields shown in the header or the meta line, not in the panel. */
const NOT_IN_PANEL = new Set(['name', 'full_name', 'created_at', 'updated_at']);

function badge(entity: RecordEntity, record: RecordRow, fields: EntityField[]): string | null {
  if (entity === 'deal') return (record.stage as { name?: string } | undefined)?.name ?? null;
  const field = fields.find(
    (f) => f.name === (entity === 'company' ? 'status' : 'outreach_status'),
  );
  const value = record[field?.name ?? ''];
  return field?.options?.find((o) => o.value === value)?.label ?? (value ? String(value) : null);
}

/**
 * One generic record page (#39) for companies, contacts and deals, driven by the
 * registry: a header with the status or stage, the fields panel grouped by registry group
 * and editable in place, related records, and tabs with Historik first.
 */
/** A sponsorship deal's amount is the sum of its contributions (#49): read-only then. */
function lockedByContributions(entity: RecordEntity, row: RecordRow, field: string): boolean {
  return (
    entity === 'deal' &&
    Number(row.contribution_count ?? 0) > 0 &&
    (field === 'amount_minor' || field === 'amount_interval')
  );
}

export function RecordPage({ entity }: { entity: RecordEntity }) {
  const { t } = useTranslation();
  const translate = t as unknown as Translate;
  const { id = '' } = useParams();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const toast = useToast();
  const canWrite = usePermission('records.write');
  const record = useRecord(entity, id);
  const meta = useEntityFields(entity);
  const refresh = useRefreshRecord(entity);
  // The Attestro tier suggestion's Använd (#48) is an ordinary field edit.
  const saveField = useSaveField(entity);
  const deleteWithUndo = useDeleteWithUndo(() => void refresh(id));
  const [restoring, setRestoring] = useState(false);
  const tabs = tabsFor(entity);
  const [tab, setTab] = useState(tabs[0]?.id ?? 'history');
  // "Ny anteckning" from ⌘K (#51) opens the notes tab; the tab takes the action.
  useRecordActionListener((action) => {
    const target = ACTION_TABS[action];
    if (tabs.some((x) => x.id === target)) setTab(target);
  });
  // On a phone (#132): one column, the fields panel ("Uppgifter") collapsible.
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const panelId = useId();
  const [fieldsOpen, setFieldsOpen] = useState(() => readStorage(FIELDS_OPEN_KEY) !== 'false');
  function toggleFields() {
    setFieldsOpen((open) => {
      writeStorage(FIELDS_OPEN_KEY, String(!open));
      return !open;
    });
  }
  const listUrl = orgPath(organization.slug, `/${ENTITY_PATHS[entity]}`);
  const name = record.data ? rowName(record.data) : '';
  useDocumentTitle(name || t(LIST_LABELS[entity]));

  if (record.isError) {
    return record.error instanceof ApiError && record.error.status === 404 ? (
      <NotFoundPage />
    ) : (
      <p role="alert">{t('errors.generic')}</p>
    );
  }
  if (!record.data || !meta.data) return <RouteSkeleton />;

  const row = record.data;
  const fields = meta.data.fields;
  const deleted = Boolean(row.deleted_at);
  const readOnly = deleted || !canWrite;
  const statusBadge = badge(entity, row, fields);
  const owner = row.owner as {
    id: string;
    name: string;
    active: boolean;
    read_only: boolean;
  } | null;
  const groups = new Map<string, EntityField[]>();
  for (const field of fields) {
    if (
      NOT_IN_PANEL.has(field.name) ||
      (field.computed && field.name !== 'tags' && field.name !== 'primary_email')
    ) {
      continue;
    }
    if (!field.group_key && field.name !== 'tags' && field.name !== 'primary_email') continue;
    const group = field.group_key ?? 'recordPage.fields';
    groups.set(group, [...(groups.get(group) ?? []), field]);
  }
  const shownTabs = tabs.filter((x) => x.isVisible?.(row) ?? true);
  const ActiveTab = shownTabs.find((x) => x.id === tab)?.component;

  async function restore() {
    setRestoring(true);
    try {
      await restoreRecords(organization.slug, entity, [row.id], false);
      await refresh(row.id);
    } finally {
      setRestoring(false);
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast({ message: t('recordPage.linkCopied') });
    } catch {
      // Clipboard denied: the address bar still has the link.
    }
  }

  async function remove() {
    await deleteWithUndo({ entityType: entity, labelKey: `entities.${entity}`, ids: [row.id] });
    void navigate(listUrl);
  }

  const companyLink = row.company as { id: string; name: string | null; deleted: boolean } | null;
  const contactLink = row.primary_contact as {
    id: string;
    name: string | null;
    deleted: boolean;
  } | null;

  return (
    <div className="record-page">
      {typeof row.redirect_to === 'string' && entity !== 'deal' ? (
        <MergedBanner entity={entity} survivorId={row.redirect_to} />
      ) : (
        deleted && <DeletedRecordBanner onRestore={() => void restore()} restoring={restoring} />
      )}
      {entity === 'deal' && !deleted && <StageSuggestionBanner dealId={row.id} />}
      <header className="record-page__header">
        <Link className="record-page__back" to={listUrl}>
          {t('recordPage.back', { list: t(LIST_LABELS[entity]) })}
        </Link>
        <div className="record-page__title-row">
          <Avatar name={name} variant={entity === 'person' ? 'user' : 'org'} />
          <h1 className="record-page__title">{name}</h1>
          {statusBadge && <span className="record-page__badge">{statusBadge}</span>}
          {owner && (
            <OwnerCell
              owner={{
                id: owner.id,
                name: owner.name,
                active: owner.active,
                readOnly: owner.read_only,
              }}
            />
          )}
          <div className="record-page__actions">
            {headerActionsFor(entity).map((action) => (
              <span key={action.id}>{action.render({ entity, record: row })}</span>
            ))}
            <button type="button" className="button" onClick={() => void copyLink()}>
              {t('recordPage.copyLink')}
            </button>
            {!deleted && (
              <Can permission="records.delete">
                <button
                  type="button"
                  className="button button--danger"
                  onClick={() => void remove()}
                >
                  {t('recordPage.delete')}
                </button>
              </Can>
            )}
          </div>
        </div>
        {entity === 'deal' && <StageStepper deal={row} readOnly={readOnly} />}
      </header>
      <div className="record-page__columns">
        {isMobile && (
          <button
            type="button"
            className="record-page__panel-toggle"
            aria-expanded={fieldsOpen}
            aria-controls={panelId}
            onClick={toggleFields}
          >
            <ChevronDown aria-hidden="true" size={18} className="record-page__chevron" />
            {t('recordPage.fields')}
          </button>
        )}
        <aside
          id={panelId}
          className="record-page__panel"
          aria-label={t('recordPage.fields')}
          hidden={isMobile && !fieldsOpen}
        >
          {[...groups.entries()]
            // Övriga fält (custom fields, #47) last.
            .sort(
              ([a], [b]) => Number(a === CUSTOM_FIELDS_GROUP) - Number(b === CUSTOM_FIELDS_GROUP),
            )
            .map(([group, groupFields]) => (
              <section key={group} className="record-page__group">
                <h2>{translate(group)}</h2>
                <dl>
                  {groupFields
                    .filter((field) => isFieldVisible(field, row))
                    .map((field) => {
                      const label = fieldLabelText(field, translate);
                      return (
                        <div key={field.name} className="record-page__field">
                          <dt>{label}</dt>
                          <dd>
                            <EditableField
                              entity={entity}
                              field={field}
                              row={row}
                              label={label}
                              readOnly={readOnly || lockedByContributions(entity, row, field.name)}
                            />
                            {field.hint && !readOnly && (
                              <TierSuggestionChip
                                field={field}
                                values={row}
                                onUse={(value) =>
                                  void saveField(
                                    row,
                                    [
                                      {
                                        field: field.name,
                                        expected: row[field.name] ?? null,
                                        value,
                                      },
                                    ],
                                    label,
                                  )
                                }
                              />
                            )}
                          </dd>
                        </div>
                      );
                    })}
                </dl>
              </section>
            ))}
          {entity === 'company' && (
            <>
              <RelatedList
                title={t('recordPage.related.people')}
                entity="person"
                field="company_id"
                record={row}
                newLabel={t('recordPage.related.newPerson')}
              />
              {!readOnly && (
                <button
                  type="button"
                  className="button button--link"
                  onClick={() => openQuickAdd({ id: row.id, name })}
                >
                  {t('quickAdd.fromSignature')}
                </button>
              )}
              <RelatedList
                title={t('recordPage.related.deals')}
                entity="deal"
                field="company_id"
                record={row}
                newLabel={t('recordPage.related.newDeal')}
                prefill={{ company: { id: row.id, name, deleted: false } }}
              />
            </>
          )}
          {(entity === 'person' || entity === 'deal') && (
            <NextFollowUpSection entity={entity} record={row} readOnly={readOnly} />
          )}
          {(entity === 'person' || entity === 'company' || entity === 'deal') && (
            <UpcomingMeetings entity={entity} recordId={row.id} />
          )}
          {entity === 'person' && (
            <>
              <PrivacySection record={row} readOnly={readOnly} />
              <NewsletterSection personId={row.id} readOnly={readOnly} />
              <section className="record-page__related">
                <h3>{t('recordPage.related.company')}</h3>
                <RecordChip entity="company" link={companyLink} />
              </section>
              <RelatedList
                title={t('recordPage.related.deals')}
                entity="deal"
                field="primary_contact_id"
                record={row}
                newLabel={t('recordPage.related.newDeal')}
                prefill={{
                  company: companyLink
                    ? {
                        id: companyLink.id,
                        name: companyLink.name ?? '',
                        deleted: companyLink.deleted,
                      }
                    : undefined,
                  contact: { id: row.id, name, deleted: false },
                }}
              />
            </>
          )}
          {entity === 'deal' && (
            <section className="record-page__related">
              <h3>{t('recordPage.related.company')}</h3>
              <RecordChip entity="company" link={companyLink} />
              <h3>{t('recordPage.related.contact')}</h3>
              <RecordChip entity="person" link={contactLink} />
            </section>
          )}
          <p className="record-page__muted record-page__meta">
            {row.created_by
              ? t('recordPage.created', {
                  date: formatDate(String(row.created_at)),
                  name: String(row.created_by),
                })
              : t('recordPage.createdNoName', { date: formatDate(String(row.created_at)) })}
            <br />
            {row.updated_by
              ? t('recordPage.updated', {
                  date: formatDate(String(row.updated_at)),
                  name: String(row.updated_by),
                })
              : t('recordPage.updatedNoName', { date: formatDate(String(row.updated_at)) })}
          </p>
        </aside>
        <section className="record-page__tabs">
          <div role="tablist" aria-label={t('recordPage.tabs')}>
            {shownTabs.map((x) => (
              <button
                key={x.id}
                type="button"
                role="tab"
                id={`tab-${x.id}`}
                aria-selected={tab === x.id}
                aria-controls={`panel-${x.id}`}
                className="record-page__tab"
                onClick={() => setTab(x.id)}
              >
                {translate(x.labelKey)}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {ActiveTab && <ActiveTab entity={entity} record={row} />}
          </div>
        </section>
      </div>
    </div>
  );
}
