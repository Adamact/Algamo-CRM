import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';

import { useEntityMeta } from '@/api/meta';
import {
  type TimelineItemData,
  type TimelineKinds,
  type TimelineRecord,
  type TimelineUser,
  useTimeline,
} from '@/api/timeline';
import { ChildItem } from '@/components/timeline/ChildItem';
import { HistoryItem } from '@/components/timeline/TimelineItem';
import {
  registerTimelineRenderer,
  rendererFor,
  type TimelineRenderContext,
} from '@/components/timeline/renderers';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import './timeline.css';

registerTimelineRenderer('history', HistoryItem);
registerTimelineRenderer('child', ChildItem);

function monthLabel(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(intlLocale(), { timeZone, month: 'long', year: 'numeric' }).format(
    new Date(iso),
  );
}

interface MonthGroup {
  label: string;
  items: TimelineItemData[];
}

function byMonth(items: TimelineItemData[], timeZone: string): MonthGroup[] {
  const groups: MonthGroup[] = [];
  for (const item of items) {
    const label = monthLabel(item.occurred_at, timeZone);
    const last = groups[groups.length - 1];
    if (last?.label === label) last.items.push(item);
    else groups.push({ label, items: [item] });
  }
  return groups;
}

/**
 * The Historik of one record: who changed what and when, newest first, grouped by month,
 * 50 at a time ("Visa fler"). Mounted on record pages (KUN epic) and the organization
 * settings (#23). Other item kinds come from `registerTimelineRenderer`.
 */
export function RecordTimeline({
  entityType,
  entityId,
  now,
  kinds,
}: {
  entityType: string;
  entityId: string;
  /** Only these item kinds (#40 filter chips); all when undefined. */
  kinds?: TimelineKinds;
  /** For tests; the current time otherwise. */
  now?: Date;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const timeline = useTimeline(entityType, entityId, kinds);
  const meta = useEntityMeta();

  const { items, users, records } = useMemo(() => {
    const pages = timeline.data?.pages ?? [];
    const merged: Record<string, TimelineUser> = {};
    const named: Record<string, TimelineRecord> = {};
    for (const page of pages) {
      Object.assign(merged, page.users);
      Object.assign(named, page.records ?? {});
    }
    return { items: pages.flatMap((page) => page.items), users: merged, records: named };
  }, [timeline.data]);

  const context: TimelineRenderContext = {
    entity: meta.data?.get(entityType),
    related: meta.data,
    users,
    records,
    currency: organization.currency,
    timeZone: organization.time_zone,
    now: now ?? new Date(),
  };

  if (timeline.isPending) {
    return <p className="timeline__status">{t('timeline.loading')}</p>;
  }
  if (timeline.isError) {
    return (
      <p className="timeline__status" role="alert">
        {t('errors.generic')}
      </p>
    );
  }
  if (items.length === 0) {
    return <p className="timeline__status">{t('timeline.empty')}</p>;
  }

  return (
    <section className="timeline" aria-label={t('timeline.title')}>
      {byMonth(items, organization.time_zone).map((group) => (
        <div key={group.label} className="timeline__month">
          <h3 className="timeline__month-title">{group.label}</h3>
          <ol className="timeline__list">
            {group.items.map((item) => {
              const Renderer = rendererFor(item.kind);
              return Renderer ? (
                <Renderer key={`${item.kind}:${item.id}`} item={item} context={context} />
              ) : null;
            })}
          </ol>
        </div>
      ))}
      {timeline.hasNextPage && (
        <button
          type="button"
          className="timeline__more"
          disabled={timeline.isFetchingNextPage}
          onClick={() => void timeline.fetchNextPage()}
        >
          {t('timeline.showMore')}
        </button>
      )}
    </section>
  );
}
