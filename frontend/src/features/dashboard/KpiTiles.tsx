import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { DashboardKpis } from '@/api/dashboard';
import { formatCount } from '@/lib/format';

import { formatWholeMoney, notCountedText } from './format';

interface TileProps {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  note?: string | null;
}

function Tile({ label, value, detail, note }: TileProps) {
  return (
    <div className="dashboard-tile">
      <dt className="dashboard-tile__label">{label}</dt>
      <dd className="dashboard-tile__value">{value}</dd>
      {detail && <dd className="dashboard-tile__detail">{detail}</dd>}
      {note && <dd className="dashboard-tile__note">{note}</dd>}
    </div>
  );
}

interface KpiTilesProps {
  kpis: DashboardKpis | undefined;
  /** Följ upp idag for the same Ansvarig. */
  followUpsHref: string;
}

/**
 * Öppen pipeline, Öppna affärer, Vunnet i perioden and Att följa upp idag (#97). Sums are
 * in the pipeline's currency; deals in other currencies are listed under the value.
 */
export function KpiTiles({ kpis, followUpsHref }: KpiTilesProps) {
  const { t } = useTranslation();
  const currency = kpis?.pipeline?.currency ?? 'SEK';
  const money = (minor: number | undefined) =>
    kpis?.pipeline && minor !== undefined ? formatWholeMoney(minor, currency) : '–';
  const count = (n: number | undefined) => (n === undefined ? '–' : formatCount(n));
  const due = kpis ? kpis.follow_ups_overdue + kpis.follow_ups_today : undefined;

  return (
    <section aria-label={t('dashboard.kpis.label')}>
      <dl className="dashboard-tiles">
        <Tile
          label={t('dashboard.kpis.openValue')}
          value={money(kpis?.open_value_minor)}
          detail={kpis && !kpis.pipeline ? t('dashboard.kpis.noPipeline') : null}
          note={kpis ? notCountedText(kpis.open_other_currency) : null}
        />
        <Tile label={t('dashboard.kpis.openCount')} value={count(kpis?.open_count)} />
        <Tile
          label={t('dashboard.kpis.won')}
          value={money(kpis?.won_value_minor)}
          detail={
            kpis
              ? t('dashboard.kpis.wonDetail', {
                  count: kpis.won_count,
                  start: kpis.period.start,
                  end: kpis.period.end,
                })
              : null
          }
          note={kpis ? notCountedText(kpis.won_other_currency) : null}
        />
        <Tile
          label={t('dashboard.kpis.followUps')}
          value={
            <Link
              to={followUpsHref}
              aria-label={t('dashboard.kpis.followUpsLink', { count: due ?? 0 })}
            >
              {count(due)}
            </Link>
          }
          detail={
            kpis
              ? t('dashboard.kpis.followUpsDetail', {
                  overdue: formatCount(kpis.follow_ups_overdue),
                  today: formatCount(kpis.follow_ups_today),
                })
              : null
          }
        />
      </dl>
    </section>
  );
}
