import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router';

import { recordUrl } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { RecordTable } from '@/components/record-table/RecordTable';
import { encodeFilters, type FilterItem } from '@/lib/filters';
import { formatDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { useOrg } from '@/org/useOrg';

import '@/features/sponsorship/sponsorship.css';

const COLUMNS = [
  'description',
  'company_id',
  'deal_id',
  'season',
  'type',
  'due_date',
  'status',
  'responsible_user_id',
];

const QUICK = ['mine', 'overdue', 'upcoming', 'delivered', 'noActive'] as const;
type Quick = (typeof QUICK)[number];
const QUICK_KEYS = {
  mine: 'obligations.quick.mine',
  overdue: 'obligations.quick.overdue',
  upcoming: 'obligations.quick.upcoming',
  delivered: 'obligations.quick.delivered',
  noActive: 'obligations.quick.noActive',
} as const;

/** The quick filters as record-table filters (#38); "today" is the Stockholm date. */
export function quickFilters(quick: Quick, today: string): FilterItem[] {
  switch (quick) {
    case 'mine':
      return [{ field: 'responsible_user_id', op: 'me' }];
    case 'overdue':
      return [
        { field: 'due_date', op: 'before', value: today },
        { field: 'status', op: 'any_of', value: ['planned', 'in_progress'] },
      ];
    case 'upcoming':
      return [{ field: 'due_date', op: 'next_days', value: 30 }];
    case 'delivered':
      return [{ field: 'status', op: 'any_of', value: ['delivered'] }];
    case 'noActive':
      return [{ field: 'responsible_user_id', op: 'no_active' }];
  }
}

/** Seasons around this one: 2024/25 … 2027/28. */
function seasons(today: string): string[] {
  const year = Number(today.slice(0, 4));
  return [year - 2, year - 1, year, year + 1].map(
    (y) => `${y}/${String((y + 1) % 100).padStart(2, '0')}`,
  );
}

/** Motprestationer (#50): every sponsor's return obligations across deals. */
export function ObligationsPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('nav.obligations'));
  const { organization } = useOrg();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const today = formatDate(new Date());
  const current = params.get('f');

  function apply(filters: FilterItem[]) {
    setParams(
      (now) => {
        const next = new URLSearchParams(now);
        const encoded = encodeFilters(filters);
        if (filters.length === 0 || next.get('f') === encoded) next.delete('f');
        else next.set('f', encoded);
        return next;
      },
      { replace: true },
    );
  }

  const seasonValue = (current && decodeSeason(current)) ?? '';

  return (
    <>
      <div className="obligations__quick" role="group" aria-label={t('obligations.quickLabel')}>
        {QUICK.map((quick) => {
          const encoded = encodeFilters(quickFilters(quick, today));
          return (
            <button
              key={quick}
              type="button"
              className="button"
              aria-pressed={current === encoded}
              onClick={() => apply(quickFilters(quick, today))}
            >
              {t(QUICK_KEYS[quick])}
            </button>
          );
        })}
        <select
          aria-label={t('obligations.quick.season')}
          value={seasonValue}
          onChange={(e) =>
            apply(e.target.value ? [{ field: 'season', op: 'is', value: e.target.value }] : [])
          }
        >
          <option value="">{t('obligations.quick.allSeasons')}</option>
          {seasons(today).map((season) => (
            <option key={season} value={season}>
              {season}
            </option>
          ))}
        </select>
      </div>
      <RecordTable
        entityType="sponsor_obligation"
        title={t('nav.obligations')}
        countLabel={(count) => t('obligations.count', { count })}
        defaultColumns={COLUMNS}
        emptyText={t('obligations.emptyAll')}
        // A row opens its deal (the obligations live in its Sponsring tab).
        onOpen={(row) => void navigate(recordUrl(organization.slug, 'deal', String(row.deal_id)))}
        rowHref={(row) => recordUrl(organization.slug, 'deal', String(row.deal_id))}
        rowClassName={(row: RecordRow) => (row.overdue ? 'record-table__row--overdue' : undefined)}
      />
    </>
  );
}

function decodeSeason(encoded: string): string | null {
  try {
    const filters = JSON.parse(encoded) as FilterItem[];
    const season = filters.length === 1 ? filters[0] : undefined;
    return season?.field === 'season' && typeof season.value === 'string' ? season.value : null;
  } catch {
    return null;
  }
}
