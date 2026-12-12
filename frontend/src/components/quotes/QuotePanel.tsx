import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { recordUrl } from '@/api/patchRecord';
import {
  createQuote,
  type Quote,
  type QuoteLink,
  type QuoteTier,
  type QuoteValues,
  restoreQuote,
  updateQuote,
  useQuote,
  useQuoteSettings,
  useQuoteTiers,
  useRefreshQuotes,
} from '@/api/quotes';
import { MemberPicker } from '@/components/members/MemberPicker';
import type { OwnerInfo } from '@/components/members/OwnerCell';
import { DeletedRecordBanner } from '@/components/records/DeletedRecordBanner';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { useToast } from '@/components/toast/Toast';
import { ContactCombobox } from '@/features/deals/ContactCombobox';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { type AmountInterval, amountInput } from '@/lib/money';
import { useSession } from '@/lib/session';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { AmountInput, parseAmountInput } from './AmountInput';
import { QuoteStatusBadge } from './quoteDisplay';
import { QuotePdfSection } from './QuotePdfSection';
import { QuoteStatusActions, QuoteVersionLinks } from './QuoteStatusActions';
import '@/features/companies/companies.css';
import '@/features/people/people.css';
import './quotes.css';

/** The deal a new quote is created on, as its record page knows it. */
export interface QuoteDealContext {
  id: string;
  name: string;
  companyId: string | null;
  contact: QuoteLink | null;
  amountMinor: number | null;
  currency: string;
  interval: AmountInterval;
  /** A sponsorship deal's quote names its package (#49) instead of a tier. */
  sponsorship: boolean;
  sponsorshipPackage: { id: string; name: string; is_active: boolean } | null;
}

interface QuotePanelProps {
  /** The quote to show and edit; leave out (with `deal`) for "Ny offert". */
  quoteId?: string | null;
  deal?: QuoteDealContext;
  onClose: () => void;
}

const PERIODS = {
  one_time: 'fields.quote.billing_period.one_time',
  monthly: 'fields.quote.billing_period.monthly',
  yearly: 'fields.quote.billing_period.yearly',
} as const;

function isPeriod(value: string): value is AmountInterval {
  return Object.hasOwn(PERIODS, value);
}

/** The deal's name, an en dash and "offert", like the API's default title. */
export function defaultQuoteTitle(dealName: string): string {
  return `${dealName} – offert`;
}

/** Today in Stockholm plus `days`, as YYYY-MM-DD. */
export function validUntilFrom(days: number, now: Date = new Date()): string {
  const [year, month, day] = formatDate(now).split('-').map(Number);
  const date = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, (day ?? 1) + days));
  return date.toISOString().slice(0, 10);
}

/**
 * The side panel "Ny offert" and a quote's own panel (#120): every field editable in
 * place, tier prefill, Swedish amounts, the status badge and the quote's Historik. A save
 * sends the version the panel read (`updated_at`); when someone else saved first, the
 * panel says so and keeps what the user typed (nothing is overwritten).
 */
