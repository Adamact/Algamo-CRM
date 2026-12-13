import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { BulkFollowUpAction, BulkFollowUpResult } from '@/api/followUps';

import { CompleteDialog, ReassignDialog, SnoozeDialog } from './ActionDialogs';

/** At most this many rows per request (the bulk endpoint's limit). */
export const BULK_LIMIT = 200;

const REASON_KEYS = {
  stale_write: 'followUps.queue.bulk.reasons.staleWrite',
  follow_up_state: 'followUps.queue.bulk.reasons.followUpState',
  not_found: 'followUps.queue.bulk.reasons.notFound',
  invalid_action: 'followUps.queue.bulk.reasons.invalidAction',
} as const;

interface BulkBarProps {
  count: number;
  /** The selected rows' due dates (YYYY-MM-DD), for the snooze dialog's preset dates. */
  dueDates?: readonly string[];
  onSubmit: (action: BulkFollowUpAction, params: Record<string, unknown>) => Promise<unknown>;
  onClear: () => void;
}

/**
 * The bulk bar of Följ upp idag (#90), shown while rows are selected: **Snooza**,
 * **Markera som klar** and **Byt ansvarig**, each with the single-row dialog's form (#91).
 * No bulk skip and no bulk drafts (R9).
 */
export function BulkBar({ count, dueDates, onSubmit, onClear }: BulkBarProps) {
  const { t } = useTranslation();
  const [dialog, setDialog] = useState<BulkFollowUpAction | null>(null);
  const tooMany = count > BULK_LIMIT;
  const close = () => setDialog(null);
  const submit = (action: BulkFollowUpAction) => (params: Record<string, unknown>) =>
    onSubmit(action, params);
  return (
    <div className="queue-bulk" role="region" aria-label={t('followUps.queue.bulk.label')}>
      <p className="queue-bulk__count" aria-live="polite">
        {t('followUps.queue.bulk.selected', { count })}
      </p>
      {tooMany && (
        <p className="queue-bulk__limit">
          {t('followUps.queue.bulk.tooMany', { max: BULK_LIMIT })}
        </p>
      )}
      <div className="queue-bulk__actions">
        <button
          type="button"
          className="button"
          disabled={tooMany}
          onClick={() => setDialog('snooze')}
        >
          {t('followUps.queue.bulk.snooze')}
        </button>
        <button
          type="button"
          className="button"
          disabled={tooMany}
          onClick={() => setDialog('complete')}
        >
          {t('followUps.queue.bulk.complete')}
        </button>
        <button
          type="button"
          className="button"
          disabled={tooMany}
          onClick={() => setDialog('reassign')}
        >
          {t('followUps.queue.bulk.reassign')}
        </button>
        <button type="button" className="button" onClick={onClear}>
          {t('followUps.queue.bulk.clear')}
        </button>
      </div>
      {dialog === 'snooze' && (
        <SnoozeDialog
          title={t('followUps.queue.bulk.snoozeTitle', { count })}
          dueDates={dueDates}
          onSubmit={submit('snooze')}
          onClose={close}
        />
      )}
      {dialog === 'complete' && (
        <CompleteDialog
          title={t('followUps.queue.bulk.completeTitle', { count })}
          onSubmit={submit('complete')}
          onClose={close}
        />
      )}
      {dialog === 'reassign' && (
        <ReassignDialog
          title={t('followUps.queue.bulk.reassignTitle', { count })}
          onSubmit={submit('reassign')}
          onClose={close}
        />
      )}
    </div>
  );
}

interface BulkResultNoticeProps {
  result: BulkFollowUpResult;
  /** How many rows were sent. */
  total: number;
  /** Row names by follow-up id, for the details. */
  names: ReadonlyMap<string, string>;
  onUndo: (token: string) => void;
  onDismiss: () => void;
}

/**
 * "{x} av {y} uppdaterade" after a bulk action, with **Visa detaljer** (the skipped rows
 * and why) and **Ångra** while the server keeps the batch's undo.
 */
export function BulkResultNotice({
  result,
  total,
  names,
  onUndo,
  onDismiss,
}: BulkResultNoticeProps) {
  const { t } = useTranslation();
  const [details, setDetails] = useState(false);
  const [undoable, setUndoable] = useState(result.undo_token !== null);
  const detailsId = useId();

  useEffect(() => {
    if (!result.undo_token) return;
    const timer = setTimeout(() => setUndoable(false), result.undo_seconds * 1000);
    return () => clearTimeout(timer);
  }, [result]);

  const token = result.undo_token;
  return (
    <div className="queue-result">
      <p className="queue-result__message">
        {t('followUps.queue.bulk.result', { applied: result.applied.length, total })}
      </p>
      <div className="queue-result__actions">
        {result.skipped.length > 0 && (
          <button
            type="button"
            className="button"
            aria-expanded={details}
            aria-controls={detailsId}
            onClick={() => setDetails((value) => !value)}
          >
            {details ? t('followUps.queue.bulk.hideDetails') : t('followUps.queue.bulk.details')}
          </button>
        )}
        {token && undoable && result.applied.length > 0 && (
          <button type="button" className="button" onClick={() => onUndo(token)}>
            {t('followUps.actions.undo')}
          </button>
        )}
        <button type="button" className="button" onClick={onDismiss}>
          {t('followUps.queue.bulk.dismiss')}
        </button>
      </div>
      <div id={detailsId} className="queue-result__details" hidden={!details}>
        {details && (
          <>
            <h2 className="queue-result__title">{t('followUps.queue.bulk.skippedTitle')}</h2>
            <ul className="queue-result__skipped">
              {result.skipped.map((skip) => (
                <li key={skip.id}>
                  {t('followUps.queue.bulk.skipped', {
                    name: names.get(skip.id) ?? t('followUps.queue.unnamed'),
                    reason:
                      skip.reason in REASON_KEYS
                        ? t(REASON_KEYS[skip.reason as keyof typeof REASON_KEYS])
                        : t('followUps.queue.bulk.reasons.other'),
                  })}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
