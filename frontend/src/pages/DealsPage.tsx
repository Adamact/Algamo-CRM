import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { type Deal, usePipelines } from '@/api/deals';
import { recordUrl } from '@/api/patchRecord';
import { RecordTable } from '@/components/record-table/RecordTable';
import { DealDialog } from '@/features/deals/DealDialog';
import { KanbanBoard } from '@/features/kanban/KanbanBoard';
import { ImportButton } from '@/features/import/ImportEntry';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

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

/**
 * Affärer (#37, #38): the record table or the kanban per pipeline (#45, `?layout=kanban`);
 * a row or a card opens the deal.
 */
export function DealsPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('nav.deals'));
  const pipelines = usePipelines();
  const [editing, setEditing] = useState<Deal | 'new' | null>(null);
  const navigate = useNavigate();
  const { organization } = useOrg();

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
          <>
            <ImportButton shape="deals_with_company_contact" />
            <Can permission="records.write">
              <button
                type="button"
                className="button button--primary"
                onClick={() => setEditing('new')}
              >
                {t('deals.new')}
              </button>
            </Can>
          </>
        }
        // A row opens the record page (#39).
        onOpen={(row) => void navigate(recordUrl(organization.slug, 'deal', row.id))}
        rowHref={(row) => recordUrl(organization.slug, 'deal', row.id)}
        board={(props) => <KanbanBoard {...props} />}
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
