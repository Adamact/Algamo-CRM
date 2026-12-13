import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  changeQuoteStatus,
  newQuoteVersion,
  prepareQuoteDraft,
  type Quote,
  type QuoteAction,
  type QuoteDraftResult,
  type QuoteStatusChange,
} from '@/api/quotes';
import { useToast } from '@/components/toast/Toast';
import { DraftFrame, FallbackSteps, ServerDraftSteps } from '@/features/follow-ups/OpenDraftButton';
import { useOpenDraft } from '@/features/follow-ups/useOpenDraft';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import { useQuotePdfs } from './QuotePdfSection';

interface QuoteStatusActionsProps {
  quote: Quote;
  /** The "Giltig till" offered when an expired quote is sent again (YYYY-MM-DD). */
  resendValidUntil: string;
  /** The quote after a status change (with its toast), or the new version (`created`). */
  onChanged: (quote: Quote, created: boolean, message?: string) => Promise<void>;
  /** Someone else changed the quote first (409 `stale_write`). */
  onConflict: () => void;
}

type Asking = 'accept' | 'reject' | 'resend' | null;

const SEND_ACTIONS = {
  send: 'send',
  accept: 'accept',
  reject: 'reject',
  withdraw: 'withdraw',
} as const satisfies Record<string, QuoteAction>;
const NEW_VERSION: QuoteAction = 'new_version';

const DONE_KEYS = {
  send: 'quotes.status.done.send',
  accept: 'quotes.status.done.accept',
  reject: 'quotes.status.done.reject',
  withdraw: 'quotes.status.done.withdraw',
} as const satisfies Record<QuoteStatusChange['action'], string>;

/**
 * The offert's status actions (#121): only the ones the server allows now
 * (`allowed_actions`). **Markera som accepterad** asks whether the deal is won before the
 * request, **Markera som avböjd** needs an **Orsak**, an expired quote is sent again with
 * a new **Giltig till**. **Förbered e-post** prepares a draft and never sends (R1).
 */
export function QuoteStatusActions({
  quote,
  resendValidUntil,
  onChanged,
  onConflict,
}: QuoteStatusActionsProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<Asking>(null);
  const allowed = quote.allowed_actions ?? [];
  const can = (action: QuoteAction) => allowed.includes(action);

  /** The error a dialog shows next to its field, or null when it was handled here. */
  function handle(error: unknown): string | null {
    if (error instanceof ApiError && error.code === 'stale_write') {
      setAsking(null);
      onConflict();
      return null;
    }
    if (error instanceof ApiError && error.code === 'invalid_field') return errorMessage(error);
    setAsking(null);
    toast({ message: error instanceof ApiError ? errorMessage(error) : t('errors.generic') });
    return null;
  }

  async function change(body: Omit<QuoteStatusChange, 'expected_updated_at'>) {
    setBusy(true);
    try {
      const result = await changeQuoteStatus(slug, quote.id, {
        ...body,
        expected_updated_at: quote.updated_at,
      });
      setAsking(null);
      if (result.deal_moved) {
        // The Affär moved: its page, the kanban and the lists show the new stage.
        await queryClient.invalidateQueries({ queryKey: ['org', slug] });
      }
      await onChanged(result.quote, false, t(DONE_KEYS[body.action]));
      return null;
    } catch (error) {
      return handle(error);
    } finally {
      setBusy(false);
    }
  }

  /** "Markera som skickad" without a dialog: a field error (a "Giltig till" already past)
   * has no field to sit next to, so it is a toast rather than lost. */
  async function sendNow() {
    const message = await change({ action: 'send' });
    if (message) toast({ message });
  }

  async function newVersion() {
    setBusy(true);
    try {
      const created = await newQuoteVersion(slug, quote.id, quote.updated_at);
      await onChanged(created.quote, true);
    } catch (error) {
      handle(error);
    } finally {
      setBusy(false);
    }
  }

  const expired = quote.status === 'expired';
  return (
    <div className="quote-actions" role="group" aria-label={t('quotes.status.label')}>
      {can(SEND_ACTIONS.send) && (
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() => (expired ? setAsking('resend') : void sendNow())}
        >
          {expired ? t('quotes.status.resend') : t('quotes.status.send')}
        </button>
      )}
      {can(SEND_ACTIONS.accept) && (
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => setAsking('accept')}
        >
          {t('quotes.status.accept')}
        </button>
      )}
      {can(SEND_ACTIONS.reject) && (
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => setAsking('reject')}
        >
          {t('quotes.status.reject')}
        </button>
      )}
      {can(SEND_ACTIONS.withdraw) && (
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => void change({ action: 'withdraw' })}
        >
          {t('quotes.status.withdraw')}
        </button>
      )}
      {can(NEW_VERSION) && (
        <button type="button" className="button" disabled={busy} onClick={() => void newVersion()}>
          {t('quotes.status.newVersion')}
        </button>
      )}
      <QuoteDraftButton quote={quote} />
      {asking === 'accept' && (
        <DraftFrame alert title={t('quotes.status.accept')} onClose={() => setAsking(null)}>
          <p>{t('quotes.status.moveToWon')}</p>
          <div className="dialog__actions">
            <button type="button" className="button" onClick={() => setAsking(null)}>
              {t('companies.cancel')}
            </button>
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void change({ action: 'accept', move_deal_to_won: false })}
            >
              {t('quotes.status.no')}
            </button>
            <button
              type="button"
              className="button button--primary"
              disabled={busy}
              onClick={() => void change({ action: 'accept', move_deal_to_won: true })}
            >
              {t('quotes.status.yes')}
            </button>
          </div>
        </DraftFrame>
      )}
      {asking === 'reject' && (
        <ReasonDialog
          busy={busy}
          onCancel={() => setAsking(null)}
          onSubmit={(reason) => change({ action: 'reject', reason })}
        />
      )}
      {asking === 'resend' && (
        <ResendDialog
          busy={busy}
          initial={resendValidUntil}
          onCancel={() => setAsking(null)}
          onSubmit={(validUntil) => change({ action: 'send', valid_until: validUntil })}
        />
      )}
    </div>
  );
}

