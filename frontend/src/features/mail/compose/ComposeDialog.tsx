import { useQuery } from '@tanstack/react-query';
import {
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useToast } from '@/components/toast/Toast';
import { syncGmailNow } from '@/features/mail/gmail/api';
import { type EmailTemplate, previewTemplate, useTemplates } from '@/features/mail/templates/api';
import { PRIVACY_LINK_VARIABLE } from '@/features/mail/privacyLink';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { MAILTO_MAX_LENGTH, mailtoUrl } from '@/lib/mailto';
import { orgPath, useOrg } from '@/org/useOrg';

import {
  type ComposeContext,
  composeKey,
  createDraft,
  type DraftInput,
  fetchComposeContext,
  type OpenMethod,
} from './api';
import { type FallbackAction, FallbackMenu } from './FallbackMenu';
import { GmailLeftOut, gmailLeftOut, type GmailLeftOutValues } from './GmailLeftOut';
import { copyText, downloadFile, isHttpsUrl, openMailto, preopenTab } from './openDraft';
import { isServerDraftNoLink, ServerDraftNotice } from './ServerDraftNotice';
import { SentPrompt } from './SentPrompt';
import { SentWatch } from './SentWatch';
import { useRefreshAfterDraft } from './useRefreshAfterDraft';

import '@/components/records/records.css';
import './compose.css';

export interface ComposeDialogProps {
  contactId: string;
  /** The deal the dialog was opened from (**Koppla till affär** is preselected). */
  dealId?: string | null;
  /** A template chosen by the caller (follow-ups, #92) instead of the default. */
  templateId?: string | null;
  onClose: () => void;
}

type Action = 'outlook_web' | 'gmail' | FallbackAction;
type Done =
  | { kind: 'outlook'; url: string; opened: boolean; draftId: string }
  // In the Drafts folder of an IMAP mailbox (#126): no link, the mailto fallback.
  | { kind: 'server'; draftId: string; mailtoUrl: string | null }
  /**
   * **Öppna i Gmail** (#124): the compose window. `pasted`: the text did not fit in the
   * link and was copied (null: copying failed, the text is shown to copy by hand).
   */
  | {
      kind: 'gmail';
      url: string;
      opened: boolean;
      draftId: string;
      pasted: boolean | null;
      leftOut: GmailLeftOutValues;
    }
  | { kind: 'eml'; draftId: string }
  | { kind: 'mailto'; draftId: string };

/** Error codes with their own message; anything else is "could not create the draft". */
const SPECIFIC_ERRORS = new Set([
  'reauth',
  'mailbox_not_linked',
  'mailto_too_long',
  'do_not_contact',
  'email_suppressed',
  'rate_limited',
]);

/** The primary button follows the member's **Öppna utkast i** choice. */
const PRIMARY_LABELS = {
  outlook_web: 'mail.compose.primary.outlook_web',
  gmail: 'mail.compose.primary.gmail',
  eml: 'mail.compose.primary.eml',
  mailto: 'mail.compose.primary.mailto',
} as const;

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])';

/** The **Första kontakt** default in the contact's language, else in any language. */
export function defaultTemplate(
  templates: EmailTemplate[],
  language: string,
): EmailTemplate | undefined {
  const defaults = templates.filter((t) => t.purpose === 'outreach' && t.is_default);
  return defaults.find((t) => t.language === language) ?? defaults[0];
}

function timeAgo(iso: string): string {
  const hours = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 3_600_000));
  const format = new Intl.RelativeTimeFormat('sv', { numeric: 'auto' });
  return hours < 24 ? format.format(-hours, 'hour') : format.format(-Math.round(hours / 24), 'day');
}

function newId(): string {
  return globalThis.crypto.randomUUID();
}

/**
 * **Nytt e-postutkast** (#75): pick a template, adjust the text and open the prepared
 * email in the member's own mail program. **There is no Send button**: the person
 * reviews the draft and sends it themselves (R1).
 */
