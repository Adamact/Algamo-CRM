import { type KeyboardEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { FollowUp, QueueDraftState } from '@/api/followUps';
import { Can } from '@/org/Can';

import { CompleteDialog, ReassignDialog, SkipDialog, SnoozeDialog } from './ActionDialogs';
import { OpenDraftButton } from './OpenDraftButton';
import { useFollowUpMutations } from './useFollowUpMutations';
import { OPEN_DRAFT_ATTRIBUTE } from './useOpenDraft';

type Dialog = 'snooze' | 'skip' | 'complete' | 'reassign';

interface FollowUpActionMenuProps {
  followUp: FollowUp;
  /** Who the follow-up is about, for the dialog texts. */
  name: string;
  /** Whether **Öppna utkast** can prepare a draft (the queue row's state, #92). */
  draft?: QueueDraftState;
}

/**
 * The actions of one follow-up (#91), for the queue page (#90) and record pages: open
 * the draft (`o`, #92), snooze (`s`), mark as done (`d`), mark as replied, skip,
 * reassign; a final review is closed or continued; a manual reminder is done or removed.
 * Every action can be undone from its toast. Hidden for members who cannot edit records.
 */
export function FollowUpActionMenu({ followUp, name, draft }: FollowUpActionMenuProps) {
  const { t } = useTranslation();
  const { run } = useFollowUpMutations();
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [busy, setBusy] = useState(false);
  const automatic = followUp.kind === 'no_reply';
  const review = followUp.kind === 'final_review';
  const manual = followUp.kind === 'manual';
  // An offert's reminder (#121) is marked Klar like a manual one; it goes by itself when the
  // offert no longer awaits an answer.
  const reminder = manual || followUp.kind === 'quote_expiry';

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
    else if (reminder) void direct('complete', { schedule_next: false });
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
    } else if (event.key === 'o') {
      // The button's own click: the Outlook tab opens from this key press.
      const button = event.currentTarget.querySelector<HTMLButtonElement>(
        `[${OPEN_DRAFT_ATTRIBUTE}]`,
      );
      if (!button || button.disabled) return;
      event.preventDefault();
      button.click();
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
        {/* A final review decides whether to go on; there is nothing to write yet. */}
        {!review && <OpenDraftButton followUp={followUp} draft={draft} />}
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