function ReasonDialog({
  busy,
  onCancel,
  onSubmit,
}: {
  busy: boolean;
  onCancel: () => void;
  onSubmit: (reason: string) => Promise<string | null>;
}) {
  const { t } = useTranslation();
  const fieldId = useId();
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reason.trim()) {
      setError(t('quotes.errors.reasonRequired'));
      return;
    }
    setError(await onSubmit(reason.trim()));
  }

  return (
    <DraftFrame title={t('quotes.status.reject')} onClose={onCancel}>
      <form className="company-form" onSubmit={(event) => void submit(event)} noValidate>
        <div className="company-form__field">
          <label htmlFor={fieldId}>{t('quotes.status.reason')}</label>
          <textarea
            id={fieldId}
            rows={3}
            maxLength={2000}
            value={reason}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${fieldId}-error` : undefined}
            onChange={(e) => setReason(e.target.value)}
          />
          {error && (
            <span id={`${fieldId}-error`} className="company-form__error">
              {error}
            </span>
          )}
        </div>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy}>
            {t('quotes.status.reject')}
          </button>
        </div>
      </form>
    </DraftFrame>
  );
}

function ResendDialog({
  busy,
  initial,
  onCancel,
  onSubmit,
}: {
  busy: boolean;
  initial: string;
  onCancel: () => void;
  onSubmit: (validUntil: string) => Promise<string | null>;
}) {
  const { t } = useTranslation();
  const fieldId = useId();
  const [validUntil, setValidUntil] = useState(initial);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!validUntil) {
      setError(t('quotes.errors.validUntilRequired'));
      return;
    }
    setError(await onSubmit(validUntil));
  }

  return (
    <DraftFrame title={t('quotes.status.resend')} onClose={onCancel}>
      <form className="company-form" onSubmit={(event) => void submit(event)} noValidate>
        <p>{t('quotes.status.resendHint')}</p>
        <div className="company-form__field">
          <label htmlFor={fieldId}>{t('fields.quote.valid_until.label')}</label>
          <input
            id={fieldId}
            type="date"
            value={validUntil}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${fieldId}-error` : undefined}
            onChange={(e) => setValidUntil(e.target.value)}
          />
          {error && (
            <span id={`${fieldId}-error`} className="company-form__error">
              {error}
            </span>
          )}
        </div>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy}>
            {t('quotes.status.resend')}
          </button>
        </div>
      </form>
    </DraftFrame>
  );
}

/**
 * **Förbered e-post** (#121): the organization's **Offert** template to the quote's
 * Kontaktperson, opened in the member's own mail program like **Öppna utkast**. The
 * quote's status does not change; **Markera som skickad** is the member's own step.
 * With a PDF on the quote it is **Förbered e-post med offert** (#122): the Outlook draft
 * gets the current version attached; a fallback without attachments offers the download.
 * A Gmail user (#124) reads **Öppna i Gmail**: Gmail's compose window takes no attachment,
 * so with a PDF the button says it is attached by hand.
 */
