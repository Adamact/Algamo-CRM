import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import type { Person } from '@/api/people';
import { recordUrl } from '@/api/patchRecord';
import { rowName } from '@/components/record-table/cells';
import { RecordTable } from '@/components/record-table/RecordTable';
import { openQuickAdd } from '@/features/command-menu/createDialogs';
import { openComposeDialog } from '@/features/mail/compose';
import { PersonDialog } from '@/features/people/PersonDialog';
import { ImportButton, ImportEmptyAction } from '@/features/import/ImportEntry';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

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
  const navigate = useNavigate();
  const { organization } = useOrg();

  return (
    <>
      <RecordTable
        entityType="person"
        title={t('nav.people')}
        countLabel={(count) => t('recordTable.count.person', { count })}
        defaultColumns={COLUMNS}
        emptyText={t('people.empty')}
        emptyAction={<ImportEmptyAction shape="contacts_with_company" offerImport={false} />}
        createButton={
          <>
            <ImportButton shape="contacts_with_company" />{' '}
            <Can permission="records.write">
              <button type="button" className="button" onClick={() => openQuickAdd()}>
                {t('quickAdd.openButton')}
              </button>{' '}
              <button
                type="button"
                className="button button--primary"
                onClick={() => setEditing('new')}
              >
                {t('people.new')}
              </button>
            </Can>
          </>
        }
        // A row opens the record page (#39).
        onOpen={(row) => void navigate(recordUrl(organization.slug, 'person', row.id))}
        rowHref={(row) => recordUrl(organization.slug, 'person', row.id)}
        // **Skriv e-post** (#75): the compose dialog for this contact.
        rowActions={(row) => (
          <Can permission="records.write">
            <button
              type="button"
              className="button button--link"
              aria-label={t('mail.compose.rowAction', { name: rowName(row) })}
              onClick={() => openComposeDialog({ contactId: row.id })}
            >
              {t('mail.compose.action')}
            </button>
          </Can>
        )}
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
