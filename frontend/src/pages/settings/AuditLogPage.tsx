import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { type AuditFilter, type AuditItem, exportAuditLog, fetchAuditLog } from '@/api/auditLog';
import { fetchMembers } from '@/api/members';
import { capitalize, entityLabel } from '@/components/records/entityLabels';
import { PageHeader } from '@/components/shell/PageHeader';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { actorName } from '@/components/timeline/TimelineItem';
import { ApiError } from '@/lib/api';
import { AUDIT_ACTIONS, auditActionLabel } from '@/lib/audit';
import { errorMessage } from '@/lib/errors';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { formatMetadata } from '@/pages/settings/audit/metadataFormatters';
import { intlLocale } from '@/i18n/locale';

import './audit/audit-log.css';

const RECORD_KEYS = {
  created: 'audit.viewer.record.created',
  updated: 'audit.viewer.record.updated',
  deleted: 'audit.viewer.record.deleted',
  restored: 'audit.viewer.record.restored',
  erased: 'audit.viewer.record.erased',
} as const;

const OUTCOME_KEYS = {
  success: 'audit.viewer.outcome.success',
  denied: 'audit.viewer.outcome.denied',
  error: 'audit.viewer.outcome.error',
} as const;

/** The filter lives in the URL, so it survives reloads, links and pagination. */
function filterFrom(search: URLSearchParams): AuditFilter {
  return {
    from: search.get('from') ?? '',
    to: search.get('to') ?? '',
    actor: search.get('actor') ?? '',
    actions: search.getAll('actions'),
    includeRequests: search.get('requests') === '1',
    includeRecordEvents: search.get('records') === '1',
  };
}

function searchFrom(filter: AuditFilter): URLSearchParams {
  const search = new URLSearchParams();
  if (filter.from) search.set('from', filter.from);
  if (filter.to) search.set('to', filter.to);
  if (filter.actor) search.set('actor', filter.actor);
  for (const action of filter.actions) search.append('actions', action);
  if (filter.includeRequests) search.set('requests', '1');
  if (filter.includeRecordEvents) search.set('records', '1');
  return search;
}

function entityName(labelKey: string | null, type: string): string {
  return labelKey ? entityLabel(labelKey, 'singular', type) : type;
}

/** "Ändringsanrop", "Bjöd in medlem", "Ändrade företag Exempel AB", … */
/** A plain translate function: the typed `t` recurses too deep for a key chosen at runtime. */
type Translate = (key: string, options?: Record<string, unknown>) => string;

function eventLabel(item: AuditItem, t: Translate): string {
  if (item.kind === 'record') {
    const key = RECORD_KEYS[item.action as keyof typeof RECORD_KEYS];
    const entity = item.target ? entityName(item.target.label_key, item.target.type) : '';
    const name = item.target?.name ?? '';
    // A plain signature: a union of keys is too deep for tsc against the full catalogue.
    const translate = t as unknown as (key: string, options: Record<string, string>) => string;
    return key ? translate(key, { entity, name }).trim() : item.action;
  }
  return auditActionLabel(item.action);
}

function RequestSummary({ item }: { item: AuditItem }) {
  const { t } = useTranslation();
  if (!item.request) return null;
  return (
    <span className="audit-log__request">
      <code>
        {item.request.method} {item.request.route}
      </code>{' '}
      <span className={`audit-log__outcome audit-log__outcome--${item.outcome}`}>
        {t(OUTCOME_KEYS[item.outcome])}
      </span>
    </span>
  );
}

function TargetCell({ item }: { item: AuditItem }) {
  const { t } = useTranslation();
  const target = item.target;
  if (!target) return null;
  const name = target.name ?? capitalize(entityName(target.label_key, target.type));
  if (target.state === 'exists' && target.href) return <Link to={target.href}>{name}</Link>;
  if (target.state === 'deleted') return <>{t('audit.viewer.inTrash', { name })}</>;
  return <>{name}</>;
}

