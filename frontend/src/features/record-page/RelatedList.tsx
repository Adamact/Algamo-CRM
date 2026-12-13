import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { recordUrl, type RecordEntity } from '@/api/patchRecord';
import { type RecordRow, useRecords } from '@/api/records';
import { rowName } from '@/components/record-table/cells';
import { DealDialog } from '@/features/deals/DealDialog';
import { PersonDialog } from '@/features/people/PersonDialog';
import i18n from '@/i18n';
import { formatAmount } from '@/lib/money';
import type { AmountInterval } from '@/lib/money';
import { systemLabel } from '@/lib/systemValues';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

interface LinkedRecord {
  id: string;
  name: string | null;
  deleted: boolean;
}

/** A linked record as a chip; a deleted one says "(borttaget)". */
export function RecordChip({ entity, link }: { entity: RecordEntity; link: LinkedRecord | null }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  if (!link) return <span className="field-value--empty">–</span>;
  const name = link.deleted ? t('records.deletedName', { name: link.name ?? '' }) : link.name;
  return (
    <Link
      className="tag-picker__chip record-page__chip"
      to={recordUrl(organization.slug, entity, link.id)}
    >
      {name}
    </Link>
  );
}

function deal(row: RecordRow): string {
  const named = row.stage as { name?: string; system_key?: string | null } | undefined;
  const stage = systemLabel(i18n.t, named?.system_key, named?.name ?? '');
  const amount =
    typeof row.amount_minor === 'number'
      ? ` · ${formatAmount(row.amount_minor, String(row.currency ?? 'SEK'), row.amount_interval as AmountInterval)}`
      : '';
  return `${stage}${amount}`;
}

/**
 * Related records loaded through the record list (#38) with a relation filter: a company's
 * contacts and deals, a contact's deals. Deleted ones are not listed.
 */
export function RelatedList({
  title,
  entity,
  field,
  record,
  newLabel,
  prefill,
}: {
  title: string;
  entity: 'person' | 'deal';
  field: 'company_id' | 'primary_contact_id';
  record: RecordRow;
  newLabel?: string;
  prefill?: Parameters<typeof DealDialog>[0]['prefill'];
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [creating, setCreating] = useState(false);
  const related = useRecords(entity, {
    search: '',
    filters: [{ field, op: 'is', value: record.id }],
    sorts: [],
  });
  const rows = related.data?.pages.flatMap((page) => page.rows) ?? [];
  const total = related.data?.pages[0]?.total_count ?? 0;

  return (
    <section className="record-page__related" aria-label={title}>
      <header>
        <h3>
          {title} <span className="record-page__muted">({total})</span>
        </h3>
        {newLabel && !record.deleted_at && (
          <Can permission="records.write">
            <button type="button" className="button button--link" onClick={() => setCreating(true)}>
              {newLabel}
            </button>
          </Can>
        )}
      </header>
      {rows.length === 0 ? (
        <p className="record-page__muted">{t('recordPage.related.none')}</p>
      ) : (
        <ul>
          {rows.map((row) => (
            <li key={row.id}>
              <Link to={recordUrl(organization.slug, entity, row.id)}>{rowName(row)}</Link>
              <span className="record-page__muted">
                {' '}
                {entity === 'deal' ? deal(row) : String(row.job_title ?? '')}
              </span>
            </li>
          ))}
        </ul>
      )}
      {creating &&
        (entity === 'person' ? (
          <PersonDialog
            prefill={{ company: { id: record.id, name: rowName(record), deleted: false } }}
            onClose={() => setCreating(false)}
          />
        ) : (
          <DealDialog prefill={prefill} onClose={() => setCreating(false)} />
        ))}
    </section>
  );
}
