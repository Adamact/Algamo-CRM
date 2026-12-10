import { useTranslation } from 'react-i18next';

import type { Quote, QuoteStatus } from '@/api/quotes';
import { formatDate } from '@/lib/format';
import { formatAmount } from '@/lib/money';

import './quotes.css';

const STATUS_KEYS = {
  draft: 'fields.quote.status.draft',
  sent: 'fields.quote.status.sent',
  accepted: 'fields.quote.status.accepted',
  rejected: 'fields.quote.status.rejected',
  expired: 'fields.quote.status.expired',
  withdrawn: 'fields.quote.status.withdrawn',
} as const;

export function useStatusLabel(): (status: QuoteStatus) => string {
  const { t } = useTranslation();
  return (status) => t(STATUS_KEYS[status]);
}

/** The status badge; the status actions themselves are #121. */
export function QuoteStatusBadge({ status }: { status: QuoteStatus }) {
  const label = useStatusLabel();
  return <span className={`quote-status quote-status--${status}`}>{label(status)}</span>;
}

/** Nivå: the tier, or a sponsorship deal's package; "(inaktiv)" when deactivated. */
export function TierName({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  const level = quote.tier ?? quote.sponsorship_package;
  if (!level) return null;
  return <>{level.is_active ? level.name : t('quotes.inactive', { name: level.name })}</>;
}

/** Ansvarig, "{Namn} (har lämnat)" when the owner left the organization. */
export function QuoteOwner({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  if (!quote.owner) return <span className="quote-owner--missing">{t('quotes.noOwner')}</span>;
  if (!quote.owner.active) {
    return (
      <span className="quote-owner--left">{t('quotes.ownerLeft', { name: quote.owner.name })}</span>
    );
  }
  return <>{quote.owner.name}</>;
}

/** "12 500 kr", "990 kr/mån" with `Intl.NumberFormat('sv-SE', {style: 'currency'})`. */
export function quoteAmount(quote: Pick<Quote, 'amount_minor' | 'currency' | 'billing_period'>) {
  if (quote.amount_minor === null) return '';
  return formatAmount(quote.amount_minor, quote.currency, quote.billing_period);
}

export function quoteValidUntil(quote: Pick<Quote, 'valid_until'>): string {
  return quote.valid_until ? formatDate(`${quote.valid_until}T12:00:00Z`) : '';
}
