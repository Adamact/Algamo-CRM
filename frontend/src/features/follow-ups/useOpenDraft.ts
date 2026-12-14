import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type DraftUnavailableReason,
  type FollowUp,
  type FollowUpDraftResult,
  openFollowUpDraft,
} from '@/api/followUps';
import { useToast } from '@/components/toast/Toast';
import { fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { fetchMailPreferences, mailPreferencesKey } from '@/features/mail/compose/api';
import { gmailLeftOut, type GmailLeftOutValues } from '@/features/mail/compose/GmailLeftOut';
import {
  copyText,
  downloadFile,
  isHttpsUrl,
  openMailto,
  type PreopenedTab,
  preopenTab,
} from '@/features/mail/compose/openDraft';
import { isServerDraftNoLink } from '@/features/mail/compose/ServerDraftNotice';
import { useRefreshAfterDraft } from '@/features/mail/compose/useRefreshAfterDraft';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { MAILTO_MAX_LENGTH, mailtoUrl } from '@/lib/mailto';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { useOrg } from '@/org/useOrg';

import { useFollowUpMutations } from './useFollowUpMutations';

/**
 * Carried by every **Öppna utkast** button: the queue's `o` key (useQueueKeyboard) and the
 * action menu's clicks the button of the active row, so the draft opens from a user
 * action and the browser allows the new tab.
 */
export const OPEN_DRAFT_ATTRIBUTE = 'data-open-draft';

/** The tooltip of a disabled **Öppna utkast**, and the message of the same API error. */
export const DRAFT_REASON_KEYS = {
  no_email: 'followUps.draft.noEmail',
  no_contact: 'followUps.draft.noContact',
  do_not_contact: 'followUps.draft.doNotContact',
  choose_recipient: 'followUps.draft.chooseRecipient',
  contact_deleted: 'followUps.draft.contactDeleted',
} as const satisfies Record<DraftUnavailableReason, string>;

function isReason(code: string): code is DraftUnavailableReason {
  return Object.hasOwn(DRAFT_REASON_KEYS, code);
}

/** Where the open draft is, once the server has prepared it. */
export type DraftStep =
  | { kind: 'idle' }
  | { kind: 'busy' }
  /** `409 missing_values`: "Saknar värde: … Öppna ändå?" */
  | { kind: 'missing'; missing: string[] }
  /** The Outlook draft exists but its tab could not be opened: a link instead. */
  | { kind: 'outlook'; result: FollowUpDraftResult; url: string }
  /** In the Drafts folder of the member's IMAP mailbox (#126): nothing to open here. */
  | { kind: 'server'; result: FollowUpDraftResult }
  /** No Outlook draft: the mailto link or the .eml, then "Har du skickat mejlet?". */
  | { kind: 'fallback'; result: FollowUpDraftResult; delivered: Delivered; gmail?: GmailOpened };

/**
 * What was opened without an Outlook draft. `paste`: a phone, and the text is too long
 * for a mailto link: copy it and open an empty message to the contact (#132). `gmail`:
 * the Gmail compose window (#124).
 */
export type Delivered = 'mailto' | 'eml' | 'paste' | 'gmail' | null;

/**
 * **Öppna i Gmail** (#124): whether the tab opened, and for a text too long for the link
 * whether it was copied (`pasted` true), could not be copied (null) or was in the link
 * (false). `leftOut`: recipients (and the subject) that did not fit in the link either.
 */
export interface GmailOpened {
  url: string;
  opened: boolean;
  pasted: boolean | null;
  leftOut: GmailLeftOutValues;
}

/** The server's clipboard subject line reads "Ämne: …" (src/crm/mail/drafts.py). */
const SUBJECT_PREFIX = /^Ämne:\s*/;

/**
 * A short mailto link for the `paste` route: the recipients and the subject, no body
 * (the body is what does not fit). Only the recipients if even that is too long.
 */
export function pasteMailto(result: FollowUpDraftResult): string {
  const to = result.clipboard?.recipients ?? '';
  const subject = (result.clipboard?.subject_line ?? '').replace(SUBJECT_PREFIX, '');
  const url = mailtoUrl(to, subject, '');
  return url.length <= MAILTO_MAX_LENGTH ? url : mailtoUrl(to, '', '');
}

/** Five minutes: a member rarely changes their mailbox or **Öppna utkast i** mid-queue. */
const MAIL_STATE_STALE_MS = 5 * 60 * 1000;

/**
 * **Öppna utkast** for one follow-up (#92), with the compose dialog's open handling
 * (#75): the server picks the template and the member's open method; Outlook on the web
 * opens in a tab that is opened in the click itself (a popup blocker allows only that),
 * otherwise the mailto link or the .eml download follows. The CRM never sends (R1): the
 * member reviews the draft and presses Send in their own mail program.
 */
export function useOpenDraft(
  followUp: Pick<FollowUp, 'id'>,
  enabled = true,
  /** Another endpoint that prepares the draft, such as an offert's **Förbered e-post** (#121). */
  prepare?: (openAnyway: boolean) => Promise<FollowUpDraftResult>,
) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const { refresh } = useFollowUpMutations();
  // The contact is not known here: every contact's waiting drafts are refreshed.
  const refreshAfterDraft = useRefreshAfterDraft();
  const [step, setStep] = useState<DraftStep>({ kind: 'idle' });
  const inFlight = useRef(false);
  // A phone cannot open an .eml as a draft (#132): mailto, or copy and paste.
  const isMobile = useMediaQuery(MOBILE_QUERY);

  const preferences = useQuery({
    queryKey: mailPreferencesKey(slug),
    queryFn: () => fetchMailPreferences(slug),
    staleTime: MAIL_STATE_STALE_MS,
    retry: false,
    enabled,
  });
  const account = useQuery({
    queryKey: mailAccountKey(slug),
    queryFn: () => fetchMailAccount(slug),
    staleTime: MAIL_STATE_STALE_MS,
    retry: false,
    enabled,
  });

  const method = preferences.data?.default_open_method ?? 'outlook_web';

  /** Whether the answer opens in a new tab (Outlook or Gmail), so it is opened in the click. */
  function expectsTab(): boolean {
    // Gmail's compose window needs no mailbox (#124).
    if (method === 'gmail') return true;
    if (method !== 'outlook_web') return false;
    const card = account.data;
    // Not known yet: assume the mailbox; an unused tab is closed again.
    return card ? card.linked_here && !card.needs_reauth : true;
  }

  function failed(caught: unknown) {
    const code = caught instanceof ApiError ? caught.code : 'unknown';
    if (code === 'missing_values' && caught instanceof ApiError) {
      const missing = Array.isArray(caught.details.missing)
        ? caught.details.missing.map(String)
        : [];
      setStep({ kind: 'missing', missing });
      return;
    }
    setStep({ kind: 'idle' });
    // The app's own toast already says "För många förfrågningar" (#109).
    if (code === 'rate_limited') return;
    if (code === 'draft_in_progress') {
      // Another click (or tab) is still preparing this follow-up's draft.
      toast({ message: t('followUps.draft.inProgress') });
      return;
    }
    if (isReason(code)) {
      toast({ message: t(DRAFT_REASON_KEYS[code]) });
    } else if (code === 'follow_up_state') {
      // Handled by someone else, or the earlier draft was sent in the meantime.
      toast({ message: t('followUps.draft.notOpen') });
    } else if (code === 'not_found') {
      toast({ message: errorMessage({ code }) });
    } else {
      toast({ message: t('followUps.draft.failed') });
      return;
    }
    // The row has changed since the page loaded: show it as it is now.
    void refresh();
  }

  async function deliverGmail(result: FollowUpDraftResult, tab: PreopenedTab | null) {
    const url = result.gmail_url && isHttpsUrl(result.gmail_url) ? result.gmail_url : '';
    const opened = tab !== null && url !== '' && tab.navigate(url);
    if (!opened) tab?.close();
    let pasted: boolean | null = false;
    if (result.gmail_body_in_url === false) {
      // The link has the recipients and the subject; the member pastes the text.
      pasted = await copyText(result.clipboard?.body ?? '');
      if (pasted) toast({ message: t('mobile.draft.copied') });
      else pasted = null;
    }
    // Invisible to the CRM: "Har du skickat mejlet?" follows (#124).
    setStep({
      kind: 'fallback',
      result,
      delivered: 'gmail',
      gmail: { url, opened, pasted, leftOut: gmailLeftOut(result) },
    });
  }

  function deliver(result: FollowUpDraftResult, tab: PreopenedTab | null) {
    if (isServerDraftNoLink(result)) {
      tab?.close();
      setStep({ kind: 'server', result });
      return;
    }
    if (result.open_method === 'gmail') {
      void deliverGmail(result, tab);
      return;
    }
    if (result.open_method === 'outlook_web') {
      const url = result.url && isHttpsUrl(result.url) ? result.url : '';
      const opened = tab !== null && url !== '' && tab.navigate(url);
      if (opened) {
        toast({
          message: result.reused ? t('followUps.draft.reopened') : t('followUps.draft.opened'),
        });
        setStep({ kind: 'idle' });
        return;
      }
      tab?.close();
      setStep({ kind: 'outlook', result, url });
      return;
    }
    tab?.close();
    let delivered: Delivered = null;
    if (isMobile && result.open_method !== 'clipboard') {
      if (result.mailto_url) {
        openMailto(result.mailto_url);
        delivered = 'mailto';
      } else {
        delivered = 'paste';
      }
    } else if (result.open_method === 'mailto' && result.mailto_url) {
      openMailto(result.mailto_url);
      delivered = 'mailto';
    } else if (result.open_method !== 'clipboard' && result.eml_url) {
      // Too long for a mailto link, or the member's choice: the unsent .eml.
      downloadFile(result.eml_url);
      delivered = 'eml';
    }
    setStep({ kind: 'fallback', result, delivered });
  }

  async function request(tab: PreopenedTab | null, openAnyway: boolean) {
    let result: FollowUpDraftResult;
    try {
      result = prepare
        ? await prepare(openAnyway)
        : await openFollowUpDraft(slug, followUp.id, openAnyway);
    } catch (caught) {
      tab?.close();
      failed(caught);
      return;
    }
    deliver(result, tab);
    // "Utkast öppnat" on the row and the entry on the timeline, and the contact page's
    // **Utkast – ej skickat ännu** (#351).
    void refreshAfterDraft();
  }

  /**
   * Call it synchronously from a click or a key press, never after an `await`: the
   * Outlook tab must be opened while the browser still counts the user's action.
   */
  function open(openAnyway = false) {
    if (inFlight.current) return; // a double click prepares one draft
    inFlight.current = true;
    const tab = expectsTab() ? preopenTab() : null;
    setStep({ kind: 'busy' });
    void request(tab, openAnyway).finally(() => {
      inFlight.current = false;
    });
  }

  function close() {
    setStep({ kind: 'idle' });
  }

  /** The member's **Öppna utkast i**: the button reads "Öppna i Gmail" for `gmail`. */
  return { step, open, close, refresh, method };
}