export function ComposeDialog({
  contactId,
  dealId = null,
  templateId,
  onClose,
}: ComposeDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const context = useQuery({
    queryKey: composeKey(organization.slug, contactId, dealId),
    queryFn: () => fetchComposeContext(organization.slug, contactId, dealId),
    // Always fresh: another member may have prepared a draft a minute ago.
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
  const templates = useTemplates(false);

  if (context.data && templates.data) {
    return (
      <ComposeForm
        context={context.data}
        templates={templates.data}
        initialDealId={dealId}
        initialTemplateId={templateId ?? null}
        onClose={onClose}
      />
    );
  }
  const failed = context.isError || templates.isError;
  return (
    <DialogFrame onRequestClose={onClose}>
      {failed ? (
        <p role="alert">{t('mail.compose.loadFailed')}</p>
      ) : (
        <p role="status">{t('mail.compose.loading')}</p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('mail.compose.cancel')}
        </button>
      </div>
    </DialogFrame>
  );
}

/** The modal: labelled, focus kept inside, Esc asks to close. */
function DialogFrame({
  onRequestClose,
  children,
}: {
  onRequestClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  const dialog = useRef<HTMLDivElement>(null);

  useEffect(() => {
    dialog.current?.focus();
  }, []);

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.stopPropagation();
      onRequestClose();
      return;
    }
    if (event.key !== 'Tab' || !dialog.current) return;
    const items = [...dialog.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === dialog.current)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialog}
        className="dialog compose"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <h2 id={titleId} className="compose__title">
          {t('mail.compose.title')}
        </h2>
        {children}
      </div>
    </div>
  );
}

interface ComposeFormProps {
  context: ComposeContext;
  templates: EmailTemplate[];
  initialDealId: string | null;
  initialTemplateId: string | null;
  onClose: () => void;
}

function ComposeForm({
  context,
  templates,
  initialDealId,
  initialTemplateId,
  onClose,
}: ComposeFormProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const slug = organization.slug;
  const { contact, mailbox } = context;
  // An IMAP mailbox (#126): "in my own mailbox" is its Drafts folder, with nothing to open.
  const imap = mailbox.provider === 'imap';
  const refreshAfterDraft = useRefreshAfterDraft(contact.id);
  const [overrideReason, setOverrideReason] = useState('');
  const ids = {
    override: useId(),
    overrideTitle: useId(),
    to: useId(),
    template: useId(),
    deal: useId(),
    subject: useId(),
    body: useId(),
    manual: useId(),
  };

  const [to, setTo] = useState(contact.emails[0] ?? '');
  const [cc, setCc] = useState<string[]>([]);
  const [templateId, setTemplateId] = useState(
    () => initialTemplateId ?? defaultTemplate(templates, contact.preferred_language)?.id ?? '',
  );
  const [dealId, setDealId] = useState(
    initialDealId && context.deals.some((d) => d.id === initialDealId) ? initialDealId : '',
  );
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [missing, setMissing] = useState<string[]>([]);
  const [dirty, setDirty] = useState(false);
  const [pendingTemplate, setPendingTemplate] = useState<string | null>(null);
  const [confirmClose, setConfirmClose] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ code: string; action: Action; cause: unknown } | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [manualCopy, setManualCopy] = useState<string | null>(null);
  // After copying: the draft the member may already have sent from another program.
  const [copiedDraftId, setCopiedDraftId] = useState<string | null>(null);
  // One id per text and way of opening: a repeated click is idempotent on the server,
  // an edited text is a new draft.
  const draftIds = useRef(new Map<string, string>());
  const rendering = useRef(0);

  async function applyTemplate(id: string, deal: string) {
    const template = templates.find((item) => item.id === id);
    if (!template) return;
    const ticket = ++rendering.current;
    try {
      const preview = await previewTemplate(slug, {
        subject: template.subject,
        body: template.body,
        contact_id: contact.id,
        deal_id: deal || null,
      });
      if (ticket !== rendering.current) return; // a later choice won
      setSubject(preview.subject);
      setBody(preview.body_text);
      setMissing(preview.missing);
      setDirty(false);
    } catch {
      if (ticket === rendering.current) setMissing([]);
    }
  }

  // The first template is rendered once, when the dialog opens.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    void applyTemplate(templateId, dealId);
  });

  function chooseTemplate(id: string) {
    if (id && dirty && (subject.trim() || body.trim())) {
      setPendingTemplate(id);
      return;
    }
    setTemplateId(id);
    void applyTemplate(id, dealId);
  }

  function chooseDeal(id: string) {
    setDealId(id);
    // The deal's variables ({affar.namn}) follow, as long as the text is untouched.
    if (!dirty) void applyTemplate(templateId, id);
  }

  function requestClose() {
    if (dirty && !done) setConfirmClose(true);
    else onClose();
  }

  function draftInput(method: OpenMethod): DraftInput {
    const reason = contact.do_not_contact ? overrideReason.trim() : '';
    const key = JSON.stringify([method, to, cc, subject, body, templateId, dealId, reason]);
    let id = draftIds.current.get(key);
    if (!id) {
      id = newId();
      draftIds.current.set(key, id);
    }
    return {
      draft_id: id,
      contact_id: contact.id,
      to: [to],
      cc,
      subject,
      body_text: body,
      template_id: templateId || null,
      deal_id: dealId || null,
      open_method: method,
      ...(reason ? { override_reason: reason } : {}),
    };
  }

  async function run(action: Action) {
    setBusy(true);
    setError(null);
    setManualCopy(null);
    setCopiedDraftId(null);
    // Before the first await, or the browser blocks the new tab.
    const tab = (action === 'outlook_web' && !imap) || action === 'gmail' ? preopenTab() : null;
    const method: OpenMethod =
      action === 'copyText' || action === 'copyRecipients' ? 'clipboard' : action;
    try {
      const result = await createDraft(slug, draftInput(method));
      // The page behind the dialog: the waiting draft and "Utkast skapat" (#351).
      void refreshAfterDraft();
      if (action === 'outlook_web' && isServerDraftNoLink(result)) {
        tab?.close();
        setDone({ kind: 'server', draftId: result.draft_id, mailtoUrl: result.mailto_url ?? null });
      } else if (action === 'outlook_web') {
        const url = result.url && isHttpsUrl(result.url) ? result.url : '';
        const openedTab = tab !== null && url !== '' && tab.navigate(url);
        if (!openedTab) tab?.close();
        setDone({ kind: 'outlook', url, opened: openedTab, draftId: result.draft_id });
      } else if (action === 'gmail') {
        const url = result.gmail_url && isHttpsUrl(result.gmail_url) ? result.gmail_url : '';
        const openedTab = tab !== null && url !== '' && tab.navigate(url);
        if (!openedTab) tab?.close();
        let pasted: boolean | null = false;
        if (result.gmail_body_in_url === false) {
          // Too long for the link: the window has recipients and subject, the text is
          // pasted by the member.
          pasted = await copyText(result.clipboard?.body ?? body);
          if (pasted) toast({ message: t('mobile.draft.copied') });
          else pasted = null;
        }
        setDone({
          kind: 'gmail',
          url,
          opened: openedTab,
          draftId: result.draft_id,
          pasted,
          leftOut: gmailLeftOut(result, subject),
        });
      } else if (action === 'eml') {
        if (result.eml_url) downloadFile(result.eml_url);
        setDone({ kind: 'eml', draftId: result.draft_id });
      } else if (action === 'mailto') {
        if (!result.mailto_url) {
          setError({ code: 'mailto_too_long', action, cause: null });
        } else {
          openMailto(result.mailto_url);
          setDone({ kind: 'mailto', draftId: result.draft_id });
        }
      } else {
        const clip = result.clipboard;
        const text =
          action === 'copyText'
            ? `${clip?.subject_line ?? subject}\n\n${clip?.body ?? body}`
            : [clip?.recipients ?? to, clip?.cc ?? cc.join(', ')].filter(Boolean).join(', ');
        if (await copyText(text)) toast({ message: t('mail.compose.copied') });
        else setManualCopy(text);
        setCopiedDraftId(result.draft_id);
      }
    } catch (caught) {
      tab?.close();
      setError({
        code: caught instanceof ApiError ? caught.code : 'unknown',
        action,
        cause: caught,
      });
    } finally {
      setBusy(false);
    }
  }

  const settingsLink = (
    <Link to={orgPath(slug, '/settings/email')} onClick={onClose}>
      {t('mail.compose.settingsLink')}
    </Link>
  );
  const primary = context.default_open_method;
  const incomplete =
    !to || (contact.do_not_contact && !overrideReason.trim()) || !subject.trim() || !body.trim();
  const mailtoTooLong =
    mailtoUrl(to, subject, body).length +
      (cc.length ? 4 + encodeURIComponent(cc.join(',')).length : 0) >
    MAILTO_MAX_LENGTH;
  const primaryDisabled =
    busy ||
    incomplete ||
    (primary === 'outlook_web' && mailbox.state !== 'linked') ||
    // Gmail needs no mailbox here: a compose window in the member's own browser (#124).
    (primary === 'mailto' && mailtoTooLong);

  if (done) {
    return (
      <DialogFrame onRequestClose={onClose}>
        <div className="compose__done" role="status">
          {done.kind === 'outlook' && (
            <>
              <p>{t('mail.compose.created')}</p>
              {done.url && (
                <a href={done.url} target="_blank" rel="noopener noreferrer">
                  {done.opened ? t('mail.compose.openAgain') : t('mail.compose.openBlocked')}
                </a>
              )}
            </>
          )}
          {done.kind === 'server' && <ServerDraftNotice mailtoUrl={done.mailtoUrl} />}
          {done.kind === 'gmail' && (
            <>
              {done.opened && <p>{t('mail.compose.gmailOpened')}</p>}
              {done.url && (
                <a href={done.url} target="_blank" rel="noopener noreferrer">
                  {done.opened
                    ? t('mail.compose.gmailOpenAgain')
                    : t('mail.compose.gmailOpenBlocked')}
                </a>
              )}
              {done.pasted !== false && <p>{t('mail.compose.gmailPaste')}</p>}
              <GmailLeftOut {...done.leftOut} />
            </>
          )}
          {done.kind === 'eml' && <p>{t('mail.compose.downloaded')}</p>}
          {done.kind === 'mailto' && <p>{t('mail.compose.mailtoOpened')}</p>}
        </div>
        {done.kind === 'gmail' && done.pasted === null && (
          <div className="compose__manual">
            <label htmlFor={ids.manual}>{t('mail.compose.copyManual')}</label>
            <textarea
              id={ids.manual}
              readOnly
              rows={4}
              value={body}
              onFocus={(event) => event.target.select()}
            />
          </div>
        )}
        {done.kind === 'gmail' && mailbox.gmail_detects_sent ? (
          // The Gmail metadata sync (#125) sees the send in Skickat by itself.
          <SentWatch
            draftId={done.draftId}
            contactId={contact.id}
            onDone={onClose}
            syncWith={syncGmailNow}
          />
        ) : done.kind === 'gmail' ? (
          // Without a synced Gmail mailbox the compose window is invisible to the CRM, even
          // with a synced Outlook mailbox: the member says whether it was sent (#124).
          <SentPrompt draftId={done.draftId} contactId={contact.id} onDone={onClose} />
        ) : mailbox.detects_sent ? (
          // The synced mailbox shows the send in Skickat, from any mail program (#81).
          <SentWatch draftId={done.draftId} contactId={contact.id} onDone={onClose} />
        ) : done.kind === 'outlook' && !imap ? (
          <div className="dialog__actions">
            <button type="button" className="button button--primary" onClick={onClose}>
              {t('mail.compose.done')}
            </button>
          </div>
        ) : (
          // Without a synced mailbox the CRM cannot see the send by itself (#81).
          <SentPrompt draftId={done.draftId} contactId={contact.id} onDone={onClose} />
        )}
      </DialogFrame>
    );
  }

  const recent = context.recent_drafts[0];
  return (
    <DialogFrame onRequestClose={requestClose}>
      <p className="compose__contact">
        {contact.name}
        {contact.company && <span className="compose__muted"> · {contact.company.name}</span>}
      </p>
      {recent && (
        <p className="compose__warning" role="status">
          {t('mail.compose.recentDraft', {
            name: recent.user_name,
            when: timeAgo(recent.created_at),
          })}
        </p>
      )}
      {contact.do_not_contact && (
        <div className="compose__override" role="group" aria-labelledby={ids.overrideTitle}>
          <p id={ids.overrideTitle} role="alert">
            {t('mail.compose.override.question')}
          </p>
          <label htmlFor={ids.override}>{t('mail.compose.override.reason')}</label>
          <input
            id={ids.override}
            type="text"
            required
            maxLength={500}
            placeholder={t('mail.compose.override.placeholder')}
            value={overrideReason}
            onChange={(event) => setOverrideReason(event.target.value)}
          />
        </div>
      )}
      {contact.emails.length === 0 && <p role="alert">{t('mail.compose.noEmail')}</p>}

      <div className="compose__grid">
        <span className="compose__label">{t('mail.compose.from')}</span>
        <div>
          {primary === 'gmail' && (
            <span>{t('fields.membership_mail_preference.default_open_method.gmail')}</span>
          )}
          {primary !== 'gmail' && mailbox.state === 'linked' && (
            <span>{mailbox.email_address}</span>
          )}
          {primary !== 'gmail' && mailbox.state === 'needs_reauth' && (
            <p className="compose__hint">
              {mailbox.email_address}: {t('mail.lifecycle.reauthBanner')} {settingsLink}
            </p>
          )}
          {primary !== 'gmail' && mailbox.state === 'none' && (
            <p className="compose__hint">
              {t('mail.compose.connectHint')} {settingsLink}
            </p>
          )}
        </div>

        <label className="compose__label" htmlFor={ids.to}>
          {t('mail.compose.to')}
        </label>
        <select
          id={ids.to}
          value={to}
          disabled={contact.emails.length < 2}
          onChange={(event) => setTo(event.target.value)}
        >
          {contact.emails.length === 0 && <option value="">–</option>}
          {contact.emails.map((email) => (
            <option key={email} value={email}>
              {email}
            </option>
          ))}
        </select>

        {context.colleagues.length > 0 && (
          <>
            <span className="compose__label">{t('mail.compose.cc')}</span>
            <fieldset className="compose__cc">
              <legend className="visually-hidden">{t('mail.compose.cc')}</legend>
              {context.colleagues.map((colleague) => (
                <label key={colleague.id}>
                  <input
                    type="checkbox"
                    checked={cc.includes(colleague.email)}
                    onChange={(event) =>
                      setCc((current) =>
                        event.target.checked
                          ? [...current, colleague.email]
                          : current.filter((email) => email !== colleague.email),
                      )
                    }
                  />{' '}
                  {colleague.name} <span className="compose__muted">{colleague.email}</span>
                </label>
              ))}
            </fieldset>
          </>
        )}

        <label className="compose__label" htmlFor={ids.template}>
          {t('mail.compose.template')}
        </label>
        <select
          id={ids.template}
          value={templateId}
          onChange={(event) => chooseTemplate(event.target.value)}
        >
          <option value="">{t('mail.compose.noTemplate')}</option>
          {templates.map((template) => (
            <option key={template.id} value={template.id}>
              {template.name}
            </option>
          ))}
        </select>

        {context.deals.length > 0 && (
          <>
            <label className="compose__label" htmlFor={ids.deal}>
              {t('mail.compose.deal')}
            </label>
            <select
              id={ids.deal}
              value={dealId}
              onChange={(event) => chooseDeal(event.target.value)}
            >
              <option value="">{t('mail.compose.noDeal')}</option>
              {context.deals.map((deal) => (
                <option key={deal.id} value={deal.id}>
                  {deal.name}
                </option>
              ))}
            </select>
          </>
        )}
      </div>

      {pendingTemplate !== null && (
        <div
          className="compose__confirm"
          role="alertdialog"
          aria-label={t('mail.compose.replaceConfirm')}
        >
          <p>{t('mail.compose.replaceConfirm')}</p>
          <button
            type="button"
            className="button"
            onClick={() => {
              const id = pendingTemplate;
              setPendingTemplate(null);
              setTemplateId(id);
              void applyTemplate(id, dealId);
            }}
          >
            {t('mail.compose.replace')}
          </button>
          <button type="button" className="button" onClick={() => setPendingTemplate(null)}>
            {t('mail.compose.keep')}
          </button>
        </div>
      )}

      <label className="compose__label" htmlFor={ids.subject}>
        {t('mail.compose.subject')}
      </label>
      <input
        id={ids.subject}
        className="compose__subject"
        value={subject}
        maxLength={255}
        onChange={(event) => {
          setSubject(event.target.value);
          setDirty(true);
        }}
      />
      <label className="compose__label" htmlFor={ids.body}>
        {t('mail.compose.body')}
      </label>
      <textarea
        id={ids.body}
        className="compose__body"
        rows={12}
        value={body}
        maxLength={20000}
        onChange={(event) => {
          setBody(event.target.value);
          setDirty(true);
        }}
      />
      {missing.map((key) => (
        <p key={key} className="compose__warning" role="status">
          {key === PRIVACY_LINK_VARIABLE
            ? t('mail.templates.privacyLinkMissing')
            : t('mail.compose.missing', { variable: `{${key}}` })}
        </p>
      ))}

      <ul className="compose__help">
        {primary === 'gmail' ? (
          <li>{t('mail.compose.helpReviewGmail')}</li>
        ) : (
          <>
            <li>{imap ? t('mail.imap.helpReview') : t('mail.compose.helpReview')}</li>
            <li>{imap ? t('mail.imap.helpSignature') : t('mail.compose.helpSignature')}</li>
          </>
        )}
        <li>{t('mail.compose.helpVisible')}</li>
      </ul>

      {error && (
        <p role="alert" className="compose__error">
          {error.code === 'reauth' && (
            <>
              {t('mail.lifecycle.reauthBanner')} {settingsLink}
            </>
          )}
          {error.code === 'mailbox_not_linked' && (
            <>
              {t('mail.compose.connectHint')} {settingsLink}
            </>
          )}
          {error.code === 'mailto_too_long' && t('mail.compose.mailtoTooLong')}
          {(error.code === 'do_not_contact' || error.code === 'rate_limited') &&
            errorMessage({ code: error.code })}
          {error.code === 'email_suppressed' && t('mail.compose.suppressed')}
          {!SPECIFIC_ERRORS.has(error.code) &&
            (error.action === 'outlook_web'
              ? imap
                ? t('mail.imap.draftFailed')
                : t('mail.compose.failed')
              : t('mail.compose.failedOther'))}
        </p>
      )}
      {manualCopy !== null && (
        <div className="compose__manual">
          <label htmlFor={ids.manual}>{t('mail.compose.copyManual')}</label>
          <textarea
            id={ids.manual}
            readOnly
            rows={4}
            value={manualCopy}
            onFocus={(event) => event.target.select()}
          />
        </div>
      )}

      {copiedDraftId !== null &&
        (mailbox.detects_sent ? (
          <SentWatch
            key={copiedDraftId}
            draftId={copiedDraftId}
            contactId={contact.id}
            onDone={() => setCopiedDraftId(null)}
            onSent={onClose}
          />
        ) : (
          <SentPrompt
            key={copiedDraftId}
            draftId={copiedDraftId}
            contactId={contact.id}
            onDone={() => setCopiedDraftId(null)}
            onSent={onClose}
          />
        ))}

      {confirmClose ? (
        <div
          className="compose__confirm"
          role="alertdialog"
          aria-label={t('mail.compose.closeConfirm')}
        >
          <p>{t('mail.compose.closeConfirm')}</p>
          <button type="button" className="button button--danger" onClick={onClose}>
            {t('mail.compose.closeDiscard')}
          </button>
          <button type="button" className="button" onClick={() => setConfirmClose(false)}>
            {t('mail.compose.closeStay')}
          </button>
        </div>
      ) : (
        <div className="dialog__actions compose__actions">
          <button type="button" className="button" onClick={requestClose}>
            {t('mail.compose.cancel')}
          </button>
          <FallbackMenu
            disabled={busy || incomplete}
            mailtoTooLong={mailtoTooLong}
            onSelect={(action) => void run(action)}
          />
          <button
            type="button"
            className="button button--primary"
            disabled={primaryDisabled}
            onClick={() => void run(primary)}
          >
            {imap && primary === 'outlook_web'
              ? t('mail.imap.primary')
              : t(PRIMARY_LABELS[primary])}
          </button>
        </div>
      )}
    </DialogFrame>
  );
}
