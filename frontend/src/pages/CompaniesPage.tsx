import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import type { Company } from '@/api/companies';
import { recordUrl } from '@/api/patchRecord';
import { RecordTable } from '@/components/record-table/RecordTable';
import { CompanyDialog } from '@/features/companies/CompanyDialog';
import { ImportButton, ImportEmptyAction } from '@/features/import/ImportEntry';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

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
  const navigate = useNavigate();
  const { organization } = useOrg();

  return (
    <>
      <RecordTable
        entityType="company"
        title={t('nav.companies')}
        countLabel={(count) => t('recordTable.count.company', { count })}
        defaultColumns={COLUMNS}
        emptyText={t('companies.empty')}
        emptyAction={<ImportEmptyAction shape="companies" offerImport />}
        createButton={
          <>
            <ImportButton shape="companies" />
            <Can permission="records.write">
              <button
                type="button"
                className="button button--primary"
                onClick={() => setEditing('new')}
              >
                {t('companies.new')}
              </button>
            </Can>
          </>
        }
        // A row opens the record page (#39).
        onOpen={(row) => void navigate(recordUrl(organization.slug, 'company', row.id))}
        rowHref={(row) => recordUrl(organization.slug, 'company', row.id)}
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
