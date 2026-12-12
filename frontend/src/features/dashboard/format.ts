import type { CurrencyCount } from '@/api/dashboard';
import i18n from '@/i18n';
import { intlLocale, perLocale } from '@/i18n/locale';

const whole = new Map<string, Intl.NumberFormat>();
const compact = new Map<string, Intl.NumberFormat>();

function cached(
  cache: Map<string, Intl.NumberFormat>,
  currency: string,
  options: Intl.NumberFormatOptions,
): Intl.NumberFormat {
  const locale = intlLocale();
  let formatter = cache.get(`${locale}:${currency}`);
  if (!formatter) {
    formatter = new Intl.NumberFormat(locale, { style: 'currency', currency, ...options });
    cache.set(`${locale}:${currency}`, formatter);
  }
  return formatter;
}

/** Öre as whole kronor (or the pipeline's currency): `83 160 kr`. */
export function formatWholeMoney(minor: number, currency: string): string {
  return cached(whole, currency, { maximumFractionDigits: 0 }).format(minor / 100);
}

/** Axis ticks: `1,2 mn kr`. */
export function formatCompactMoney(minor: number, currency: string): string {
  return cached(compact, currency, { notation: 'compact', maximumFractionDigits: 1 }).format(
    minor / 100,
  );
}

const percent = perLocale((l) => new Intl.NumberFormat(l, { style: 'percent' }));

/** A share (0–1) as `40 %`; null (hidden: too little data) as an en dash. */
export function formatPercent(share: number | null): string {
  return share === null ? '–' : percent().format(share);
}

/** "Ej inräknat: 2 affärer i EUR, 1 affär i NOK", or null when every deal was summed. */
export function notCountedText(counts: CurrencyCount[]): string | null {
  if (counts.length === 0) return null;
  const list = counts
    .map((item) =>
      i18n.t('dashboard.dealsInCurrency', { count: item.count, currency: item.currency }),
    )
    .join(', ');
  return i18n.t('dashboard.notCounted', { list });
}

/** Per-currency counts of several stages added up, in currency order. */
export function sumCounts(lists: CurrencyCount[][]): CurrencyCount[] {
  const totals = new Map<string, number>();
  for (const list of lists) {
    for (const item of list)
      totals.set(item.currency, (totals.get(item.currency) ?? 0) + item.count);
  }
  return [...totals.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([currency, count]) => ({ currency, count }));
}
