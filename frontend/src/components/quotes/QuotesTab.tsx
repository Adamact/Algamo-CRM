import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { DealLink } from '@/api/deals';
import { type Quote, useParentQuotes } from '@/api/quotes';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import type { AmountInterval } from '@/lib/money';
import { usePermission } from '@/org/usePermission';

import { QuotePanel, type QuoteDealContext } from './QuotePanel';
import {
  QuoteOwner,
  QuoteStatusBadge,
  TierName,
  quoteAmount,
  quoteValidUntil,
} from './quoteDisplay';
import '@/components/record-table/record-table.css';
import './quotes.css';

/** What "Ny offert" needs from the deal record (`GET /deals/{id}`). */
function dealContext(record: RecordTabProps['record']): QuoteDealContext {
  const company = record.company as { id: string } | null | undefined;
  return {
    id: record.id,
    name: String(record.name ?? ''),
    companyId: company?.id ?? (record.company_id as string | null | undefined) ?? null,
    contact: (record.primary_contact as DealLink | null | undefined) ?? null,
    amountMinor: (record.amount_minor as number | null | undefined) ?? null,
    currency: String(record.currency ?? 'SEK').trim(),
    interval: (record.amount_interval as AmountInterval | undefined) ?? 'one_time',
    sponsorship: record.pipeline_kind === 'sponsorship',
    sponsorshipPackage:
      (record.sponsorship_package as QuoteDealContext['sponsorshipPackage'] | undefined) ?? null,
  };
}

/**
 * The "Offerter" tab (#120): on a deal its quotes, newest first, with "Ny offert"; on a
 * company the quotes of all its deals (read and open). A row opens the quote's panel.
 */
export function QuotesTab({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const parent = entity === 'deal' ? 'deal' : 'company';
  const quotes = useParentQuotes(parent, record.id);
  const canWrite = usePermission('records.write');
  const [open, setOpen] = useState<string | 'new' | null>(null);
  const onDeal = entity === 'deal';
  const deal = onDeal ? dealContext(record) : undefined;
  const canCreate = onDeal && canWrite && !record.deleted_at;
  const noCompany = onDeal && !deal?.companyId;

  const newButton = canCreate && (
    <button
      type="button"
      className="button button--primary"
      disabled={noCompany}
      aria-describedby={noCompany ? `quotes-no-company-${record.id}` : undefined}
      onClick={() => setOpen('new')}
    >
      {t('quotes.new')}
    </button>
  );
  const noCompanyHint = canCreate && noCompany && (
    <p id={`quotes-no-company-${record.id}`} className="record-page__muted">
      {t('quotes.errors.dealWithoutCompany')}
    </p>
  );
  const list: Quote[] = quotes.data ?? [];

  return (
    <div className="quotes-tab">
      {quotes.isPending ? (
        <p role="status">{t('common.loading')}</p>
      ) : quotes.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : list.length === 0 ? (
        <div className="record-table__empty">
          <p>{t('quotes.emptyTab')}</p>
          {newButton}
          {noCompanyHint}
        </div>
      ) : (
        <>
          {newButton && (
            <div className="quotes-tab__actions">
              {newButton}
              {noCompanyHint}
            </div>
          )}
          <div className="record-table__scroll">
            <table className="record-table__table">
              <thead>
                <tr>
                  <th scope="col">{t('fields.quote.quote_number.label')}</th>
                  <th scope="col">{t('fields.quote.title.label')}</th>
                  {!onDeal && <th scope="col">{t('fields.quote.deal.label')}</th>}
                  <th scope="col">{t('fields.quote.tier.label')}</th>
                  <th scope="col">{t('fields.quote.amount.label')}</th>
                  <th scope="col">{t('fields.quote.valid_until.label')}</th>
                  <th scope="col">{t('fields.quote.status.label')}</th>
                  <th scope="col">{t('fields.quote.owner.label')}</th>
                </tr>
              </thead>
              <tbody>
                {list.map((quote) => (
                  <tr key={quote.id} className="record-table__row">
                    <td>
                      <button
                        type="button"
                        className="button button--link"
                        onClick={() => setOpen(quote.id)}
                      >
                        {quote.quote_number}
                      </button>
                    </td>
                    <td>{quote.title}</td>
                    {!onDeal && <td>{quote.deal?.name}</td>}
                    <td>
                      <TierName quote={quote} />
                    </td>
                    <td>{quoteAmount(quote)}</td>
                    <td>{quoteValidUntil(quote)}</td>
                    <td>
                      <QuoteStatusBadge status={quote.status} />
                    </td>
                    <td>
                      <QuoteOwner quote={quote} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {open && (
        <QuotePanel
          key={open}
          quoteId={open === 'new' ? null : open}
          deal={open === 'new' ? deal : undefined}
          onClose={() => setOpen(null)}
        />
      )}
    </div>
  );
}
