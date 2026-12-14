import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { FollowUp, FollowUpDraftResult, QueueDraftState } from '@/api/followUps';
import { useToast } from '@/components/toast/Toast';
import { connectUrl } from '@/features/mail/api';
import { GmailLeftOut } from '@/features/mail/compose/GmailLeftOut';
import { copyText, downloadFile } from '@/features/mail/compose/openDraft';
import { SentPrompt } from '@/features/mail/compose/SentPrompt';
import { SentWatch } from '@/features/mail/compose/SentWatch';
import { ServerDraftNotice } from '@/features/mail/compose/ServerDraftNotice';
import {
  fetchGmailCard,
  gmailCardKey,
  gmailDetectsSent,
  syncGmailNow,
} from '@/features/mail/gmail/api';
import { fetchImapCard, imapCardKey } from '@/features/mail/imap/api';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { useOrg } from '@/org/useOrg';
import { useFocusTrap } from '@/lib/useFocusTrap';

import {
  type Delivered,
  DRAFT_REASON_KEYS,
  type GmailOpened,
  OPEN_DRAFT_ATTRIBUTE,
  pasteMailto,
  useOpenDraft,
} from './useOpenDraft';

import '@/components/records/records.css';
import '@/features/mail/compose/compose.css';
import './follow-ups.css';

interface OpenDraftButtonProps {
  followUp: Pick<FollowUp, 'id' | 'contact_id'>;
  /**
   * From the queue row (#92). Without it the button is enabled and the server answers
   * with the reason (no email, no contact, Kontakta inte) if there is one.
   */
  draft?: QueueDraftState;
}

/**
 * **Öppna utkast** (#92, key `o`): one click prepares this attempt's follow-up from its
 * template and opens it in the member's own mail program. **There is no Send**: the
 * member reviews the draft and sends it themselves (R1), one contact at a time (R9).
 */
export function OpenDraftButton({ followUp, draft }: OpenDraftButtonProps) {
  const { t } = useTranslation();
  const toast = useToast();
  const reasonId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const reason = draft && !draft.available ? draft.reason : null;
  const { step, open, close, refresh, method } = useOpenDraft(followUp, draft?.available !== false);

  // Not offered at all for a follow-up the server cannot draft and gives no reason for.
  if (draft && !draft.available && reason === null) return null;
  const reasonText = reason ? t(DRAFT_REASON_KEYS[reason]) : null;

  /** Back to the button, so a keyboard user keeps their place in the queue. */
  function dismiss() {
    close();
    buttonRef.current?.focus();
  }

  function finish() {
    dismiss();
    // "Ja, markera som skickat" schedules the next attempt: the queue moves on.
    void refresh();
  }

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className="button follow-ups__draft"
        {...{ [OPEN_DRAFT_ATTRIBUTE]: '' }}
        disabled={step.kind === 'busy'}
        aria-disabled={reasonText ? true : undefined}
        aria-describedby={reasonText ? reasonId : undefined}
        title={reasonText ?? undefined}
        onClick={() => {
          if (reasonText) toast({ message: reasonText });
          else open();
        }}
      >
        {/* Gmail users (#124): the compose window opens in a new tab. */}
        {method === 'gmail' ? t('followUps.draft.openGmail') : t('followUps.draft.open')}
      </button>
      {reasonText && (
        <span id={reasonId} className="visually-hidden">
          {reasonText}
        </span>
      )}
      {step.kind === 'missing' && (
        <DraftFrame alert onClose={dismiss}>
          <p>{t('followUps.draft.missing', { list: step.missing.join(', ') })}</p>
          <div className="dialog__actions">
            <button type="button" className="button" onClick={dismiss}>
              {t('followUps.cancel')}
            </button>
            {/* A click of its own, so the Outlook tab may open again. */}
            <button type="button" className="button button--primary" onClick={() => open(true)}>
              {t('followUps.draft.openAnyway')}
            </button>
          </div>
        </DraftFrame>
      )}
      {step.kind === 'outlook' && (
        <DraftFrame onClose={finish}>
          <div className="compose__done" role="status">
            <p>{t('followUps.draft.created')}</p>
            {step.url && (
              <a href={step.url} target="_blank" rel="noopener noreferrer">
                {t('mail.compose.openBlocked')}
              </a>
            )}
          </div>
          <div className="dialog__actions">
            <button type="button" className="button button--primary" onClick={finish}>
              {t('mail.compose.done')}
            </button>
          </div>
        </DraftFrame>
      )}
      {step.kind === 'server' && (
        <DraftFrame onClose={finish}>
          <ServerDraftSteps
            result={step.result}
            contactId={followUp.contact_id ?? ''}
            onDone={finish}
          />
        </DraftFrame>
      )}
      {step.kind === 'fallback' && (
        <DraftFrame onClose={finish}>
          <FallbackSteps
            result={step.result}
            delivered={step.delivered}
            gmail={step.gmail}
            contactId={followUp.contact_id ?? ''}
            onDone={finish}
          />
        </DraftFrame>
      )}
    </>
  );
}

/** The modal around a step: labelled, focused when it opens, Esc closes it. */
export function DraftFrame({
  alert = false,
  title,
  onClose,
  children,
}: {
  /** A question that needs an answer ("Öppna ändå?"). */
  alert?: boolean;
  /** The heading; **Utkast för uppföljningen** when left out. */
  title?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  const dialog = useRef<HTMLDivElement>(null);
  useEffect(() => {
    dialog.current?.focus();
  }, []);
  // Focus inside, Tab kept in, Escape closes, focus back on close (#286).
  useFocusTrap(dialog, true, onClose);
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialog}
        className="dialog follow-ups__dialog"
        role={alert ? 'alertdialog' : 'dialog'}
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <h2 id={titleId}>{title ?? t('followUps.draft.title')}</h2>
        {children}
      </div>
    </div>
  );
}

