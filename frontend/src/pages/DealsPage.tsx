import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Deal, usePipelines } from '@/api/deals';
import { RecordTable } from '@/components/record-table/RecordTable';
import { DealDialog } from '@/features/deals/DealDialog';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';

const COLUMNS = [
  'name',
  'company_id',
  'pipeline_id',
  'stage_id',
  'amount_minor',
  'expected_close_date',
  'probability',
  'owner_user_id',
];

/** Affärer (#37, #38): the record table (the kanban is #45); a row opens the deal. */
export function DealsPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('nav.deals'));
  const pipelines = usePipelines();
  const [editing, setEditing] = useState<Deal | 'new' | null>(null);

  return (
    <>
      <RecordTable
        entityType="deal"
        title={t('nav.deals')}
        countLabel={(count) => t('recordTable.count.deal', { count })}
        defaultColumns={COLUMNS}
        // Pipeline only when there is more than one.
        hiddenColumns={(pipelines.data?.length ?? 0) > 1 ? [] : ['pipeline_id']}
        emptyText={t('deals.empty')}
        createButton={
          <Can permission="records.write">
            <button
              type="button"
              className="button button--primary"
              onClick={() => setEditing('new')}
            >
              {t('deals.new')}
            </button>
          </Can>
        }
        onOpen={(row) => setEditing(row as unknown as Deal)}
      />
      {editing && (
        <DealDialog
          deal={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </>
  );
}
