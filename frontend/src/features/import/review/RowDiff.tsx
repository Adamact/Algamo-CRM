import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { fetchRowDiff, type RowDiffChange, type StagedRow } from '@/api/imports';

interface RowDiffProps {
  slug: string;
  batchId: string;
  row: StagedRow;
  /** The column label of a staged field. */
  fieldLabel: (field: string) => string;
}

export function rowDiffKey(slug: string, batchId: string, rowId: string, updatedAt: string) {
  return ['org', slug, 'import-rows', batchId, rowId, 'diff', updatedAt] as const;
}

function valueText(value: unknown, empty: string): string {
  if (value === null || value === undefined || value === '') return empty;
  if (Array.isArray(value)) return value.length ? value.map(String).join(', ') : empty;
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/**
 * An update row's changes (#59): field, the record's value now and after the import, as
 * the batch's update policy decides. Unchanged fields are left out by the server.
 */
export function RowDiff({ slug, batchId, row, fieldLabel }: RowDiffProps) {
  const { t } = useTranslation();
  const diff = useQuery({
    queryKey: rowDiffKey(slug, batchId, row.id, row.updated_at),
    queryFn: () => fetchRowDiff(slug, batchId, row.id),
  });
  const empty = t('imports.review.action.empty');

  function label(change: RowDiffChange): string {
    if (change.field === 'emails') return t('imports.review.action.emails');
    if (change.field === 'import_note') return t('imports.review.action.importNote');
    return fieldLabel(change.field);
  }

  if (diff.isPending) {
    return (
      <p className="import-diff__state" role="status">
        {t('imports.review.action.diffLoading')}
      </p>
    );
  }
  if (diff.isError) return <p role="alert">{t('imports.review.action.diffFailed')}</p>;
  if (diff.data.changes.length === 0) {
    return <p className="import-diff__state">{t('imports.review.action.diffNone')}</p>;
  }
  return (
    <table className="import-diff">
      <caption className="visually-hidden">
        {t('imports.review.action.diffCaption', { name: row.match_record?.name ?? '' })}
      </caption>
      <thead>
        <tr>
          <th scope="col">{t('imports.review.action.diffField')}</th>
          <th scope="col">{t('imports.review.action.diffCurrent')}</th>
          <th scope="col">{t('imports.review.action.diffNew')}</th>
        </tr>
      </thead>
      <tbody>
        {diff.data.changes.map((change) => (
          <tr key={change.field}>
            <th scope="row">{label(change)}</th>
            <td className="import-diff__current">{valueText(change.current, empty)}</td>
            <td className="import-diff__new">{valueText(change.new, empty)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
