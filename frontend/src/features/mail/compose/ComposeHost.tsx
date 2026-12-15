import { useEffect, useId, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';

import { useRecord } from '@/api/patchRecord';
import { useRecords } from '@/api/records';
import { type SearchRecord, searchRecords } from '@/api/search';
import { rowName } from '@/components/record-table/cells';
import { PersonDialog } from '@/features/people/PersonDialog';
import { useOrg } from '@/org/useOrg';

import { ComposeDialog } from './ComposeDialog';
import { closeComposeDialog, type ComposeRequest, getRequest, subscribe } from './store';

import '@/components/records/records.css';
import './compose.css';

/** Mounted once in the app shell: shows the dialog `openComposeDialog` asked for. */
export function ComposeDialogHost() {
  const request = useSyncExternalStore(subscribe, getRequest, getRequest);
  if (!request) return null;
  // A new request is a new dialog, with nothing left over from the previous one.
  return <ComposeFlow key={request.key} request={request} />;
}

function ComposeFlow({ request }: { request: ComposeRequest }) {
  const [contactId, setContactId] = useState(request.contactId ?? null);
  if (!contactId) {
    return (
      <ContactPicker
        companyId={request.companyId ?? null}
        onPick={setContactId}
        onClose={closeComposeDialog}
      />
    );
  }
  return (
    <ComposeDialog
      contactId={contactId}
      dealId={request.dealId}
      templateId={request.templateId}
      onClose={closeComposeDialog}
    />
  );
}

interface ContactPickerProps {
  /** Only this company's contacts (the Företag page); otherwise a search. */
  companyId: string | null;
  onPick: (contactId: string) => void;
  onClose: () => void;
}

/**
 * **Välj kontaktperson**: outreach is one contact at a time (R9). A company's only contact
 * is chosen without asking. **Ny kontaktperson** adds the one to write to (at the company,
 * when there is one) and goes on to the email.
 */
function ContactPicker({ companyId, onPick, onClose }: ContactPickerProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    // "Ny kontaktperson" is a dialog of its own, with its own Esc.
    if (adding) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [adding, onClose]);

  if (adding) {
    return companyId ? (
      <NewCompanyContact companyId={companyId} onPick={onPick} onClose={() => setAdding(false)} />
    ) : (
      <PersonDialog
        composeOnly
        onCompose={(person) => onPick(person.id)}
        onClose={() => setAdding(false)}
      />
    );
  }

  return (
    <div className="dialog-backdrop">
      <div className="dialog compose" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId} className="compose__title">
          {t('mail.compose.pickContact')}
        </h2>
        {companyId ? (
          <CompanyContacts companyId={companyId} onPick={onPick} />
        ) : (
          <ContactSearch onPick={onPick} />
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('mail.compose.cancel')}
          </button>
          <button type="button" className="button" onClick={() => setAdding(true)}>
            {t('people.new')}
          </button>
        </div>
      </div>
    </div>
  );
}

/** "Ny kontaktperson" at the company the email was started from. */
function NewCompanyContact({
  companyId,
  onPick,
  onClose,
}: {
  companyId: string;
  onPick: (contactId: string) => void;
  onClose: () => void;
}) {
  // The company page already holds it; elsewhere (a deal) it is fetched once.
  const company = useRecord('company', companyId);
  if (company.isPending) return null;
  return (
    <PersonDialog
      prefill={
        company.data
          ? { company: { id: companyId, name: rowName(company.data), deleted: false } }
          : undefined
      }
      composeOnly
      onCompose={(person) => onPick(person.id)}
      onClose={onClose}
    />
  );
}

function CompanyContacts({
  companyId,
  onPick,
}: {
  companyId: string;
  onPick: (contactId: string) => void;
}) {
  const { t } = useTranslation();
  const contacts = useRecords('person', {
    search: '',
    filters: [{ field: 'company_id', op: 'is', value: companyId }],
    sorts: [],
  });
  const rows = contacts.data?.pages.flatMap((page) => page.rows) ?? [];
  // Decided on fresh rows: a colleague may just have added a second contact.
  const settled = !contacts.isFetching && !contacts.hasNextPage;
  const only = settled && rows.length === 1 ? rows[0]?.id : undefined;
  useEffect(() => {
    // Nothing to choose between.
    if (only) onPick(only);
  }, [only, onPick]);
  if (contacts.isPending || only || (rows.length === 1 && contacts.isFetching)) {
    return <p role="status">{t('mail.compose.loading')}</p>;
  }
  if (rows.length === 0) return <p>{t('mail.compose.noContacts')}</p>;
  return (
    <ul className="compose__contacts">
      {rows.map((row) => (
        <li key={row.id}>
          <button type="button" className="button button--link" onClick={() => onPick(row.id)}>
            {rowName(row)}
          </button>
        </li>
      ))}
    </ul>
  );
}

function ContactSearch({ onPick }: { onPick: (contactId: string) => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const inputId = useId();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchRecord[] | null>(null);

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      searchRecords(organization.slug, q, controller.signal)
        .then((data) => setResults(data.groups.person))
        .catch(() => {
          if (!controller.signal.aborted) setResults([]);
        });
    }, 200);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, organization.slug]);

  const shown = query.trim().length < 2 ? null : results;
  return (
    <>
      <label className="compose__label" htmlFor={inputId}>
        {t('mail.compose.searchContact')}
      </label>
      <input
        id={inputId}
        type="search"
        autoFocus
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      {shown !== null && shown.length === 0 && <p role="status">{t('mail.compose.noResults')}</p>}
      {shown !== null && shown.length > 0 && (
        <ul className="compose__contacts">
          {shown.map((record) => (
            <li key={record.id}>
              <button
                type="button"
                className="button button--link"
                onClick={() => onPick(record.id)}
              >
                {record.name}
                {record.entity_type === 'person' && record.company && (
                  <span className="compose__muted"> · {record.company}</span>
                )}
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