function DetailsCell({ item }: { item: AuditItem }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const lines =
    item.kind === 'record'
      ? (item.fields ?? []).length > 0
        ? [
            {
              label: t('audit.viewer.details.fields'),
              value: (item.fields ?? [])
                .map((f) => (f.label_key ? String(t(`${f.label_key}.label` as never)) : f.field))
                .join(', '),
            },
          ]
        : []
      : formatMetadata(item.action, item.metadata);
  if (lines.length === 0) return null;
  return (
    <>
      <button
        type="button"
        className="audit-log__toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {open ? t('audit.viewer.hideDetails') : t('audit.viewer.showDetails')}
      </button>
      {open && (
        <dl className="audit-log__details">
          {lines.map((entry) => (
            <div key={entry.label}>
              <dt>{entry.label}</dt>
              <dd>{entry.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </>
  );
}

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/** Granskningslogg: the organization's audit log, read-only, for owners and admins (#27). */
export function AuditLogPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canRead = usePermission('audit.read');
  const [search, setSearch] = useSearchParams();
  const filter = useMemo(() => filterFrom(search), [search]);
  const [exporting, setExporting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const log = useInfiniteQuery({
    queryKey: ['org', organization.slug, 'audit-log', filter],
    queryFn: ({ pageParam }) => fetchAuditLog(organization.slug, filter, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    enabled: canRead,
  });
  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'all'],
    queryFn: () => fetchMembers(organization.slug, 'all'),
    enabled: canRead,
  });

  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        timeZone: organization.time_zone,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hourCycle: 'h23',
      }),
    [organization.time_zone],
  );

  if (!canRead) return <NotFoundPage />;

  const items = log.data?.pages.flatMap((page) => page.items) ?? [];

  function update(patch: Partial<AuditFilter>) {
    setNotice(null);
    setSearch(searchFrom({ ...filter, ...patch }), { replace: true });
  }

  function toggleAction(action: string) {
    const actions = filter.actions.includes(action)
      ? filter.actions.filter((value) => value !== action)
      : [...filter.actions, action];
    update({ actions });
  }

  async function runExport() {
    setExporting(true);
    setNotice(null);
    try {
      const result = await exportAuditLog(organization.slug, filter);
      download(result.blob, result.filename);
      setNotice(
        result.truncated
          ? t('audit.viewer.exportTruncated', { count: result.rows })
          : t('audit.viewer.exported', { count: result.rows }),
      );
    } catch (error) {
      setNotice(error instanceof ApiError ? errorMessage(error) : t('errors.generic'));
    } finally {
      setExporting(false);
    }
  }

  return (
    <>
      <PageHeader
        title={t('audit.viewer.title')}
        actions={
          <button
            type="button"
            className="button"
            onClick={() => void runExport()}
            disabled={exporting}
          >
            {t('audit.viewer.export')}
          </button>
        }
      />
      <p className="audit-log__readonly">{t('audit.viewer.readOnly')}</p>

      <div className="audit-log__filters">
        <label>
          {t('audit.viewer.filters.from')}
          <input
            type="date"
            value={filter.from}
            max={filter.to || undefined}
            onChange={(event) => update({ from: event.target.value })}
          />
        </label>
        <label>
          {t('audit.viewer.filters.to')}
          <input
            type="date"
            value={filter.to}
            min={filter.from || undefined}
            onChange={(event) => update({ to: event.target.value })}
          />
        </label>
        <label>
          {t('audit.viewer.filters.actor')}
          <select value={filter.actor} onChange={(event) => update({ actor: event.target.value })}>
            <option value="">{t('audit.viewer.filters.anyone')}</option>
            {(members.data?.members ?? []).map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.name}
              </option>
            ))}
          </select>
        </label>
        <details className="audit-log__actions">
          <summary>
            {filter.actions.length > 0
              ? t('audit.viewer.filters.actionsSelected', { count: filter.actions.length })
              : t('audit.viewer.filters.actions')}
          </summary>
          <fieldset>
            <legend className="visually-hidden">{t('audit.viewer.filters.actions')}</legend>
            {AUDIT_ACTIONS.filter((action) => action !== 'http.request').map((action) => (
              <label key={action}>
                <input
                  type="checkbox"
                  checked={filter.actions.includes(action)}
                  onChange={() => toggleAction(action)}
                />
                {auditActionLabel(action)}
              </label>
            ))}
          </fieldset>
        </details>
        <label className="audit-log__switch">
          <input
            type="checkbox"
            checked={filter.includeRequests}
            onChange={(event) => update({ includeRequests: event.target.checked })}
          />
          {t('audit.viewer.filters.includeRequests')}
        </label>
        <label className="audit-log__switch">
          <input
            type="checkbox"
            checked={filter.includeRecordEvents}
            onChange={(event) => update({ includeRecordEvents: event.target.checked })}
          />
          {t('audit.viewer.filters.includeRecordEvents')}
        </label>
      </div>

      {notice && (
        <p className="audit-log__notice" role="status">
          {notice}
        </p>
      )}

      {log.isPending ? (
        <RouteSkeleton />
      ) : log.isError ? (
        <p role="alert">
          {log.error instanceof ApiError ? errorMessage(log.error) : t('errors.generic')}
        </p>
      ) : items.length === 0 ? (
        <p className="audit-log__empty">{t('audit.viewer.empty')}</p>
      ) : (
        <table className="audit-log__table">
          <thead>
            <tr>
              <th scope="col">{t('audit.viewer.columns.time')}</th>
              <th scope="col">{t('audit.viewer.columns.actor')}</th>
              <th scope="col">{t('audit.viewer.columns.event')}</th>
              <th scope="col">{t('audit.viewer.columns.target')}</th>
              <th scope="col">{t('audit.viewer.columns.details')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={`${item.kind}-${item.id}`}>
                <td>
                  <time dateTime={item.occurred_at}>
                    {formatter.format(new Date(item.occurred_at))}
                  </time>
                </td>
                <td>{actorName(item.actor)}</td>
                <td>
                  {eventLabel(item, t as unknown as Translate)}
                  <RequestSummary item={item} />
                </td>
                <td>
                  <TargetCell item={item} />
                </td>
                <td>
                  <DetailsCell item={item} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {log.hasNextPage && (
        <button
          type="button"
          className="button audit-log__more"
          onClick={() => void log.fetchNextPage()}
          disabled={log.isFetchingNextPage}
        >
          {t('audit.viewer.loadMore')}
        </button>
      )}
    </>
  );
}
