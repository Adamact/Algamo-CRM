import { useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { HistoryPayload } from '@/api/timeline';
import { type SavedView, useViewHistory } from '@/api/views';
import { actorName } from '@/components/timeline/TimelineItem';
import { formatDate } from '@/lib/format';

import type { ViewConfig } from './viewConfig';

type Translate = (key: string, options?: Record<string, unknown>) => string;

const CONFIG_PARTS = [
  ['search', 'views.changed.search'],
  ['filters', 'views.changed.filters'],
  ['sorts', 'views.changed.sorts'],
  ['columns', 'views.changed.columns'],
] as const;

const FIELD_KEYS: Record<string, string> = {
  name: 'views.changed.name',
  visibility: 'views.changed.visibility',
  layout: 'views.changed.layout',
};

/** What a history row changed: `Filter`, `Sortering`, `Kolumner` … */
export function changedParts(payload: HistoryPayload, t: Translate): string[] {
  const parts: string[] = [];
  for (const change of payload.changes) {
    if (change.field === 'config') {
      const before = (change.old ?? {}) as ViewConfig;
      const after = (change.new ?? {}) as ViewConfig;
      for (const [part, key] of CONFIG_PARTS) {
        if (JSON.stringify(before[part] ?? null) !== JSON.stringify(after[part] ?? null)) {
          parts.push(t(key));
        }
      }
    } else if (FIELD_KEYS[change.field]) {
      parts.push(t(FIELD_KEYS[change.field] as string));
    }
  }
  return [...new Set(parts)];
}

/** `Visa historik` for a view: who changed which part, newest first. */
export function ViewHistoryDialog({ view, onClose }: { view: SavedView; onClose: () => void }) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const text = t as unknown as Translate;
  const titleId = useId();
  const history = useViewHistory(view.id);
  const items = history.data?.items ?? [];

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('views.historyTitle', { name: view.name })}
        </h2>
        {history.isPending ? (
          <p>{t('common.loading')}</p>
        ) : items.length === 0 ? (
          <p>{t('views.historyEmpty')}</p>
        ) : (
          <ul className="views__history">
            {items.map((item) => {
              const payload = item.payload as unknown as HistoryPayload;
              const name = actorName(item.actor);
              const parts = changedParts(payload, text);
              const sentence =
                payload.action === 'created'
                  ? t('views.historyCreated', { name })
                  : payload.action === 'deleted'
                    ? t('views.historyDeleted', { name })
                    : t('views.historyChanged', { name, what: parts.join(', ') });
              return (
                <li key={item.id}>
                  <span>{sentence}</span>{' '}
                  <span className="record-page__muted">{formatDate(item.occurred_at)}</span>
                </li>
              );
            })}
          </ul>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('views.close')}
          </button>
        </div>
      </div>
    </div>
  );
}
