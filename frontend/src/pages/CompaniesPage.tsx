import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Company } from '@/api/companies';
import { RecordTable } from '@/components/record-table/RecordTable';
import { CompanyDialog } from '@/features/companies/CompanyDialog';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';

const COLUMNS = [
  'name',
  'status',
  'domain',
  'industry',
  'owner_user_id',
  'city',
  'lead_source',
  'tags',
  'created_at',
  'updated_at',
];

/** Företag (#34, #38): the record table; a row opens the company (#39: its page). */
export function CompaniesPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('nav.companies'));
  const [editing, setEditing] = useState<Company | 'new' | null>(null);

  return (
    <>
      <RecordTable
        entityType="company"
        title={t('nav.companies')}
        countLabel={(count) => t('recordTable.count.company', { count })}
        defaultColumns={COLUMNS}
        emptyText={t('companies.empty')}
        createButton={
          <Can permission="records.write">
            <button
              type="button"
              className="button button--primary"
              onClick={() => setEditing('new')}
            >
              {t('companies.new')}
            </button>
          </Can>
        }
        onOpen={(row) => setEditing(row as unknown as Company)}
      />
      {editing && (
        <CompanyDialog
          company={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </>
  );
}
