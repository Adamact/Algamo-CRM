import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportBatch } from '@/api/imports';

import { undoOpen } from './historyLabels';
import { UndoImportDialog } from './UndoImportDialog';
import { intlLocale } from '@/i18n/locale';

const UNTIL = () =>
  new Intl.DateTimeFormat(intlLocale(), {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'Europe/Stockholm',
  });

const IMPORTED = new Set(['committed', 'partially_committed']);

interface UndoButtonProps {
  slug: string;
  batch: ImportBatch;
  /** The importer or an org admin: others see no button. */
  allowed: boolean;
  onStarted: () => void;
}

/**
 * "Ångra import" with "Kan ångras till 30 dec. 2026"; after the 30 days it stays,
 * disabled, with "Importer kan ångras i 30 dagar" (#61). On the batch detail page and
 * the done screen.
 */
export function UndoButton({ slug, batch, allowed, onStarted }: UndoButtonProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!allowed || !IMPORTED.has(batch.status)) return null;
  const possible = undoOpen(batch);
  return (
    <div className="import-undo">
      <button
        type="button"
        className="button"
        disabled={!possible}
        title={possible ? undefined : t('imports.history.undo.expired')}
        onClick={() => setOpen(true)}
      >
        {t('imports.history.undo.button')}
      </button>
      <span className="import-undo__hint">
        {possible && batch.undo_expires_at
          ? t('imports.history.undo.until', {
              date: UNTIL().format(new Date(batch.undo_expires_at)),
            })
          : t('imports.history.undo.expired')}
      </span>
      {open && (
        <UndoImportDialog
          slug={slug}
          batchId={batch.id}
          onKeep={() => setOpen(false)}
          onStarted={() => {
            setOpen(false);
            onStarted();
          }}
        />
      )}
    </div>
  );
}
