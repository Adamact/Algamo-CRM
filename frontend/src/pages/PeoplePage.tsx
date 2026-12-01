import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useEntityFields } from '@/api/meta';
import { PAGE_SIZE, type Person, usePeople } from '@/api/people';
import { OwnerCell } from '@/components/members/OwnerCell';
import { PageHeader } from '@/components/shell/PageHeader';
import { PersonDialog } from '@/features/people/PersonDialog';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';
import '@/features/people/people.css';

/** Kontaktpersoner (#36): a plain list with search until the record table (#38). */
export function PeoplePage() {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Person | 'new' | null>(null);
  const people = usePeople(query, offset);
  const meta = useEntityFields('person');
  const statusLabel = (value: string) =>
    meta.data?.fields
      .find((field) => field.name === 'outreach_status')
      ?.options?.find((option) => option.value === value)?.label ?? value;

  const page = people.data;
  const from = page && page.total > 0 ? offset + 1 : 0;
  const to = page ? offset + page.people.length : 0;

  return (
    <div className="companies">
      <PageHeader
        title={t('nav.people')}
        actions={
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
      />
      <div className="companies__toolbar">
        <input
          type="search"
          aria-label={t('people.search')}
          placeholder={t('people.search')}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setOffset(0);
          }}
        />
        {page && (
          <span className="companies__count">
            {t('companies.range', { from, to, total: page.total })}
          </span>
        )}
      </div>
      {people.isPending ? (
        <p>{t('common.loading')}</p>
      ) : people.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : page && page.people.length === 0 ? (
        <p className="companies__empty">{query ? t('people.noMatch') : t('people.empty')}</p>
      ) : (
        <table className="companies__table">
          <thead>
            <tr>
              <th scope="col">{t('people.name')}</th>
              <th scope="col">{t('fields.person.job_title.label')}</th>
              <th scope="col">{t('fields.person.company.label')}</th>
              <th scope="col">{t('fields.person_email.email.label')}</th>
              <th scope="col">{t('fields.person.outreach_status.label')}</th>
              <th scope="col">{t('fields.person.owner.label')}</th>
            </tr>
          </thead>
          <tbody>
            {page?.people.map((person) => (
              <tr key={person.id}>
                <td>
                  <button
                    type="button"
                    className="companies__open"
                    onClick={() => setEditing(person)}
                  >
                    {person.display_name}
                  </button>
                </td>
                <td>{person.job_title}</td>
                <td>
                  {person.company &&
                    (person.company.deleted
                      ? t('records.deletedName', { name: person.company.name })
                      : person.company.name)}
                </td>
                <td>{person.emails.find((e) => e.is_primary)?.email}</td>
                <td>{statusLabel(person.outreach_status)}</td>
                <td>
                  <OwnerCell
                    owner={
                      person.owner && {
                        id: person.owner.id,
                        name: person.owner.name,
                        active: person.owner.active,
                        readOnly: person.owner.read_only,
                      }
                    }
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {page && page.total > PAGE_SIZE && (
        <div className="companies__pager">
          <button
            type="button"
            className="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            {t('companies.previous')}
          </button>
          <button
            type="button"
            className="button"
            disabled={to >= page.total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            {t('companies.next')}
          </button>
        </div>
      )}
      {editing && (
        <PersonDialog
          person={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