export function QuotePanel({ quoteId = null, deal, onClose }: QuotePanelProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const refresh = useRefreshQuotes();
  const headingId = useId();
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [currentId, setCurrentId] = useState<string | null>(quoteId);
  const loaded = useQuote(currentId);
  const settings = useQuoteSettings();
  // The version the form edits: kept until a save or "Ladda om", whatever refetches.
  const [base, setBase] = useState<Quote | null>(null);
  const [epoch, setEpoch] = useState(0);
  const [conflict, setConflict] = useState(false);
  const [restoring, setRestoring] = useState(false);
  if (loaded.data && (!base || base.id !== loaded.data.id)) setBase(loaded.data);
  const quote = base && base.id === currentId ? base : null;

  useEffect(() => {
    headingRef.current?.focus();
  }, [currentId]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return;
      onClose();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  async function reload() {
    const fresh = await loaded.refetch();
    if (fresh.data) setBase(fresh.data);
    setConflict(false);
    setEpoch((n) => n + 1);
  }

  function onConflict() {
    setConflict(true);
    toast({
      message: t('quotes.staleWrite'),
      action: { label: t('quotes.reload'), onClick: reload },
    });
  }

  async function onSaved(saved: Quote, created: boolean, message?: string) {
    setBase(saved);
    setEpoch((n) => n + 1);
    setConflict(false);
    if (created) {
      setCurrentId(saved.id);
      toast({ message: t('quotes.created', { number: saved.quote_number }) });
    } else {
      toast({ message: message ?? t('quotes.saved') });
    }
    await refresh();
  }

  async function restore() {
    if (!quote) return;
    setRestoring(true);
    try {
      await onSaved((await restoreQuote(slug, quote.id)).quote, false);
    } finally {
      setRestoring(false);
    }
  }

  const creating = currentId === null;
  const validityDays = settings.data?.default_validity_days ?? 30;
  const deleted = Boolean(quote?.deleted_at);

  return (
    <aside className="quote-panel" aria-labelledby={headingId}>
      <div className="quote-panel__header">
        <h2 id={headingId} ref={headingRef} tabIndex={-1} className="quote-panel__title">
          {quote && <span className="quote-panel__number">{quote.quote_number}</span>}
          {quote ? quote.title : t('quotes.new')}
        </h2>
        <button
          type="button"
          className="button"
          aria-label={t('quotes.closePanel')}
          onClick={onClose}
        >
          ×
        </button>
      </div>
      {deleted && <DeletedRecordBanner onRestore={() => void restore()} restoring={restoring} />}
      {quote && (
        <div className="quote-panel__links">
          <QuoteStatusBadge status={quote.status} />
          {quote.deal && (
            <span>
              {t('fields.quote.deal.label')}:{' '}
              <Link to={recordUrl(slug, 'deal', quote.deal.id)}>{quote.deal.name}</Link>
            </span>
          )}
          {quote.company && (
            <span>
              {t('quotes.columns.company')}:{' '}
              <Link to={recordUrl(slug, 'company', quote.company.id)}>{quote.company.name}</Link>
            </span>
          )}
        </div>
      )}
      {quote && <QuoteVersionLinks quote={quote} onOpen={setCurrentId} />}
      {quote?.status === 'rejected' && quote.decision_reason && (
        <p className="quote-panel__reason">
          {t('quotes.status.reasonShown', { reason: quote.decision_reason })}
        </p>
      )}
      {quote && !deleted && (
        <Can permission="records.write">
          <QuoteStatusActions
            quote={quote}
            resendValidUntil={validUntilFrom(validityDays)}
            onChanged={onSaved}
            onConflict={onConflict}
          />
        </Can>
      )}
      {quote && !deleted && <QuotePdfSection quoteId={quote.id} />}
      {creating && deal && <QuoteStatusBadge status="draft" />}
      {conflict && (
        <div className="quote-panel__conflict" role="alert">
          <span>{t('quotes.staleWrite')}</span>
          <button type="button" className="button" onClick={() => void reload()}>
            {t('quotes.reload')}
          </button>
        </div>
      )}
      {!creating && loaded.isError && !quote ? (
        <p role="alert">
          {loaded.error instanceof ApiError ? errorMessage(loaded.error) : t('errors.generic')}
        </p>
      ) : (creating && !deal) || (!creating && !quote) || (creating && settings.isPending) ? (
        <p role="status">{t('common.loading')}</p>
      ) : (
        <QuoteForm
          key={`${quote?.id ?? 'new'}:${epoch}`}
          quote={quote}
          deal={deal}
          validityDays={validityDays}
          readOnly={deleted}
          onSaved={onSaved}
          onConflict={onConflict}
          onCancel={onClose}
        />
      )}
      {quote && (
        <section className="quote-panel__section" aria-labelledby={`${headingId}-history`}>
          <h3 id={`${headingId}-history`}>{t('quotes.history')}</h3>
          <RecordTimeline entityType="quote" entityId={quote.id} />
        </section>
      )}
    </aside>
  );
}

interface QuoteFormProps {
  quote: Quote | null;
  deal?: QuoteDealContext;
  validityDays: number;
  readOnly: boolean;
  onSaved: (quote: Quote, created: boolean) => Promise<void>;
  onConflict: () => void;
  onCancel: () => void;
}

type FieldErrors = Partial<Record<string, string>>;

function FieldError({ message }: { message: string | undefined }) {
  return message ? <span className="company-form__error">{message}</span> : null;
}

/** "12" → 12, "" → null; a negative or broken number is an error. */
function parseCount(
  text: string,
): { ok: true; value: number | null } | { ok: false; negative: boolean } {
  const trimmed = text.trim().replace(/\s/g, '');
  if (!trimmed) return { ok: true, value: null };
  if (/^[-−–]/.test(trimmed)) return { ok: false, negative: true };
  if (!/^\d{1,10}$/.test(trimmed)) return { ok: false, negative: false };
  return { ok: true, value: Number(trimmed) };
}

function QuoteForm({
  quote,
  deal,
  validityDays,
  readOnly: deletedQuote,
  onSaved,
  onConflict,
  onCancel,
}: QuoteFormProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const session = useSession();
  const canEdit = usePermission('records.write');
  const tiers = useQuoteTiers();
  const ids = useId();
  const id = (field: string) => `${ids}-${field}`;
  const readOnly = deletedQuote || !canEdit;

  const [title, setTitle] = useState(quote?.title ?? (deal ? defaultQuoteTitle(deal.name) : ''));
  const [tierId, setTierId] = useState(quote?.tier_id ?? '');
  const [amount, setAmount] = useState(
    amountInput(quote ? quote.amount_minor : (deal?.amountMinor ?? null)),
  );
  const [currency, setCurrency] = useState(
    quote?.currency ?? deal?.currency ?? organization.currency,
  );
  const [period, setPeriod] = useState<AmountInterval>(
    quote?.billing_period ?? deal?.interval ?? 'one_time',
  );
  const [valueDescription, setValueDescription] = useState(quote?.value_description ?? '');
  const [invoices, setInvoices] = useState(
    quote?.invoice_volume_per_month === null || quote?.invoice_volume_per_month === undefined
      ? ''
      : String(quote.invoice_volume_per_month),
  );
  const [binding, setBinding] = useState(
    quote?.binding_months === null || quote?.binding_months === undefined
      ? ''
      : String(quote.binding_months),
  );
  const [validUntil, setValidUntil] = useState(
    quote ? (quote.valid_until ?? '') : validUntilFrom(validityDays),
  );
  const [contact, setContact] = useState<QuoteLink | null>(
    quote ? quote.contact_person : (deal?.contact ?? null),
  );
  const [ownerId, setOwnerId] = useState<string | null>(
    quote ? quote.owner_user_id : (session.data?.user.id ?? null),
  );
  const [notes, setNotes] = useState(quote?.notes ?? '');
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);

  const companyId = quote?.company_id ?? deal?.companyId ?? null;
  const sponsorship = quote ? quote.sponsorship_package !== null : Boolean(deal?.sponsorship);
  const sponsorshipPackage = quote ? quote.sponsorship_package : (deal?.sponsorshipPackage ?? null);
  const tierList: QuoteTier[] = (tiers.data ?? []).filter((x) => x.is_active || x.id === tierId);

  function chooseTier(next: string) {
    setTierId(next);
    const tier = tiers.data?.find((x) => x.id === next);
    if (!tier) return;
    // The tier's defaults, all still editable.
    if (tier.default_amount_minor !== null) setAmount(amountInput(tier.default_amount_minor));
    setCurrency(tier.currency);
    setPeriod(tier.billing_period);
    if (tier.invoice_quota_per_month !== null) setInvoices(String(tier.invoice_quota_per_month));
    if (tier.binding_months !== null) setBinding(String(tier.binding_months));
  }

  /** Every field's value, or null with the errors shown. */
  function collect(): QuoteValues | null {
    const found: FieldErrors = {};
    if (!title.trim()) found.title = t('quotes.errors.titleRequired');
    const parsedAmount = parseAmountInput(amount);
    const parsedInvoices = parseCount(invoices);
    if (!parsedInvoices.ok) {
      found.invoice_volume_per_month = parsedInvoices.negative
        ? t('quotes.errors.invoiceVolumeNegative')
        : t('quotes.errors.wholeNumber');
    }
    const parsedBinding = parseCount(binding);
    if (!parsedBinding.ok) {
      found.binding_months = parsedBinding.negative
        ? t('quotes.errors.bindingNegative')
        : t('quotes.errors.wholeNumber');
    }
    if (!/^[A-Za-z]{3}$/.test(currency.trim())) found.currency = t('quotes.errors.currency');
    setErrors(found);
    if (
      Object.keys(found).length > 0 ||
      !parsedAmount.ok ||
      !parsedInvoices.ok ||
      !parsedBinding.ok
    ) {
      return null;
    }
    return {
      title: title.trim(),
      ...(sponsorship ? {} : { tier_id: tierId || null }),
      amount_minor: parsedAmount.minor,
      currency: currency.trim().toUpperCase(),
      billing_period: period,
      value_description: valueDescription.trim() || null,
      invoice_volume_per_month: parsedInvoices.value,
      binding_months: parsedBinding.value,
      valid_until: validUntil || null,
      contact_person_id: contact?.id ?? null,
      owner_user_id: ownerId,
      notes: notes.trim() || null,
    };
  }

  /** Only what differs from the quote as it was read. */
  function changed(values: QuoteValues, from: Quote): QuoteValues {
    const out: Record<string, unknown> = {};
    for (const [field, value] of Object.entries(values)) {
      if ((from as unknown as Record<string, unknown>)[field] !== value) out[field] = value;
    }
    return out as QuoteValues;
  }

  function showServerError(error: unknown) {
    if (!(error instanceof ApiError)) {
      setFormError(t('errors.generic'));
      return;
    }
    if (error.code === 'stale_write') {
      onConflict();
      return;
    }
    if (error.code === 'owner_not_assignable') {
      setErrors({ owner_user_id: t('companies.errors.owner') });
      return;
    }
    const field = typeof error.details.field === 'string' ? error.details.field : null;
    if (error.code === 'invalid_field' && field) {
      const message = errorMessage(error);
      const key = field === 'amount' ? 'amount_minor' : field;
      setErrors({
        [key]: message === t('errors.generic') ? t('companies.errors.invalid') : message,
      });
      return;
    }
    setFormError(errorMessage(error));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitted(true);
    setFormError(null);
    const values = collect();
    if (!values) return;
    const body = quote ? changed(values, quote) : values;
    if (quote && Object.keys(body).length === 0) return;
    setBusy(true);
    try {
      if (quote) {
        const saved = await updateQuote(organization.slug, quote.id, body, quote.updated_at);
        await onSaved(saved.quote, false);
      } else if (deal) {
        const saved = await createQuote(organization.slug, { ...body, deal_id: deal.id });
        await onSaved(saved.quote, true);
      }
    } catch (error) {
      showServerError(error);
    } finally {
      setBusy(false);
    }
  }

  const ownerInfo = ((): OwnerInfo | null => {
    if (!ownerId) return null;
    if (quote?.owner && quote.owner.id === ownerId) {
      return { ...quote.owner, readOnly: false };
    }
    const name = ownerId === session.data?.user.id ? session.data.user.display_name : '';
    return { id: ownerId, name, active: true, readOnly: false };
  })();
  // "(har lämnat)": the owner left the organization; the next person reassigns (#31).
  const leftOwner =
    quote?.owner && !quote.owner.active && quote.owner.id === ownerId ? quote.owner.name : null;

  return (
    <form className="company-form" onSubmit={(event) => void submit(event)} noValidate>
      <fieldset disabled={readOnly || busy} className="company-form__grid">
        <div className="company-form__field company-form__wide">
          <label htmlFor={id('title')}>{t('fields.quote.title.label')}</label>
          <input
            id={id('title')}
            maxLength={200}
            value={title}
            aria-invalid={errors.title ? true : undefined}
            onChange={(e) => setTitle(e.target.value)}
          />
          <FieldError message={errors.title} />
        </div>
        <div className="company-form__field">
          {sponsorship ? (
            <>
              <span className="company-form__label">{t('fields.quote.tier.label')}</span>
              <span className="quote-panel__readonly">
                {sponsorshipPackage
                  ? sponsorshipPackage.is_active
                    ? sponsorshipPackage.name
                    : t('quotes.inactive', { name: sponsorshipPackage.name })
                  : t('quotes.noTier')}
              </span>
            </>
          ) : (
            <>
              <label htmlFor={id('tier')}>{t('fields.quote.tier.label')}</label>
              <select id={id('tier')} value={tierId} onChange={(e) => chooseTier(e.target.value)}>
                <option value="">{t('quotes.noTier')}</option>
                {tierList.map((tier) => (
                  <option key={tier.id} value={tier.id}>
                    {tier.is_active ? tier.name : t('quotes.inactive', { name: tier.name })}
                  </option>
                ))}
              </select>
              <FieldError message={errors.tier_id} />
            </>
          )}
        </div>
        <div className="company-form__field">
          <label htmlFor={id('amount')}>{t('fields.quote.amount.label')}</label>
          <AmountInput
            id={id('amount')}
            value={amount}
            onChange={setAmount}
            validate={submitted}
            serverError={errors.amount_minor ?? null}
          />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('currency')}>{t('fields.quote.currency.label')}</label>
          <input
            id={id('currency')}
            maxLength={3}
            value={currency}
            aria-invalid={errors.currency ? true : undefined}
            onChange={(e) => setCurrency(e.target.value)}
          />
          <FieldError message={errors.currency} />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('period')}>{t('fields.quote.billing_period.label')}</label>
          <select
            id={id('period')}
            value={period}
            onChange={(e) => {
              if (isPeriod(e.target.value)) setPeriod(e.target.value);
            }}
          >
            <option value="one_time">{t(PERIODS.one_time)}</option>
            <option value="monthly">{t(PERIODS.monthly)}</option>
            <option value="yearly">{t(PERIODS.yearly)}</option>
          </select>
        </div>
        <div className="company-form__field">
          <label htmlFor={id('invoices')}>{t('fields.quote.invoice_volume.label')}</label>
          <input
            id={id('invoices')}
            inputMode="numeric"
            value={invoices}
            aria-invalid={errors.invoice_volume_per_month ? true : undefined}
            onChange={(e) => setInvoices(e.target.value)}
          />
          <FieldError message={errors.invoice_volume_per_month} />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('binding')}>{t('fields.quote.binding_months.label')}</label>
          <input
            id={id('binding')}
            inputMode="numeric"
            value={binding}
            aria-invalid={errors.binding_months ? true : undefined}
            onChange={(e) => setBinding(e.target.value)}
          />
          <FieldError message={errors.binding_months} />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('valid')}>{t('fields.quote.valid_until.label')}</label>
          <input
            id={id('valid')}
            type="date"
            value={validUntil}
            onChange={(e) => setValidUntil(e.target.value)}
          />
          <FieldError message={errors.valid_until} />
        </div>
        <ContactCombobox
          label={t('fields.quote.contact_person.label')}
          value={contact}
          onChange={setContact}
          companyId={companyId}
          disabled={readOnly}
        />
        <div className="company-form__field">
          <span className="company-form__label">{t('fields.quote.owner.label')}</span>
          <MemberPicker
            value={ownerInfo}
            onChange={setOwnerId}
            label={t('fields.quote.owner.label')}
          />
          {leftOwner !== null && (
            <span className="company-form__hint">
              {t('quotes.ownerLeftHint', { name: leftOwner })}
            </span>
          )}
          <FieldError message={errors.owner_user_id} />
        </div>
        <div className="company-form__field company-form__wide">
          <label htmlFor={id('value')}>{t('fields.quote.value_description.label')}</label>
          <textarea
            id={id('value')}
            rows={2}
            maxLength={2000}
            value={valueDescription}
            onChange={(e) => setValueDescription(e.target.value)}
          />
          <FieldError message={errors.value_description} />
        </div>
        <div className="company-form__field company-form__wide">
          <label htmlFor={id('notes')}>{t('fields.quote.notes.label')}</label>
          <textarea
            id={id('notes')}
            rows={3}
            maxLength={10000}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
          <FieldError message={errors.notes} />
        </div>
      </fieldset>
      {formError && (
        <p className="company-form__error" role="alert">
          {formError}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onCancel}>
          {readOnly ? t('companies.close') : t('companies.cancel')}
        </button>
        {!readOnly && (
          <button type="submit" className="button button--primary" disabled={busy}>
            {quote ? t('companies.save') : t('quotes.create')}
          </button>
        )}
      </div>
    </form>
  );
}