/**
 * Without an Outlook draft (no mailbox, an expired connection, or the member's choice):
 * what was opened, **Kopiera text** and the .eml as alternatives, then **Har du skickat
 * mejlet?** (#81). Nothing reads "skickat" until the member says so. On a phone (#132)
 * there is no .eml; a text too long for a mailto link is copied and pasted instead. The
 * Gmail compose window (#124) is invisible to the CRM, so it asks the same question,
 * unless the member's Gmail mailbox is synced here (#125): then it waits for the send.
 */
/**
 * A draft in the IMAP Drafts folder (#126): where it is, the mailto link as a way out,
 * and **Har du skickat mejlet?** until the mailbox's first poll has worked (after that the
 * poll sees the send in Skickat by itself).
 */
export function ServerDraftSteps({
  result,
  contactId,
  onDone,
}: {
  result: FollowUpDraftResult;
  contactId: string;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const imap = useQuery({
    queryKey: imapCardKey(organization.slug),
    queryFn: () => fetchImapCard(organization.slug),
    retry: false,
  });
  const polled = Boolean(imap.data?.account?.last_synced_at);
  return (
    <>
      <div className="compose__done" role="status">
        <ServerDraftNotice mailtoUrl={result.mailto_url} />
      </div>
      {polled ? (
        <div className="dialog__actions">
          <button type="button" className="button button--primary" onClick={onDone}>
            {t('mail.compose.done')}
          </button>
        </div>
      ) : (
        <SentPrompt draftId={result.draft_id} contactId={contactId} onDone={onDone} />
      )}
    </>
  );
}

export function FallbackSteps({
  result,
  delivered,
  gmail,
  contactId,
  onDone,
}: {
  result: FollowUpDraftResult;
  delivered: Delivered;
  gmail?: GmailOpened;
  contactId: string;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const paste = delivered === 'paste' || (gmail !== undefined && gmail.pasted !== false);
  const gmailCard = useQuery({
    queryKey: gmailCardKey(organization.slug),
    queryFn: () => fetchGmailCard(organization.slug),
    retry: false,
    enabled: gmail !== undefined,
  });
  const watchGmail = gmail !== undefined && gmailDetectsSent(gmailCard.data);
  const manualId = useId();
  const [manualCopy, setManualCopy] = useState<string | null>(null);
  const clip = result.clipboard;

  async function copy() {
    // `paste`: the subject is already in the mailto link, only the body is missing.
    const text = paste ? (clip?.body ?? '') : `${clip?.subject_line ?? ''}\n\n${clip?.body ?? ''}`;
    if (await copyText(text)) {
      setManualCopy(null);
      toast({ message: paste ? t('mobile.draft.copied') : t('mail.compose.copied') });
    } else {
      setManualCopy(text);
    }
  }

  return (
    <>
      {result.reconnect && (
        <div className="compose__warning" role="alert">
          <p>{t('followUps.draft.reconnect')}</p>
          <button
            type="button"
            className="button"
            onClick={() => window.location.assign(connectUrl(organization.slug))}
          >
            {t('mail.connect.reconnect')}
          </button>
        </div>
      )}
      <div className="compose__done" role="status">
        {gmail?.opened && <p>{t('mail.compose.gmailOpened')}</p>}
        {gmail && gmail.url !== '' && (
          <a href={gmail.url} target="_blank" rel="noopener noreferrer">
            {gmail.opened ? t('mail.compose.gmailOpenAgain') : t('mail.compose.gmailOpenBlocked')}
          </a>
        )}
        {gmail && gmail.pasted !== false && <p>{t('mail.compose.gmailPaste')}</p>}
        {gmail && <GmailLeftOut {...gmail.leftOut} />}
        {delivered === 'mailto' && <p>{t('mail.compose.mailtoOpened')}</p>}
        {delivered === 'eml' && <p>{t('mail.compose.downloaded')}</p>}
        {delivered === null && <p>{t('followUps.draft.copyHint')}</p>}
        {delivered === 'paste' && <p>{t('mobile.draft.tooLong')}</p>}
      </div>
      <div className="follow-ups__actions">
        {clip && (
          <button
            type="button"
            className={paste ? 'button button--primary' : 'button'}
            onClick={() => void copy()}
          >
            {t('followUps.draft.copyText')}
          </button>
        )}
        {delivered === 'paste' && (
          <a className="button" href={pasteMailto(result)}>
            {t('mobile.draft.openMail')}
          </a>
        )}
        {delivered !== 'eml' && delivered !== 'gmail' && !isMobile && result.eml_url && (
          <button
            type="button"
            className="button"
            title={t('mail.compose.emlHint')}
            onClick={() => downloadFile(result.eml_url ?? '')}
          >
            {t('mail.compose.eml')}
          </button>
        )}
      </div>
      {manualCopy !== null && (
        <div className="compose__manual">
          <label htmlFor={manualId}>{t('mail.compose.copyManual')}</label>
          <textarea
            id={manualId}
            readOnly
            rows={4}
            value={manualCopy}
            onFocus={(event) => event.target.select()}
          />
        </div>
      )}
      {watchGmail ? (
        <SentWatch
          draftId={result.draft_id}
          contactId={contactId}
          onDone={onDone}
          syncWith={syncGmailNow}
        />
      ) : (
        <SentPrompt draftId={result.draft_id} contactId={contactId} onDone={onDone} />
      )}
    </>
  );
}
