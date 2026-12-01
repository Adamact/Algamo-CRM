import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Company, PAGE_SIZE, useCompanies } from '@/api/companies';
import { useEntityFields } from '@/api/meta';
import { OwnerCell } from '@/components/members/OwnerCell';
import { PageHeader } from '@/components/shell/PageHeader';
import { CompanyDialog } from '@/features/companies/CompanyDialog';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';

/** Företag (#34): a plain list with search until the record table (#38) takes over. */
export function CompaniesPage() {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Company | 'new' | null>(null);
  const companies = useCompanies(query, offset);
  const meta = useEntityFields('company');
  const statusLabel = (value: string) =>
    meta.data?.fields
      .find((field) => field.name === 'status')
      ?.options?.find((option) => option.value === value)?.label ?? value;

  const page = companies.data;
  const from = page && page.total > 0 ? offset + 1 : 0;
  const to = page ? offset + page.companies.length : 0;

  return (
    <div className="companies">
      <PageHeader
        title={t('nav.companies')}
        actions={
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
      />
      <div className="companies__toolbar">
        <input
          type="search"
          aria-label={t('companies.search')}
          placeholder={t('companies.search')}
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
      {companies.isPending ? (
        <p>{t('common.loading')}</p>
      ) : companies.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : page && page.companies.length === 0 ? (
        <p className="companies__empty">{query ? t('companies.noMatch') : t('companies.empty')}</p>
      ) : (
        <table className="companies__table">
          <thead>
            <tr>
              <th scope="col">{t('fields.company.name.label')}</th>
              <th scope="col">{t('fields.company.org_number.label')}</th>
              <th scope="col">{t('fields.company.status.label')}</th>
              <th scope="col">{t('fields.company.city.label')}</th>
              <th scope="col">{t('fields.company.owner.label')}</th>
            </tr>
          </thead>
          <tbody>
            {page?.companies.map((company) => (
              <tr key={company.id}>
                <td>
                  <button
                    type="button"
                    className="companies__open"
                    onClick={() => setEditing(company)}
                  >
                    {company.name}
                  </button>
                  {company.tags.length > 0 && (
                    <span className="companies__tags">
                      {company.tags.map((tag) => (
                        <span key={tag.id} className="tag-picker__chip">
                          {tag.name}
                        </span>
                      ))}
                    </span>
                  )}
                </td>
                <td>{company.org_number_formatted}</td>
                <td>{statusLabel(company.status)}</td>
                <td>{company.city}</td>
                <td>
                  <OwnerCell
                    owner={
                      company.owner && {
                        id: company.owner.id,
                        name: company.owner.name,
                        active: company.owner.active,
                        readOnly: company.owner.read_only,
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
        <CompanyDialog
          company={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
