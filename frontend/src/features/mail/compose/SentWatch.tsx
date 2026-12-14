import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useOrg } from '@/org/useOrg';

import { syncNow } from '../api';
import { draftKey, fetchDraft, markDraftSent } from './api';
import { useRefreshAfterDraft } from './useRefreshAfterDraft';
import { intlLocale } from '@/i18n/locale';

/** How often the dialog asks whether send detection has seen the email. */
export const WATCH_POLL_MS = 5_000;
/** How often it asks for a mailbox sync while waiting (the server allows one a minute). */
export const WATCH_SYNC_MS = 65_000;
/** After this the dialog stops waiting; the sync keeps looking in the background. */
export const WATCH_LIMIT_MS = 10 * 60_000;

interface SentWatchProps {
  draftId: string;
  contactId: string;
  /** Stäng while waiting, and Klar after the send unless `onSent` is given. */
  onDone: () => void;
  /** Klar once the email is sent, when that differs from closing the wait. */
  onSent?: () => void;
  /**
   * Which mailbox to ask for a sync while waiting: the Outlook or IMAP one (default), or
   * the Gmail one after **Öppna i Gmail** (#125).
   */
  syncWith?: (slug: string) => Promise<unknown>;
}

/**
 * The member's mailbox is synced (#76), so the CRM sees the send in Skickat by itself
 * (#81), whichever mail program they press Send in. Instead of asking **Har du skickat
 * mejlet?**, the dialog waits and says when the email turned up. The CRM never sends (R1):
 * it only reads Skickat.
 */
export function SentWatch({
  draftId,
  contactId,
  onDone,
  onSent,
  syncWith = syncNow,
}: SentWatchProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const refreshAfterDraft = useRefreshAfterDraft(contactId);
  const [timedOut, setTimedOut] = useState(false);

  const draft = useQuery({
    queryKey: draftKey(slug, draftId),
    queryFn: () => fetchDraft(slug, draftId),
    refetchInterval: (query) =>
      query.state.data?.status === 'sent' || timedOut ? false : WATCH_POLL_MS,
  });
  const sent = draft.data?.status === 'sent';
  const waiting = !sent && !timedOut;

  useEffect(() => {
    const timer = window.setTimeout(() => setTimedOut(true), WATCH_LIMIT_MS);
    return () => window.clearTimeout(timer);
  }, []);

  // Ask for a sync now and then, so the email shows up in seconds rather than at the
  // next scheduled sync. A refusal (429, a paused mailbox) only means waiting longer.
  useEffect(() => {
    if (!waiting) return undefined;
    const nudge = () => void syncWith(slug).catch(() => undefined);
    nudge();
    const timer = window.setInterval(nudge, WATCH_SYNC_MS);
    return () => window.clearInterval(timer);
  }, [waiting, slug, syncWith]);

  // The contact's status, timeline and next follow-up changed with the send.
  const refreshed = useRef(false);
  useEffect(() => {
    if (!sent || refreshed.current) return;
    refreshed.current = true;
    void refreshAfterDraft();
  }, [sent, refreshAfterDraft]);

  const mark = useMutation({
    mutationFn: () => markDraftSent(slug, draftId),
    onSuccess: ({ draft: marked }) => queryClient.setQueryData(draftKey(slug, draftId), marked),
  });

  if (sent) {
    const at = draft.data?.sent_at
      ? new Intl.DateTimeFormat(intlLocale(), { timeStyle: 'short' }).format(
          new Date(draft.data.sent_at),
        )
      : '';
    return (
      <div className="compose__confirm" role="status">
        <p>
          {draft.data?.match_method === 'manual'
            ? t('mail.detectSent.marked')
            : t('mail.detectSent.detected', { time: at })}
        </p>
        <button type="button" className="button button--primary" onClick={onSent ?? onDone}>
          {t('mail.compose.done')}
        </button>
      </div>
    );
  }
  return (
    <div className="compose__confirm" role="status" aria-busy={waiting}>
      <p>{timedOut ? t('mail.detectSent.slow') : t('mail.detectSent.watching')}</p>
      <button type="button" className="button button--primary" onClick={onDone}>
        {t('mail.detectSent.close')}
      </button>
      {/* For a send the sync cannot see, such as one from another mailbox. */}
      <button
        type="button"
        className="button"
        disabled={mark.isPending}
        onClick={() => mark.mutate()}
      >
        {t('mail.detectSent.mark')}
      </button>
      {mark.isError && <p role="alert">{t('mail.detectSent.failed')}</p>}
    </div>
  );
}
