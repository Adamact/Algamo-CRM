import { useQuery } from '@tanstack/react-query';
import { type MouseEvent, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { fetchAssignable } from '@/api/members';
import { recordUrl } from '@/api/patchRecord';
import {
  QUOTE_SORTS,
  QUOTE_STATUSES,
  type QuoteFilters,
  type QuoteOrder,
  type QuoteSort,
  type QuoteStatus,
  useQuotes,
  useQuoteTiers,
} from '@/api/quotes';
import { QuotePanel, validUntilFrom } from '@/components/quotes/QuotePanel';
import {
  QuoteOwner,
  QuoteStatusBadge,
  TierName,
  quoteAmount,
  quoteValidUntil,
  useStatusLabel,
} from '@/components/quotes/quoteDisplay';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/components/record-table/record-table.css';
import '@/components/quotes/quotes.css';

/** "Giltig till": before or after a date, or within the next X days. */
type ValidMode = '' | 'before' | 'after' | 'within';

const DEFAULT_ORDER: QuoteOrder = { sort: 'created_at', desc: true };
/** URL parameters of the filters; `quote` (the open panel) is not one. */
const FILTER_PARAMS = ['status', 'tier', 'owner', 'missing', 'valid', 'date', 'days'];

const COLUMNS: { key: string; labelKey: string; sort?: QuoteSort }[] = [
  { key: 'number', labelKey: 'fields.quote.quote_number.label', sort: 'quote_number' },
  { key: 'title', labelKey: 'fields.quote.title.label', sort: 'title' },
  { key: 'company', labelKey: 'quotes.columns.company' },
  { key: 'deal', labelKey: 'fields.quote.deal.label' },
  { key: 'tier', labelKey: 'fields.quote.tier.label' },
  { key: 'amount', labelKey: 'fields.quote.amount.label', sort: 'amount_minor' },
  { key: 'valid', labelKey: 'fields.quote.valid_until.label', sort: 'valid_until' },
  { key: 'status', labelKey: 'fields.quote.status.label', sort: 'status' },
  { key: 'owner', labelKey: 'fields.quote.owner.label' },
];

function isStatus(value: string): value is QuoteStatus {
  return (QUOTE_STATUSES as readonly string[]).includes(value);
}

function isSort(value: string | null): value is QuoteSort {
  return value !== null && (QUOTE_SORTS as readonly string[]).includes(value);
}

function isIsoDate(value: string | null): value is string {
  return value !== null && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

/** The day before or after an ISO date. */
function shiftDate(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** The filters from the URL (shareable within the organization). */
export function filtersFromParams(params: URLSearchParams): QuoteFilters {
  const mode = params.get('valid') as ValidMode | null;
  const date = params.get('date');
  const days = Number(params.get('days'));
  return {
    statuses: params.getAll('status').filter(isStatus),
    tierId: params.get('tier') || null,
    ownerId: params.get('owner') || null,
    ownerMissing: params.get('missing') === '1',
    // "Före" and "efter" a date exclude the date itself; the API's bounds include it.
    validFrom: mode === 'after' && isIsoDate(date) ? shiftDate(date, 1) : null,
    validTo: mode === 'before' && isIsoDate(date) ? shiftDate(date, -1) : null,
    validWithinDays:
      mode === 'within' && params.get('days') !== '' && Number.isInteger(days) && days >= 0
        ? Math.min(days, 3650)
        : null,
  };
}

function orderFromParams(params: URLSearchParams): QuoteOrder {
  const sort = params.get('sort');
  if (!isSort(sort)) return DEFAULT_ORDER;
  return { sort, desc: params.get('order') === 'desc' };
}

function hasFilters(filters: QuoteFilters): boolean {
  return (
    filters.statuses.length > 0 ||
    filters.tierId !== null ||
    filters.ownerId !== null ||
    filters.ownerMissing ||
    filters.validFrom !== null ||
    filters.validTo !== null ||
    filters.validWithinDays !== null
  );
}

/**
 * Offerter (#120): every quote of the organization with filters on status, tier, owner,
 * validity and "Ansvarig saknas eller har lämnat"; sort on the quote's own columns. A row
 * opens the quote's panel (`?quote=<id>`, also the link from Papperskorg and Historik).
 */
export function QuotesPage() {
  const { t } = useTranslation();
  const statusLabel = useStatusLabel();
  useDocumentTitle(t('nav.quotes'));
  const { organization } = useOrg();
  const slug = organization.slug;
  const [params, setParams] = useSearchParams();
  const filters = filtersFromParams(params);
  const order = orderFromParams(params);
  const quotes = useQuotes(filters, order);
  const tiers = useQuoteTiers();
  const members = useQuery({
    queryKey: ['org', slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(slug),
  });
  const openId = params.get('quote');
  const validMode = (params.get('valid') ?? '') as ValidMode;
  const rows = quotes.data?.pages.flatMap((page) => page.quotes) ?? [];
  const filtered = hasFilters(filters);

  function change(apply: (next: URLSearchParams) => void) {
    setParams(
      (now) => {
        const next = new URLSearchParams(now);
        apply(next);
        return next;
      },
      { replace: true },
    );
  }

  function set(name: string, value: string | null) {
    change((next) => {
      if (value === null || value === '') next.delete(name);
      else next.set(name, value);
    });
  }

  function toggleStatus(status: QuoteStatus) {
    change((next) => {
      const current = next.getAll('status').filter(isStatus);
      next.delete('status');
      const chosen = current.includes(status)
        ? current.filter((s) => s !== status)
        : [...current, status];
      for (const s of QUOTE_STATUSES) if (chosen.includes(s)) next.append('status', s);
    });
  }

  function clearFilters() {
    change((next) => {
      for (const name of FILTER_PARAMS) next.delete(name);
    });
  }

  /** Ascending, descending, then back to the default (newest first). */
  function cycleSort(sort: QuoteSort) {
    change((next) => {
      if (order.sort !== sort) {
        next.set('sort', sort);
        next.set('order', 'asc');
      } else if (!order.desc) {
        next.set('order', 'desc');
      } else {
        next.delete('sort');
        next.delete('order');
      }
    });
  }

  function openQuote(id: string) {
    change((next) => next.set('quote', id));
  }

  // "Visa fler" loads itself when it scrolls into view.
  const sentinel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = sentinel.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      if (
        entries.some((e) => e.isIntersecting) &&
        quotes.hasNextPage &&
        !quotes.isFetchingNextPage
      ) {
        void quotes.fetchNextPage();
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [quotes]);

  const stop = (event: MouseEvent) => event.stopPropagation();

  return (
    <div className="record-table">
      <header className="record-table__header">
        <h1 className="page-header__title">{t('nav.quotes')}</h1>
        <div className="record-table__actions">
          <Link className="button button--link" to={orgPath(slug, '/trash?type=quote')}>
            {t('recordTable.trash')}
          </Link>
        </div>
      </header>
      <form
        className="quotes-filters"
        aria-label={t('quotes.filters.label')}
        onSubmit={(event) => event.preventDefault()}
      >
        <fieldset>
          <legend>{t('fields.quote.status.label')}</legend>
          {QUOTE_STATUSES.map((status) => (
            <label key={status} className="quotes-filters__check">
              <input
                type="checkbox"
                checked={filters.statuses.includes(status)}
                onChange={() => toggleStatus(status)}
              />
              {statusLabel(status)}
            </label>
          ))}
        </fieldset>
        <label className="quotes-filters__field">
          <span>{t('fields.quote.tier.label')}</span>
          <select value={filters.tierId ?? ''} onChange={(e) => set('tier', e.target.value)}>
            <option value="">{t('quotes.filters.anyTier')}</option>
            {(tiers.data ?? []).map((tier) => (
              <option key={tier.id} value={tier.id}>
                {tier.is_active ? tier.name : t('quotes.inactive', { name: tier.name })}
              </option>
            ))}
          </select>
        </label>
        <label className="quotes-filters__field">
          <span>{t('fields.quote.owner.label')}</span>
          <select value={filters.ownerId ?? ''} onChange={(e) => set('owner', e.target.value)}>
            <option value="">{t('quotes.filters.anyOwner')}</option>
            {(members.data?.members ?? []).map((member) => (
              <option key={member.id} value={member.id}>
                {member.name}
              </option>
            ))}
          </select>
        </label>
        <label className="quotes-filters__field">
          <span>{t('fields.quote.valid_until.label')}</span>
          <select
            value={validMode}
            onChange={(e) =>
              change((next) => {
                const mode = e.target.value as ValidMode;
                if (mode) next.set('valid', mode);
                else next.delete('valid');
                if (mode === 'within') {
                  next.delete('date');
                  if (!next.get('days')) next.set('days', '30');
                } else if (mode) {
                  next.delete('days');
                  if (!next.get('date')) next.set('date', validUntilFrom(0));
                } else {
                  next.delete('date');
                  next.delete('days');
                }
              })
            }
          >
            <option value="">{t('quotes.filters.validAny')}</option>
            <option value="before">{t('quotes.filters.validBefore')}</option>
            <option value="after">{t('quotes.filters.validAfter')}</option>
            <option value="within">{t('quotes.filters.validWithin')}</option>
          </select>
        </label>
        {(validMode === 'before' || validMode === 'after') && (
          <label className="quotes-filters__field">
            <span>{t('quotes.filters.validDate')}</span>
            <input
              type="date"
              value={params.get('date') ?? ''}
              onChange={(e) => set('date', e.target.value)}
            />
          </label>
        )}
        {validMode === 'within' && (
          <label className="quotes-filters__field">
            <span>{t('quotes.filters.validDays')}</span>
            <input
              type="number"
              min={0}
              max={3650}
              value={params.get('days') ?? ''}
              onChange={(e) => set('days', e.target.value)}
            />
          </label>
        )}
        <label className="quotes-filters__check">
          <input
            type="checkbox"
            checked={filters.ownerMissing}
            onChange={(e) => set('missing', e.target.checked ? '1' : null)}
          />
          {t('quotes.filters.ownerMissing')}
        </label>
        {filtered && (
          <button type="button" className="button button--link" onClick={clearFilters}>
            {t('recordTable.clearFilters')}
          </button>
        )}
      </form>
      {quotes.isPending ? (
        <p role="status">{t('common.loading')}</p>
      ) : quotes.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : rows.length === 0 ? (
        <div className="record-table__empty">
          {filtered ? (
            <>
              <p>{t('quotes.noMatches')}</p>
              <button type="button" className="button" onClick={clearFilters}>
                {t('recordTable.clearFilters')}
              </button>
            </>
          ) : (
            <p>{t('quotes.emptyList')}</p>
          )}
        </div>
      ) : (
        <div className="record-table__scroll">
          <table className="record-table__table">
            <thead>
              <tr>
                {COLUMNS.map((column) => {
                  const sorted = column.sort !== undefined && order.sort === column.sort;
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      aria-sort={sorted ? (order.desc ? 'descending' : 'ascending') : undefined}
                    >
                      {column.sort ? (
                        <button
                          type="button"
                          className="record-table__sort"
                          onClick={() => cycleSort(column.sort as QuoteSort)}
                        >
                          {t(column.labelKey as never)}
                          {sorted && <span aria-hidden="true">{order.desc ? ' ↓' : ' ↑'}</span>}
                        </button>
                      ) : (
                        t(column.labelKey as never)
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((quote) => (
                <tr
                  key={quote.id}
                  className="record-table__row"
                  onClick={() => openQuote(quote.id)}
                >
                  <td>
                    <button
                      type="button"
                      className="button button--link"
                      onClick={(event) => {
                        stop(event);
                        openQuote(quote.id);
                      }}
                    >
                      {quote.quote_number}
                    </button>
                  </td>
                  <td>{quote.title}</td>
                  <td>
                    {quote.company && (
                      <Link to={recordUrl(slug, 'company', quote.company.id)} onClick={stop}>
                        {quote.company.name}
                      </Link>
                    )}
                  </td>
                  <td>
                    {quote.deal && (
                      <Link to={recordUrl(slug, 'deal', quote.deal.id)} onClick={stop}>
                        {quote.deal.name}
                      </Link>
                    )}
                  </td>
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
          <div ref={sentinel} />
          {quotes.hasNextPage && (
            <button
              type="button"
              className="button record-table__more"
              disabled={quotes.isFetchingNextPage}
              onClick={() => void quotes.fetchNextPage()}
            >
              {t('recordTable.showMore')}
            </button>
          )}
        </div>
      )}
      {openId && <QuotePanel key={openId} quoteId={openId} onClose={() => set('quote', null)} />}
    </div>
  );
}
