import { type KeyboardEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { FollowUp } from '@/api/followUps';
import { Can } from '@/org/Can';

import { CompleteDialog, ReassignDialog, SkipDialog, SnoozeDialog } from './ActionDialogs';
import { useFollowUpMutations } from './useFollowUpMutations';

type Dialog = 'snooze' | 'skip' | 'complete' | 'reassign';

interface FollowUpActionMenuProps {
  followUp: FollowUp;
  /** Who the follow-up is about, for the dialog texts. */
  name: string;
}

/**
 * The actions of one follow-up (#91), for the queue page (#90) and record pages: snooze
 * (`s`), mark as done (`d`), mark as replied, skip, reassign; a final review is closed or
 * continued; a manual reminder is done or removed. Every action can be undone from its
 * toast. Hidden for members who cannot edit records.
 */
export function FollowUpActionMenu({ followUp, name }: FollowUpActionMenuProps) {
  const { t } = useTranslation();
  const { run } = useFollowUpMutations();
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [busy, setBusy] = useState(false);
  const automatic = followUp.kind === 'no_reply';
  const review = followUp.kind === 'final_review';
  const manual = followUp.kind === 'manual';

  async function direct(action: Parameters<typeof run>[1], body: Record<string, unknown> = {}) {
    setBusy(true);
    try {
      await run(followUp, action, body);
    } catch {
      // The conflict toast is shown by `run`; anything else leaves the row as it is.
    } finally {
      setBusy(false);
    }
  }

  function done() {
    if (automatic) setDialog('complete');
    else if (manual) void direct('complete', { schedule_next: false });
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (dialog !== null || event.target !== event.currentTarget) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === 's') {
      event.preventDefault();
      setDialog('snooze');
    } else if (event.key === 'd' && !review) {
      event.preventDefault();
      done();
    }
  }

  const props = { followUp, name, onClose: () => setDialog(null) };
  return (
    <Can permission="records.write">
      <div
        className="follow-ups__actions"
        role="group"
        aria-label={t('followUps.actions.label', { name })}
        tabIndex={0}
        onKeyDown={onKeyDown}
      >
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => setDialog('snooze')}
        >
          {t('followUps.actions.snooze')}
        </button>
        {!review && (
          <button type="button" className="button" disabled={busy} onClick={done}>
            {t('followUps.actions.complete')}
          </button>
        )}
        {(automatic || review) && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void direct('mark-replied')}
          >
            {t('followUps.actions.markReplied')}
          </button>
        )}
        {automatic && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => setDialog('skip')}
          >
            {t('followUps.actions.skip')}
          </button>
        )}
        {review && (
          <>
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void direct('close-sequence')}
            >
              {t('followUps.actions.closeSequence')}
            </button>
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void direct('continue-sequence')}
            >
              {t('followUps.actions.continueSequence')}
            </button>
          </>
        )}
        {manual && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void direct('cancel')}
          >
            {t('followUps.actions.remove')}
          </button>
        )}
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => setDialog('reassign')}
        >
          {t('followUps.actions.reassign')}
        </button>
      </div>
      {dialog === 'snooze' && <SnoozeDialog {...props} />}
      {dialog === 'skip' && <SkipDialog {...props} />}
      {dialog === 'complete' && <CompleteDialog {...props} />}
      {dialog === 'reassign' && <ReassignDialog {...props} />}
    </Can>
  );
}
