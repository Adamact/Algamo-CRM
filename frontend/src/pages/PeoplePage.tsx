import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Person } from '@/api/people';
import { RecordTable } from '@/components/record-table/RecordTable';
import { PersonDialog } from '@/features/people/PersonDialog';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';
import '@/features/people/people.css';

const COLUMNS = [
  'full_name',
  'company_id',
  'job_title',
  'primary_email',
  'phone',
  'outreach_status',
  'owner_user_id',
  'last_contacted_at',
];

/** Kontaktpersoner (#36, #38): the record table; a row opens the person. */
export function PeoplePage() {
  const { t } = useTranslation();
  useDocumentTitle(t('nav.people'));
  const [editing, setEditing] = useState<Person | 'new' | null>(null);

  return (
    <>
      <RecordTable
        entityType="person"
        title={t('nav.people')}
        countLabel={(count) => t('recordTable.count.person', { count })}
        defaultColumns={COLUMNS}
        emptyText={t('people.empty')}
        createButton={
          <Can permission="records.write">
            <button
              type="button"
              className="button button--primary"
              onClick={() => setEditing('new')}
            >
              {t('people.new')}
            </button>
          </Can>
        }
        onOpen={(row) => setEditing(row as unknown as Person)}
      />
      {editing && (
        <PersonDialog
          person={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </>
  );
}
