import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Deal, PAGE_SIZE, useDeals } from '@/api/deals';
import { OwnerCell } from '@/components/members/OwnerCell';
import { PageHeader } from '@/components/shell/PageHeader';
import { DealDialog } from '@/features/deals/DealDialog';
import { formatAmount } from '@/lib/money';
import { Can } from '@/org/Can';

import '@/features/companies/companies.css';

/** Affärer (#37): a plain list until the table (#38) and the kanban (#45). */
export function DealsPage() {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Deal | 'new' | null>(null);
  const deals = useDeals(query, offset);
  const page = deals.data;
  const from = page && page.total > 0 ? offset + 1 : 0;
  const to = page ? offset + page.deals.length : 0;

  return (
    <div className="companies">
      <PageHeader
        title={t('nav.deals')}
        actions={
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
      />
      <div className="companies__toolbar">
        <input
          type="search"
          aria-label={t('deals.search')}
          placeholder={t('deals.search')}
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
      {deals.isPending ? (
        <p>{t('common.loading')}</p>
      ) : deals.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : page && page.deals.length === 0 ? (
        <p className="companies__empty">{query ? t('deals.noMatch') : t('deals.empty')}</p>
      ) : (
        <table className="companies__table">
          <thead>
            <tr>
              <th scope="col">{t('fields.deal.name.label')}</th>
              <th scope="col">{t('fields.deal.stage.label')}</th>
              <th scope="col">{t('fields.deal.amount.label')}</th>
              <th scope="col">{t('fields.deal.company.label')}</th>
              <th scope="col">{t('fields.deal.expected_close_date.label')}</th>
              <th scope="col">{t('fields.deal.owner.label')}</th>
            </tr>
          </thead>
          <tbody>
            {page?.deals.map((deal) => (
              <tr key={deal.id}>
                <td>
                  <button
                    type="button"
                    className="companies__open"
                    onClick={() => setEditing(deal)}
                  >
                    {deal.name}
                  </button>
                </td>
                <td>{deal.stage.name}</td>
                <td>
                  {deal.amount_minor !== null &&
                    formatAmount(deal.amount_minor, deal.currency, deal.amount_interval)}
                </td>
                <td>
                  {deal.company &&
                    (deal.company.deleted
                      ? t('records.deletedName', { name: deal.company.name })
                      : deal.company.name)}
                </td>
                <td>{deal.expected_close_date}</td>
                <td>
                  <OwnerCell
                    owner={
                      deal.owner && {
                        id: deal.owner.id,
                        name: deal.owner.name,
                        active: deal.owner.active,
                        readOnly: deal.owner.read_only,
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
        <DealDialog
          deal={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
