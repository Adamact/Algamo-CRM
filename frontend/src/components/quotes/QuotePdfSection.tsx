import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type ChangeEvent, type DragEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  deleteQuoteAttachment,
  listQuoteAttachments,
  type QuoteAttachment,
  quoteAttachmentsKey,
  restoreQuoteAttachment,
  uploadQuoteAttachment,
} from '@/api/quotes';
import { timelineQueryKey } from '@/api/timeline';
import { useToast } from '@/components/toast/Toast';
import { intlLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

/** The server refuses anything larger (and anything that is not a PDF). */
export const MAX_PDF_BYTES = 10 * 1024 * 1024;

/** The quote's current PDF, shared with "Förbered e-post med offert". */
export function useQuotePdfs(quoteId: string, includeDeleted = false) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: quoteAttachmentsKey(organization.slug, quoteId, includeDeleted),
    queryFn: () => listQuoteAttachments(organization.slug, quoteId, includeDeleted),
  });
}

function formatSize(bytes: number): string {
  const megabytes = bytes / (1024 * 1024);
  const format = new Intl.NumberFormat(intlLocale(), { maximumFractionDigits: 1 });
  return megabytes >= 0.1 ? `${format.format(megabytes)} MB` : `${format.format(bytes / 1024)} kB`;
}

/**
 * **PDF** on the quote panel (#122): "Ladda upp PDF" (or a dropped file), the versions with
 * the current one first ("Version 3 (aktuell)"), each with "Ladda ner" and "Ta bort", and
 * deleted versions under "Visa borttagna" with "Återställ". The file goes to the server
 * as is and is stored encrypted; downloads are attachments, never shown inline.
 */
export function QuotePdfSection({ quoteId }: { quoteId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const headingId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [showDeleted, setShowDeleted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const listing = useQuotePdfs(quoteId, showDeleted);
  const attachments = listing.data?.attachments ?? [];
  const live = attachments.filter((a) => a.deleted_at === null);
  const deleted = attachments.filter((a) => a.deleted_at !== null);

  async function refresh() {
    await queryClient.invalidateQueries({
      queryKey: ['quote-attachments', organization.slug, quoteId],
    });
    await queryClient.invalidateQueries({
      queryKey: timelineQueryKey(organization.slug, 'quote', quoteId),
    });
  }

  function fail(error: unknown) {
    toast({ message: error instanceof ApiError ? errorMessage(error) : t('errors.generic') });
  }

  async function upload(file: File) {
    // By name or by type: some systems report another type for a .pdf file (or none).
    // The server checks the content itself.
    const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
    if (file.size === 0 || file.size > MAX_PDF_BYTES || !isPdf) {
      toast({ message: t('quotes.pdf.invalid') });
      return;
    }
    setBusy(true);
    try {
      const answer = await uploadQuoteAttachment(organization.slug, quoteId, file);
      toast({ message: t(answer.created ? 'quotes.pdf.uploaded' : 'quotes.pdf.alreadyUploaded') });
      await refresh();
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  }

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file) void upload(file);
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files[0];
    if (file && !busy) void upload(file);
  }

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      await refresh();
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="quote-panel__section quote-pdf" aria-labelledby={headingId}>
      <h3 id={headingId}>{t('quotes.pdf.title')}</h3>
      <Can permission="records.write">
        <div
          className={`quote-pdf__drop${dragging ? ' quote-pdf__drop--active' : ''}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <input
            ref={inputRef}
            type="file"
            accept="application/pdf,.pdf"
            className="visually-hidden"
            tabIndex={-1}
            aria-hidden="true"
            aria-label={t('quotes.pdf.upload')}
            onChange={onPick}
          />
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => inputRef.current?.click()}
          >
            {busy ? t('quotes.pdf.uploading') : t('quotes.pdf.upload')}
          </button>
          <span className="quote-pdf__hint">{t('quotes.pdf.dropHint')}</span>
        </div>
      </Can>
      {listing.isPending ? (
        <p role="status">{t('common.loading')}</p>
      ) : listing.isError ? (
        <p className="quote-pdf__empty">{t('errors.generic')}</p>
      ) : live.length === 0 ? (
        <p className="quote-pdf__empty">{t('quotes.pdf.empty')}</p>
      ) : (
        <ul className="quote-pdf__list">
          {live.map((attachment) => (
            <PdfRow
              key={attachment.id}
              attachment={attachment}
              busy={busy}
              onDelete={() => run(() => deleteQuoteAttachment(organization.slug, attachment.id))}
            />
          ))}
        </ul>
      )}
      <button
        type="button"
        className="button--link quote-pdf__toggle"
        aria-expanded={showDeleted}
        onClick={() => setShowDeleted((value) => !value)}
      >
        {showDeleted ? t('quotes.pdf.hideDeleted') : t('quotes.pdf.showDeleted')}
      </button>
      {showDeleted && !listing.isPending && !listing.isError && deleted.length === 0 && (
        <p className="quote-pdf__empty">{t('quotes.pdf.noDeleted')}</p>
      )}
      {showDeleted && deleted.length > 0 && (
        <ul className="quote-pdf__list quote-pdf__list--deleted">
          {deleted.map((attachment) => (
            <PdfRow
              key={attachment.id}
              attachment={attachment}
              busy={busy}
              onRestore={() => run(() => restoreQuoteAttachment(organization.slug, attachment.id))}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function PdfRow({
  attachment,
  busy,
  onDelete,
  onRestore,
}: {
  attachment: QuoteAttachment;
  busy: boolean;
  onDelete?: () => void;
  onRestore?: () => void;
}) {
  const { t } = useTranslation();
  const label = attachment.is_current
    ? t('quotes.pdf.current', { version: attachment.version })
    : t('quotes.pdf.version', { version: attachment.version });
  return (
    <li className="quote-pdf__item">
      <div className="quote-pdf__text">
        <strong>{label}</strong>
        {attachment.deleted_at && (
          <span className="quote-pdf__deleted">{t('quotes.pdf.deleted')}</span>
        )}
        <span className="quote-pdf__meta">
          {t('quotes.pdf.meta', {
            name: attachment.file_name,
            size: formatSize(attachment.size_bytes),
            date: formatDate(attachment.created_at),
          })}
        </span>
      </div>
      <div className="quote-pdf__actions">
        {!attachment.deleted_at && (
          <a className="button" href={attachment.download_url} download={attachment.file_name}>
            {t('quotes.pdf.download')}
          </a>
        )}
        {onDelete && (
          <Can permission="records.delete">
            <button type="button" className="button" disabled={busy} onClick={onDelete}>
              {t('quotes.pdf.delete')}
            </button>
          </Can>
        )}
        {onRestore && (
          <Can permission="records.restore_own">
            <button type="button" className="button" disabled={busy} onClick={onRestore}>
              {t('quotes.pdf.restore')}
            </button>
          </Can>
        )}
      </div>
    </li>
  );
}
