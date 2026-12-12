import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchRecomputePreview, fetchRecomputeStatus, startRecompute } from '@/api/followUps';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { useOrg } from '@/org/useOrg';

const POLL_MS = 1500;
const MAX_POLLS = 20;

type State =
  | { step: 'idle' }
  | { step: 'ask'; count: number }
  | { step: 'working' }
  | { step: 'done'; changed: number }
  | { step: 'later' };

/**
 * After Arbetsdagar or Uppföljning is saved (#88): when open follow-ups would get a new
 * date, ask "Räkna om öppna uppföljningar?". Ja flags them and starts the due-date job;
 * Nej leaves them, so the change applies to new follow-ups only. `saved` is the page's
 * "just saved" flag.
 */
export function RecomputePrompt({ saved }: { saved: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const titleId = useId();
  const [state, setState] = useState<State>({ step: 'idle' });
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc answers "Nej" (#286); while it works, Esc waits.
  useFocusTrap(dialogPanel, state.step === 'ask' || state.step === 'working', () => {
    if (state.step === 'ask') setState({ step: 'idle' });
  });
  const cancelled = useRef(false);

  useEffect(() => {
    cancelled.current = false;
    return () => {
      cancelled.current = true;
    };
  }, []);

  useEffect(() => {
    if (!saved) return;
    let stale = false;
    void fetchRecomputePreview(organization.slug)
      .then(({ count }) => {
        if (!stale && count > 0) setState({ step: 'ask', count });
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, [saved, organization.slug]);

  async function recompute() {
    setState({ step: 'working' });
    try {
      const { batch_id: batchId, flagged } = await startRecompute(organization.slug);
      if (flagged === 0) {
        setState({ step: 'done', changed: 0 });
        return;
      }
      for (let attempt = 0; attempt < MAX_POLLS && !cancelled.current; attempt += 1) {
        const status = await fetchRecomputeStatus(organization.slug, batchId);
        if (status.done) {
          await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] });
          setState({ step: 'done', changed: status.changed });
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      }
      // Still queued: the job also runs on its own schedule.
      setState({ step: 'later' });
    } catch {
      setState({ step: 'later' });
    }
  }

  if (state.step === 'idle') return null;
  if (state.step === 'done' || state.step === 'later') {
    return (
      <p role="status" className="settings__saved">
        {state.step === 'done'
          ? t('followUps.recompute.done', { count: state.changed })
          : t('followUps.recompute.later')}
      </p>
    );
  }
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
          {t('followUps.recompute.title')}
        </h2>
        {state.step === 'ask' ? (
          <>
            <p>{t('followUps.recompute.question', { count: state.count })}</p>
            <div className="dialog__actions">
              <button type="button" className="button" onClick={() => setState({ step: 'idle' })}>
                {t('followUps.recompute.no')}
              </button>
              <button
                type="button"
                className="button button--primary"
                onClick={() => void recompute()}
              >
                {t('followUps.recompute.yes')}
              </button>
            </div>
          </>
        ) : (
          <p role="status">{t('followUps.recompute.working')}</p>
        )}
      </div>
    </div>
  );
}
