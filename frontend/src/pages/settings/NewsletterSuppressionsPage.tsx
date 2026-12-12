import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  blockAddress,
  checkSuppression,
  type SuppressionCheck,
  type SuppressionReason,
  SUPPRESSIONS_PAGE,
  useSuppressions,
} from '@/api/newsletter';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useOrg } from '@/org/useOrg';
import { TableScroll } from '@/components/table/TableScroll';

import '@/features/newsletter/newsletter.css';
import './settings.css';

/** The list shows this much of each keyed hash: enough to tell rows apart, no address. */
const HASH_SHOWN = 8;

const REASON_LABELS = {
  unsubscribed: 'newsletter.suppressions.reasons.unsubscribed',
  hard_bounce: 'newsletter.suppressions.reasons.hard_bounce',
  complaint: 'newsletter.suppressions.reasons.complaint',
  manual_opt_out: 'newsletter.suppressions.reasons.manual_opt_out',
  erased: 'newsletter.suppressions.reasons.erased',
  admin_block: 'newsletter.suppressions.reasons.admin_block',
} as const satisfies Record<SuppressionReason, string>;

const SOURCE_LABELS: Record<string, string> = {
  crm_admin: 'newsletter.suppressions.sources.crm_admin',
  crm_manual: 'newsletter.suppressions.sources.crm_manual',
  esp_unsubscribe: 'newsletter.suppressions.sources.esp_unsubscribe',
  esp_bounce: 'newsletter.suppressions.sources.esp_bounce',
  esp_complaint: 'newsletter.suppressions.sources.esp_complaint',
  erasure: 'newsletter.suppressions.sources.erasure',
};

/**
 * Inställningar → Nyhetsbrev → Spärrlista (#139), admins only. Addresses on it never get
 * the newsletter or a batch draft. The list holds keyed hashes, so it never shows an
 * address; one can be checked or blocked, and nothing on it can be deleted.
 */
export function NewsletterSuppressionsPage() {
  const { t } = useTranslation();
  return (
    <>
      <PageHeader title={t('newsletter.suppressions.title')} />
      <p>{t('newsletter.suppressions.intro')}</p>
      <CheckAddress />
      <BlockAddress />
      <SuppressionTable />
    </>
  );
}

function CheckAddress() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const ids = useId();
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SuppressionCheck | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await checkSuppression(organization.slug, email.trim()));
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="newsletter-settings__form"
      aria-labelledby={`${ids}-title`}
      onSubmit={(event) => void submit(event)}
    >
      <h2 id={`${ids}-title`}>{t('newsletter.suppressions.check.title')}</h2>
      <label htmlFor={`${ids}-email`}>{t('newsletter.suppressions.check.email')}</label>
      <input
        id={`${ids}-email`}
        type="email"
        required
        maxLength={320}
        autoComplete="off"
        value={email}
        onChange={(event) => {
          setEmail(event.target.value);
          setResult(null);
        }}
      />
      <span>
        <button type="submit" className="button" disabled={busy || !email.trim()}>
          {t('newsletter.suppressions.check.submit')}
        </button>
      </span>
      {error && <p role="alert">{error}</p>}
      {result && (
        <p role="status">
          {result.suppressed && result.reason
            ? t('newsletter.suppressions.check.suppressed', {
                date: result.created_at ? formatDate(result.created_at) : '',
                reason: t(REASON_LABELS[result.reason]),
              })
            : t('newsletter.suppressions.check.notSuppressed')}
        </p>
      )}
    </form>
  );
}

function BlockAddress() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const ids = useId();
  const [email, setEmail] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await blockAddress(organization.slug, email.trim(), note.trim() || null);
      setEmail('');
      setNote('');
      toast({
        message: result.already_suppressed
          ? t('newsletter.suppressions.block.already', {
              date: formatDate(result.suppression.created_at),
            })
          : t('newsletter.suppressions.block.done'),
      });
      await queryClient.invalidateQueries({
        queryKey: ['org', organization.slug, 'newsletter', 'suppressions'],
      });
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="newsletter-settings__form"
      aria-labelledby={`${ids}-title`}
      onSubmit={(event) => void submit(event)}
    >
      <h2 id={`${ids}-title`}>{t('newsletter.suppressions.block.title')}</h2>
      <label htmlFor={`${ids}-email`}>{t('newsletter.suppressions.block.email')}</label>
      <input
        id={`${ids}-email`}
        type="email"
        required
        maxLength={320}
        autoComplete="off"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
      />
      <label htmlFor={`${ids}-note`}>{t('newsletter.suppressions.block.note')}</label>
      <textarea
        id={`${ids}-note`}
        rows={2}
        maxLength={2000}
        value={note}
        onChange={(event) => setNote(event.target.value)}
      />
      <span>
        <button type="submit" className="button button--primary" disabled={busy || !email.trim()}>
          {t('newsletter.suppressions.block.submit')}
        </button>
      </span>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}

function SuppressionTable() {
  const { t } = useTranslation();
  const [offset, setOffset] = useState(0);
  const list = useSuppressions(offset);

  if (list.isPending) return <p>{t('newsletter.suppressions.loading')}</p>;
  if (list.isError) return <p role="alert">{t('errors.generic')}</p>;
  const { items, total } = list.data;
  if (total === 0) return <p>{t('newsletter.suppressions.empty')}</p>;

  return (
    <>
      <TableScroll label={t('newsletter.suppressions.caption')}>
        <table className="newsletter-settings__table">
          <caption>{t('newsletter.suppressions.caption')}</caption>
          <thead>
            <tr>
              <th scope="col">{t('newsletter.suppressions.columns.hash')}</th>
              <th scope="col">{t('newsletter.suppressions.columns.reason')}</th>
              <th scope="col">{t('newsletter.suppressions.columns.source')}</th>
              <th scope="col">{t('newsletter.suppressions.columns.date')}</th>
              <th scope="col">{t('newsletter.suppressions.columns.lifted')}</th>
              <th scope="col">{t('newsletter.suppressions.columns.note')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((row) => (
              <tr key={row.id}>
                <td className="newsletter-settings__hash">
                  {row.hash_prefix.slice(0, HASH_SHOWN)}
                </td>
                <td>{t(REASON_LABELS[row.reason])}</td>
                <td>
                  {SOURCE_LABELS[row.source] ? t(SOURCE_LABELS[row.source] as never) : row.source}
                </td>
                <td>{formatDate(row.created_at)}</td>
                <td>
                  {row.lifted_at
                    ? t('newsletter.suppressions.lifted', { date: formatDate(row.lifted_at) })
                    : t('newsletter.suppressions.active')}
                </td>
                <td className="newsletter-settings__note">{row.note ?? '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
      {total > SUPPRESSIONS_PAGE && (
        <div className="newsletter-settings__pager">
          <button
            type="button"
            className="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - SUPPRESSIONS_PAGE))}
          >
            {t('newsletter.suppressions.previous')}
          </button>
          <span>
            {t('newsletter.suppressions.page', {
              from: offset + 1,
              to: Math.min(offset + SUPPRESSIONS_PAGE, total),
              total,
            })}
          </span>
          <button
            type="button"
            className="button"
            disabled={offset + SUPPRESSIONS_PAGE >= total}
            onClick={() => setOffset(offset + SUPPRESSIONS_PAGE)}
          >
            {t('newsletter.suppressions.next')}
          </button>
        </div>
      )}
    </>
  );
}