function QuoteDraftButton({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const pdfs = useQuotePdfs(quote.id);
  const hasPdf = (pdfs.data?.attachments.length ?? 0) > 0;
  const hintId = useId();
  const gmailHintId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const noContact = quote.contact_person === null;
  const { step, open, close, method } = useOpenDraft({ id: quote.id }, !noContact, (openAnyway) =>
    prepareQuoteDraft(organization.slug, quote.id, openAnyway),
  );
  const gmail = method === 'gmail';
  const label = gmail
    ? t('followUps.draft.openGmail')
    : hasPdf
      ? t('quotes.status.prepareDraftWithPdf')
      : t('quotes.status.prepareDraft');
  const gmailPdfHint = gmail && hasPdf && !noContact;
  const describedBy = noContact ? hintId : gmailPdfHint ? gmailHintId : undefined;

  function dismiss() {
    close();
    buttonRef.current?.focus();
  }

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className="button"
        disabled={noContact || step.kind === 'busy'}
        aria-describedby={describedBy}
        onClick={() => open()}
      >
        {label}
      </button>
      {noContact && (
        <span id={hintId} className="company-form__hint">
          {t('quotes.status.draftNeedsContact')}
        </span>
      )}
      {gmailPdfHint && (
        <span id={gmailHintId} className="company-form__hint">
          {t('quotes.status.gmailPdfHint')}
        </span>
      )}
      {step.kind === 'missing' && (
        <DraftFrame alert title={label} onClose={dismiss}>
          <p>{t('followUps.draft.missing', { list: step.missing.join(', ') })}</p>
          <div className="dialog__actions">
            <button type="button" className="button" onClick={dismiss}>
              {t('followUps.cancel')}
            </button>
            <button type="button" className="button button--primary" onClick={() => open(true)}>
              {t('followUps.draft.openAnyway')}
            </button>
          </div>
        </DraftFrame>
      )}
      {step.kind === 'outlook' && (
        <DraftFrame title={label} onClose={dismiss}>
          <div className="compose__done" role="status">
            <p>{t('followUps.draft.created')}</p>
            <PdfNote result={step.result} />
            {step.url && (
              <a href={step.url} target="_blank" rel="noopener noreferrer">
                {t('mail.compose.openBlocked')}
              </a>
            )}
          </div>
          <div className="dialog__actions">
            <button type="button" className="button button--primary" onClick={dismiss}>
              {t('mail.compose.done')}
            </button>
          </div>
        </DraftFrame>
      )}
      {step.kind === 'server' && (
        <DraftFrame title={label} onClose={dismiss}>
          <PdfNote result={step.result} />
          <ServerDraftSteps
            result={step.result}
            contactId={quote.contact_person_id ?? ''}
            onDone={dismiss}
          />
        </DraftFrame>
      )}
      {step.kind === 'fallback' && (
        <DraftFrame title={label} onClose={dismiss}>
          <PdfNote result={step.result} />
          <FallbackSteps
            result={step.result}
            delivered={step.delivered}
            gmail={step.gmail}
            contactId={quote.contact_person_id ?? ''}
            onDone={dismiss}
          />
        </DraftFrame>
      )}
    </>
  );
}

/** What happened to the quote's PDF in "Förbered e-post med offert" (#122). */
function PdfNote({ result }: { result: QuoteDraftResult }) {
  const { t } = useTranslation();
  const attachment = result.attachment;
  if (!attachment) return null;
  if (attachment.attached) {
    return <p>{t('quotes.pdf.attached', { version: attachment.version })}</p>;
  }
  return (
    <p className="quote-pdf__fallback" role="note">
      {t('quotes.pdf.notAttached')}{' '}
      <a href={attachment.download_url} download={attachment.file_name}>
        {t('quotes.pdf.downloadPdf')}
      </a>
    </p>
  );
}

/** "Ersätter OFF-…" and "Ersatt av OFF-…": the versions on either side (#121). */
export function QuoteVersionLinks({
  quote,
  onOpen,
}: {
  quote: Quote;
  onOpen: (quoteId: string) => void;
}) {
  const { t } = useTranslation();
  const older = quote.supersedes ?? null;
  const newer = quote.superseded_by ?? null;
  if (!older && !newer) return null;
  return (
    <p className="quote-panel__versions">
      {newer && (
        <span>
          {t('quotes.versions.supersededBy')}{' '}
          <button type="button" className="button--link" onClick={() => onOpen(newer.id)}>
            {newer.quote_number}
          </button>
        </span>
      )}
      {older && (
        <span>
          {t('quotes.versions.supersedes')}{' '}
          {older.deleted ? (
            older.quote_number
          ) : (
            <button type="button" className="button--link" onClick={() => onOpen(older.id)}>
              {older.quote_number}
            </button>
          )}
        </span>
      )}
    </p>
  );
}
