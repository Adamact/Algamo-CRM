import { useTranslation } from 'react-i18next';

import type { DraftResult } from './api';

/** The server's clipboard subject line reads "Ämne: …" (src/crm/mail/drafts.py). */
const SUBJECT_PREFIX = /^Ämne:\s*/;

/**
 * What a Gmail compose link (#124) had to leave out when not even the recipients and the
 * subject fit in it: the Cc (then To) recipients that did not fit, and the subject when it
 * did not. Empty when everything but the text is in the link.
 */
export interface GmailLeftOutValues {
  recipients: string[];
  subject: string | null;
}

export function gmailLeftOut(result: DraftResult, fallbackSubject = ''): GmailLeftOutValues {
  const subject =
    result.gmail_subject_in_url === false
      ? (result.clipboard?.subject_line ?? '').replace(SUBJECT_PREFIX, '') || fallbackSubject
      : null;
  return { recipients: result.gmail_missing_recipients ?? [], subject };
}

/** "Lägg till dem själv i Gmail: …": nothing is left out silently. */
export function GmailLeftOut({ recipients, subject }: GmailLeftOutValues) {
  const { t } = useTranslation();
  if (recipients.length === 0 && subject === null) return null;
  return (
    <>
      {recipients.length > 0 && (
        <p role="note">
          {t('mail.compose.gmailMissingRecipients', { list: recipients.join(', ') })}
        </p>
      )}
      {subject !== null && <p role="note">{t('mail.compose.gmailMissingSubject', { subject })}</p>}
    </>
  );
}
