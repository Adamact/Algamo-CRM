import { useTranslation } from 'react-i18next';

import type { NewsletterState, NewsletterSummary } from '@/api/newsletter';
import { formatDate } from '@/lib/format';

import './newsletter.css';

const SUPPRESSED: ReadonlySet<NewsletterState> = new Set([
  'unsubscribed',
  'bounced',
  'complaint',
  'blocked',
]);

/** Whether the contact must never get the newsletter or a batch draft. */
export function isSuppressed(summary: NewsletterSummary | null | undefined): boolean {
  return summary ? SUPPRESSED.has(summary.state) : false;
}

const PLAIN = {
  pending: 'newsletter.chip.pending',
  existing_customer: 'newsletter.chip.existing_customer',
  none: 'newsletter.chip.none',
  bounced: 'newsletter.chip.bounced',
  complaint: 'newsletter.chip.complaint',
  blocked: 'newsletter.chip.blocked',
} as const satisfies Record<Exclude<NewsletterState, 'subscribed' | 'unsubscribed'>, string>;

/** The chip's text: "Prenumererar (bekräftad 2026-03-01)", "Spärrad – studsade", … */
export function useChipText() {
  const { t } = useTranslation();
  return (summary: NewsletterSummary): string => {
    const date = summary.since ? formatDate(summary.since) : null;
    switch (summary.state) {
      case 'subscribed':
        return date
          ? t('newsletter.chip.subscribed', { date })
          : t('newsletter.chip.subscribedNoDate');
      case 'unsubscribed':
        return date
          ? t('newsletter.chip.unsubscribed', { date })
          : t('newsletter.chip.unsubscribedNoDate');
      default:
        return t(PLAIN[summary.state]);
    }
  };
}

interface NewsletterStatusChipProps {
  summary: NewsletterSummary;
  /** In table cells: no date, the column is narrow. */
  compact?: boolean;
}

/** A contact's newsletter status (#139), on the record page and in the Nyhetsbrev column. */
export function NewsletterStatusChip({ summary, compact = false }: NewsletterStatusChipProps) {
  const text = useChipText();
  const shown = compact ? { ...summary, since: null } : summary;
  const tone = isSuppressed(summary)
    ? 'suppressed'
    : summary.state === 'none'
      ? 'none'
      : summary.state === 'pending'
        ? 'pending'
        : 'active';
  return (
    <span className={`newsletter-chip newsletter-chip--${tone}`} data-state={summary.state}>
      {text(shown)}
    </span>
  );
}

/** "Spärrad för utskick": next to a suppressed contact's name in tables and on cards. */
export function SuppressedBadge() {
  const { t } = useTranslation();
  return <span className="newsletter-badge">{t('newsletter.badge')}</span>;
}
