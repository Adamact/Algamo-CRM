import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { RecordTimeline } from '@/components/timeline/RecordTimeline';

export interface TimelineChip {
  id: string;
  /** Catalogue key of the chip's label. */
  labelKey: string;
  /** The item kinds the chip shows. */
  kinds: string[];
  order: number;
}

const chips = new Map<string, TimelineChip>();

/**
 * A filter chip above record timelines (#40): `Uppgifter` (#41) and `E-post` (MAIL) add
 * theirs. Returns the function that removes it again.
 */
export function registerTimelineChip(chip: TimelineChip): () => void {
  chips.set(chip.id, chip);
  return () => {
    if (chips.get(chip.id) === chip) chips.delete(chip.id);
  };
}

registerTimelineChip({
  id: 'changes',
  labelKey: 'timeline.filters.changes',
  kinds: ['history', 'child'],
  order: 10,
});

const RELATED = 'related';
const ALL_CHIP = { id: 'all', labelKey: 'timeline.filters.all' };
/** Which records show their related records' events by default. */
const RELATED_DEFAULT: Record<string, boolean> = { company: true, person: false };

function storageKey(userId: string, entityType: string): string {
  return `crm.timeline.related.${userId}.${entityType}`;
}

function loadToggle(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? fallback : raw === 'true';
  } catch {
    return fallback;
  }
}

function saveToggle(key: string, value: boolean): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // Private mode: the toggle just does not stick.
  }
}

/** Historik with the chips (Alla, Ändringar, Anteckningar, …) and the related toggle. */
export function FilteredTimeline({
  entityType,
  entityId,
  userId,
}: {
  entityType: string;
  entityId: string;
  userId: string;
}) {
  const { t } = useTranslation();
  const translate = t as unknown as (key: string) => string;
  const [chip, setChip] = useState('all');
  const hasRelated = Object.hasOwn(RELATED_DEFAULT, entityType);
  const key = storageKey(userId, entityType);
  const [related, setRelated] = useState(() =>
    loadToggle(key, RELATED_DEFAULT[entityType] ?? false),
  );
  const list = [...chips.values()].sort((a, b) => a.order - b.order);
  const allKinds = [...new Set(list.flatMap((c) => c.kinds))];
  const selected = list.find((c) => c.id === chip);
  let kinds: string[] | undefined;
  if (selected) kinds = related && hasRelated ? [...selected.kinds, RELATED] : selected.kinds;
  else if (!related || !hasRelated) kinds = allKinds;

  return (
    <div className="timeline-filters">
      <div className="timeline-filters__bar">
        <div
          role="group"
          aria-label={t('timeline.filters.label')}
          className="timeline-filters__chips"
        >
          {[ALL_CHIP, ...list].map((c) => (
            <button
              key={c.id}
              type="button"
              className="timeline-filters__chip"
              aria-pressed={chip === c.id}
              onClick={() => setChip(c.id)}
            >
              {translate(c.labelKey)}
            </button>
          ))}
        </div>
        {hasRelated && (
          <label className="timeline-filters__toggle">
            <input
              type="checkbox"
              checked={related}
              onChange={(event) => {
                setRelated(event.target.checked);
                saveToggle(key, event.target.checked);
              }}
            />{' '}
            {t('timeline.filters.related')}
          </label>
        )}
      </div>
      <RecordTimeline entityType={entityType} entityId={entityId} kinds={kinds} />
    </div>
  );
}
